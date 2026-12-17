package gateway

import (
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"

	"github.com/staff-os/staffos-agent-studio/staffos-sandbox-gateway/internal/sandbox"
)

const maxControlBody = 64 << 10

type createSandboxRequest struct {
	TenantID        string       `json:"tenantId"`
	HomeSnapshotRef string       `json:"homeSnapshotRef"`
	Spec            *sandboxSpec `json:"spec"`
}

// sandboxSpec is the optional per-sandbox override of this deployment's
// container defaults, carrying an Environment's declaration down to the
// container that gets built from it.
//
// An EXTENSION of the create contract, not a change to it. Upstream's own
// caller sends {tenantId, homeSnapshotRef?} and knows nothing about this
// field; omitting it has to keep meaning exactly what it meant before, which
// is why every field is optional and a zero is the deployment default rather
// than "unlimited".
type sandboxSpec struct {
	Image     string  `json:"image"`
	MemoryMB  int64   `json:"memoryMb"`
	CPUs      float64 `json:"cpus"`
	PidsLimit int64   `json:"pidsLimit"`
}

// Bounds on what one request may ask for, above whatever the host can actually
// provide. These are not a security boundary -- the daemon enforces the limits
// it is given -- but a typo'd memoryMb of 1 builds a container that dies on
// start, and finding that out from a 400 beats finding it out from a crash
// loop.
const (
	minSandboxMemoryMB = 256
	maxSandboxMemoryMB = 65536
	maxSandboxCPUs     = 64
	minSandboxPids     = 64
	maxSandboxPids     = 16384
)

// toManagerSpec validates the request's overrides and converts the units.
//
// The wire speaks megabytes and fractional CPUs because that is what an
// operator writes in an Environment; Docker speaks bytes and nanocpus. The
// conversion belongs here, at the edge, so nothing further in carries two
// possible meanings for the same field.
func (g *Gateway) toManagerSpec(req *createSandboxRequest) (sandbox.Spec, error) {
	if req.Spec == nil {
		return sandbox.Spec{}, nil
	}
	in := req.Spec
	if !g.cfg.ImageAllowed(in.Image) {
		return sandbox.Spec{}, fmt.Errorf("image %q is not in this gateway's image allowlist", in.Image)
	}
	if in.MemoryMB != 0 && (in.MemoryMB < minSandboxMemoryMB || in.MemoryMB > maxSandboxMemoryMB) {
		return sandbox.Spec{}, fmt.Errorf("memoryMb must be between %d and %d", minSandboxMemoryMB, maxSandboxMemoryMB)
	}
	if in.CPUs < 0 || in.CPUs > maxSandboxCPUs {
		return sandbox.Spec{}, fmt.Errorf("cpus must be between 0 and %d", maxSandboxCPUs)
	}
	if in.PidsLimit != 0 && (in.PidsLimit < minSandboxPids || in.PidsLimit > maxSandboxPids) {
		return sandbox.Spec{}, fmt.Errorf("pidsLimit must be between %d and %d", minSandboxPids, maxSandboxPids)
	}
	return sandbox.Spec{
		Image:     in.Image,
		MemBytes:  in.MemoryMB * 1024 * 1024,
		NanoCPUs:  int64(in.CPUs * 1e9),
		PidsLimit: in.PidsLimit,
	}, nil
}

type createSandboxResponse struct {
	SandboxID string `json:"sandboxId"`
}

// handleCreateSandbox allocates one sandbox and returns its id.
//
// Upstream will immediately proxy an initialization script into the new
// sandbox (mkdir the Home, clear the Workspace, chmod both), so the id is only
// returned once the container is actually answering.
func (g *Gateway) handleCreateSandbox(w http.ResponseWriter, r *http.Request) {
	var req createSandboxRequest
	if err := decodeJSON(r, &req); err != nil {
		writeError(w, http.StatusBadRequest, reasonBadRequest, err.Error())
		return
	}
	if req.TenantID == "" {
		writeError(w, http.StatusBadRequest, reasonBadRequest, "tenantId is required")
		return
	}

	spec, err := g.toManagerSpec(&req)
	if err != nil {
		// 400, not 500: the request asked for something this deployment does
		// not offer, and the caller is the only one who can fix that.
		writeError(w, http.StatusBadRequest, reasonSpecRejected, err.Error())
		return
	}

	sb, err := g.mgr.CreateWithSpec(r.Context(), req.TenantID, req.HomeSnapshotRef, spec)
	switch {
	case err == nil:
		g.log.Info("created sandbox", "sandbox", sb.ID, "tenant", req.TenantID)
		writeJSON(w, http.StatusCreated, createSandboxResponse{SandboxID: sb.ID})
	case errors.Is(err, sandbox.ErrSnapshotUnsupported):
		writeError(w, http.StatusNotImplemented, reasonSnapshot,
			"this gateway cannot materialize a Home from a snapshot")
	case errors.Is(err, sandbox.ErrSnapshotNotFound):
		// 404 on create is safe: create_binding upstream has no status
		// special-casing at all, so this arrives as a plain BindingCreateError
		// carrying the message. Only the proxy path reads 404 as sandbox-gone.
		writeError(w, http.StatusNotFound, reasonSnapshotMissing, err.Error())
	case errors.Is(err, sandbox.ErrSnapshotBusy):
		writeError(w, http.StatusConflict, reasonSnapshotBusy, err.Error())
	case errors.Is(err, sandbox.ErrCapacity):
		writeError(w, http.StatusTooManyRequests, reasonCapacity,
			"this host is already running the maximum number of sandboxes")
	default:
		g.log.Error("failed to create sandbox", "tenant", req.TenantID, "error", err)
		writeError(w, http.StatusInternalServerError, reasonInternal, err.Error())
	}
}

// handleDeleteSandbox destroys a sandbox and both of its volumes.
//
// Deleting something already gone is success — upstream retries destroy, and
// its own client treats a 404 here as "already deleted" anyway.
func (g *Gateway) handleDeleteSandbox(w http.ResponseWriter, r *http.Request) {
	id := r.PathValue("id")
	if !sandbox.ValidID(id) {
		writeError(w, http.StatusBadRequest, reasonBadRequest, "malformed sandbox id")
		return
	}
	if err := g.mgr.Destroy(r.Context(), id); err != nil {
		g.log.Error("failed to destroy sandbox", "sandbox", id, "error", err)
		writeError(w, http.StatusInternalServerError, reasonInternal, err.Error())
		return
	}
	g.log.Info("destroyed sandbox", "sandbox", id)
	w.WriteHeader(http.StatusNoContent)
}

type createSnapshotRequest struct {
	TenantID       string `json:"tenantId"`
	AgentID        string `json:"agentId"`
	HomeSnapshotID string `json:"homeSnapshotId"`
}

type createSnapshotResponse struct {
	SnapshotRef string `json:"snapshotRef"`
	Bytes       int64  `json:"bytes"`
	SHA256      string `json:"sha256"`
}

// handleCreateSnapshot captures one sandbox Home into the snapshot store.
//
// Of every status this can return, 413 is the only one upstream reads
// specifically (it becomes HomeSnapshotTooLargeError); the rest collapse into
// a generic HomeSnapshotCreateError carrying the message. That is why the size
// limit is enforced here rather than left to the disk filling up.
func (g *Gateway) handleCreateSnapshot(w http.ResponseWriter, r *http.Request) {
	id := r.PathValue("id")
	if !sandbox.ValidID(id) {
		writeError(w, http.StatusBadRequest, reasonBadRequest, "malformed sandbox id")
		return
	}
	var req createSnapshotRequest
	if err := decodeJSON(r, &req); err != nil {
		writeError(w, http.StatusBadRequest, reasonBadRequest, err.Error())
		return
	}

	meta, err := g.mgr.CaptureHome(r.Context(), id, req.TenantID, req.AgentID, req.HomeSnapshotID)
	switch {
	case err == nil:
		g.log.Info("captured home snapshot", "sandbox", id, "ref", meta.Ref, "bytes", meta.Bytes)
		writeJSON(w, http.StatusCreated, createSnapshotResponse{
			SnapshotRef: meta.Ref,
			Bytes:       meta.Bytes,
			SHA256:      meta.SHA256,
		})
	case errors.Is(err, sandbox.ErrSnapshotUnsupported):
		writeError(w, http.StatusNotImplemented, reasonSnapshot,
			"Home Snapshots are not implemented by this gateway")
	case errors.Is(err, sandbox.ErrSnapshotTooLarge):
		writeError(w, http.StatusRequestEntityTooLarge, reasonSnapshotTooLarge, err.Error())
	case errors.Is(err, sandbox.ErrSnapshotBusy):
		// Passed through rather than retried: shellctl serialises snapshot work
		// with a TryLock, and the caller own timeout is only 35s.
		writeError(w, http.StatusConflict, reasonSnapshotBusy, err.Error())
	case errors.Is(err, sandbox.ErrNotFound):
		writeError(w, http.StatusNotFound, reasonSandboxNotFound, "sandbox does not exist")
	default:
		g.log.Error("failed to capture home snapshot", "sandbox", id, "error", err)
		writeError(w, http.StatusInternalServerError, reasonInternal, err.Error())
	}
}

// handleDeleteSnapshot removes one stored archive.
//
// The ref arrives with its slashes intact, because upstream quotes it with
// safe set to the slash character, so it is matched as a wildcard suffix
// rather than as a single path segment.
func (g *Gateway) handleDeleteSnapshot(w http.ResponseWriter, r *http.Request) {
	ref := r.PathValue("ref")
	err := g.mgr.DeleteSnapshot(ref)
	switch {
	case err == nil:
		w.WriteHeader(http.StatusNoContent)
	case errors.Is(err, sandbox.ErrSnapshotUnsupported):
		writeError(w, http.StatusNotImplemented, reasonSnapshot,
			"Home Snapshots are not implemented by this gateway")
	default:
		g.log.Error("failed to delete home snapshot", "ref", ref, "error", err)
		writeError(w, http.StatusInternalServerError, reasonInternal, err.Error())
	}
}

// handleOrphans lists sandboxes that look abandoned.
//
// Read-only on purpose. The gateway cannot tell an abandoned Binding from a
// user who is on holiday — only Dify knows, and there is no way to ask — so the
// decision to delete stays with a person.
func (g *Gateway) handleOrphans(w http.ResponseWriter, r *http.Request) {
	orphans, err := g.mgr.ScanOrphans(r.Context())
	if err != nil {
		g.log.Error("orphan scan failed", "error", err)
		writeError(w, http.StatusInternalServerError, reasonInternal, err.Error())
		return
	}
	if orphans == nil {
		orphans = []sandbox.Orphan{}
	}
	note := "reported only; this gateway never deletes a sandbox on its own"
	if g.mgr.ReclaimEnabled() {
		note = "reconciled against Dify on each scan; only sandboxes it disowns are removed"
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"orphans": orphans,
		"count":   len(orphans),
		"note":    note,
	})
}

// handleReclaim runs one reconciliation pass on demand.
//
// It defaults to a dry run: an operator asking what this would delete must not
// find out by having it deleted. Pass apply=true to act.
func (g *Gateway) handleReclaim(w http.ResponseWriter, r *http.Request) {
	apply := r.URL.Query().Get("apply") == "true"

	decisions, err := g.mgr.Reclaim(r.Context(), !apply)
	switch {
	case err == nil:
	case errors.Is(err, sandbox.ErrReconcileUnavailable):
		writeError(w, http.StatusNotImplemented, reasonReconcile,
			"no reverse channel to Dify is configured, so nothing can be reclaimed automatically")
		return
	default:
		g.log.Error("reclaim pass failed", "error", err)
		writeError(w, http.StatusBadGateway, reasonReconcile, err.Error())
		return
	}

	if decisions == nil {
		decisions = []sandbox.ReclaimDecision{}
	}
	reclaimed := 0
	for _, d := range decisions {
		if d.Reclaimed {
			reclaimed++
		}
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"dryRun":     !apply,
		"candidates": len(decisions),
		"reclaimed":  reclaimed,
		"decisions":  decisions,
	})
}

func decodeJSON(r *http.Request, out any) error {
	// Deliberately tolerant of unknown fields: upstream adding one to a
	// request body must not break an existing gateway.
	dec := json.NewDecoder(io.LimitReader(r.Body, maxControlBody))
	if err := dec.Decode(out); err != nil {
		if errors.Is(err, io.EOF) {
			return errors.New("request body is empty")
		}
		return err
	}
	return nil
}
