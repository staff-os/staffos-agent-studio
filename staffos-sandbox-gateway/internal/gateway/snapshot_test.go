package gateway

import (
	"context"
	"encoding/json"
	"net/http"
	"strings"
	"testing"

	"github.com/staff-os/staffos-agent-studio/staffos-sandbox-gateway/internal/config"
	"github.com/staff-os/staffos-agent-studio/staffos-sandbox-gateway/internal/dockertest"
	"github.com/staff-os/staffos-agent-studio/staffos-sandbox-gateway/internal/reconcile"
	"github.com/staff-os/staffos-agent-studio/staffos-sandbox-gateway/internal/snapstore"
)

// withSnapshots turns the snapshot endpoints on for one harness. The manager
// is a pointer the gateway already holds, so attaching a store after
// construction is enough.
func withSnapshots(t *testing.T, h *harness) snapstore.FileStore {
	t.Helper()
	store := snapstore.FileStore{Root: t.TempDir()}
	h.mgr.WithSnapshots(store)
	return store
}

func TestCreateSnapshotReturnsARef(t *testing.T) {
	h := newHarness(t)
	withSnapshots(t, h)
	id := h.createSandbox(t)

	resp := h.do(t, http.MethodPost, "/v1/sandboxes/"+id+"/home-snapshots",
		`{"tenantId":"tenant-1","agentId":"agent-9","homeSnapshotId":"snap-a"}`, nil)
	if resp.StatusCode != http.StatusCreated {
		t.Fatalf("want 201, got %d", resp.StatusCode)
	}

	var body struct {
		SnapshotRef string `json:"snapshotRef"`
		Bytes       int64  `json:"bytes"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&body); err != nil {
		t.Fatalf("decode: %v", err)
	}
	// Upstream refuses a blank or non-string ref outright, so this field is
	// load-bearing.
	if body.SnapshotRef != "tenant-1/snap-a" {
		t.Fatalf("unexpected snapshotRef %q", body.SnapshotRef)
	}
	if body.Bytes == 0 {
		t.Fatal("the reported size is zero")
	}
}

// 413 is the only status upstream reads specifically: it becomes
// HomeSnapshotTooLargeError instead of a generic create failure.
func TestCreateSnapshotReportsAnOversizedHomeAs413(t *testing.T) {
	h := newHarness(t, func(c *config.Config) { c.SnapshotMaxBytes = 1024 })
	withSnapshots(t, h)
	h.stub.snapshotPayload = make([]byte, 4096)
	id := h.createSandbox(t)

	resp := h.do(t, http.MethodPost, "/v1/sandboxes/"+id+"/home-snapshots",
		`{"tenantId":"tenant-1","homeSnapshotId":"snap-a"}`, nil)
	if resp.StatusCode != http.StatusRequestEntityTooLarge {
		t.Fatalf("want 413, got %d", resp.StatusCode)
	}
}

func TestCreateSnapshotPassesTheBusyConflictThrough(t *testing.T) {
	h := newHarness(t)
	withSnapshots(t, h)
	h.stub.snapshotBusy = true
	id := h.createSandbox(t)

	resp := h.do(t, http.MethodPost, "/v1/sandboxes/"+id+"/home-snapshots",
		`{"tenantId":"tenant-1","homeSnapshotId":"snap-a"}`, nil)
	if resp.StatusCode != http.StatusConflict {
		t.Fatalf("want 409, got %d", resp.StatusCode)
	}
}

func TestCreateSnapshotRejectsAMalformedSandboxID(t *testing.T) {
	h := newHarness(t)
	withSnapshots(t, h)

	resp := h.do(t, http.MethodPost, "/v1/sandboxes/not-an-id/home-snapshots",
		`{"tenantId":"tenant-1","homeSnapshotId":"snap-a"}`, nil)
	if resp.StatusCode != http.StatusBadRequest {
		t.Fatalf("want 400, got %d", resp.StatusCode)
	}
}

// The ref carries its slashes through the URL because upstream quotes it with
// the slash left unescaped, so the route has to match the whole tail.
func TestDeleteSnapshotAcceptsARefWithSlashes(t *testing.T) {
	h := newHarness(t)
	store := withSnapshots(t, h)
	id := h.createSandbox(t)

	resp := h.do(t, http.MethodPost, "/v1/sandboxes/"+id+"/home-snapshots",
		`{"tenantId":"tenant-1","homeSnapshotId":"snap-a"}`, nil)
	if resp.StatusCode != http.StatusCreated {
		t.Fatalf("capture: want 201, got %d", resp.StatusCode)
	}

	resp = h.do(t, http.MethodDelete, "/v1/home-snapshots/tenant-1/snap-a", "", nil)
	if resp.StatusCode != http.StatusNoContent {
		t.Fatalf("want 204, got %d", resp.StatusCode)
	}
	if _, err := store.Stat("tenant-1/snap-a"); err == nil {
		t.Fatal("the archive survived the delete")
	}

	// Upstream retries deletion while destroying a Binding.
	resp = h.do(t, http.MethodDelete, "/v1/home-snapshots/tenant-1/snap-a", "", nil)
	if resp.StatusCode != http.StatusNoContent {
		t.Fatalf("want a repeated delete to succeed, got %d", resp.StatusCode)
	}
}

func TestDeleteSnapshotRejectsARefThatClimbsOut(t *testing.T) {
	h := newHarness(t)
	withSnapshots(t, h)

	resp := h.do(t, http.MethodDelete, "/v1/home-snapshots/tenant-1/../../etc/passwd", "", nil)
	if resp.StatusCode == http.StatusNoContent {
		t.Fatal("a traversing ref was accepted")
	}
}

func TestCreateSandboxRestoresFromASnapshotRef(t *testing.T) {
	h := newHarness(t)
	withSnapshots(t, h)
	id := h.createSandbox(t)

	resp := h.do(t, http.MethodPost, "/v1/sandboxes/"+id+"/home-snapshots",
		`{"tenantId":"tenant-1","homeSnapshotId":"snap-a"}`, nil)
	if resp.StatusCode != http.StatusCreated {
		t.Fatalf("capture: want 201, got %d", resp.StatusCode)
	}
	// Free the slot: the harness caps this host at two sandboxes.
	if err := h.mgr.Destroy(context.Background(), id); err != nil {
		t.Fatalf("Destroy: %v", err)
	}

	resp = h.do(t, http.MethodPost, "/v1/sandboxes",
		`{"tenantId":"tenant-1","homeSnapshotRef":"tenant-1/snap-a"}`, nil)
	if resp.StatusCode != http.StatusCreated {
		t.Fatalf("want 201, got %d", resp.StatusCode)
	}
}

// A ref that does not resolve must fail the create rather than hand back a
// sandbox with a silently empty Home.
func TestCreateSandboxRefusesAnUnknownSnapshotRef(t *testing.T) {
	h := newHarness(t)
	withSnapshots(t, h)

	resp := h.do(t, http.MethodPost, "/v1/sandboxes",
		`{"tenantId":"tenant-1","homeSnapshotRef":"tenant-1/never-captured"}`, nil)
	if resp.StatusCode != http.StatusNotFound {
		t.Fatalf("want 404, got %d", resp.StatusCode)
	}
	var body errorBody
	if err := json.NewDecoder(resp.Body).Decode(&body); err != nil {
		t.Fatalf("decode: %v", err)
	}
	// Must not be one of the codes upstream reads as "the sandbox is gone",
	// or a bad ref would retire the user Workspace.
	for _, forbidden := range []string{"not_found", "sandbox_expired", "sandbox_not_found"} {
		if body.Reason == forbidden {
			t.Fatalf("reason %q would be read as a lost Binding", body.Reason)
		}
	}
}

func TestReclaimIsNotImplementedWithoutAReverseChannel(t *testing.T) {
	h := newHarness(t)

	resp := h.do(t, http.MethodPost, "/v1/orphans/reclaim", "", nil)
	if resp.StatusCode != http.StatusNotImplemented {
		t.Fatalf("want 501, got %d", resp.StatusCode)
	}
}

// The endpoint defaults to a dry run: an operator asking what this would
// delete must not find out by having it deleted.
func TestReclaimDefaultsToADryRun(t *testing.T) {
	h := newHarness(t)
	h.mgr.WithReconciler(&alwaysRetired{})
	// A container carrying our label that the table does not know about is a
	// candidate immediately, with no clock to advance.
	h.docker.Add(&dockertest.Container{
		ID:      "ctr-stray",
		Name:    "staffos-sandbox-" + strings.Repeat("b", 32),
		Labels:  map[string]string{"staffos.sandbox": "1", "staffos.sandbox.id": strings.Repeat("b", 32)},
		Running: true,
		Nets:    map[string]bool{"sandbox-net": true},
	})

	resp := h.do(t, http.MethodPost, "/v1/orphans/reclaim", "", nil)
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("want 200, got %d", resp.StatusCode)
	}
	var body struct {
		DryRun     bool `json:"dryRun"`
		Candidates int  `json:"candidates"`
		Reclaimed  int  `json:"reclaimed"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&body); err != nil {
		t.Fatalf("decode: %v", err)
	}
	if !body.DryRun {
		t.Fatal("the default must be a dry run")
	}
	if body.Candidates != 1 {
		t.Fatalf("want the stray container listed as a candidate, got %d", body.Candidates)
	}
	if body.Reclaimed != 0 {
		t.Fatalf("a dry run reported %d deletions", body.Reclaimed)
	}
	if h.docker.ContainerCount() != 1 {
		t.Fatal("a dry run deleted a container")
	}

	// And with apply=true it acts.
	resp = h.do(t, http.MethodPost, "/v1/orphans/reclaim?apply=true", "", nil)
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("want 200, got %d", resp.StatusCode)
	}
	if err := json.NewDecoder(resp.Body).Decode(&body); err != nil {
		t.Fatalf("decode: %v", err)
	}
	if body.DryRun || body.Reclaimed != 1 {
		t.Fatalf("want one reclaim, got %+v", body)
	}
	if h.docker.ContainerCount() != 0 {
		t.Fatal("the disowned container survived")
	}
}

// alwaysRetired stands in for a Dify that has disowned everything it is asked
// about.
type alwaysRetired struct{}

func (alwaysRetired) Enabled() bool { return true }

func (alwaysRetired) Resolve(_ context.Context, refs []string) (map[string]reconcile.Status, error) {
	out := make(map[string]reconcile.Status, len(refs))
	for _, ref := range refs {
		out[ref] = reconcile.StatusRetired
	}
	return out, nil
}
