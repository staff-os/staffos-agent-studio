// Package config reads the gateway's deployment settings from the environment.
//
// Every knob has a default that works for a single-host Docker Compose
// deployment; only the shared token has no sensible default and must be set.
package config

import (
	"fmt"
	"os"
	"regexp"
	"strconv"
	"strings"
	"time"
)

// Canonical layout inside a sandbox container.
//
// These are NOT configurable. The upstream Enterprise backend hard-codes
// RuntimeLayout(home_dir="/home/dify", workspace_dir="/workspace") and
// profile.py never passes an override, so a sandbox image that puts them
// elsewhere simply does not work. See docs/staffos/sandbox-gateway-design.md §3.3.
const (
	HomeDir      = "/home/dify"
	WorkspaceDir = "/workspace"

	// DefaultShellctlPort is the port shellctl listens on inside the sandbox
	// image. Configurable only so tests can point at a stub.
	DefaultShellctlPort = 5004
)

// Config is the fully resolved gateway configuration.
type Config struct {
	Listen string
	Token  string

	DockerHost   string
	SandboxImage string
	Network      string
	ExtraNetwork string
	EgressProxy  string
	// LegacyOwnerLabel is the ownership label used by an earlier installation.
	LegacyOwnerLabel string

	ShellctlPort int
	MaxSandboxes int
	MemBytes     int64
	NanoCPUs     int64
	PidsLimit    int64

	IdlePause time.Duration
	IdleStop  time.Duration
	SweepMin  time.Duration

	// ReadyTimeout bounds how long a request will wait for a sandbox to become
	// usable — both after creation and when waking a paused or stopped one.
	//
	// Keep it comfortably under the upstream acquire() validation timeout of 5s
	// plus its HTTP grace, or a slow wake-up surfaces as a failed acquire.
	ReadyTimeout time.Duration

	// StopTimeout is passed to Docker when stopping an idle container.
	StopTimeout time.Duration

	// StateFile persists sandbox activity across restarts. Empty disables
	// persistence, which is safe but resets every idle clock on restart.
	StateFile string

	// OrphanAfter is how long a sandbox must go untouched before it is
	// reported as abandoned. Reporting only — nothing is ever deleted on this
	// signal. Zero disables the idle half of the scan.
	OrphanAfter time.Duration

	// OrphanScanInterval is how often that report runs. Zero disables it.
	OrphanScanInterval time.Duration

	// SnapshotEnabled turns the Home Snapshot endpoints on. While it is off
	// both of them answer 501, which upstream reads as "this deployment cannot
	// do snapshots at all" rather than as a failure of one capture.
	//
	// On by default. Upstream captures a Home Snapshot on every Agent Build
	// Apply — the "save draft" button — so a gateway with this off leaves no
	// Agent editable at all, which is not a trade an operator would make to
	// save disk.
	SnapshotEnabled bool

	// SnapshotDir is where captured Home archives are stored. It must survive
	// a gateway restart: a snapshot ref handed to Dify outlives this process.
	SnapshotDir string

	// SnapshotMaxBytes bounds one captured archive. Exceeding it is the only
	// condition upstream special-cases (413 -> HomeSnapshotTooLargeError), so
	// the limit is enforced by the gateway rather than left to the disk.
	SnapshotMaxBytes int64

	// SnapshotTimeout bounds one capture or restore against shellctl. Keep it
	// under the client's own snapshot_timeout (35s) so the gateway, not the
	// caller, is the one that gives up and can say why.
	SnapshotTimeout time.Duration

	// SnapshotExcludes are gitignore-syntax patterns passed to shellctl on
	// every capture, on top of the runtime's own defaults.
	SnapshotExcludes []string

	// ReconcileURL is the Dify endpoint that answers "is this sandbox still
	// attached to a live Binding?". Empty disables reclaiming entirely: with
	// no way to ask, the gateway must not guess.
	ReconcileURL   string
	ReconcileToken string

	// Reclaim allows the orphan scanner to destroy sandboxes Dify has
	// confirmed are gone. Off by default, and inert without ReconcileURL.
	Reclaim bool

	// ImageAllowlist bounds which images a create request may ask for.
	//
	// A create that names no image gets SandboxImage, so an empty allowlist
	// means exactly one thing: this deployment offers only its default image,
	// and any request naming one is refused. It does NOT mean "anything goes" --
	// an image ref is arbitrary code on this host's daemon, so the permissive
	// reading of an unset variable is the wrong one here. That is the opposite
	// of how the egress allowlist reads an empty value, and deliberately so:
	// leaving egress open is the status quo of every existing deployment,
	// whereas no deployment has ever been able to choose an image at all.
	ImageAllowlist []string

	// PoolSize is how many sandboxes to keep built and running ahead of demand.
	//
	// Zero disables the pool, which is the default: a warm sandbox is a real
	// container holding real memory, so a deployment opts into spending
	// PoolSize x STAFFOS_SANDBOX_MEM to take the cold start off the first tool
	// call. It also counts against STAFFOS_SANDBOX_MAX, so a pool as large as
	// the cap would leave no room for anything else.
	PoolSize int
}

// ImageAllowed reports whether a create request may ask for this image.
//
// An empty ref always passes: it means "use the deployment default", which is
// what every request made before this field existed asked for.
func (c Config) ImageAllowed(image string) bool {
	if image == "" {
		return true
	}
	for _, allowed := range c.ImageAllowlist {
		if allowed == image {
			return true
		}
	}
	return false
}

// Load resolves configuration from the process environment.
func Load() (Config, error) {
	c := Config{
		Listen:           env("STAFFOS_SANDBOX_GATEWAY_LISTEN", ":5010"),
		Token:            os.Getenv("STAFFOS_SANDBOX_GATEWAY_TOKEN"),
		DockerHost:       env("DOCKER_HOST", "unix:///var/run/docker.sock"),
		SandboxImage:     env("STAFFOS_SANDBOX_IMAGE", "langgenius/dify-agent-local-sandbox:1.17.1-fix"),
		Network:          env("STAFFOS_SANDBOX_NETWORK", "staffos_sandbox_net"),
		ExtraNetwork:     os.Getenv("STAFFOS_SANDBOX_EXTRA_NETWORK"),
		EgressProxy:      os.Getenv("STAFFOS_SANDBOX_EGRESS_PROXY"),
		LegacyOwnerLabel: strings.TrimSpace(os.Getenv("STAFFOS_SANDBOX_LEGACY_OWNER_LABEL")),
	}

	var err error
	if c.ShellctlPort, err = envInt("STAFFOS_SANDBOX_SHELLCTL_PORT", DefaultShellctlPort); err != nil {
		return Config{}, err
	}
	if c.MaxSandboxes, err = envInt("STAFFOS_SANDBOX_MAX", 200); err != nil {
		return Config{}, err
	}
	if c.MemBytes, err = envBytes("STAFFOS_SANDBOX_MEM", "2g"); err != nil {
		return Config{}, err
	}
	if c.NanoCPUs, err = envCPUs("STAFFOS_SANDBOX_CPUS", "1.0"); err != nil {
		return Config{}, err
	}
	pids, err := envInt("STAFFOS_SANDBOX_PIDS", 512)
	if err != nil {
		return Config{}, err
	}
	c.PidsLimit = int64(pids)

	if c.IdlePause, err = envDuration("STAFFOS_SANDBOX_IDLE_PAUSE", 5*time.Minute); err != nil {
		return Config{}, err
	}
	if c.IdleStop, err = envDuration("STAFFOS_SANDBOX_IDLE_STOP", 30*time.Minute); err != nil {
		return Config{}, err
	}
	if c.SweepMin, err = envDuration("STAFFOS_SANDBOX_SWEEP_INTERVAL", 30*time.Second); err != nil {
		return Config{}, err
	}
	if c.ReadyTimeout, err = envDuration("STAFFOS_SANDBOX_READY_TIMEOUT", 60*time.Second); err != nil {
		return Config{}, err
	}
	if c.StopTimeout, err = envDuration("STAFFOS_SANDBOX_STOP_TIMEOUT", 10*time.Second); err != nil {
		return Config{}, err
	}
	c.StateFile = envOptional("STAFFOS_SANDBOX_STATE_FILE", "/var/lib/staffos-sandbox-gateway/state.json")
	if c.OrphanAfter, err = envDuration("STAFFOS_SANDBOX_ORPHAN_AFTER", 7*24*time.Hour); err != nil {
		return Config{}, err
	}
	if c.OrphanScanInterval, err = envDuration("STAFFOS_SANDBOX_ORPHAN_SCAN_INTERVAL", time.Hour); err != nil {
		return Config{}, err
	}
	c.SnapshotEnabled = envBool("STAFFOS_SANDBOX_SNAPSHOT_ENABLED", true)
	// envOptional, not env: an operator who writes the variable down as blank
	// has made a mistake, and silently falling back to the default path would
	// hide it until the first capture.
	c.SnapshotDir = envOptional("STAFFOS_SANDBOX_SNAPSHOT_DIR", "/var/lib/staffos-sandbox-gateway/snapshots")
	if c.SnapshotMaxBytes, err = envBytes("STAFFOS_SANDBOX_SNAPSHOT_MAX_BYTES", "2g"); err != nil {
		return Config{}, err
	}
	if c.SnapshotTimeout, err = envDuration("STAFFOS_SANDBOX_SNAPSHOT_TIMEOUT", 30*time.Second); err != nil {
		return Config{}, err
	}
	c.SnapshotExcludes = envList("STAFFOS_SANDBOX_SNAPSHOT_EXCLUDES")

	c.ReconcileURL = strings.TrimSpace(os.Getenv("STAFFOS_SANDBOX_RECONCILE_URL"))
	c.ReconcileToken = strings.TrimSpace(os.Getenv("STAFFOS_SANDBOX_RECONCILE_TOKEN"))
	c.Reclaim = envBool("STAFFOS_SANDBOX_RECLAIM", false)
	c.ImageAllowlist = envList("STAFFOS_SANDBOX_IMAGE_ALLOWLIST")
	if c.PoolSize, err = envInt("STAFFOS_SANDBOX_POOL_SIZE", 0); err != nil {
		return Config{}, err
	}

	return c, c.validate()
}

func (c Config) validate() error {
	if matched, _ := regexp.MatchString(`^[a-z][a-z0-9.-]*\.sandbox$`, c.LegacyOwnerLabel); c.LegacyOwnerLabel != "" && !matched {
		return fmt.Errorf("STAFFOS_SANDBOX_LEGACY_OWNER_LABEL must be a Docker label key ending in .sandbox")
	}
	if strings.TrimSpace(c.Token) == "" {
		return fmt.Errorf("STAFFOS_SANDBOX_GATEWAY_TOKEN is required")
	}
	if strings.TrimSpace(c.SandboxImage) == "" {
		return fmt.Errorf("STAFFOS_SANDBOX_IMAGE must not be blank")
	}
	if strings.TrimSpace(c.Network) == "" {
		return fmt.Errorf("STAFFOS_SANDBOX_NETWORK must not be blank")
	}
	if c.ShellctlPort <= 0 || c.ShellctlPort > 65535 {
		return fmt.Errorf("STAFFOS_SANDBOX_SHELLCTL_PORT must be a valid port")
	}
	if c.MaxSandboxes <= 0 {
		return fmt.Errorf("STAFFOS_SANDBOX_MAX must be positive")
	}
	// A pool that fills the host leaves no room for the tenants it was built
	// for: every create would find the cap reached and fail with 429, while the
	// pool sat there full. Refused at startup rather than discovered under load.
	if c.PoolSize < 0 {
		return fmt.Errorf("STAFFOS_SANDBOX_POOL_SIZE must not be negative")
	}
	if c.PoolSize >= c.MaxSandboxes {
		return fmt.Errorf(
			"STAFFOS_SANDBOX_POOL_SIZE (%d) must be smaller than STAFFOS_SANDBOX_MAX (%d)",
			c.PoolSize, c.MaxSandboxes)
	}
	// A stop threshold below the pause threshold would stop containers that
	// were never paused, silently killing running jobs far earlier than the
	// operator asked for.
	if c.IdleStop > 0 && c.IdlePause > 0 && c.IdleStop < c.IdlePause {
		return fmt.Errorf("STAFFOS_SANDBOX_IDLE_STOP must not be shorter than STAFFOS_SANDBOX_IDLE_PAUSE")
	}
	// An orphan threshold shorter than the stop threshold would flag sandboxes
	// that are merely idle, not abandoned — and the report is meant to be short
	// enough that an operator actually reads it.
	if c.OrphanAfter > 0 && c.IdleStop > 0 && c.OrphanAfter < c.IdleStop {
		return fmt.Errorf("STAFFOS_SANDBOX_ORPHAN_AFTER must not be shorter than STAFFOS_SANDBOX_IDLE_STOP")
	}
	if c.SnapshotEnabled {
		if strings.TrimSpace(c.SnapshotDir) == "" {
			return fmt.Errorf("STAFFOS_SANDBOX_SNAPSHOT_DIR must be set when snapshots are enabled")
		}
		if c.SnapshotMaxBytes <= 0 {
			return fmt.Errorf("STAFFOS_SANDBOX_SNAPSHOT_MAX_BYTES must be positive")
		}
		if c.SnapshotTimeout <= 0 {
			return fmt.Errorf("STAFFOS_SANDBOX_SNAPSHOT_TIMEOUT must be positive")
		}
	}
	// Reclaiming without a way to ask Dify would mean deleting on a guess; the
	// gateway cannot tell an abandoned Binding from a user who is on holiday.
	if c.Reclaim && c.ReconcileURL == "" {
		return fmt.Errorf("STAFFOS_SANDBOX_RECLAIM requires STAFFOS_SANDBOX_RECONCILE_URL")
	}
	if c.ReconcileURL != "" && c.ReconcileToken == "" {
		return fmt.Errorf("STAFFOS_SANDBOX_RECONCILE_TOKEN is required alongside STAFFOS_SANDBOX_RECONCILE_URL")
	}
	return nil
}

// envList splits a comma-separated setting, dropping blanks so a trailing
// comma in a compose file does not turn into an empty pattern.
func envList(key string) []string {
	raw := strings.TrimSpace(os.Getenv(key))
	if raw == "" {
		return nil
	}
	var out []string
	for _, part := range strings.Split(raw, ",") {
		if p := strings.TrimSpace(part); p != "" {
			out = append(out, p)
		}
	}
	return out
}

func env(key, def string) string {
	if v := strings.TrimSpace(os.Getenv(key)); v != "" {
		return v
	}
	return def
}

// envOptional distinguishes "not set" from "set to empty". For the state file
// that difference is the whole feature: not setting it means "use the default
// path", while setting it to an empty value means "do not persist at all".
// env() cannot express the second, because it treats blank as absent.
func envOptional(key, def string) string {
	raw, ok := os.LookupEnv(key)
	if !ok {
		return def
	}
	return strings.TrimSpace(raw)
}

func envInt(key string, def int) (int, error) {
	raw := strings.TrimSpace(os.Getenv(key))
	if raw == "" {
		return def, nil
	}
	n, err := strconv.Atoi(raw)
	if err != nil {
		return 0, fmt.Errorf("%s: %w", key, err)
	}
	return n, nil
}

func envBool(key string, def bool) bool {
	raw := strings.TrimSpace(os.Getenv(key))
	if raw == "" {
		return def
	}
	b, err := strconv.ParseBool(raw)
	if err != nil {
		return def
	}
	return b
}

func envDuration(key string, def time.Duration) (time.Duration, error) {
	raw := strings.TrimSpace(os.Getenv(key))
	if raw == "" {
		return def, nil
	}
	d, err := time.ParseDuration(raw)
	if err != nil {
		return 0, fmt.Errorf("%s: %w", key, err)
	}
	if d < 0 {
		return 0, fmt.Errorf("%s must not be negative", key)
	}
	return d, nil
}

// envBytes parses sizes the way operators write them in compose files:
// "2g", "512m", "1024k", or a plain byte count.
func envBytes(key, def string) (int64, error) {
	raw := strings.TrimSpace(os.Getenv(key))
	if raw == "" {
		raw = def
	}
	n, err := parseBytes(raw)
	if err != nil {
		return 0, fmt.Errorf("%s: %w", key, err)
	}
	return n, nil
}

func parseBytes(raw string) (int64, error) {
	s := strings.ToLower(strings.TrimSpace(raw))
	if s == "" || s == "0" {
		return 0, nil
	}
	mult := int64(1)
	switch {
	case strings.HasSuffix(s, "g"), strings.HasSuffix(s, "gb"):
		mult = 1 << 30
	case strings.HasSuffix(s, "m"), strings.HasSuffix(s, "mb"):
		mult = 1 << 20
	case strings.HasSuffix(s, "k"), strings.HasSuffix(s, "kb"):
		mult = 1 << 10
	case strings.HasSuffix(s, "b"):
		mult = 1
	}
	trimmed := strings.TrimRight(s, "gmkb")
	if trimmed == "" {
		return 0, fmt.Errorf("invalid size %q", raw)
	}
	n, err := strconv.ParseFloat(trimmed, 64)
	if err != nil {
		return 0, fmt.Errorf("invalid size %q", raw)
	}
	if n < 0 {
		return 0, fmt.Errorf("size %q must not be negative", raw)
	}
	return int64(n * float64(mult)), nil
}

// envCPUs converts a CPU count ("1.5") into Docker's NanoCpus unit.
func envCPUs(key, def string) (int64, error) {
	raw := strings.TrimSpace(os.Getenv(key))
	if raw == "" {
		raw = def
	}
	n, err := strconv.ParseFloat(raw, 64)
	if err != nil {
		return 0, fmt.Errorf("%s: invalid cpu count %q", key, raw)
	}
	if n < 0 {
		return 0, fmt.Errorf("%s must not be negative", key)
	}
	return int64(n * 1e9), nil
}
