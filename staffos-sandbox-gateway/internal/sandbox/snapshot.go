package sandbox

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"strconv"
	"time"

	"github.com/staff-os/staffos-agent-studio/staffos-sandbox-gateway/internal/snapstore"
)

// Trailer names shellctl uses to report the outcome of a capture. They are
// trailers, not headers, because the digest is only known once the last byte
// has been streamed.
//
// See dify-agent-runtime/internal/server/snapshot.go.
const (
	trailerStatus = "X-Snapshot-Status"
	trailerSHA256 = "X-Snapshot-Sha256"
	trailerBytes  = "X-Snapshot-Bytes"
	statusOK      = "ok"
)

// SnapshotStore is the slice of snapstore the manager needs.
type SnapshotStore interface {
	Begin(ref string) (*snapstore.Writer, error)
	Open(ref string) (io.ReadCloser, snapstore.Meta, error)
	Stat(ref string) (snapstore.Meta, error)
	Delete(ref string) error
}

// WithSnapshots attaches a snapshot store, turning the Home Snapshot
// endpoints on. Without one every snapshot call reports
// ErrSnapshotUnsupported.
func (m *Manager) WithSnapshots(store SnapshotStore) *Manager {
	m.snaps = store
	return m
}

// SnapshotsEnabled reports whether this gateway can do Home Snapshots.
func (m *Manager) SnapshotsEnabled() bool { return m.snaps != nil }

// CaptureHome streams one sandbox's Home into the snapshot store and returns
// the ref Dify should remember it by.
//
// The sandbox is woken first: a paused container cannot answer, and capturing
// is exactly the moment a long-idle Binding tends to get archived.
func (m *Manager) CaptureHome(ctx context.Context, sandboxID, tenantID, agentID, snapshotID string) (_ snapstore.Meta, err error) {
	if m.snaps == nil {
		return snapstore.Meta{}, ErrSnapshotUnsupported
	}
	if tenantID == "" || snapshotID == "" {
		return snapstore.Meta{}, errors.New("tenantId and homeSnapshotId are both required")
	}
	ref := snapstore.Ref(tenantID, snapshotID)
	if _, rerr := snapstore.CleanRef(ref); rerr != nil {
		return snapstore.Meta{}, rerr
	}

	sb, err := m.Ensure(ctx, sandboxID)
	if err != nil {
		return snapstore.Meta{}, err
	}
	_, addr, _ := sb.Snapshot()

	ctx, cancel := m.snapshotContext(ctx)
	defer cancel()

	body, err := json.Marshal(map[string]any{"excludes": m.cfg.SnapshotExcludes})
	if err != nil {
		return snapstore.Meta{}, err
	}
	resp, err := m.shellctl(ctx, http.MethodPost, addr, "/v1/snapshot/save", sb.Token,
		"application/json", bytes.NewReader(body))
	if err != nil {
		return snapstore.Meta{}, fmt.Errorf("capture home of %s: %w", sandboxID, err)
	}
	defer drainAndClose(resp.Body)

	if resp.StatusCode != http.StatusOK {
		return snapstore.Meta{}, shellctlError(resp)
	}

	w, err := m.snaps.Begin(ref)
	if err != nil {
		return snapstore.Meta{}, err
	}
	defer func() {
		if err != nil {
			w.Abort()
		}
	}()

	hasher := sha256.New()
	limited := &limitWriter{w: io.MultiWriter(w, hasher), limit: m.cfg.SnapshotMaxBytes}
	if _, err = io.Copy(limited, resp.Body); err != nil {
		if errors.Is(err, errTooLarge) {
			return snapstore.Meta{}, ErrSnapshotTooLarge
		}
		// A stream that stops early is the failure mode this whole path exists
		// to catch: shellctl abandons the response with panic(ErrAbortHandler)
		// once bytes are already on the wire, so the status line still said 200.
		return snapstore.Meta{}, fmt.Errorf("capture home of %s: truncated stream: %w", sandboxID, err)
	}

	// Trailers are only populated once the body has been read to EOF.
	if err = verifyTrailers(resp.Trailer, hasher.Sum(nil), limited.n); err != nil {
		return snapstore.Meta{}, fmt.Errorf("capture home of %s: %w", sandboxID, err)
	}

	meta := snapstore.Meta{
		Ref:        ref,
		TenantID:   tenantID,
		AgentID:    agentID,
		SnapshotID: snapshotID,
		Bytes:      limited.n,
		SHA256:     hex.EncodeToString(hasher.Sum(nil)),
		CreatedAt:  m.now().UTC(),
	}
	if err = w.Commit(meta); err != nil {
		return snapstore.Meta{}, err
	}
	m.log.Info("captured home snapshot",
		"sandbox", sandboxID, "ref", ref, "bytes", meta.Bytes)
	return meta, nil
}

// DeleteSnapshot removes one stored archive.
func (m *Manager) DeleteSnapshot(ref string) error {
	if m.snaps == nil {
		return ErrSnapshotUnsupported
	}
	if err := m.snaps.Delete(ref); err != nil {
		return err
	}
	m.log.Info("deleted home snapshot", "ref", ref)
	return nil
}

// restoreHome pushes a stored archive into a freshly created sandbox.
//
// This must finish before Create returns: upstream immediately runs its
// initialization script, which clears the Workspace and starts writing to
// Home, so a late restore would land on top of live state.
func (m *Manager) restoreHome(ctx context.Context, sb *Sandbox, ref string) error {
	if m.snaps == nil {
		return ErrSnapshotUnsupported
	}
	stream, meta, err := m.snaps.Open(ref)
	if err != nil {
		if errors.Is(err, snapstore.ErrNotFound) {
			return fmt.Errorf("home snapshot %q: %w", ref, ErrSnapshotNotFound)
		}
		return err
	}
	defer stream.Close() //nolint:errcheck

	_, addr, _ := sb.Snapshot()
	ctx, cancel := m.snapshotContext(ctx)
	defer cancel()

	resp, err := m.shellctl(ctx, http.MethodPost, addr, "/v1/snapshot/restore", sb.Token,
		"application/octet-stream", stream)
	if err != nil {
		return fmt.Errorf("restore home snapshot %q: %w", ref, err)
	}
	defer drainAndClose(resp.Body)

	if resp.StatusCode != http.StatusOK {
		return fmt.Errorf("restore home snapshot %q: %w", ref, shellctlError(resp))
	}
	m.log.Info("restored home snapshot",
		"sandbox", sb.ID, "ref", ref, "bytes", meta.Bytes)
	return nil
}

// snapshotContext bounds one snapshot call.
//
// A zero timeout means no extra deadline rather than an already-expired one:
// configuration validation rejects zero when snapshots are enabled, so
// reaching here with zero means a caller wired the store up directly, and
// failing every capture instantly would be a baffling way to say so.
func (m *Manager) snapshotContext(ctx context.Context) (context.Context, context.CancelFunc) {
	if m.cfg.SnapshotTimeout <= 0 {
		return context.WithCancel(ctx)
	}
	return context.WithTimeout(ctx, m.cfg.SnapshotTimeout)
}

// shellctl issues one authenticated request against a sandbox's own shellctl.
func (m *Manager) shellctl(ctx context.Context, method, addr, path, token, contentType string, body io.Reader) (*http.Response, error) {
	if addr == "" {
		return nil, errors.New("sandbox has no address")
	}
	req, err := http.NewRequestWithContext(ctx, method, "http://"+addr+path, body)
	if err != nil {
		return nil, err
	}
	req.Header.Set("Authorization", "Bearer "+token)
	req.Header.Set("Content-Type", contentType)
	return m.snapHTTP.Do(req)
}

// shellctlError turns a shellctl failure response into an error, keeping the
// 409 distinguishable because it is the one the caller may sensibly retry.
func shellctlError(resp *http.Response) error {
	var payload struct {
		Reason  string `json:"reason"`
		Message string `json:"message"`
	}
	raw, _ := io.ReadAll(io.LimitReader(resp.Body, 8<<10))
	_ = json.Unmarshal(raw, &payload)

	detail := payload.Message
	if detail == "" {
		detail = string(raw)
	}
	if resp.StatusCode == http.StatusConflict {
		return fmt.Errorf("%w: %s", ErrSnapshotBusy, detail)
	}
	return fmt.Errorf("shellctl returned %d (%s): %s", resp.StatusCode, payload.Reason, detail)
}

// verifyTrailers is the reason this client is hand-written rather than a
// proxy: a capture that failed halfway still arrives as a 200 with a
// plausible-looking body. Only the trailer says whether the archive is whole,
// and a truncated archive on disk is a snapshot that can never be restored.
func verifyTrailers(trailer http.Header, digest []byte, got int64) error {
	status := trailer.Get(trailerStatus)
	if status == "" {
		return errors.New("shellctl sent no completion trailer; the archive may be truncated")
	}
	if status != statusOK {
		return fmt.Errorf("shellctl reported snapshot status %q", status)
	}
	if want := trailer.Get(trailerSHA256); want != "" {
		if have := hex.EncodeToString(digest); have != want {
			return fmt.Errorf("snapshot digest mismatch: shellctl sent %s, received %s", want, have)
		}
	}
	if raw := trailer.Get(trailerBytes); raw != "" {
		want, err := strconv.ParseInt(raw, 10, 64)
		if err != nil {
			return fmt.Errorf("malformed %s trailer %q", trailerBytes, raw)
		}
		if want != got {
			return fmt.Errorf("snapshot length mismatch: shellctl sent %d bytes, received %d", want, got)
		}
	}
	return nil
}

var errTooLarge = errors.New("snapshot exceeds the configured limit")

// limitWriter stops the copy as soon as the limit would be passed, so an
// oversized Home costs bounded disk and bounded time rather than filling the
// state volume before anyone notices.
type limitWriter struct {
	w     io.Writer
	limit int64
	n     int64
}

func (l *limitWriter) Write(p []byte) (int, error) {
	if l.limit > 0 && l.n+int64(len(p)) > l.limit {
		return 0, errTooLarge
	}
	n, err := l.w.Write(p)
	l.n += int64(n)
	return n, err
}

func newSnapshotHTTPClient() *http.Client {
	return &http.Client{
		// No client-level Timeout: each call carries its own context deadline,
		// and a Timeout here would also cap the streaming body.
		Transport: &http.Transport{
			DisableKeepAlives:   true,
			TLSHandshakeTimeout: 5 * time.Second,
		},
	}
}

func drainAndClose(body io.ReadCloser) {
	_, _ = io.Copy(io.Discard, io.LimitReader(body, 4<<10))
	_ = body.Close()
}
