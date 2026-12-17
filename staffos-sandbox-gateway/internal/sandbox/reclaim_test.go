package sandbox

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/staff-os/staffos-agent-studio/staffos-sandbox-gateway/internal/dockertest"
	"github.com/staff-os/staffos-agent-studio/staffos-sandbox-gateway/internal/reconcile"
)

// stubReconciler answers for Dify without one.
type stubReconciler struct {
	answers map[string]reconcile.Status
	err     error
	asked   [][]string
}

func (s *stubReconciler) Enabled() bool { return true }

func (s *stubReconciler) Resolve(_ context.Context, refs []string) (map[string]reconcile.Status, error) {
	s.asked = append(s.asked, append([]string(nil), refs...))
	if s.err != nil {
		return nil, s.err
	}
	out := make(map[string]reconcile.Status, len(refs))
	for _, ref := range refs {
		if status, ok := s.answers[ref]; ok {
			out[ref] = status
		} else {
			out[ref] = reconcile.StatusUnknown
		}
	}
	return out, nil
}

func newReclaimManager(t *testing.T, stub *stubReconciler) (*Manager, *dockertest.Fake, *time.Time) {
	t.Helper()
	m, docker, clock := newTestManager(t, nil)
	cfg := testConfig()
	cfg.OrphanAfter = time.Hour
	cfg.MaxSandboxes = 5
	cfg.Reclaim = true
	m.cfg = cfg
	m.WithReconciler(stub)
	return m, docker, clock
}

func TestReclaimRemovesSandboxesDifyHasRetired(t *testing.T) {
	stub := &stubReconciler{answers: map[string]reconcile.Status{}}
	m, docker, clock := newReclaimManager(t, stub)

	sb, err := m.Create(context.Background(), "tenant-1", "")
	if err != nil {
		t.Fatalf("Create: %v", err)
	}
	stub.answers[sb.ID] = reconcile.StatusRetired
	*clock = clock.Add(48 * time.Hour)

	decisions, err := m.Reclaim(context.Background(), false)
	if err != nil {
		t.Fatalf("Reclaim: %v", err)
	}
	if len(decisions) != 1 || !decisions[0].Reclaimed {
		t.Fatalf("want the retired sandbox reclaimed, got %+v", decisions)
	}
	if m.Count() != 0 {
		t.Fatal("the sandbox is still in the table")
	}
	if docker.ContainerCount() != 0 || docker.VolumeCount() != 0 {
		t.Fatalf("resources survived: %d containers, %d volumes",
			docker.ContainerCount(), docker.VolumeCount())
	}
}

// The whole point of the reverse channel: idle is not abandoned. A sandbox
// Dify still owns stays, however long its user has been away.
func TestReclaimKeepsSandboxesDifyStillOwns(t *testing.T) {
	stub := &stubReconciler{answers: map[string]reconcile.Status{}}
	m, docker, clock := newReclaimManager(t, stub)

	sb, err := m.Create(context.Background(), "tenant-1", "")
	if err != nil {
		t.Fatalf("Create: %v", err)
	}
	stub.answers[sb.ID] = reconcile.StatusActive
	*clock = clock.Add(365 * 24 * time.Hour)

	decisions, err := m.Reclaim(context.Background(), false)
	if err != nil {
		t.Fatalf("Reclaim: %v", err)
	}
	if len(decisions) != 1 || decisions[0].Reclaimed {
		t.Fatalf("an active Binding was reclaimed: %+v", decisions)
	}
	if m.Count() != 1 || docker.ContainerCount() != 1 {
		t.Fatal("a sandbox Dify still owns was destroyed")
	}
}

// A sandbox that has been touched recently is not even a candidate, so Dify is
// never asked about it — that keeps the reconcile call small and keeps a busy
// host off the deletion path entirely.
func TestReclaimNeverAsksAboutBusySandboxes(t *testing.T) {
	stub := &stubReconciler{answers: map[string]reconcile.Status{}}
	m, _, _ := newReclaimManager(t, stub)

	if _, err := m.Create(context.Background(), "tenant-1", ""); err != nil {
		t.Fatalf("Create: %v", err)
	}

	decisions, err := m.Reclaim(context.Background(), false)
	if err != nil {
		t.Fatalf("Reclaim: %v", err)
	}
	if len(decisions) != 0 {
		t.Fatalf("a fresh sandbox became a candidate: %+v", decisions)
	}
	if len(stub.asked) != 0 {
		t.Fatalf("Dify was asked about a busy sandbox: %v", stub.asked)
	}
}

// A failed reconcile must reclaim nothing. Keeping a dead container costs
// disk; deleting a live one costs a user their files.
func TestReclaimDeletesNothingWhenDifyCannotBeReached(t *testing.T) {
	stub := &stubReconciler{err: errors.New("connection refused")}
	m, docker, clock := newReclaimManager(t, stub)

	if _, err := m.Create(context.Background(), "tenant-1", ""); err != nil {
		t.Fatalf("Create: %v", err)
	}
	*clock = clock.Add(48 * time.Hour)

	if _, err := m.Reclaim(context.Background(), false); err == nil {
		t.Fatal("want the failure surfaced, not swallowed")
	}
	if m.Count() != 1 || docker.ContainerCount() != 1 {
		t.Fatal("something was deleted despite an unusable answer")
	}
}

func TestReclaimDryRunDeletesNothing(t *testing.T) {
	stub := &stubReconciler{answers: map[string]reconcile.Status{}}
	m, docker, clock := newReclaimManager(t, stub)

	sb, err := m.Create(context.Background(), "tenant-1", "")
	if err != nil {
		t.Fatalf("Create: %v", err)
	}
	stub.answers[sb.ID] = reconcile.StatusRetired
	*clock = clock.Add(48 * time.Hour)

	decisions, err := m.Reclaim(context.Background(), true)
	if err != nil {
		t.Fatalf("Reclaim: %v", err)
	}
	if len(decisions) != 1 {
		t.Fatalf("want the candidate listed, got %+v", decisions)
	}
	if decisions[0].Reclaimed {
		t.Fatal("a dry run reported a deletion")
	}
	if decisions[0].Status != reconcile.StatusRetired {
		t.Fatalf("the dry run must show what Dify said, got %q", decisions[0].Status)
	}
	if m.Count() != 1 || docker.ContainerCount() != 1 {
		t.Fatal("a dry run deleted something")
	}
}

// A container with our label but no id label cannot be asked about, so it can
// never be confirmed dead. It stays on the report for a person.
func TestReclaimSkipsContainersItCannotIdentify(t *testing.T) {
	stub := &stubReconciler{answers: map[string]reconcile.Status{}}
	m, docker, _ := newReclaimManager(t, stub)
	docker.Add(&dockertest.Container{
		ID:      "ctr-nolabel",
		Name:    "staffos-sandbox-broken",
		Labels:  map[string]string{OwnerLabel: "1"},
		Running: true,
	})

	decisions, err := m.Reclaim(context.Background(), false)
	if err != nil {
		t.Fatalf("Reclaim: %v", err)
	}
	if len(decisions) != 0 {
		t.Fatalf("an unidentifiable container became a candidate: %+v", decisions)
	}
	if docker.ContainerCount() != 1 {
		t.Fatal("an unidentifiable container was deleted")
	}
}

// Foreign containers never reach the scan, so they can never reach reclaiming.
func TestReclaimNeverTouchesForeignContainers(t *testing.T) {
	stub := &stubReconciler{answers: map[string]reconcile.Status{}}
	m, docker, _ := newReclaimManager(t, stub)
	docker.Add(&dockertest.Container{
		ID:      "foreign",
		Name:    "someone-elses-postgres",
		Labels:  map[string]string{"com.docker.compose.service": "db"},
		Running: true,
	})

	if _, err := m.Reclaim(context.Background(), false); err != nil {
		t.Fatalf("Reclaim: %v", err)
	}
	if docker.ContainerCount() != 1 {
		t.Fatal("a container we do not own was deleted")
	}
	if len(stub.asked) != 0 {
		t.Fatalf("Dify was asked about a foreign container: %v", stub.asked)
	}
}

// An adopted container Dify has no row for is the case the reverse channel was
// built for: the Binding was deleted while this gateway was unreachable.
func TestReclaimRemovesUnadoptedContainersDifyDoesNotKnow(t *testing.T) {
	stub := &stubReconciler{answers: map[string]reconcile.Status{
		strings32("b"): reconcile.StatusUnknown,
	}}
	m, docker, _ := newReclaimManager(t, stub)
	docker.Add(&dockertest.Container{
		ID:      "ctr-stray",
		Name:    "staffos-sandbox-" + strings32("b"),
		Labels:  map[string]string{OwnerLabel: "1", IDLabel: strings32("b"), TenantLabel: "tenant-x"},
		Running: true,
		Nets:    map[string]bool{"sandbox-net": true},
	})

	decisions, err := m.Reclaim(context.Background(), false)
	if err != nil {
		t.Fatalf("Reclaim: %v", err)
	}
	if len(decisions) != 1 || !decisions[0].Reclaimed {
		t.Fatalf("want the stray container reclaimed, got %+v", decisions)
	}
	if docker.ContainerCount() != 0 {
		t.Fatal("the stray container survived")
	}
}

func TestReclaimIsUnavailableWithoutAReconciler(t *testing.T) {
	m, _, _ := newTestManager(t, nil)
	if m.ReclaimEnabled() {
		t.Fatal("reclaiming must be off without a reverse channel")
	}
	if _, err := m.Reclaim(context.Background(), true); !errors.Is(err, ErrReconcileUnavailable) {
		t.Fatalf("want ErrReconcileUnavailable, got %v", err)
	}
}

// The switch and the channel are separate: an operator can wire up
// reconciliation, watch the dry runs for a while, and only then turn deletion
// on.
func TestReclaimStaysOffUntilExplicitlyEnabled(t *testing.T) {
	stub := &stubReconciler{answers: map[string]reconcile.Status{}}
	m, _, _ := newTestManager(t, nil)
	cfg := testConfig()
	cfg.Reclaim = false
	m.cfg = cfg
	m.WithReconciler(stub)

	if m.ReclaimEnabled() {
		t.Fatal("a configured channel must not by itself enable deletion")
	}
}
