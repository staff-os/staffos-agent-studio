package sandbox

import (
	"context"
	"testing"
	"time"

	"github.com/staff-os/staffos-agent-studio/staffos-sandbox-gateway/internal/dockertest"
)

func TestScanOrphansFindsNothingWhenEverythingIsBusy(t *testing.T) {
	m, _, _ := newTestManager(t, nil)
	if _, err := m.Create(context.Background(), "tenant-1", ""); err != nil {
		t.Fatalf("Create: %v", err)
	}

	orphans, err := m.ScanOrphans(context.Background())
	if err != nil {
		t.Fatalf("ScanOrphans: %v", err)
	}
	if len(orphans) != 0 {
		t.Fatalf("a fresh sandbox is not an orphan, got %+v", orphans)
	}
}

func TestScanOrphansFlagsLongIdleSandboxes(t *testing.T) {
	m, _, clock := newTestManager(t, nil)
	cfg := testConfig()
	cfg.OrphanAfter = 7 * 24 * time.Hour
	m.cfg = cfg

	sb, err := m.Create(context.Background(), "tenant-9", "")
	if err != nil {
		t.Fatalf("Create: %v", err)
	}

	*clock = clock.Add(8 * 24 * time.Hour)
	orphans, err := m.ScanOrphans(context.Background())
	if err != nil {
		t.Fatalf("ScanOrphans: %v", err)
	}
	if len(orphans) != 1 {
		t.Fatalf("want 1 orphan, got %d", len(orphans))
	}
	got := orphans[0]
	if got.SandboxID != sb.ID || got.Reason != ReasonIdle {
		t.Fatalf("unexpected orphan: %+v", got)
	}
	if got.TenantID != "tenant-9" {
		t.Fatalf("the report must name the tenant, got %q", got.TenantID)
	}
	if got.LastSeen == nil {
		t.Fatal("the report must carry lastSeen so an operator can judge it")
	}
}

// Scanning must never delete: the gateway cannot tell an abandoned Binding from
// a user who is away, and only Dify knows which it is.
func TestScanOrphansNeverDeletesAnything(t *testing.T) {
	m, docker, clock := newTestManager(t, nil)
	cfg := testConfig()
	cfg.OrphanAfter = time.Hour
	m.cfg = cfg

	if _, err := m.Create(context.Background(), "tenant-1", ""); err != nil {
		t.Fatalf("Create: %v", err)
	}
	*clock = clock.Add(48 * time.Hour)

	if _, err := m.ScanOrphans(context.Background()); err != nil {
		t.Fatalf("ScanOrphans: %v", err)
	}
	if docker.ContainerCount() != 1 || docker.VolumeCount() != 2 {
		t.Fatal("the scan removed resources; it must only report")
	}
	if docker.CallsFor("remove:") != 0 || docker.CallsFor("volume-remove:") != 0 {
		t.Fatal("the scan issued a removal call")
	}
	if m.Count() != 1 {
		t.Fatal("the scan dropped a sandbox from the table")
	}
}

// A container carrying our label that adoption could not take on is the other
// kind of orphan — typically a gateway whose state file was lost.
func TestScanOrphansFlagsUnadoptedContainers(t *testing.T) {
	m, docker, _ := newTestManager(t, nil)
	docker.Add(&dockertest.Container{
		ID:      "ctr-stray",
		Name:    "staffos-sandbox-" + strings32("b"),
		Labels:  map[string]string{OwnerLabel: "1", IDLabel: strings32("b"), TenantLabel: "tenant-x"},
		Running: true,
		Nets:    map[string]bool{"sandbox-net": true},
	})

	orphans, err := m.ScanOrphans(context.Background())
	if err != nil {
		t.Fatalf("ScanOrphans: %v", err)
	}
	if len(orphans) != 1 || orphans[0].Reason != ReasonUnadopted {
		t.Fatalf("want one unadopted orphan, got %+v", orphans)
	}
	if orphans[0].ContainerID != "ctr-stray" {
		t.Fatalf("the report must name the container, got %q", orphans[0].ContainerID)
	}
}

func TestScanOrphansFlagsContainersMissingAnIDLabel(t *testing.T) {
	m, docker, _ := newTestManager(t, nil)
	docker.Add(&dockertest.Container{
		ID:      "ctr-nolabel",
		Name:    "staffos-sandbox-broken",
		Labels:  map[string]string{OwnerLabel: "1"},
		Running: true,
	})

	orphans, err := m.ScanOrphans(context.Background())
	if err != nil {
		t.Fatalf("ScanOrphans: %v", err)
	}
	if len(orphans) != 1 || orphans[0].Reason != ReasonUnadopted {
		t.Fatalf("want the unlabelled container reported, got %+v", orphans)
	}
}

// The owner label is the guard. A scan that reported other people's containers
// would put them on a list someone is expected to clean up.
func TestScanOrphansIgnoresForeignContainers(t *testing.T) {
	m, docker, _ := newTestManager(t, nil)
	docker.Add(&dockertest.Container{
		ID:      "foreign",
		Name:    "someone-elses-postgres",
		Labels:  map[string]string{"com.docker.compose.service": "db"},
		Running: true,
	})

	orphans, err := m.ScanOrphans(context.Background())
	if err != nil {
		t.Fatalf("ScanOrphans: %v", err)
	}
	if len(orphans) != 0 {
		t.Fatalf("foreign containers must never be reported, got %+v", orphans)
	}
}

func TestScanOrphansHonoursADisabledThreshold(t *testing.T) {
	m, _, clock := newTestManager(t, nil)
	cfg := testConfig()
	cfg.OrphanAfter = 0 // disabled
	m.cfg = cfg

	if _, err := m.Create(context.Background(), "tenant-1", ""); err != nil {
		t.Fatalf("Create: %v", err)
	}
	*clock = clock.Add(365 * 24 * time.Hour)

	orphans, err := m.ScanOrphans(context.Background())
	if err != nil {
		t.Fatalf("ScanOrphans: %v", err)
	}
	if len(orphans) != 0 {
		t.Fatalf("idle reporting is off; got %+v", orphans)
	}
}

func TestScanOrphansSortsMostIdleFirst(t *testing.T) {
	m, _, clock := newTestManager(t, nil)
	cfg := testConfig()
	cfg.OrphanAfter = time.Hour
	cfg.MaxSandboxes = 5
	m.cfg = cfg

	older, err := m.Create(context.Background(), "tenant-1", "")
	if err != nil {
		t.Fatalf("Create: %v", err)
	}
	*clock = clock.Add(10 * time.Hour)
	newer, err := m.Create(context.Background(), "tenant-1", "")
	if err != nil {
		t.Fatalf("Create: %v", err)
	}
	*clock = clock.Add(10 * time.Hour)

	orphans, err := m.ScanOrphans(context.Background())
	if err != nil {
		t.Fatalf("ScanOrphans: %v", err)
	}
	if len(orphans) != 2 {
		t.Fatalf("want both reported, got %d", len(orphans))
	}
	if orphans[0].SandboxID != older.ID || orphans[1].SandboxID != newer.ID {
		t.Fatalf("want the most idle first, got %s then %s", orphans[0].SandboxID, orphans[1].SandboxID)
	}
}
