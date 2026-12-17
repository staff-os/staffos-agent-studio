package sandbox

import (
	"context"
	"errors"
	"io"
	"log/slog"
	"strings"
	"testing"
	"time"

	"github.com/staff-os/staffos-agent-studio/staffos-sandbox-gateway/internal/config"
	"github.com/staff-os/staffos-agent-studio/staffos-sandbox-gateway/internal/dockerapi"
	"github.com/staff-os/staffos-agent-studio/staffos-sandbox-gateway/internal/dockertest"
)

func testConfig() config.Config {
	return config.Config{
		SandboxImage: "sandbox:test",
		Network:      "sandbox-net",
		ExtraNetwork: "egress-net",
		EgressProxy:  "http://squid:3128",
		ShellctlPort: 5004,
		MaxSandboxes: 3,
		MemBytes:     2 << 30,
		NanoCPUs:     1e9,
		PidsLimit:    512,
		IdlePause:    5 * time.Minute,
		IdleStop:     30 * time.Minute,
		ReadyTimeout: 2 * time.Second,
		StopTimeout:  time.Second,
	}
}

func quietLogger() *slog.Logger {
	return slog.New(slog.NewTextHandler(io.Discard, nil))
}

// newTestManager wires a manager onto a fake daemon with a probe the test
// controls and a clock the test can move.
func newTestManager(t *testing.T, ready func() error) (*Manager, *dockertest.Fake, *time.Time) {
	t.Helper()
	docker := dockertest.New()
	clock := time.Date(2026, 9, 14, 12, 0, 0, 0, time.UTC)
	m := New(docker, testConfig(), func(context.Context, string) error {
		if ready == nil {
			return nil
		}
		return ready()
	}, quietLogger())
	m.now = func() time.Time { return clock }
	return m, docker, &clock
}

func TestCreateProvisionsAContainerAndTwoVolumes(t *testing.T) {
	m, docker, _ := newTestManager(t, nil)

	sb, err := m.Create(context.Background(), "tenant-1", "")
	if err != nil {
		t.Fatalf("Create: %v", err)
	}
	if state, addr, _ := sb.Snapshot(); state != StateRunning || addr == "" {
		t.Fatalf("want a running sandbox with an address, got state=%q addr=%q", state, addr)
	}
	if got := docker.VolumeCount(); got != 2 {
		t.Fatalf("want 2 volumes, got %d", got)
	}

	c := docker.Only()
	if c.Labels[OwnerLabel] != "1" || c.Labels[IDLabel] != sb.ID || c.Labels[TenantLabel] != "tenant-1" {
		t.Fatalf("ownership labels are wrong: %v", c.Labels)
	}
	if !c.Running {
		t.Fatal("container should be running")
	}
	if !c.Nets["sandbox-net"] || !c.Nets["egress-net"] {
		t.Fatalf("want both networks attached, got %v", c.Nets)
	}

	if !c.HasEnv(tokenEnvKey + "=" + sb.Token) {
		t.Fatalf("container env must carry this sandbox's own token, got %v", c.Env)
	}
}

// Each sandbox must get its own shellctl credential; a shared one would let
// any sandbox drive any other's shellctl (design §7).
func TestCreateIssuesADistinctTokenPerSandbox(t *testing.T) {
	m, _, _ := newTestManager(t, nil)

	first, err := m.Create(context.Background(), "tenant-1", "")
	if err != nil {
		t.Fatalf("Create: %v", err)
	}
	second, err := m.Create(context.Background(), "tenant-1", "")
	if err != nil {
		t.Fatalf("Create: %v", err)
	}
	if first.Token == "" || first.Token == second.Token {
		t.Fatalf("tokens must be non-empty and distinct, got %q and %q", first.Token, second.Token)
	}
}

// Upstream requires materializing from the exact snapshot or failing outright;
// phase one has no snapshot store, so it must refuse rather than hand back a
// fresh empty Home.
func TestCreateRefusesSnapshotRestore(t *testing.T) {
	m, docker, _ := newTestManager(t, nil)

	_, err := m.Create(context.Background(), "tenant-1", "tenant-1/snap-1")
	if !errors.Is(err, ErrSnapshotUnsupported) {
		t.Fatalf("want ErrSnapshotUnsupported, got %v", err)
	}
	if docker.ContainerCount() != 0 {
		t.Fatal("a refused create must not leave a container behind")
	}
}

func TestCreateStopsAtCapacity(t *testing.T) {
	m, _, _ := newTestManager(t, nil)

	for i := 0; i < 3; i++ {
		if _, err := m.Create(context.Background(), "tenant-1", ""); err != nil {
			t.Fatalf("Create #%d: %v", i, err)
		}
	}
	if _, err := m.Create(context.Background(), "tenant-1", ""); !errors.Is(err, ErrCapacity) {
		t.Fatalf("want ErrCapacity once full, got %v", err)
	}
	if m.Count() != 3 {
		t.Fatalf("capacity must not be exceeded, got %d", m.Count())
	}
}

func TestCreateRollsBackEverythingWhenStartFails(t *testing.T) {
	m, docker, _ := newTestManager(t, nil)
	docker.FailNext("start", errors.New("boom"))

	if _, err := m.Create(context.Background(), "tenant-1", ""); err == nil {
		t.Fatal("Create should have failed")
	}
	if docker.ContainerCount() != 0 {
		t.Fatalf("container left behind: %d", docker.ContainerCount())
	}
	if docker.VolumeCount() != 0 {
		t.Fatalf("volumes left behind: %d", docker.VolumeCount())
	}
	if m.Count() != 0 {
		t.Fatalf("failed sandbox still occupies a slot: %d", m.Count())
	}
}

// A container that starts but whose shellctl never answers is not a usable
// sandbox — claw's two-layer health check exists for exactly this case.
func TestCreateRollsBackWhenShellctlNeverAnswers(t *testing.T) {
	m, docker, _ := newTestManager(t, func() error { return errors.New("connection refused") })
	cfg := testConfig()
	cfg.ReadyTimeout = 10 * time.Millisecond
	m.cfg = cfg

	if _, err := m.Create(context.Background(), "tenant-1", ""); err == nil {
		t.Fatal("Create should have failed when the probe never succeeds")
	}
	if docker.ContainerCount() != 0 || docker.VolumeCount() != 0 {
		t.Fatal("an unready sandbox must be torn down completely")
	}
}

func TestEnsureUnpausesAPausedSandbox(t *testing.T) {
	m, docker, _ := newTestManager(t, nil)
	sb, err := m.Create(context.Background(), "tenant-1", "")
	if err != nil {
		t.Fatalf("Create: %v", err)
	}
	m.Sweep(context.Background()) // not idle yet
	if err := docker.PauseContainer(context.Background(), sb.ContainerID); err != nil {
		t.Fatalf("pause: %v", err)
	}
	sb.mu.Lock()
	sb.state, sb.addr = StatePaused, ""
	sb.mu.Unlock()

	got, err := m.Ensure(context.Background(), sb.ID)
	if err != nil {
		t.Fatalf("Ensure: %v", err)
	}
	if state, addr, _ := got.Snapshot(); state != StateRunning || addr == "" {
		t.Fatalf("want running with an address, got %q / %q", state, addr)
	}
	if docker.CallsFor("unpause:") != 1 {
		t.Fatalf("want exactly one unpause, got %d", docker.CallsFor("unpause:"))
	}
}

func TestEnsureStartsAStoppedSandbox(t *testing.T) {
	m, docker, _ := newTestManager(t, nil)
	sb, err := m.Create(context.Background(), "tenant-1", "")
	if err != nil {
		t.Fatalf("Create: %v", err)
	}
	if err := docker.StopContainer(context.Background(), sb.ContainerID, time.Second); err != nil {
		t.Fatalf("stop: %v", err)
	}
	sb.mu.Lock()
	sb.state, sb.addr = StateStopped, ""
	sb.mu.Unlock()

	if _, err := m.Ensure(context.Background(), sb.ID); err != nil {
		t.Fatalf("Ensure: %v", err)
	}
	if !docker.Only().Running {
		t.Fatal("container should have been started")
	}
}

// The fast path is taken on every proxied request, so it must not cost a
// Docker round trip.
func TestEnsureFastPathSkipsDocker(t *testing.T) {
	m, docker, _ := newTestManager(t, nil)
	sb, err := m.Create(context.Background(), "tenant-1", "")
	if err != nil {
		t.Fatalf("Create: %v", err)
	}
	before := docker.CallsFor("inspect:")

	for i := 0; i < 5; i++ {
		if _, err := m.Ensure(context.Background(), sb.ID); err != nil {
			t.Fatalf("Ensure: %v", err)
		}
	}
	if got := docker.CallsFor("inspect:"); got != before {
		t.Fatalf("fast path made %d extra inspect calls", got-before)
	}
}

func TestEnsureReportsNotFoundOnlyWhenTheContainerIsGone(t *testing.T) {
	m, docker, _ := newTestManager(t, nil)
	sb, err := m.Create(context.Background(), "tenant-1", "")
	if err != nil {
		t.Fatalf("Create: %v", err)
	}
	if err := docker.RemoveContainer(context.Background(), sb.ContainerID); err != nil {
		t.Fatalf("remove: %v", err)
	}

	if _, err := m.EnsureFresh(context.Background(), sb.ID); !errors.Is(err, ErrNotFound) {
		t.Fatalf("want ErrNotFound, got %v", err)
	}
	if m.Count() != 0 {
		t.Fatal("a confirmed-gone sandbox should be dropped from the table")
	}
}

// A sandbox that exists but cannot be made ready must NOT surface as
// ErrNotFound: upstream reads that as confirmed loss and retires the
// Workspace (design §3.3 ①).
func TestEnsureDoesNotReportNotFoundForAnUnreadySandbox(t *testing.T) {
	probeErr := errors.New("connection refused")
	m, docker, _ := newTestManager(t, func() error { return probeErr })
	cfg := testConfig()
	cfg.ReadyTimeout = 10 * time.Millisecond
	m.cfg = cfg

	// Adopt a container that exists and is running but never answers.
	docker.Add(&dockertest.Container{
		ID:      "ctr-x",
		Name:    "staffos-sandbox-" + strings32("a"),
		Labels:  map[string]string{OwnerLabel: "1", IDLabel: strings32("a"), TenantLabel: "t"},
		Env:     []string{tokenEnvKey + "=tok"},
		Running: true,
		IP:      "10.0.0.9",
		Nets:    map[string]bool{"sandbox-net": true},
	})
	if _, err := m.Adopt(context.Background()); err != nil {
		t.Fatalf("Adopt: %v", err)
	}

	_, err := m.EnsureFresh(context.Background(), strings32("a"))
	if err == nil {
		t.Fatal("Ensure should fail when shellctl never answers")
	}
	if errors.Is(err, ErrNotFound) {
		t.Fatal("an unready sandbox must never be reported as not found")
	}
	if m.Count() != 1 {
		t.Fatal("an unready sandbox must stay in the table")
	}
}

func TestDestroyIsIdempotentAndRemovesVolumes(t *testing.T) {
	m, docker, _ := newTestManager(t, nil)
	sb, err := m.Create(context.Background(), "tenant-1", "")
	if err != nil {
		t.Fatalf("Create: %v", err)
	}

	if err := m.Destroy(context.Background(), sb.ID); err != nil {
		t.Fatalf("Destroy: %v", err)
	}
	if docker.ContainerCount() != 0 || docker.VolumeCount() != 0 {
		t.Fatal("destroy must remove the container and both volumes")
	}
	// Upstream retries destroy; a second call must still succeed.
	if err := m.Destroy(context.Background(), sb.ID); err != nil {
		t.Fatalf("second Destroy: %v", err)
	}
}

func TestSweepPausesThenStops(t *testing.T) {
	m, docker, clock := newTestManager(t, nil)
	sb, err := m.Create(context.Background(), "tenant-1", "")
	if err != nil {
		t.Fatalf("Create: %v", err)
	}

	*clock = clock.Add(6 * time.Minute)
	m.Sweep(context.Background())
	if state, _, _ := sb.Snapshot(); state != StatePaused {
		t.Fatalf("want paused after the pause threshold, got %q", state)
	}
	if !docker.Only().Paused {
		t.Fatal("container should be paused")
	}

	*clock = clock.Add(31 * time.Minute)
	m.Sweep(context.Background())
	if state, _, _ := sb.Snapshot(); state != StateStopped {
		t.Fatalf("want stopped after the stop threshold, got %q", state)
	}
	if docker.Only().Running {
		t.Fatal("container should be stopped")
	}
}

func TestSweepLeavesBusySandboxesAlone(t *testing.T) {
	m, docker, clock := newTestManager(t, nil)
	sb, err := m.Create(context.Background(), "tenant-1", "")
	if err != nil {
		t.Fatalf("Create: %v", err)
	}

	*clock = clock.Add(4 * time.Minute)
	if _, err := m.Ensure(context.Background(), sb.ID); err != nil { // refreshes lastSeen
		t.Fatalf("Ensure: %v", err)
	}
	*clock = clock.Add(4 * time.Minute)
	m.Sweep(context.Background())

	if state, _, _ := sb.Snapshot(); state != StateRunning {
		t.Fatalf("a recently used sandbox must stay running, got %q", state)
	}
	if docker.CallsFor("pause:") != 0 {
		t.Fatal("no pause should have been issued")
	}
}

// A gateway restart must not orphan live containers: ids come back from the
// label and the private token from the container's own environment.
func TestAdoptRebuildsTheTableIncludingTokens(t *testing.T) {
	m, docker, _ := newTestManager(t, nil)
	sb, err := m.Create(context.Background(), "tenant-7", "")
	if err != nil {
		t.Fatalf("Create: %v", err)
	}

	fresh := New(docker, testConfig(), func(context.Context, string) error { return nil }, quietLogger())
	adopted, err := fresh.Adopt(context.Background())
	if err != nil {
		t.Fatalf("Adopt: %v", err)
	}
	if adopted != 1 || fresh.Count() != 1 {
		t.Fatalf("want 1 adopted sandbox, got %d (count %d)", adopted, fresh.Count())
	}
	got, err := fresh.Ensure(context.Background(), sb.ID)
	if err != nil {
		t.Fatalf("Ensure after adopt: %v", err)
	}
	if got.Token != sb.Token {
		t.Fatalf("adopted token mismatch: %q vs %q", got.Token, sb.Token)
	}
	if got.TenantID != "tenant-7" {
		t.Fatalf("adopted tenant mismatch: %q", got.TenantID)
	}
}

func TestAdoptKeepsExistingSandboxesAcrossTheBrandChange(t *testing.T) {
	m, docker, _ := newTestManager(t, nil)
	m.cfg.LegacyOwnerLabel = "previous.sandbox"
	id := strings32("a")
	docker.Add(&dockertest.Container{
		ID:   "prior-build",
		Name: "previously-managed-sandbox",
		Labels: map[string]string{
			"previous.sandbox":           "1",
			"previous.sandbox.id":        id,
			"previous.sandbox.tenant-id": "tenant-7",
		},
		Env:     []string{tokenEnvKey + "=existing-token"},
		Running: true,
		IP:      "192.0.2.30",
		Nets:    map[string]bool{"sandbox-net": true},
	})

	ctx := context.Background()
	if count, err := m.Adopt(ctx); count != 1 || err != nil {
		t.Fatalf("Adopt: got %d, %v", count, err)
	}
	adopted, err := m.Ensure(ctx, id)
	if err != nil {
		t.Fatalf("Ensure: %v", err)
	}
	if adopted.ContainerID != "prior-build" || adopted.TenantID != "tenant-7" || adopted.Token != "existing-token" {
		t.Fatal("existing container and credentials were not preserved")
	}
}

// The owner label is the only thing standing between this gateway and someone
// else's containers.
func TestAdoptIgnoresContainersItDoesNotOwn(t *testing.T) {
	m, docker, _ := newTestManager(t, nil)
	docker.Add(&dockertest.Container{
		ID:      "foreign",
		Name:    "someone-elses-service",
		Labels:  map[string]string{"com.docker.compose.service": "api"},
		Running: true,
		Nets:    map[string]bool{"sandbox-net": true},
	})

	adopted, err := m.Adopt(context.Background())
	if err != nil {
		t.Fatalf("Adopt: %v", err)
	}
	if adopted != 0 || m.Count() != 0 {
		t.Fatalf("foreign containers must not be adopted, got %d", adopted)
	}
}

func TestValidIDRejectsAnythingNotIssuedHere(t *testing.T) {
	for _, id := range []string{"", "../etc", strings32("a") + "x", "ZZZZ", "staffos-sandbox-1"} {
		if ValidID(id) {
			t.Fatalf("%q should be rejected", id)
		}
	}
	if !ValidID(strings32("a")) {
		t.Fatal("a 32-char hex id should be accepted")
	}
}

func TestRefreshAddrFailsLoudlyWithoutAnAddress(t *testing.T) {
	m, docker, _ := newTestManager(t, nil)
	sb, err := m.Create(context.Background(), "tenant-1", "")
	if err != nil {
		t.Fatalf("Create: %v", err)
	}
	docker.HideIP(sb.ContainerID)
	sb.mu.Lock()
	sb.state, sb.addr = StatePaused, ""
	sb.mu.Unlock()

	_, err = m.EnsureFresh(context.Background(), sb.ID)
	if err == nil {
		t.Fatal("want an error when the container has no address")
	}
	if errors.Is(err, ErrNotFound) {
		t.Fatal("a missing address is not the same as a missing sandbox")
	}
}

func TestDockerNotFoundDetection(t *testing.T) {
	if !dockerapi.IsNotFound(dockertest.NotFound("container")) {
		t.Fatal("404 should be detected as not found")
	}
	if dockerapi.IsNotFound(errors.New("other")) {
		t.Fatal("plain errors are not 404s")
	}
}

// strings32 builds a syntactically valid sandbox id for tests.
func strings32(seed string) string {
	out := ""
	for len(out) < 32 {
		out += seed
	}
	return out[:32]
}

// A missing network must stop the gateway at startup. Left to run, it reports
// healthy and fails every create, with the reason only in its own logs.
func TestVerifyNetworksRejectsAMissingNetwork(t *testing.T) {
	m, docker, _ := newTestManager(t, nil)
	docker.AddNetwork("sandbox-net") // the egress network is absent

	err := m.VerifyNetworks(context.Background())
	if err == nil {
		t.Fatal("want an error when a configured network does not exist")
	}
	if !strings.Contains(err.Error(), "egress-net") {
		t.Fatalf("the error must name the missing network, got: %v", err)
	}
}

func TestVerifyNetworksPassesWhenAllArePresent(t *testing.T) {
	m, docker, _ := newTestManager(t, nil)
	docker.AddNetwork("sandbox-net", "egress-net")

	if err := m.VerifyNetworks(context.Background()); err != nil {
		t.Fatalf("VerifyNetworks: %v", err)
	}
}

func TestVerifyNetworksSkipsAnUnsetExtraNetwork(t *testing.T) {
	m, docker, _ := newTestManager(t, nil)
	cfg := testConfig()
	cfg.ExtraNetwork = ""
	m.cfg = cfg
	docker.AddNetwork("sandbox-net")

	if err := m.VerifyNetworks(context.Background()); err != nil {
		t.Fatalf("an unset extra network is not a failure: %v", err)
	}
}
