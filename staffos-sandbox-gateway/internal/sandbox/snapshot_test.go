package sandbox

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/staff-os/staffos-agent-studio/staffos-sandbox-gateway/internal/dockertest"
	"github.com/staff-os/staffos-agent-studio/staffos-sandbox-gateway/internal/snapstore"
)

// stubShellctl stands in for the snapshot half of shellctl.
type stubShellctl struct {
	payload []byte

	// omitTrailer, badStatus and badDigest reproduce the three ways a capture
	// can arrive looking fine and be unusable.
	omitTrailer bool
	badStatus   string
	badDigest   bool

	// truncate aborts the response mid-stream the way shellctl does when
	// SaveHome fails after bytes are already on the wire.
	truncate bool

	busy       bool
	restoreErr int

	mu       sync.Mutex
	restored []byte
	saves    int
	excludes string
}

func (s *stubShellctl) handler() http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/healthz":
			w.WriteHeader(http.StatusOK)
		case "/v1/snapshot/save":
			s.handleSave(w, r)
		case "/v1/snapshot/restore":
			s.handleRestore(w, r)
		default:
			w.WriteHeader(http.StatusNotFound)
		}
	})
}

func (s *stubShellctl) handleSave(w http.ResponseWriter, r *http.Request) {
	body, _ := io.ReadAll(r.Body)
	s.mu.Lock()
	s.saves++
	s.excludes = string(body)
	s.mu.Unlock()

	if s.busy {
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusConflict)
		_, _ = w.Write([]byte(`{"reason":"snapshot_busy","message":"another snapshot operation is in progress"}`))
		return
	}

	w.Header().Set("Trailer", strings.Join([]string{trailerStatus, trailerSHA256, trailerBytes}, ", "))
	w.Header().Set("Content-Type", "application/octet-stream")

	if s.truncate {
		// Write a prefix, then abandon the response. The status line has
		// already gone out as 200 — this is exactly the trap the trailer check
		// exists for.
		_, _ = w.Write(s.payload[:len(s.payload)/2])
		if f, ok := w.(http.Flusher); ok {
			f.Flush()
		}
		panic(http.ErrAbortHandler)
	}

	_, _ = w.Write(s.payload)
	if s.omitTrailer {
		return
	}
	status := statusOK
	if s.badStatus != "" {
		status = s.badStatus
	}
	sum := sha256.Sum256(s.payload)
	digest := hex.EncodeToString(sum[:])
	if s.badDigest {
		digest = strings.Repeat("0", len(digest))
	}
	w.Header().Set(trailerStatus, status)
	w.Header().Set(trailerSHA256, digest)
	w.Header().Set(trailerBytes, strconv.Itoa(len(s.payload)))
}

func (s *stubShellctl) handleRestore(w http.ResponseWriter, r *http.Request) {
	body, _ := io.ReadAll(r.Body)
	s.mu.Lock()
	s.restored = body
	s.mu.Unlock()

	if s.restoreErr != 0 {
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(s.restoreErr)
		_, _ = w.Write([]byte(`{"reason":"archive_malformed","message":"bad archive"}`))
		return
	}
	w.Header().Set("Content-Type", "application/json")
	_, _ = w.Write([]byte(`{"entries":3,"bytesWritten":9}`))
}

func (s *stubShellctl) restoredBody() []byte {
	s.mu.Lock()
	defer s.mu.Unlock()
	return append([]byte(nil), s.restored...)
}

func (s *stubShellctl) saveCount() int {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.saves
}

func (s *stubShellctl) lastExcludes() string {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.excludes
}

// newSnapshotManager wires a manager whose sandboxes resolve to a live stub
// shellctl, with a real on-disk snapshot store.
func newSnapshotManager(t *testing.T, stub *stubShellctl) (*Manager, snapstore.FileStore) {
	t.Helper()
	srv := httptest.NewServer(stub.handler())
	t.Cleanup(srv.Close)

	host, portRaw, err := net.SplitHostPort(strings.TrimPrefix(srv.URL, "http://"))
	if err != nil {
		t.Fatalf("split stub address: %v", err)
	}
	port, err := strconv.Atoi(portRaw)
	if err != nil {
		t.Fatalf("parse stub port: %v", err)
	}

	cfg := testConfig()
	cfg.ShellctlPort = port
	cfg.SnapshotEnabled = true
	cfg.SnapshotMaxBytes = 1 << 20
	cfg.SnapshotTimeout = 10 * time.Second
	cfg.SnapshotExcludes = []string{".cache/**"}

	store := snapstore.FileStore{Root: t.TempDir()}
	m := New(dockertest.NewWithIP(host), cfg, HTTPReadyProbe(), quietLogger())
	m.WithSnapshots(store)
	return m, store
}

func TestCaptureHomeStoresTheArchive(t *testing.T) {
	stub := &stubShellctl{payload: []byte("tar-zst-bytes")}
	m, store := newSnapshotManager(t, stub)

	sb, err := m.Create(context.Background(), "tenant-1", "")
	if err != nil {
		t.Fatalf("Create: %v", err)
	}

	meta, err := m.CaptureHome(context.Background(), sb.ID, "tenant-1", "agent-9", "snap-a")
	if err != nil {
		t.Fatalf("CaptureHome: %v", err)
	}
	if meta.Ref != "tenant-1/snap-a" {
		t.Fatalf("unexpected ref %q", meta.Ref)
	}
	if meta.Bytes != int64(len(stub.payload)) {
		t.Fatalf("want %d bytes recorded, got %d", len(stub.payload), meta.Bytes)
	}
	sum := sha256.Sum256(stub.payload)
	if meta.SHA256 != hex.EncodeToString(sum[:]) {
		t.Fatalf("digest was not recorded: %q", meta.SHA256)
	}

	stream, stored, err := store.Open(meta.Ref)
	if err != nil {
		t.Fatalf("Open: %v", err)
	}
	defer stream.Close()
	body, _ := io.ReadAll(stream)
	if string(body) != string(stub.payload) {
		t.Fatalf("stored archive is %q", body)
	}
	if stored.AgentID != "agent-9" {
		t.Fatalf("agentId was not recorded: %+v", stored)
	}
}

func TestCaptureHomePassesConfiguredExcludes(t *testing.T) {
	stub := &stubShellctl{payload: []byte("x")}
	m, _ := newSnapshotManager(t, stub)

	sb, err := m.Create(context.Background(), "tenant-1", "")
	if err != nil {
		t.Fatalf("Create: %v", err)
	}
	if _, err := m.CaptureHome(context.Background(), sb.ID, "tenant-1", "", "snap-a"); err != nil {
		t.Fatalf("CaptureHome: %v", err)
	}
	if !strings.Contains(stub.lastExcludes(), ".cache/**") {
		t.Fatalf("excludes did not reach shellctl: %s", stub.lastExcludes())
	}
}

// The whole reason this client is hand-written: a capture that fails halfway
// still arrives as a 200, and only the trailer says the archive is whole.
func TestCaptureHomeRejectsAnArchiveWithNoCompletionTrailer(t *testing.T) {
	stub := &stubShellctl{payload: []byte("tar-zst-bytes"), omitTrailer: true}
	m, store := newSnapshotManager(t, stub)

	sb, _ := m.Create(context.Background(), "tenant-1", "")
	_, err := m.CaptureHome(context.Background(), sb.ID, "tenant-1", "", "snap-a")
	if err == nil {
		t.Fatal("a stream with no trailer must not be stored")
	}
	assertNothingStored(t, store, "tenant-1/snap-a")
}

func TestCaptureHomeRejectsANonOKTrailerStatus(t *testing.T) {
	stub := &stubShellctl{payload: []byte("tar-zst-bytes"), badStatus: "failed"}
	m, store := newSnapshotManager(t, stub)

	sb, _ := m.Create(context.Background(), "tenant-1", "")
	if _, err := m.CaptureHome(context.Background(), sb.ID, "tenant-1", "", "snap-a"); err == nil {
		t.Fatal("a failed capture must not be stored")
	}
	assertNothingStored(t, store, "tenant-1/snap-a")
}

func TestCaptureHomeRejectsADigestMismatch(t *testing.T) {
	stub := &stubShellctl{payload: []byte("tar-zst-bytes"), badDigest: true}
	m, store := newSnapshotManager(t, stub)

	sb, _ := m.Create(context.Background(), "tenant-1", "")
	_, err := m.CaptureHome(context.Background(), sb.ID, "tenant-1", "", "snap-a")
	if err == nil {
		t.Fatal("a digest mismatch must not be stored")
	}
	assertNothingStored(t, store, "tenant-1/snap-a")
}

// A stream cut short mid-transfer is the failure shellctl produces with
// panic(http.ErrAbortHandler) — the status line already said 200.
func TestCaptureHomeRejectsATruncatedStream(t *testing.T) {
	stub := &stubShellctl{payload: []byte(strings.Repeat("archive", 100)), truncate: true}
	m, store := newSnapshotManager(t, stub)

	sb, _ := m.Create(context.Background(), "tenant-1", "")
	if _, err := m.CaptureHome(context.Background(), sb.ID, "tenant-1", "", "snap-a"); err == nil {
		t.Fatal("a truncated stream must not be stored")
	}
	assertNothingStored(t, store, "tenant-1/snap-a")
}

// 413 is the only status upstream reads specifically, so the limit has to be
// enforced here rather than left to the disk filling up.
func TestCaptureHomeRefusesAnOversizedHome(t *testing.T) {
	stub := &stubShellctl{payload: []byte(strings.Repeat("x", 4096))}
	m, store := newSnapshotManager(t, stub)
	m.cfg.SnapshotMaxBytes = 1024

	sb, _ := m.Create(context.Background(), "tenant-1", "")
	_, err := m.CaptureHome(context.Background(), sb.ID, "tenant-1", "", "snap-a")
	if !errors.Is(err, ErrSnapshotTooLarge) {
		t.Fatalf("want ErrSnapshotTooLarge, got %v", err)
	}
	assertNothingStored(t, store, "tenant-1/snap-a")
}

// shellctl serialises snapshot work with a TryLock. The conflict is passed
// through rather than retried: the caller has only 35s, and burning it on
// retries turns a clear answer into a timeout.
func TestCaptureHomePassesTheBusyConflictThrough(t *testing.T) {
	stub := &stubShellctl{payload: []byte("x"), busy: true}
	m, _ := newSnapshotManager(t, stub)

	sb, _ := m.Create(context.Background(), "tenant-1", "")
	_, err := m.CaptureHome(context.Background(), sb.ID, "tenant-1", "", "snap-a")
	if !errors.Is(err, ErrSnapshotBusy) {
		t.Fatalf("want ErrSnapshotBusy, got %v", err)
	}
	if stub.saveCount() != 1 {
		t.Fatalf("the conflict was retried %d times", stub.saveCount()-1)
	}
}

func TestCaptureHomeNeedsATenantAndSnapshotID(t *testing.T) {
	stub := &stubShellctl{payload: []byte("x")}
	m, _ := newSnapshotManager(t, stub)
	sb, _ := m.Create(context.Background(), "tenant-1", "")

	for _, tc := range []struct{ tenant, snap string }{{"", "snap-a"}, {"tenant-1", ""}} {
		if _, err := m.CaptureHome(context.Background(), sb.ID, tc.tenant, "", tc.snap); err == nil {
			t.Errorf("tenant=%q snapshot=%q should have been rejected", tc.tenant, tc.snap)
		}
	}
}

func TestCaptureHomeReportsUnsupportedWithoutAStore(t *testing.T) {
	m, _, _ := newTestManager(t, nil)
	sb, _ := m.Create(context.Background(), "tenant-1", "")

	if _, err := m.CaptureHome(context.Background(), sb.ID, "tenant-1", "", "snap-a"); !errors.Is(err, ErrSnapshotUnsupported) {
		t.Fatalf("want ErrSnapshotUnsupported, got %v", err)
	}
}

func TestCreateRestoresAStoredHome(t *testing.T) {
	stub := &stubShellctl{payload: []byte("tar-zst-bytes")}
	m, _ := newSnapshotManager(t, stub)
	m.cfg.MaxSandboxes = 5

	source, err := m.Create(context.Background(), "tenant-1", "")
	if err != nil {
		t.Fatalf("Create: %v", err)
	}
	meta, err := m.CaptureHome(context.Background(), source.ID, "tenant-1", "", "snap-a")
	if err != nil {
		t.Fatalf("CaptureHome: %v", err)
	}

	restored, err := m.Create(context.Background(), "tenant-1", meta.Ref)
	if err != nil {
		t.Fatalf("Create from snapshot: %v", err)
	}
	if state, _, _ := restored.Snapshot(); state != StateRunning {
		t.Fatalf("a restored sandbox must come back running, got %q", state)
	}
	if got := string(stub.restoredBody()); got != string(stub.payload) {
		t.Fatalf("shellctl received %q, want the stored archive", got)
	}
}

// Materializing from a ref that does not resolve must fail rather than hand
// the user a silently empty Home where their files should be.
func TestCreateRefusesAnUnknownSnapshotRef(t *testing.T) {
	stub := &stubShellctl{payload: []byte("x")}
	m, _ := newSnapshotManager(t, stub)

	_, err := m.Create(context.Background(), "tenant-1", "tenant-1/never-captured")
	if !errors.Is(err, ErrSnapshotNotFound) {
		t.Fatalf("want ErrSnapshotNotFound, got %v", err)
	}
	if m.Count() != 0 {
		t.Fatal("a failed create left a sandbox in the table")
	}
}

// A restore that fails must take the whole create with it: upstream treats a
// returned sandboxId as a usable Home.
func TestCreateFailsWhenTheRestoreFails(t *testing.T) {
	stub := &stubShellctl{payload: []byte("tar-zst-bytes")}
	m, _ := newSnapshotManager(t, stub)
	m.cfg.MaxSandboxes = 5

	source, _ := m.Create(context.Background(), "tenant-1", "")
	meta, err := m.CaptureHome(context.Background(), source.ID, "tenant-1", "", "snap-a")
	if err != nil {
		t.Fatalf("CaptureHome: %v", err)
	}
	stub.restoreErr = http.StatusBadRequest
	if _, err := m.Create(context.Background(), "tenant-1", meta.Ref); err == nil {
		t.Fatal("a failed restore must fail the create")
	}
	if m.Count() != 1 {
		t.Fatalf("the half-built sandbox was not cleaned up; table holds %d", m.Count())
	}
}

func TestDeleteSnapshotIsIdempotent(t *testing.T) {
	stub := &stubShellctl{payload: []byte("x")}
	m, _ := newSnapshotManager(t, stub)

	sb, _ := m.Create(context.Background(), "tenant-1", "")
	meta, err := m.CaptureHome(context.Background(), sb.ID, "tenant-1", "", "snap-a")
	if err != nil {
		t.Fatalf("CaptureHome: %v", err)
	}
	for i := 0; i < 2; i++ {
		if err := m.DeleteSnapshot(meta.Ref); err != nil {
			t.Fatalf("DeleteSnapshot #%d: %v", i, err)
		}
	}
}

func TestVerifyTrailersAcceptsACompleteCapture(t *testing.T) {
	payload := []byte("bytes")
	sum := sha256.Sum256(payload)
	h := http.Header{}
	h.Set(trailerStatus, statusOK)
	h.Set(trailerSHA256, hex.EncodeToString(sum[:]))
	h.Set(trailerBytes, strconv.Itoa(len(payload)))

	if err := verifyTrailers(h, sum[:], int64(len(payload))); err != nil {
		t.Fatalf("a complete capture was rejected: %v", err)
	}
}

func TestVerifyTrailersCatchesALengthMismatch(t *testing.T) {
	payload := []byte("bytes")
	sum := sha256.Sum256(payload)
	h := http.Header{}
	h.Set(trailerStatus, statusOK)
	h.Set(trailerBytes, "999")

	if err := verifyTrailers(h, sum[:], int64(len(payload))); err == nil {
		t.Fatal("a short archive was accepted")
	}
}

func assertNothingStored(t *testing.T, store snapstore.FileStore, ref string) {
	t.Helper()
	if _, err := store.Stat(ref); !errors.Is(err, snapstore.ErrNotFound) {
		t.Fatalf("a failed capture left something behind under %s (err=%v)", ref, err)
	}
}
