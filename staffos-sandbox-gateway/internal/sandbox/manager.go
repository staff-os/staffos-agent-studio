// Package sandbox owns the physical lifecycle of one sandbox container per
// Agent Binding: create, wake, idle down, destroy.
//
// See docs/staffos/sandbox-gateway-design.md for the reasoning behind the
// choices encoded here — in particular §5.3 (why idle sandboxes are paused
// before they are stopped) and §7 (why each sandbox gets its own shellctl
// token).
package sandbox

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"errors"
	"fmt"
	"log/slog"
	"net/http"
	"strings"
	"sync"
	"time"

	"github.com/staff-os/staffos-agent-studio/staffos-sandbox-gateway/internal/config"
	"github.com/staff-os/staffos-agent-studio/staffos-sandbox-gateway/internal/dockerapi"
	"github.com/staff-os/staffos-agent-studio/staffos-sandbox-gateway/internal/snapstore"
)

// Labels the gateway stamps on everything it creates.
//
// OwnerLabel is the load-bearing one: every sweep, adoption and orphan scan
// filters on it, so the gateway can never touch a container it did not create.
// This is lifted straight from staffos-claw, where the same guard
// (com.docker.compose.service) keeps the backend off containers owned by an
// external compose project.
const (
	OwnerLabel  = "staffos.sandbox"
	IDLabel     = "staffos.sandbox.id"
	TenantLabel = "staffos.sandbox.tenant-id"

	// PoolLabel marks a sandbox built ahead of demand and not yet claimed by
	// any tenant. It is what survives a gateway restart: a pooled container's
	// tenant label is empty, and without this the adoption path could not tell
	// it apart from a sandbox whose tenant label was somehow lost.
	PoolLabel     = "staffos.sandbox.pooled"
	OwnerSelector = OwnerLabel + "=1"

	tokenEnvKey = "SHELLCTL_AUTH_TOKEN"
)

// State is the gateway's view of one sandbox's container.
type State string

const (
	StateCreating State = "creating"
	StateRunning  State = "running"
	StatePaused   State = "paused"
	StateStopped  State = "stopped"
)

// DockerClient is the slice of the Engine API the manager needs. It exists so
// the lifecycle can be tested without a daemon.
type DockerClient interface {
	CreateContainer(ctx context.Context, name string, spec dockerapi.ContainerSpec) (string, error)
	StartContainer(ctx context.Context, id string) error
	PauseContainer(ctx context.Context, id string) error
	UnpauseContainer(ctx context.Context, id string) error
	StopContainer(ctx context.Context, id string, timeout time.Duration) error
	RemoveContainer(ctx context.Context, id string) error
	InspectContainer(ctx context.Context, id string) (*dockerapi.ContainerJSON, error)
	ListContainers(ctx context.Context, label string) ([]dockerapi.ContainerSummary, error)
	CreateVolume(ctx context.Context, name string, labels map[string]string) error
	RemoveVolume(ctx context.Context, name string) error
	ConnectNetwork(ctx context.Context, network, containerID string) error
	InspectNetwork(ctx context.Context, name string) error
	InspectImage(ctx context.Context, ref string) error
	PullImage(ctx context.Context, ref string) error
}

// ReadyProbe reports whether shellctl inside the sandbox is answering.
//
// A container being "running" is not the same as its service being up — the
// two-layer health check is borrowed from staffos-claw's DockerComputeProvider.
type ReadyProbe func(ctx context.Context, addr string) error

// Sandbox is one Binding's physical runtime.
type Sandbox struct {
	ID          string
	ContainerID string
	TenantID    string

	// Token is this sandbox's private SHELLCTL_AUTH_TOKEN. The proxy swaps the
	// caller's gateway-wide token for it, so one sandbox's credentials cannot
	// drive another's shellctl even when the network allows the connection.
	Token string

	mu        sync.Mutex
	state     State
	addr      string
	lastSeen  time.Time
	firstSeen time.Time
	// pooled means this sandbox was built ahead of demand and nobody owns it
	// yet. A pooled sandbox is excluded from idle-down and from the orphan
	// report -- it is idle and unattached on purpose, which is exactly what
	// those two read as a problem.
	pooled bool
}

// Pooled reports whether this sandbox is still waiting in the warm pool.
func (s *Sandbox) Pooled() bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.pooled
}

// FirstSeen is when this sandbox was created, or when a restarted gateway
// first adopted it.
func (s *Sandbox) FirstSeen() time.Time {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.firstSeen
}

// Snapshot returns a consistent copy of the mutable fields.
func (s *Sandbox) Snapshot() (state State, addr string, lastSeen time.Time) {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.state, s.addr, s.lastSeen
}

// record captures everything the store keeps, under one lock.
func (s *Sandbox) record() Record {
	s.mu.Lock()
	defer s.mu.Unlock()
	return Record{TenantID: s.TenantID, FirstSeen: s.firstSeen, LastSeen: s.lastSeen}
}

func (s *Sandbox) touch(now time.Time) {
	s.mu.Lock()
	s.lastSeen = now
	s.mu.Unlock()
}

// Manager owns every sandbox on this host.
type Manager struct {
	docker DockerClient
	cfg    config.Config
	probe  ReadyProbe
	log    *slog.Logger
	now    func() time.Time
	store  Store
	snaps  SnapshotStore

	// reconciler is the reverse channel to Dify. Nil means the orphan scan
	// stays a report, which is what phase two shipped.
	reconciler Reconciler

	// snapHTTP talks to shellctl for snapshot capture and restore. It is
	// separate from the proxy's transport because these calls stream whole
	// archives and must not share its keep-alive pool.
	snapHTTP *http.Client

	mu    sync.RWMutex
	boxes map[string]*Sandbox
}

// New builds a Manager. probe may be nil in tests that never wait for
// readiness.
func New(docker DockerClient, cfg config.Config, probe ReadyProbe, log *slog.Logger) *Manager {
	if log == nil {
		log = slog.Default()
	}
	return &Manager{
		docker:   docker,
		cfg:      cfg,
		probe:    probe,
		log:      log,
		now:      time.Now,
		store:    NopStore{},
		snapHTTP: newSnapshotHTTPClient(),
		boxes:    make(map[string]*Sandbox),
	}
}

// WithStore attaches a persistent store for sandbox activity. Without one the
// manager still works; it just forgets every idle clock on restart.
func (m *Manager) WithStore(store Store) *Manager {
	if store != nil {
		m.store = store
	}
	return m
}

// Count returns how many sandboxes this host is holding.
func (m *Manager) Count() int {
	m.mu.RLock()
	defer m.mu.RUnlock()
	return len(m.boxes)
}

// List returns every known sandbox, for the status endpoint.
func (m *Manager) List() []*Sandbox {
	m.mu.RLock()
	defer m.mu.RUnlock()
	out := make([]*Sandbox, 0, len(m.boxes))
	for _, sb := range m.boxes {
		out = append(out, sb)
	}
	return out
}

// Adopt rebuilds the in-memory table from containers already on the host.
//
// Without this a gateway restart orphans every live sandbox: the containers
// keep running, but no request can ever reach them again. Both the id and the
// private token survive in the container itself (label and env), so no
// persistent store is needed for this much.
func (m *Manager) Adopt(ctx context.Context) (int, error) {
	found, err := m.docker.ListContainers(ctx, OwnerSelector)
	if err != nil {
		return 0, fmt.Errorf("list owned containers: %w", err)
	}
	// 升级时接回旧版本创建的沙箱，继续使用原容器及工作卷。
	if label := m.cfg.LegacyOwnerLabel; label != "" && label != OwnerLabel {
		legacy, err := m.docker.ListContainers(ctx, label+"=1")
		if err != nil {
			return 0, fmt.Errorf("list legacy containers: %w", err)
		}
		for _, summary := range legacy {
			if summary.Labels[OwnerLabel] != "1" {
				summary.Labels = map[string]string{
					IDLabel:     summary.Labels[label+".id"],
					TenantLabel: summary.Labels[label+".tenant-id"],
					PoolLabel:   summary.Labels[label+".pooled"],
				}
				found = append(found, summary)
			}
		}
	}
	// A store that cannot be read must not stop the gateway from serving: the
	// worst case is idle clocks starting from now, which is exactly what the
	// no-store deployment does anyway.
	records, err := m.store.Load()
	if err != nil {
		m.log.Warn("could not read persisted sandbox state; idle clocks restart from now", "error", err)
		records = map[string]Record{}
	}
	now := m.now()
	adopted := 0
	for _, summary := range found {
		id := summary.Labels[IDLabel]
		if id == "" {
			m.log.Warn("skipping owned container without an id label", "container", summary.ID)
			continue
		}
		details, err := m.docker.InspectContainer(ctx, summary.ID)
		if err != nil {
			m.log.Warn("skipping owned container that could not be inspected",
				"container", summary.ID, "error", err)
			continue
		}
		sb := &Sandbox{
			ID:          id,
			ContainerID: summary.ID,
			TenantID:    summary.Labels[TenantLabel],
			Token:       details.EnvValue(tokenEnvKey),
			state:       stateOf(details),
			addr:        m.addrOf(details),
			lastSeen:    now,
			firstSeen:   now,
			// Still unclaimed only if the store has no owner for it either --
			// resolved just below, once the record is in hand.
			pooled: summary.Labels[PoolLabel] == "1",
		}
		// Restoring lastSeen is the point of the store: without it a restart
		// resets every idle clock, and "idle for a week" — the only signal the
		// gateway has for an orphan — becomes unusable.
		if rec, ok := records[id]; ok {
			if !rec.LastSeen.IsZero() {
				sb.lastSeen = rec.LastSeen
			}
			if !rec.FirstSeen.IsZero() {
				sb.firstSeen = rec.FirstSeen
			}
			if sb.TenantID == "" {
				sb.TenantID = rec.TenantID
			}
		}
		// A pooled container whose store record names an owner was claimed
		// before the restart. The label cannot be rewritten on a running
		// container, so the record is the authority here -- reading the label
		// alone would hand a live tenant's sandbox back to the pool.
		if sb.pooled && sb.TenantID != "" {
			sb.pooled = false
		}
		if sb.Token == "" {
			// Without the token the gateway cannot authenticate to this
			// sandbox's shellctl, so the container is unusable. Leave it alone
			// rather than deleting someone's Workspace on a guess.
			m.log.Warn("adopted sandbox has no shellctl token; it will fail on use",
				"sandbox", id, "container", summary.ID)
		}
		m.mu.Lock()
		if _, known := m.boxes[id]; known {
			m.mu.Unlock()
			continue
		}
		m.boxes[id] = sb
		m.mu.Unlock()
		adopted++
	}
	return adopted, nil
}

// VerifyNetworks checks at startup that every configured network exists.
//
// Without this the gateway starts, reports healthy, and fails every single
// create — the error only shows up in its logs, while compose and the health
// check both look fine. The egress network is the likely one to be missing:
// it is created by whichever service declares it, not by the gateway.
func (m *Manager) VerifyNetworks(ctx context.Context) error {
	for _, name := range []string{m.cfg.Network, m.cfg.ExtraNetwork} {
		if name == "" {
			continue
		}
		if err := m.docker.InspectNetwork(ctx, name); err != nil {
			if dockerapi.IsNotFound(err) {
				return fmt.Errorf("docker network %q does not exist; "+
					"sandboxes cannot be created without it", name)
			}
			return fmt.Errorf("check docker network %q: %w", name, err)
		}
	}
	return nil
}

// Spec overrides this deployment's container defaults for one sandbox.
//
// Every field's zero value means "use the deployment default", so a zero Spec
// reproduces exactly what the gateway built before this type existed. That is
// what lets an Environment declare only the one thing it cares about — usually
// the image — without having to restate memory, CPU and pids to keep them.
//
// Deliberately not persisted with the sandbox. A paused or stopped container
// keeps its own configuration, and a gateway that restarts adopts containers
// that already exist; there is no moment at which the gateway would have to
// rebuild a container from a spec it was handed earlier.
type Spec struct {
	// Image must have passed Config.ImageAllowed before it reaches here. The
	// manager does not re-check: the caller that accepted the request is the
	// one that can turn a refusal into a 400 instead of a 500.
	Image     string
	MemBytes  int64
	NanoCPUs  int64
	PidsLimit int64
}

// Create allocates volumes and a container for one new Binding, using this
// deployment's defaults.
//
// The returned sandbox is usable: the container is running and shellctl has
// answered. On any failure every partially created resource is removed before
// returning, so a failed create never leaves a half-built sandbox behind.
func (m *Manager) Create(ctx context.Context, tenantID, homeSnapshotRef string) (*Sandbox, error) {
	return m.CreateWithSpec(ctx, tenantID, homeSnapshotRef, Spec{})
}

// CreateWithSpec is Create with per-sandbox overrides. See Spec.
//
// Takes a warm sandbox from the pool when one is eligible, which is the whole
// reason the pool exists: the container is already running and shellctl has
// already answered, so this returns in milliseconds instead of seconds.
func (m *Manager) CreateWithSpec(
	ctx context.Context, tenantID, homeSnapshotRef string, spec Spec,
) (*Sandbox, error) {
	if sb := m.claimPooled(tenantID, homeSnapshotRef, spec); sb != nil {
		m.log.Info("claimed a pooled sandbox", "sandbox", sb.ID, "tenant", tenantID)
		m.Persist()
		return sb, nil
	}
	return m.create(ctx, tenantID, homeSnapshotRef, spec, false)
}

// create builds one sandbox from scratch. “pooled“ builds it for the warm
// pool instead of for a tenant: same container, no owner yet.
func (m *Manager) create(
	ctx context.Context, tenantID, homeSnapshotRef string, spec Spec, pooled bool,
) (_ *Sandbox, err error) {
	// Upstream requires materializing from that exact snapshot or failing —
	// falling back to a fresh Home would silently hand the user an empty
	// environment where they expected their files.
	if homeSnapshotRef != "" {
		if m.snaps == nil {
			return nil, ErrSnapshotUnsupported
		}
		// Fail before spending a container on a ref that does not resolve.
		if _, err := m.snaps.Stat(homeSnapshotRef); err != nil {
			if errors.Is(err, snapstore.ErrNotFound) {
				return nil, fmt.Errorf("home snapshot %q: %w", homeSnapshotRef, ErrSnapshotNotFound)
			}
			return nil, err
		}
	}

	id, err := newID()
	if err != nil {
		return nil, err
	}
	token, err := newToken()
	if err != nil {
		return nil, err
	}

	now := m.now()
	sb := &Sandbox{
		ID:        id,
		TenantID:  tenantID,
		Token:     token,
		state:     StateCreating,
		lastSeen:  now,
		firstSeen: now,
		pooled:    pooled,
	}

	// Reserve the slot before doing any work so concurrent creates cannot
	// overshoot the cap.
	m.mu.Lock()
	if len(m.boxes) >= m.cfg.MaxSandboxes {
		m.mu.Unlock()
		return nil, ErrCapacity
	}
	m.boxes[id] = sb
	m.mu.Unlock()

	defer func() {
		if err != nil {
			m.mu.Lock()
			delete(m.boxes, id)
			m.mu.Unlock()
			// context.WithoutCancel: the caller's request may already be gone,
			// but the half-built container must still be cleaned up.
			m.destroyResources(context.WithoutCancel(ctx), sb)
		}
	}()

	labels := map[string]string{
		OwnerLabel:  "1",
		IDLabel:     id,
		TenantLabel: tenantID,
	}
	if pooled {
		// The tenant label stays empty until somebody claims it. Docker cannot
		// relabel a running container, so the claim records the owner in the
		// state store instead -- which the adoption path already prefers when
		// the label is blank.
		labels[PoolLabel] = "1"
	}
	homeVol, workVol := volumeNames(id)
	if err = m.docker.CreateVolume(ctx, homeVol, labels); err != nil {
		return nil, fmt.Errorf("create home volume: %w", err)
	}
	if err = m.docker.CreateVolume(ctx, workVol, labels); err != nil {
		return nil, fmt.Errorf("create workspace volume: %w", err)
	}

	containerID, err := m.docker.CreateContainer(ctx, containerName(id), m.containerSpec(labels, token, homeVol, workVol, spec))
	if err != nil {
		return nil, fmt.Errorf("create container: %w", err)
	}
	sb.ContainerID = containerID

	// The primary network is set at create time; a second one (the egress path
	// to the SSRF proxy) has to be attached separately.
	if m.cfg.ExtraNetwork != "" {
		if err = m.docker.ConnectNetwork(ctx, m.cfg.ExtraNetwork, containerID); err != nil {
			return nil, fmt.Errorf("attach %s: %w", m.cfg.ExtraNetwork, err)
		}
	}
	if err = m.docker.StartContainer(ctx, containerID); err != nil {
		return nil, fmt.Errorf("start container: %w", err)
	}
	if err = m.refreshAddr(ctx, sb); err != nil {
		return nil, err
	}
	if err = m.waitReady(ctx, sb); err != nil {
		return nil, err
	}

	// Restore before returning the id: the caller immediately runs its
	// initialization script over this sandbox, so a Home that arrives later
	// would land on top of live state.
	if homeSnapshotRef != "" {
		if err = m.restoreHome(ctx, sb, homeSnapshotRef); err != nil {
			return nil, err
		}
	}

	sb.mu.Lock()
	sb.state = StateRunning
	sb.lastSeen = m.now()
	sb.mu.Unlock()
	return sb, nil
}

// Ensure returns a sandbox ready to serve traffic, waking it if needed.
//
// The fast path — a sandbox the gateway believes is running — costs no Docker
// calls at all, because it is taken on every proxied request.
func (m *Manager) Ensure(ctx context.Context, id string) (*Sandbox, error) {
	return m.ensure(ctx, id, false)
}

// EnsureFresh is Ensure without the fast path. The proxy falls back to it when
// a forwarded request cannot connect, which is how an externally paused or
// stopped container gets noticed.
func (m *Manager) EnsureFresh(ctx context.Context, id string) (*Sandbox, error) {
	return m.ensure(ctx, id, true)
}

func (m *Manager) ensure(ctx context.Context, id string, force bool) (*Sandbox, error) {
	m.mu.RLock()
	sb, ok := m.boxes[id]
	m.mu.RUnlock()
	if !ok {
		return nil, ErrNotFound
	}

	if !force {
		if state, addr, _ := sb.Snapshot(); state == StateRunning && addr != "" {
			sb.touch(m.now())
			return sb, nil
		}
	}

	sb.mu.Lock()
	defer sb.mu.Unlock()

	// Re-check under the lock: a concurrent Ensure may have woken it already.
	if !force && sb.state == StateRunning && sb.addr != "" {
		sb.lastSeen = m.now()
		return sb, nil
	}

	details, err := m.docker.InspectContainer(ctx, sb.ContainerID)
	if err != nil {
		if dockerapi.IsNotFound(err) {
			// Confirmed gone. This is the one path allowed to report loss.
			m.mu.Lock()
			delete(m.boxes, id)
			m.mu.Unlock()
			return nil, ErrNotFound
		}
		return nil, fmt.Errorf("inspect sandbox: %w", err)
	}

	switch {
	case details.State.Paused:
		if err := m.docker.UnpauseContainer(ctx, sb.ContainerID); err != nil && !dockerapi.IsConflict(err) {
			return nil, fmt.Errorf("unpause sandbox: %w", err)
		}
	case !details.State.Running:
		if err := m.docker.StartContainer(ctx, sb.ContainerID); err != nil && !dockerapi.IsConflict(err) {
			return nil, fmt.Errorf("start sandbox: %w", err)
		}
	}

	// A restarted container can come back on a different address.
	if err := m.refreshAddrLocked(ctx, sb); err != nil {
		return nil, err
	}
	if err := m.waitReadyLocked(ctx, sb); err != nil {
		return nil, err
	}
	sb.state = StateRunning
	sb.lastSeen = m.now()
	return sb, nil
}

// Destroy removes a sandbox's container and both of its volumes.
//
// Every step tolerates "already gone", because upstream's destroy_binding
// contract requires cleanup to be safe to retry. A sandbox the gateway does
// not know about is also success: it was destroyed by an earlier call.
func (m *Manager) Destroy(ctx context.Context, id string) error {
	m.mu.Lock()
	sb, ok := m.boxes[id]
	delete(m.boxes, id)
	m.mu.Unlock()
	if !ok {
		// Still sweep the named resources: an adoption gap or a crashed create
		// can leave a container the table never knew about.
		sb = &Sandbox{ID: id, ContainerID: containerName(id)}
	}
	return m.destroyResources(ctx, sb)
}

// destroyResources runs the degradation chain: container, then both volumes.
// A failure in one step is logged and the next step still runs — a leftover
// volume is cheaper than a half-cleaned sandbox nobody retries.
func (m *Manager) destroyResources(ctx context.Context, sb *Sandbox) error {
	var errs []error
	target := sb.ContainerID
	if target == "" {
		target = containerName(sb.ID)
	}
	if err := m.docker.RemoveContainer(ctx, target); err != nil {
		m.log.Warn("failed to remove sandbox container", "sandbox", sb.ID, "error", err)
		errs = append(errs, err)
	}
	homeVol, workVol := volumeNames(sb.ID)
	for _, vol := range []string{homeVol, workVol} {
		if err := m.docker.RemoveVolume(ctx, vol); err != nil {
			m.log.Warn("failed to remove sandbox volume", "sandbox", sb.ID, "volume", vol, "error", err)
			errs = append(errs, err)
		}
	}
	return errors.Join(errs...)
}

// Sweep idles down sandboxes nobody has touched recently.
//
// Pause comes first and stop only much later: pausing is a cgroup freeze that
// keeps tmux sessions and running jobs alive and wakes in milliseconds, while
// stopping releases memory at the cost of killing whatever was running. See
// design §5.3.
func (m *Manager) Sweep(ctx context.Context) {
	now := m.now()
	for _, sb := range m.List() {
		// A pooled sandbox is idle by definition. Stopping it would make it
		// cold, which is the one thing the pool exists to prevent.
		if sb.Pooled() {
			continue
		}
		state, _, lastSeen := sb.Snapshot()
		idle := now.Sub(lastSeen)

		switch {
		case m.cfg.IdleStop > 0 && idle >= m.cfg.IdleStop && state != StateStopped && state != StateCreating:
			m.idleTo(ctx, sb, StateStopped, idle)
		case m.cfg.IdlePause > 0 && idle >= m.cfg.IdlePause && state == StateRunning:
			m.idleTo(ctx, sb, StatePaused, idle)
		}
	}
}

func (m *Manager) idleTo(ctx context.Context, sb *Sandbox, target State, idle time.Duration) {
	sb.mu.Lock()
	defer sb.mu.Unlock()

	// A request may have woken it between the scan and this lock.
	if m.now().Sub(sb.lastSeen) < idle {
		return
	}

	var err error
	switch target {
	case StatePaused:
		err = m.docker.PauseContainer(ctx, sb.ContainerID)
	case StateStopped:
		err = m.docker.StopContainer(ctx, sb.ContainerID, m.cfg.StopTimeout)
	default:
		return
	}
	switch {
	case err == nil, dockerapi.IsConflict(err):
		sb.state = target
		sb.addr = ""
		m.log.Info("idled sandbox", "sandbox", sb.ID, "state", target, "idle", idle.String())
	case dockerapi.IsNotFound(err):
		m.mu.Lock()
		delete(m.boxes, sb.ID)
		m.mu.Unlock()
		m.log.Warn("sandbox container disappeared; dropped from table", "sandbox", sb.ID)
	default:
		m.log.Warn("failed to idle sandbox", "sandbox", sb.ID, "state", target, "error", err)
	}
}

// Persist writes current sandbox activity to the store.
//
// Called on every sweep tick and once more on shutdown, so the worst a crash
// costs is one sweep interval of activity.
func (m *Manager) Persist() {
	boxes := m.List()
	records := make(map[string]Record, len(boxes))
	for _, sb := range boxes {
		records[sb.ID] = sb.record()
	}
	if err := m.store.Save(records); err != nil {
		m.log.Warn("could not persist sandbox state", "error", err, "sandboxes", len(records))
	}
}

// RunSweeper drives Sweep until ctx is done.
func (m *Manager) RunSweeper(ctx context.Context) {
	if m.cfg.SweepMin <= 0 {
		return
	}
	ticker := time.NewTicker(m.cfg.SweepMin)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
			m.Sweep(ctx)
			m.Persist()
		}
	}
}

func (m *Manager) containerSpec(
	labels map[string]string, token, homeVol, workVol string, spec Spec,
) dockerapi.ContainerSpec {
	env := []string{tokenEnvKey + "=" + token}
	if m.cfg.EgressProxy != "" {
		env = append(env,
			"HTTP_PROXY="+m.cfg.EgressProxy,
			"HTTPS_PROXY="+m.cfg.EgressProxy,
			"http_proxy="+m.cfg.EgressProxy,
			"https_proxy="+m.cfg.EgressProxy,
			"NO_PROXY=localhost,127.0.0.1",
			"no_proxy=localhost,127.0.0.1",
		)
	}
	// firstOf, not a chain of ifs: every override reads the same way, and a
	// zero anywhere means the deployment default rather than an unlimited
	// container. Docker reads 0 as "no limit", so letting a zero through would
	// turn an Environment that mentions only an image into one with no memory
	// cap at all.
	pids := firstOf(spec.PidsLimit, m.cfg.PidsLimit)
	image := m.cfg.SandboxImage
	if spec.Image != "" {
		image = spec.Image
	}
	return dockerapi.ContainerSpec{
		Image:  image,
		Env:    env,
		Labels: labels,
		HostConfig: dockerapi.HostConfig{
			Mounts: []dockerapi.Mount{
				{Type: "volume", Source: homeVol, Target: config.HomeDir},
				{Type: "volume", Source: workVol, Target: config.WorkspaceDir},
			},
			// The gateway owns the lifecycle; letting Docker restart a sandbox
			// behind its back would resurrect containers it has written off.
			RestartPolicy: dockerapi.RestartPolicy{Name: "no"},
			NetworkMode:   m.cfg.Network,
			Memory:        firstOf(spec.MemBytes, m.cfg.MemBytes),
			NanoCPUs:      firstOf(spec.NanoCPUs, m.cfg.NanoCPUs),
			PidsLimit:     &pids,
			// Deliberately no SecurityOpt. shellctl isolates paths with
			// Landlock, which the default seccomp profile does not block;
			// staffos-claw's seccomp=unconfined is for bubblewrap's user
			// namespaces and must not be copied here.
		},
		Networking: &dockerapi.Networking{
			EndpointsConfig: map[string]struct{}{m.cfg.Network: {}},
		},
	}
}

func (m *Manager) refreshAddr(ctx context.Context, sb *Sandbox) error {
	sb.mu.Lock()
	defer sb.mu.Unlock()
	return m.refreshAddrLocked(ctx, sb)
}

func (m *Manager) refreshAddrLocked(ctx context.Context, sb *Sandbox) error {
	details, err := m.docker.InspectContainer(ctx, sb.ContainerID)
	if err != nil {
		if dockerapi.IsNotFound(err) {
			return ErrNotFound
		}
		return fmt.Errorf("inspect sandbox: %w", err)
	}
	ip := m.addrOf(details)
	if ip == "" {
		return fmt.Errorf("sandbox %s has no address on network %s", sb.ID, m.cfg.Network)
	}
	sb.addr = ip
	return nil
}

func (m *Manager) addrOf(details *dockerapi.ContainerJSON) string {
	ip := details.IPOn(m.cfg.Network)
	if ip == "" {
		return ""
	}
	return fmt.Sprintf("%s:%d", ip, m.cfg.ShellctlPort)
}

func (m *Manager) waitReady(ctx context.Context, sb *Sandbox) error {
	sb.mu.Lock()
	defer sb.mu.Unlock()
	return m.waitReadyLocked(ctx, sb)
}

// waitReadyLocked polls shellctl until it answers or the deadline passes.
//
// Returning an error here must never be reported as "not found": the container
// exists, it just is not talking yet.
func (m *Manager) waitReadyLocked(ctx context.Context, sb *Sandbox) error {
	if m.probe == nil {
		return nil
	}
	// The deadline is deliberately driven by the context rather than m.now:
	// the sleep between attempts is real time, so a mockable clock here would
	// only ever disagree with it.
	waitCtx, cancel := context.WithTimeout(ctx, m.cfg.ReadyTimeout)
	defer cancel()

	var last error
	for {
		probeCtx, probeCancel := context.WithTimeout(waitCtx, 2*time.Second)
		last = m.probe(probeCtx, sb.addr)
		probeCancel()
		if last == nil {
			return nil
		}
		select {
		case <-waitCtx.Done():
			if ctx.Err() != nil {
				return fmt.Errorf("sandbox %s not ready: %w", sb.ID, ctx.Err())
			}
			return fmt.Errorf("sandbox %s not ready within %s: %w", sb.ID, m.cfg.ReadyTimeout, last)
		case <-time.After(100 * time.Millisecond):
		}
	}
}

func containerName(id string) string { return "staffos-sandbox-" + id }

func volumeNames(id string) (home, work string) {
	return "evsbx-" + id + "-home", "evsbx-" + id + "-work"
}

func newID() (string, error) {
	buf := make([]byte, 16)
	if _, err := rand.Read(buf); err != nil {
		return "", fmt.Errorf("generate sandbox id: %w", err)
	}
	return hex.EncodeToString(buf), nil
}

func newToken() (string, error) {
	buf := make([]byte, 32)
	if _, err := rand.Read(buf); err != nil {
		return "", fmt.Errorf("generate sandbox token: %w", err)
	}
	return hex.EncodeToString(buf), nil
}

func stateOf(details *dockerapi.ContainerJSON) State {
	switch {
	case details.State.Paused:
		return StatePaused
	case details.State.Running:
		return StateRunning
	default:
		return StateStopped
	}
}

// ValidID reports whether an id looks like one this gateway issued. Ids reach
// the Docker API as container and volume names, so anything else is rejected
// before it gets there.
func ValidID(id string) bool {
	if len(id) != 32 {
		return false
	}
	return strings.TrimLeft(id, "0123456789abcdef") == ""
}

// firstOf returns the override when it is set, and the fallback otherwise.
func firstOf(override, fallback int64) int64 {
	if override > 0 {
		return override
	}
	return fallback
}
