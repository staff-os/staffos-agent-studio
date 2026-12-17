package gateway

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"io"
	"log/slog"
	"net"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/staff-os/staffos-agent-studio/staffos-sandbox-gateway/internal/config"
	"github.com/staff-os/staffos-agent-studio/staffos-sandbox-gateway/internal/dockertest"
	"github.com/staff-os/staffos-agent-studio/staffos-sandbox-gateway/internal/sandbox"
)

const testToken = "gateway-token"

// stubShellctl stands in for the shellctl server inside a sandbox.
type stubShellctl struct {
	mu       sync.Mutex
	requests []recordedRequest
	// abortNext makes the next non-health request drop the connection without
	// a response, which is what the gateway sees when a sandbox has gone away
	// underneath it.
	abortNext bool

	// snapshotPayload is the archive the stub streams from /v1/snapshot/save,
	// with the completion trailers a real shellctl sends. snapshotBusy turns
	// that into the 409 it returns while another capture holds its TryLock.
	snapshotPayload []byte
	snapshotBusy    bool
}

type recordedRequest struct {
	path string
	auth string
	body string
	hdr  http.Header
}

func (s *stubShellctl) handler() http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/healthz" {
			w.WriteHeader(http.StatusOK)
			return
		}
		if r.URL.Path == "/v1/snapshot/save" {
			s.writeSnapshot(w, r)
			return
		}
		if r.URL.Path == "/v1/snapshot/restore" {
			_, _ = io.Copy(io.Discard, r.Body)
			w.Header().Set("Content-Type", "application/json")
			_, _ = w.Write([]byte(`{"entries":1,"bytesWritten":1}`))
			return
		}
		body, _ := io.ReadAll(r.Body)

		s.mu.Lock()
		abort := s.abortNext
		s.abortNext = false
		s.requests = append(s.requests, recordedRequest{
			path: r.URL.Path,
			auth: r.Header.Get("Authorization"),
			body: string(body),
			hdr:  r.Header.Clone(),
		})
		s.mu.Unlock()

		if abort {
			panic(http.ErrAbortHandler)
		}
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"ok":true}`))
	})
}

// writeSnapshot reproduces the save endpoint, including the trailers that are
// the only signal distinguishing a whole archive from a truncated one.
func (s *stubShellctl) writeSnapshot(w http.ResponseWriter, r *http.Request) {
	_, _ = io.Copy(io.Discard, r.Body)
	if s.snapshotBusy {
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusConflict)
		_, _ = w.Write([]byte(`{"reason":"snapshot_busy","message":"another snapshot operation is in progress"}`))
		return
	}
	payload := s.snapshotPayload
	if payload == nil {
		payload = []byte("tar-zst-bytes")
	}
	w.Header().Set("Trailer", "X-Snapshot-Status, X-Snapshot-Sha256, X-Snapshot-Bytes")
	w.Header().Set("Content-Type", "application/octet-stream")
	_, _ = w.Write(payload)
	sum := sha256.Sum256(payload)
	w.Header().Set("X-Snapshot-Status", "ok")
	w.Header().Set("X-Snapshot-Sha256", hex.EncodeToString(sum[:]))
	w.Header().Set("X-Snapshot-Bytes", strconv.Itoa(len(payload)))
}

func (s *stubShellctl) calls() []recordedRequest {
	s.mu.Lock()
	defer s.mu.Unlock()
	return append([]recordedRequest(nil), s.requests...)
}

type harness struct {
	server *httptest.Server
	docker *dockertest.Fake
	stub   *stubShellctl
	mgr    *sandbox.Manager
	cfg    config.Config
}

func newHarness(t *testing.T, tweaks ...func(*config.Config)) *harness {
	t.Helper()

	stub := &stubShellctl{}
	sandboxSrv := httptest.NewServer(stub.handler())
	t.Cleanup(sandboxSrv.Close)

	host, portRaw, err := net.SplitHostPort(strings.TrimPrefix(sandboxSrv.URL, "http://"))
	if err != nil {
		t.Fatalf("parse stub address: %v", err)
	}
	port, err := strconv.Atoi(portRaw)
	if err != nil {
		t.Fatalf("parse stub port: %v", err)
	}

	cfg := config.Config{
		Token:        testToken,
		SandboxImage: "sandbox:test",
		Network:      "sandbox-net",
		ShellctlPort: port,
		MaxSandboxes: 2,
		IdlePause:    time.Minute,
		IdleStop:     time.Hour,
		ReadyTimeout: 2 * time.Second,
		StopTimeout:  time.Second,

		SnapshotMaxBytes: 1 << 20,
		SnapshotTimeout:  10 * time.Second,
	}
	for _, tweak := range tweaks {
		tweak(&cfg)
	}

	docker := dockertest.NewWithIP(host)
	log := slog.New(slog.NewTextHandler(io.Discard, nil))
	mgr := sandbox.New(docker, cfg, sandbox.HTTPReadyProbe(), log)

	gw := httptest.NewServer(New(mgr, cfg, log).Handler())
	t.Cleanup(gw.Close)

	return &harness{server: gw, docker: docker, stub: stub, mgr: mgr, cfg: cfg}
}

func (h *harness) do(t *testing.T, method, path, body string, headers map[string]string) *http.Response {
	t.Helper()
	var reader io.Reader
	if body != "" {
		reader = strings.NewReader(body)
	}
	req, err := http.NewRequest(method, h.server.URL+path, reader)
	if err != nil {
		t.Fatalf("build request: %v", err)
	}
	req.Header.Set(headerInnerAPIKey, testToken)
	for k, v := range headers {
		req.Header.Set(k, v)
	}
	resp, err := h.server.Client().Do(req)
	if err != nil {
		t.Fatalf("%s %s: %v", method, path, err)
	}
	t.Cleanup(func() { _ = resp.Body.Close() })
	return resp
}

// createSandbox drives the real control-plane endpoint and returns the id.
func (h *harness) createSandbox(t *testing.T) string {
	t.Helper()
	resp := h.do(t, http.MethodPost, "/v1/sandboxes", `{"tenantId":"tenant-1"}`, nil)
	if resp.StatusCode != http.StatusCreated {
		t.Fatalf("create sandbox: status %d", resp.StatusCode)
	}
	var out struct {
		SandboxID string `json:"sandboxId"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&out); err != nil {
		t.Fatalf("decode create response: %v", err)
	}
	if out.SandboxID == "" {
		t.Fatal("create response carried no sandboxId")
	}
	return out.SandboxID
}

func decodeError(t *testing.T, resp *http.Response) errorBody {
	t.Helper()
	var out errorBody
	if err := json.NewDecoder(resp.Body).Decode(&out); err != nil {
		t.Fatalf("decode error body: %v", err)
	}
	return out
}

func TestControlPlaneRequiresTheGatewayToken(t *testing.T) {
	h := newHarness(t)

	req, err := http.NewRequest(http.MethodPost, h.server.URL+"/v1/sandboxes", strings.NewReader(`{"tenantId":"t"}`))
	if err != nil {
		t.Fatalf("build request: %v", err)
	}
	req.Header.Set(headerInnerAPIKey, "wrong")
	resp, err := h.server.Client().Do(req)
	if err != nil {
		t.Fatalf("request: %v", err)
	}
	defer resp.Body.Close() //nolint:errcheck

	if resp.StatusCode != http.StatusUnauthorized {
		t.Fatalf("want 401, got %d", resp.StatusCode)
	}
	if h.docker.ContainerCount() != 0 {
		t.Fatal("an unauthorized request must not create anything")
	}
}

func TestCreateSandboxReturnsAnID(t *testing.T) {
	h := newHarness(t)
	id := h.createSandbox(t)

	if !sandbox.ValidID(id) {
		t.Fatalf("returned id is not a valid sandbox id: %q", id)
	}
	if h.docker.ContainerCount() != 1 || h.docker.VolumeCount() != 2 {
		t.Fatalf("want one container and two volumes, got %d/%d",
			h.docker.ContainerCount(), h.docker.VolumeCount())
	}
}

func TestCreateSandboxRequiresTenant(t *testing.T) {
	h := newHarness(t)
	resp := h.do(t, http.MethodPost, "/v1/sandboxes", `{}`, nil)
	if resp.StatusCode != http.StatusBadRequest {
		t.Fatalf("want 400, got %d", resp.StatusCode)
	}
}

// Upstream maps 413 to HomeSnapshotTooLargeError and everything else to a
// generic failure, which is the right outcome for "not implemented".
func TestCreateSandboxWithSnapshotRefIsNotImplemented(t *testing.T) {
	h := newHarness(t)
	resp := h.do(t, http.MethodPost, "/v1/sandboxes", `{"tenantId":"t","homeSnapshotRef":"t/snap"}`, nil)

	if resp.StatusCode != http.StatusNotImplemented {
		t.Fatalf("want 501, got %d", resp.StatusCode)
	}
	if h.docker.ContainerCount() != 0 {
		t.Fatal("a refused create must not leave a container behind")
	}
}

func TestCreateSandboxAtCapacityReturns429(t *testing.T) {
	h := newHarness(t)
	h.createSandbox(t)
	h.createSandbox(t)

	resp := h.do(t, http.MethodPost, "/v1/sandboxes", `{"tenantId":"tenant-1"}`, nil)
	if resp.StatusCode != http.StatusTooManyRequests {
		t.Fatalf("want 429 at capacity, got %d", resp.StatusCode)
	}
	if body := decodeError(t, resp); body.Reason != reasonCapacity {
		t.Fatalf("want reason %q, got %q", reasonCapacity, body.Reason)
	}
}

func TestSnapshotEndpointsAreNotImplemented(t *testing.T) {
	h := newHarness(t)
	id := h.createSandbox(t)

	cases := []struct{ method, path string }{
		{http.MethodPost, "/v1/sandboxes/" + id + "/home-snapshots"},
		{http.MethodDelete, "/v1/home-snapshots/tenant-1/snap-1"}, // refs may contain slashes
	}
	for _, tc := range cases {
		resp := h.do(t, tc.method, tc.path, `{"tenantId":"t","agentId":"a","homeSnapshotId":"s"}`, nil)
		if resp.StatusCode != http.StatusNotImplemented {
			t.Fatalf("%s %s: want 501, got %d", tc.method, tc.path, resp.StatusCode)
		}
	}
}

func TestDeleteSandboxIsIdempotent(t *testing.T) {
	h := newHarness(t)
	id := h.createSandbox(t)

	for i := 0; i < 2; i++ {
		resp := h.do(t, http.MethodDelete, "/v1/sandboxes/"+id, "", nil)
		if resp.StatusCode != http.StatusNoContent {
			t.Fatalf("delete #%d: want 204, got %d", i, resp.StatusCode)
		}
	}
	if h.docker.ContainerCount() != 0 || h.docker.VolumeCount() != 0 {
		t.Fatal("delete must remove the container and its volumes")
	}
}

func TestDeleteSandboxRejectsAMalformedID(t *testing.T) {
	h := newHarness(t)
	resp := h.do(t, http.MethodDelete, "/v1/sandboxes/not-an-id", "", nil)
	if resp.StatusCode != http.StatusBadRequest {
		t.Fatalf("want 400, got %d", resp.StatusCode)
	}
}

// The proxy must strip its mount point and present the sandbox's own token,
// not the gateway-wide one the caller sent (design §7).
func TestProxyStripsPrefixAndSwapsTheToken(t *testing.T) {
	h := newHarness(t)
	id := h.createSandbox(t)

	resp := h.do(t, http.MethodPost, "/proxy/v1/jobs/run", `{"script":"echo hi"}`, map[string]string{
		headerSandboxID: id,
		"Authorization": "Bearer " + testToken,
	})
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("want 200, got %d", resp.StatusCode)
	}

	calls := h.stub.calls()
	if len(calls) != 1 {
		t.Fatalf("want exactly one forwarded call, got %d", len(calls))
	}
	got := calls[0]
	if got.path != "/v1/jobs/run" {
		t.Fatalf("want the /proxy prefix stripped, got %q", got.path)
	}
	if got.body != `{"script":"echo hi"}` {
		t.Fatalf("body was not forwarded intact: %q", got.body)
	}
	if got.auth == "Bearer "+testToken {
		t.Fatal("the gateway-wide token must not reach the sandbox")
	}
	if !strings.HasPrefix(got.auth, "Bearer ") || len(got.auth) < 20 {
		t.Fatalf("want the sandbox's own bearer token, got %q", got.auth)
	}
	if got.hdr.Get(headerInnerAPIKey) != "" || got.hdr.Get(headerSandboxID) != "" {
		t.Fatal("gateway routing headers must not be forwarded to the sandbox")
	}
}

func TestProxyRequiresASandboxHeader(t *testing.T) {
	h := newHarness(t)
	resp := h.do(t, http.MethodPost, "/proxy/v1/jobs/run", `{}`, nil)
	if resp.StatusCode != http.StatusBadRequest {
		t.Fatalf("want 400 without "+headerSandboxID+", got %d", resp.StatusCode)
	}
}

func TestProxyWakesAPausedSandbox(t *testing.T) {
	h := newHarness(t)
	id := h.createSandbox(t)

	// Idle it out the way the sweeper would, then let the next request find
	// out the hard way — which is exactly how a paused sandbox presents: the
	// forward fails, and only then does the gateway go ask Docker.
	sb := findSandbox(t, h.mgr, id)
	pauseFromOutside(t, h, sb)

	resp := h.do(t, http.MethodPost, "/proxy/v1/jobs/run", `{"script":"echo hi"}`, map[string]string{
		headerSandboxID: id,
	})
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("want the sandbox to be woken and the call served, got %d", resp.StatusCode)
	}
	if h.docker.CallsFor("unpause:") == 0 {
		t.Fatal("the sandbox should have been unpaused")
	}
}

// The single most consequential rule in this gateway: a sandbox that exists
// but cannot be made ready is a 503. Upstream's _is_missing_sandbox turns a
// 404 — or any of its "not_found" reason strings — into BindingLostError,
// which it treats as confirmed loss and acts on by retiring the Workspace.
func TestProxyNeverReports404ForASandboxThatMerelyWillNotWake(t *testing.T) {
	h := newHarness(t)
	id := h.createSandbox(t)

	sb := findSandbox(t, h.mgr, id)
	// The container is still there; it just has no address any more.
	h.docker.HideIP(sb.ContainerID)
	pauseFromOutside(t, h, sb)

	resp := h.do(t, http.MethodPost, "/proxy/v1/jobs/run", `{"script":"echo hi"}`, map[string]string{
		headerSandboxID: id,
	})
	if resp.StatusCode == http.StatusNotFound {
		t.Fatal("a sandbox that exists must never be reported as 404")
	}
	if resp.StatusCode != http.StatusServiceUnavailable {
		t.Fatalf("want 503, got %d", resp.StatusCode)
	}

	body := decodeError(t, resp)
	for _, forbidden := range []string{"not_found", "sandbox_expired"} {
		if strings.Contains(strings.ToLower(body.Reason), forbidden) {
			t.Fatalf("reason %q would be read upstream as confirmed sandbox loss", body.Reason)
		}
	}
	if h.mgr.Count() != 1 {
		t.Fatal("the sandbox must stay in the table")
	}
}

// The one case that is allowed to 404.
func TestProxyReports404OnlyWhenTheContainerIsGone(t *testing.T) {
	h := newHarness(t)
	id := h.createSandbox(t)

	sb := findSandbox(t, h.mgr, id)
	if err := h.docker.RemoveContainer(t.Context(), sb.ContainerID); err != nil {
		t.Fatalf("remove container: %v", err)
	}
	// The fast path still believes it is running, so the forward has to fail
	// first; the refresh is what discovers the container is gone.
	h.breakNextForward()

	resp := h.do(t, http.MethodPost, "/proxy/v1/jobs/run", `{"script":"echo hi"}`, map[string]string{
		headerSandboxID: id,
	})
	if resp.StatusCode != http.StatusNotFound {
		t.Fatalf("want 404 for a container that is really gone, got %d", resp.StatusCode)
	}
	if body := decodeError(t, resp); body.Reason != reasonSandboxNotFound {
		t.Fatalf("want reason %q, got %q", reasonSandboxNotFound, body.Reason)
	}
}

// A sandbox can go unreachable between requests (an external pause, a daemon
// restart). One buffered replay turns that into a slow request instead of a
// failed job.
func TestProxyRetriesOnceWhenTheSandboxDropsTheConnection(t *testing.T) {
	h := newHarness(t)
	id := h.createSandbox(t)

	h.breakNextForward()

	resp := h.do(t, http.MethodPost, "/proxy/v1/jobs/run", `{"script":"echo hi"}`, map[string]string{
		headerSandboxID: id,
	})
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("want the retry to succeed, got %d", resp.StatusCode)
	}

	calls := h.stub.calls()
	if len(calls) != 2 {
		t.Fatalf("want one failed and one retried call, got %d", len(calls))
	}
	// The replay must carry the same body, or the retry silently runs a
	// different command than the caller asked for.
	if calls[0].body != calls[1].body || calls[1].body != `{"script":"echo hi"}` {
		t.Fatalf("replayed body differs: %q then %q", calls[0].body, calls[1].body)
	}
}

func TestProxyRejectsAMalformedSandboxID(t *testing.T) {
	h := newHarness(t)
	resp := h.do(t, http.MethodPost, "/proxy/v1/jobs/run", `{}`, map[string]string{
		headerSandboxID: "../../etc/passwd",
	})
	if resp.StatusCode != http.StatusBadRequest {
		t.Fatalf("want 400, got %d", resp.StatusCode)
	}
}

func TestHealthzIsUnauthenticated(t *testing.T) {
	h := newHarness(t)
	resp, err := h.server.Client().Get(h.server.URL + "/healthz")
	if err != nil {
		t.Fatalf("healthz: %v", err)
	}
	defer resp.Body.Close() //nolint:errcheck
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("want 200, got %d", resp.StatusCode)
	}
}

func findSandbox(t *testing.T, mgr *sandbox.Manager, id string) *sandbox.Sandbox {
	t.Helper()
	for _, sb := range mgr.List() {
		if sb.ID == id {
			return sb
		}
	}
	t.Fatalf("sandbox %s is not in the table", id)
	return nil
}

// pauseFromOutside pauses the container behind the manager's back. The
// gateway still believes the sandbox is running, so the next request takes the
// fast path, fails to reach it, and only then re-checks with Docker — the same
// sequence a real external pause produces.
func pauseFromOutside(t *testing.T, h *harness, sb *sandbox.Sandbox) {
	t.Helper()
	if err := h.docker.PauseContainer(t.Context(), sb.ContainerID); err != nil &&
		!strings.Contains(err.Error(), "no such") {
		t.Fatalf("pause: %v", err)
	}
	h.breakNextForward()
}

// breakNextForward makes the sandbox drop the next proxied connection.
func (h *harness) breakNextForward() {
	h.stub.mu.Lock()
	h.stub.abortNext = true
	h.stub.mu.Unlock()
}

// The orphan report exists so a person can decide; the gateway must not act on
// it by itself.
func TestOrphansEndpointReportsWithoutDeleting(t *testing.T) {
	h := newHarness(t)
	id := h.createSandbox(t)

	// A container carrying the owner label that this gateway never adopted —
	// the shape a lost state file leaves behind.
	h.docker.Add(&dockertest.Container{
		ID:   "ctr-stray",
		Name: "staffos-sandbox-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
		Labels: map[string]string{
			"staffos.sandbox":           "1",
			"staffos.sandbox.id":        "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
			"staffos.sandbox.tenant-id": "tenant-stray",
		},
		Running: true,
	})

	resp := h.do(t, http.MethodGet, "/v1/orphans", "", nil)
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("want 200, got %d", resp.StatusCode)
	}
	var out struct {
		Count   int `json:"count"`
		Orphans []struct {
			SandboxID string `json:"sandboxId"`
			Reason    string `json:"reason"`
		} `json:"orphans"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&out); err != nil {
		t.Fatalf("decode: %v", err)
	}
	if out.Count != 1 || len(out.Orphans) != 1 {
		t.Fatalf("want exactly the stray reported, got %+v", out)
	}
	if out.Orphans[0].Reason != "unadopted" {
		t.Fatalf("unexpected reason %q", out.Orphans[0].Reason)
	}

	// Nothing may have been removed — not the stray, not the live sandbox.
	if h.docker.ContainerCount() != 2 {
		t.Fatalf("the report deleted something: %d containers left", h.docker.ContainerCount())
	}
	if h.mgr.Count() != 1 {
		t.Fatal("the live sandbox left the table")
	}
	// And the live sandbox still works.
	run := h.do(t, http.MethodPost, "/proxy/v1/jobs/run", `{"script":"echo hi"}`, map[string]string{
		headerSandboxID: id,
	})
	if run.StatusCode != http.StatusOK {
		t.Fatalf("live sandbox broke after the scan: %d", run.StatusCode)
	}
}

func TestOrphansEndpointRequiresTheGatewayToken(t *testing.T) {
	h := newHarness(t)

	req, err := http.NewRequest(http.MethodGet, h.server.URL+"/v1/orphans", nil)
	if err != nil {
		t.Fatalf("build request: %v", err)
	}
	req.Header.Set(headerInnerAPIKey, "wrong")
	resp, err := h.server.Client().Do(req)
	if err != nil {
		t.Fatalf("request: %v", err)
	}
	defer resp.Body.Close() //nolint:errcheck
	if resp.StatusCode != http.StatusUnauthorized {
		t.Fatalf("want 401, got %d", resp.StatusCode)
	}
}
