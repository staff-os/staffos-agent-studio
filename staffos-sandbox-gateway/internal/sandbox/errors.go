package sandbox

import "errors"

var (
	// ErrNotFound means the sandbox is confirmed gone: no container, nothing to
	// wake. The proxy turns this — and only this — into a 404, which upstream
	// reads as BindingLost and acts on by retiring the user's Workspace. Never
	// return it for a sandbox that merely is not running right now.
	ErrNotFound = errors.New("sandbox not found")

	// ErrCapacity means the host is already holding MaxSandboxes.
	ErrCapacity = errors.New("sandbox capacity reached")

	// ErrSnapshotUnsupported means this deployment has no snapshot store
	// configured. It is a deployment-wide statement, not the failure of one
	// capture, and upstream reads the resulting 501 that way.
	ErrSnapshotUnsupported = errors.New("home snapshots are not supported by this gateway")

	// ErrSnapshotNotFound means the ref does not resolve to a stored archive.
	// Deliberately distinct from ErrNotFound: that one means the *sandbox* is
	// gone, which upstream acts on by retiring the user's Workspace.
	ErrSnapshotNotFound = errors.New("home snapshot not found")

	// ErrSnapshotBusy is shellctl's 409: it serialises snapshot work with a
	// TryLock, so a concurrent capture or restore is rejected outright. It is
	// passed straight through rather than retried — the caller's own
	// snapshot_timeout is 35s, and burning it on retries just turns a clear
	// conflict into a timeout.
	ErrSnapshotBusy = errors.New("a snapshot operation is already running in this sandbox")

	// ErrSnapshotTooLarge is the one condition upstream special-cases: a 413
	// becomes HomeSnapshotTooLargeError, while every other status collapses
	// into a generic create failure.
	ErrSnapshotTooLarge = errors.New("home snapshot exceeds the configured size limit")

	// ErrReconcileUnavailable means no reverse channel to Dify is configured,
	// so nothing can be reclaimed automatically. The orphan report still works.
	ErrReconcileUnavailable = errors.New("reconciliation with Dify is not configured")
)
