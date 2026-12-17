package sandbox

import (
	"context"
	"path/filepath"
	"testing"
	"time"

	"github.com/staff-os/staffos-agent-studio/staffos-sandbox-gateway/internal/dockertest"
)

// The pool trades memory for latency, so what matters is that the trade is the
// one the operator asked for: a claim is only a claim when the sandbox is
// actually the right shape, and a pooled sandbox must not be swept, reported or
// reclaimed for being exactly what it is.

func poolManager(t *testing.T, size int) (*Manager, *dockertest.Fake, *time.Time) {
	t.Helper()
	m, docker, clock := newTestManager(t, nil)
	cfg := m.cfg
	cfg.PoolSize = size
	m.cfg = cfg
	return m, docker, clock
}

func TestRefillBuildsUpToTheConfiguredSize(t *testing.T) {
	m, docker, _ := poolManager(t, 2)

	if added := m.Refill(context.Background()); added != 2 {
		t.Fatalf("added = %d, want 2", added)
	}
	if m.PooledCount() != 2 {
		t.Fatalf("pooled = %d, want 2", m.PooledCount())
	}
	if docker.ContainerCount() != 2 {
		t.Fatalf("containers = %d, want 2", docker.ContainerCount())
	}

	// Already full: a second pass must not keep building.
	if added := m.Refill(context.Background()); added != 0 {
		t.Fatalf("a full pool added %d more", added)
	}
}

func TestAPooledSandboxCarriesNoTenantUntilItIsClaimed(t *testing.T) {
	m, docker, _ := poolManager(t, 1)
	_ = m.Refill(context.Background())

	pooled := docker.Only()
	if pooled.Labels[PoolLabel] != "1" {
		t.Fatal("a pooled container must be labelled as such, or a restart cannot tell")
	}
	if pooled.Labels[TenantLabel] != "" {
		t.Fatalf("tenant label = %q, want empty until somebody claims it", pooled.Labels[TenantLabel])
	}
}

func TestADefaultCreateClaimsFromThePoolInsteadOfBuilding(t *testing.T) {
	m, docker, _ := poolManager(t, 1)
	_ = m.Refill(context.Background())
	before := docker.CallsFor("create:")

	sb, err := m.Create(context.Background(), "tenant-1", "")
	if err != nil {
		t.Fatalf("Create: %v", err)
	}

	if docker.CallsFor("create:") != before {
		t.Fatal("claiming from the pool must not build a container")
	}
	if sb.TenantID != "tenant-1" {
		t.Fatalf("tenant = %q, want the claiming one", sb.TenantID)
	}
	if sb.Pooled() {
		t.Fatal("a claimed sandbox is no longer in the pool")
	}
	if m.PooledCount() != 0 {
		t.Fatalf("pooled = %d, want 0 after the only member was claimed", m.PooledCount())
	}
}

func TestAClaimIsHandedOutOnlyOnce(t *testing.T) {
	m, docker, _ := poolManager(t, 1)
	_ = m.Refill(context.Background())
	before := docker.CallsFor("create:")

	first, err := m.Create(context.Background(), "tenant-1", "")
	if err != nil {
		t.Fatalf("first Create: %v", err)
	}
	second, err := m.Create(context.Background(), "tenant-2", "")
	if err != nil {
		t.Fatalf("second Create: %v", err)
	}

	if first.ID == second.ID {
		t.Fatal("two tenants were handed the same sandbox")
	}
	if docker.CallsFor("create:") != before+1 {
		t.Fatal("the second create had an empty pool and had to build")
	}
}

func TestACreateThatWantsSomethingElseDoesNotClaimAPooledSandbox(t *testing.T) {
	// A pooled sandbox was built from the deployment defaults with an empty
	// Home. Handing it to a request that asked for a different image, different
	// limits, or a Home restored from a snapshot would give somebody an
	// environment they did not ask for.
	for name, claim := range map[string]func(*Manager) (*Sandbox, error){
		"a different image": func(m *Manager) (*Sandbox, error) {
			return m.CreateWithSpec(context.Background(), "tenant-1", "", Spec{Image: "other:1.0"})
		},
		"different limits": func(m *Manager) (*Sandbox, error) {
			return m.CreateWithSpec(context.Background(), "tenant-1", "", Spec{MemBytes: 1 << 30})
		},
	} {
		t.Run(name, func(t *testing.T) {
			m, docker, _ := poolManager(t, 1)
			_ = m.Refill(context.Background())
			before := docker.CallsFor("create:")

			if _, err := claim(m); err != nil {
				t.Fatalf("Create: %v", err)
			}

			if docker.CallsFor("create:") != before+1 {
				t.Fatal("this request needed its own container")
			}
			if m.PooledCount() != 1 {
				t.Fatal("the pooled sandbox must still be waiting")
			}
		})
	}
}

func TestAPooledSandboxIsNeverIdledDown(t *testing.T) {
	// It is idle by definition; stopping it makes it cold, which is the one
	// thing the pool exists to prevent.
	m, docker, clock := poolManager(t, 1)
	_ = m.Refill(context.Background())

	*clock = clock.Add(2 * time.Hour)
	m.Sweep(context.Background())

	if docker.CallsFor("stop:") != 0 || docker.CallsFor("pause:") != 0 {
		t.Fatal("a pooled sandbox must survive the idle sweep")
	}
	if state, _, _ := m.List()[0].Snapshot(); state != StateRunning {
		t.Fatalf("state = %s, want it still running", state)
	}
}

func TestAPooledSandboxIsNotReportedAsAnOrphan(t *testing.T) {
	// Unattached and idle is what the pool IS. Reporting it would fill the
	// operator's list with the thing they asked for, and the reclaim pass would
	// ask Dify about a sandbox no Binding has ever named.
	m, _, clock := poolManager(t, 1)
	_ = m.Refill(context.Background())

	*clock = clock.Add(365 * 24 * time.Hour)
	orphans, err := m.ScanOrphans(context.Background())
	if err != nil {
		t.Fatalf("ScanOrphans: %v", err)
	}

	if len(orphans) != 0 {
		t.Fatalf("orphans = %+v, want none", orphans)
	}
}

func TestAClaimedSandboxIsSweptAndReportedAgain(t *testing.T) {
	// The exemptions have to end at the claim, or a sandbox that came from the
	// pool would be immortal.
	m, docker, clock := poolManager(t, 1)
	_ = m.Refill(context.Background())
	if _, err := m.Create(context.Background(), "tenant-1", ""); err != nil {
		t.Fatalf("Create: %v", err)
	}

	*clock = clock.Add(2 * time.Hour)
	m.Sweep(context.Background())

	if docker.CallsFor("stop:") == 0 {
		t.Fatal("a claimed sandbox goes back to being idled down like any other")
	}
}

func TestTheRefillerYieldsWhenTheHostIsFull(t *testing.T) {
	// The pool is an optimisation; a create that would otherwise succeed must
	// never fail because the refiller took the last slot.
	m, _, _ := poolManager(t, 2)
	cfg := m.cfg
	cfg.MaxSandboxes = 1
	m.cfg = cfg

	if _, err := m.create(context.Background(), "tenant-1", "", Spec{}, false); err != nil {
		t.Fatalf("Create: %v", err)
	}

	if added := m.Refill(context.Background()); added != 0 {
		t.Fatalf("added = %d at capacity, want 0", added)
	}
	if m.PooledCount() != 0 {
		t.Fatal("nothing should have been pooled")
	}
}

func TestPoolingIsOffUnlessAskedFor(t *testing.T) {
	m, docker, _ := poolManager(t, 0)

	if added := m.Refill(context.Background()); added != 0 {
		t.Fatalf("added = %d with pooling off, want 0", added)
	}
	if docker.ContainerCount() != 0 {
		t.Fatal("pooling off must build nothing")
	}
}

func TestARestartGivesBackThePoolButNotAClaimedSandbox(t *testing.T) {
	// The claim writes the owner to the state store because Docker cannot
	// relabel a running container. Reading the label alone on restart would
	// hand a live tenant's sandbox back to the pool.
	m, docker, _ := poolManager(t, 2)
	store := FileStore{Path: filepath.Join(t.TempDir(), "state.json")}
	m = m.WithStore(store)
	_ = m.Refill(context.Background())
	claimed, err := m.Create(context.Background(), "tenant-1", "")
	if err != nil {
		t.Fatalf("Create: %v", err)
	}
	m.Persist()

	fresh := New(docker, m.cfg, func(context.Context, string) error { return nil }, quietLogger()).WithStore(store)
	if _, err := fresh.Adopt(context.Background()); err != nil {
		t.Fatalf("Adopt: %v", err)
	}

	if fresh.PooledCount() != 1 {
		t.Fatalf("pooled after restart = %d, want 1", fresh.PooledCount())
	}
	var adopted *Sandbox
	for _, sb := range fresh.List() {
		if sb.ID == claimed.ID {
			adopted = sb
		}
	}
	if adopted == nil {
		t.Fatal("the claimed sandbox was not adopted")
	}
	if adopted.Pooled() {
		t.Fatal("a claimed sandbox must not go back into the pool on restart")
	}
	if adopted.TenantID != "tenant-1" {
		t.Fatalf("tenant after restart = %q, want tenant-1", adopted.TenantID)
	}
}
