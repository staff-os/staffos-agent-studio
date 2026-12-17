package config

import (
	"strings"
	"testing"
	"time"
)

func TestLoadRequiresAToken(t *testing.T) {
	_, err := Load()
	if err == nil || !strings.Contains(err.Error(), "TOKEN") {
		t.Fatalf("want a missing-token error, got %v", err)
	}
}

func TestLoadDefaultsAreUsableOnASingleHost(t *testing.T) {
	t.Setenv("STAFFOS_SANDBOX_GATEWAY_TOKEN", "secret")

	cfg, err := Load()
	if err != nil {
		t.Fatalf("Load: %v", err)
	}
	if cfg.Listen != ":5010" {
		t.Fatalf("unexpected listen address %q", cfg.Listen)
	}
	if cfg.ShellctlPort != DefaultShellctlPort {
		t.Fatalf("unexpected shellctl port %d", cfg.ShellctlPort)
	}
	if cfg.MemBytes != 2<<30 {
		t.Fatalf("want 2 GiB by default, got %d", cfg.MemBytes)
	}
	if cfg.NanoCPUs != 1e9 {
		t.Fatalf("want 1 CPU by default, got %d", cfg.NanoCPUs)
	}
	// Pause must come well before stop: stopping kills running jobs.
	if cfg.IdlePause != 5*time.Minute || cfg.IdleStop != 30*time.Minute {
		t.Fatalf("unexpected idle thresholds %s / %s", cfg.IdlePause, cfg.IdleStop)
	}
	// Upstream captures a Home Snapshot on every Agent Build Apply, so a
	// gateway that ships with them off leaves no Agent editable.
	if !cfg.SnapshotEnabled {
		t.Fatal("snapshots must be on by default")
	}
}

func TestLoadParsesOperatorFriendlySizes(t *testing.T) {
	t.Setenv("STAFFOS_SANDBOX_GATEWAY_TOKEN", "secret")

	for _, tc := range []struct {
		raw  string
		want int64
	}{
		{"512m", 512 << 20},
		{"4g", 4 << 30},
		{"1024k", 1 << 20},
		{"2048", 2048},
	} {
		t.Setenv("STAFFOS_SANDBOX_MEM", tc.raw)
		cfg, err := Load()
		if err != nil {
			t.Fatalf("Load(%q): %v", tc.raw, err)
		}
		if cfg.MemBytes != tc.want {
			t.Fatalf("%q: want %d bytes, got %d", tc.raw, tc.want, cfg.MemBytes)
		}
	}
}

func TestLoadParsesFractionalCPUs(t *testing.T) {
	t.Setenv("STAFFOS_SANDBOX_GATEWAY_TOKEN", "secret")
	t.Setenv("STAFFOS_SANDBOX_CPUS", "1.5")

	cfg, err := Load()
	if err != nil {
		t.Fatalf("Load: %v", err)
	}
	if cfg.NanoCPUs != 1_500_000_000 {
		t.Fatalf("want 1.5 CPUs in nanos, got %d", cfg.NanoCPUs)
	}
}

// Stopping before pausing would kill running jobs far sooner than the operator
// asked for, so the combination is rejected rather than silently reordered.
func TestLoadRejectsAStopThresholdBelowThePauseThreshold(t *testing.T) {
	t.Setenv("STAFFOS_SANDBOX_GATEWAY_TOKEN", "secret")
	t.Setenv("STAFFOS_SANDBOX_IDLE_PAUSE", "10m")
	t.Setenv("STAFFOS_SANDBOX_IDLE_STOP", "5m")

	if _, err := Load(); err == nil {
		t.Fatal("want an error when stop comes before pause")
	}
}

func TestLoadEnablesSnapshotsWithWorkableDefaults(t *testing.T) {
	t.Setenv("STAFFOS_SANDBOX_GATEWAY_TOKEN", "secret")
	t.Setenv("STAFFOS_SANDBOX_SNAPSHOT_ENABLED", "true")

	cfg, err := Load()
	if err != nil {
		t.Fatalf("Load: %v", err)
	}
	if !cfg.SnapshotEnabled {
		t.Fatal("snapshots should be on")
	}
	if cfg.SnapshotDir == "" {
		t.Fatal("a snapshot directory is needed: refs outlive the process that made them")
	}
	if cfg.SnapshotMaxBytes <= 0 {
		t.Fatal("an unbounded capture can fill the state volume")
	}
	// The client gives up at 35s; the gateway has to lose the race so the
	// failure carries a reason instead of a timeout.
	if cfg.SnapshotTimeout <= 0 || cfg.SnapshotTimeout >= 35*time.Second {
		t.Fatalf("snapshot timeout %s must be positive and under the client 35s", cfg.SnapshotTimeout)
	}
}

// A snapshot store that cannot be addressed would fail every capture at
// runtime instead of at startup.
func TestLoadRejectsEnablingSnapshotsWithoutADirectory(t *testing.T) {
	t.Setenv("STAFFOS_SANDBOX_GATEWAY_TOKEN", "secret")
	t.Setenv("STAFFOS_SANDBOX_SNAPSHOT_ENABLED", "true")
	t.Setenv("STAFFOS_SANDBOX_SNAPSHOT_DIR", " ")

	if _, err := Load(); err == nil {
		t.Fatal("want an error when snapshots are on with no directory")
	}
}

func TestLoadParsesSnapshotExcludes(t *testing.T) {
	t.Setenv("STAFFOS_SANDBOX_GATEWAY_TOKEN", "secret")
	t.Setenv("STAFFOS_SANDBOX_SNAPSHOT_EXCLUDES", ".cache/**, node_modules/**, ,")

	cfg, err := Load()
	if err != nil {
		t.Fatalf("Load: %v", err)
	}
	want := []string{".cache/**", "node_modules/**"}
	if len(cfg.SnapshotExcludes) != len(want) {
		t.Fatalf("want %v, got %v", want, cfg.SnapshotExcludes)
	}
	for i := range want {
		if cfg.SnapshotExcludes[i] != want[i] {
			t.Fatalf("want %v, got %v", want, cfg.SnapshotExcludes)
		}
	}
}

// Reclaiming without a way to ask Dify is deleting on a guess, and the guess
// that goes wrong costs a user their files.
func TestLoadRejectsReclaimWithoutAReverseChannel(t *testing.T) {
	t.Setenv("STAFFOS_SANDBOX_GATEWAY_TOKEN", "secret")
	t.Setenv("STAFFOS_SANDBOX_RECLAIM", "true")

	if _, err := Load(); err == nil {
		t.Fatal("want an error when reclaiming has nothing to reconcile against")
	}
}

// An unauthenticated reconcile call would be answered with a 401 on every
// scan, which degrades silently to never reclaiming anything.
func TestLoadRejectsAReconcileURLWithoutAToken(t *testing.T) {
	t.Setenv("STAFFOS_SANDBOX_GATEWAY_TOKEN", "secret")
	t.Setenv("STAFFOS_SANDBOX_RECONCILE_URL", "http://api:5001/staffos/api/sandbox-bindings/resolve")

	if _, err := Load(); err == nil {
		t.Fatal("want an error when the reconcile endpoint has no credentials")
	}
}

func TestLoadKeepsReclaimingOffByDefault(t *testing.T) {
	t.Setenv("STAFFOS_SANDBOX_GATEWAY_TOKEN", "secret")

	cfg, err := Load()
	if err != nil {
		t.Fatalf("Load: %v", err)
	}
	if cfg.Reclaim || cfg.ReconcileURL != "" {
		t.Fatal("a gateway nobody configured must never delete a sandbox")
	}
}

func TestLoadRejectsMalformedValues(t *testing.T) {
	t.Setenv("STAFFOS_SANDBOX_GATEWAY_TOKEN", "secret")

	for _, tc := range []struct{ key, value string }{
		{"STAFFOS_SANDBOX_MAX", "many"},
		{"STAFFOS_SANDBOX_MEM", "2 gigabytes"},
		{"STAFFOS_SANDBOX_CPUS", "one"},
		{"STAFFOS_SANDBOX_IDLE_PAUSE", "5 minutes"},
		{"STAFFOS_SANDBOX_SHELLCTL_PORT", "70000"},
	} {
		t.Setenv(tc.key, tc.value)
		if _, err := Load(); err == nil {
			t.Fatalf("%s=%q should have been rejected", tc.key, tc.value)
		}
		t.Setenv(tc.key, "")
	}
}

func TestLoadDefaultsPersistenceAndOrphanReporting(t *testing.T) {
	t.Setenv("STAFFOS_SANDBOX_GATEWAY_TOKEN", "secret")

	cfg, err := Load()
	if err != nil {
		t.Fatalf("Load: %v", err)
	}
	if cfg.StateFile == "" {
		t.Fatal("a state file path is needed, or idle clocks reset on every restart")
	}
	if cfg.OrphanAfter != 7*24*time.Hour {
		t.Fatalf("unexpected orphan threshold %s", cfg.OrphanAfter)
	}
	if cfg.OrphanScanInterval != time.Hour {
		t.Fatalf("unexpected orphan scan interval %s", cfg.OrphanScanInterval)
	}
}

// Flagging something as abandoned before it has even been idled down would fill
// the report with sandboxes that are merely quiet.
func TestLoadRejectsAnOrphanThresholdBelowTheStopThreshold(t *testing.T) {
	t.Setenv("STAFFOS_SANDBOX_GATEWAY_TOKEN", "secret")
	t.Setenv("STAFFOS_SANDBOX_IDLE_STOP", "30m")
	t.Setenv("STAFFOS_SANDBOX_ORPHAN_AFTER", "10m")

	if _, err := Load(); err == nil {
		t.Fatal("want an error when orphan reporting precedes the stop threshold")
	}
}

func TestPersistenceCanBeTurnedOff(t *testing.T) {
	t.Setenv("STAFFOS_SANDBOX_GATEWAY_TOKEN", "secret")
	t.Setenv("STAFFOS_SANDBOX_STATE_FILE", " ")

	cfg, err := Load()
	if err != nil {
		t.Fatalf("Load: %v", err)
	}
	if cfg.StateFile != "" {
		t.Fatalf("a blank state file must disable persistence, got %q", cfg.StateFile)
	}
}

// The image allowlist reads an unset value as "only the default image", the
// opposite of how the egress allowlist reads one. Both readings are deliberate:
// leaving egress open is the status quo of every deployment that predates it,
// whereas no deployment has ever been able to choose a sandbox image at all.
func TestAnUnsetImageAllowlistOffersOnlyTheDefaultImage(t *testing.T) {
	t.Setenv("STAFFOS_SANDBOX_GATEWAY_TOKEN", "secret")

	cfg, err := Load()
	if err != nil {
		t.Fatalf("Load: %v", err)
	}
	// An empty ref always passes: it is what every request made before the
	// field existed asks for.
	if !cfg.ImageAllowed("") {
		t.Fatal("naming no image must always be allowed")
	}
	if cfg.ImageAllowed("anything:1.0") {
		t.Fatal("an unset allowlist must not accept an arbitrary image")
	}
}

func TestTheImageAllowlistAcceptsOnlyWhatItLists(t *testing.T) {
	t.Setenv("STAFFOS_SANDBOX_GATEWAY_TOKEN", "secret")
	t.Setenv("STAFFOS_SANDBOX_IMAGE_ALLOWLIST", "staffos/sandbox:1.0, staffos/sandbox:2.0")

	cfg, err := Load()
	if err != nil {
		t.Fatalf("Load: %v", err)
	}
	for _, ref := range []string{"staffos/sandbox:1.0", "staffos/sandbox:2.0"} {
		if !cfg.ImageAllowed(ref) {
			t.Fatalf("%q is listed and must be allowed", ref)
		}
	}
	// Tags are part of the ref: allowing 1.0 must not allow 1.1, or pinning a
	// version in an Environment would mean nothing.
	if cfg.ImageAllowed("staffos/sandbox:1.1") {
		t.Fatal("an unlisted tag must be refused")
	}
}

// A pool as large as the cap leaves no room for the tenants it was built for:
// every create would find the cap reached and fail with 429 while the pool sat
// there full. Refused at startup rather than discovered under load.
func TestLoadRejectsAPoolAsLargeAsTheCapacity(t *testing.T) {
	t.Setenv("STAFFOS_SANDBOX_GATEWAY_TOKEN", "secret")
	t.Setenv("STAFFOS_SANDBOX_MAX", "4")
	t.Setenv("STAFFOS_SANDBOX_POOL_SIZE", "4")

	if _, err := Load(); err == nil {
		t.Fatal("want an error when the pool would fill the host")
	}
}

func TestThePoolIsOffByDefault(t *testing.T) {
	// A warm sandbox is a real container holding real memory. Spending that is
	// something a deployment opts into.
	t.Setenv("STAFFOS_SANDBOX_GATEWAY_TOKEN", "secret")

	cfg, err := Load()
	if err != nil {
		t.Fatalf("Load: %v", err)
	}
	if cfg.PoolSize != 0 {
		t.Fatalf("PoolSize = %d, want 0", cfg.PoolSize)
	}
}
