// Package gateway serves the Enterprise Gateway contract that Dify's
// dify-agent speaks when DIFY_AGENT_RUNTIME_BACKEND=enterprise.
//
// The contract is not documented upstream; it was read out of
// dify-agent/src/dify_agent/runtime_backend/enterprise.py. See
// docs/staffos/sandbox-gateway-design.md §3 for the full reading, including
// the parts that are easy to get wrong.
package gateway

import (
	"crypto/subtle"
	"log/slog"
	"net/http"
	"strings"

	"github.com/staff-os/staffos-agent-studio/staffos-sandbox-gateway/internal/config"
	"github.com/staff-os/staffos-agent-studio/staffos-sandbox-gateway/internal/sandbox"
)

const (
	headerInnerAPIKey = "X-Inner-Api-Key"
	headerSandboxID   = "X-Sandbox-Id"
)

// Gateway is the HTTP surface.
type Gateway struct {
	mgr *sandbox.Manager
	cfg config.Config
	log *slog.Logger
}

func New(mgr *sandbox.Manager, cfg config.Config, log *slog.Logger) *Gateway {
	if log == nil {
		log = slog.Default()
	}
	return &Gateway{mgr: mgr, cfg: cfg, log: log}
}

// Handler builds the router.
func (g *Gateway) Handler() http.Handler {
	mux := http.NewServeMux()

	// Unauthenticated: this is the gateway's own liveness, used by compose.
	mux.HandleFunc("GET /healthz", g.handleHealthz)

	mux.HandleFunc("POST /v1/sandboxes", g.auth(g.handleCreateSandbox))
	mux.HandleFunc("DELETE /v1/sandboxes/{id}", g.auth(g.handleDeleteSandbox))
	mux.HandleFunc("POST /v1/sandboxes/{id}/home-snapshots", g.auth(g.handleCreateSnapshot))
	// The ref may contain slashes: upstream quotes it with safe='/'.
	mux.HandleFunc("DELETE /v1/home-snapshots/{ref...}", g.auth(g.handleDeleteSnapshot))

	// Operational, not part of the upstream contract: the orphan report is for
	// whoever has to decide whether an abandoned sandbox may be deleted.
	mux.HandleFunc("GET /v1/orphans", g.auth(g.handleOrphans))
	// Dry run unless apply=true. Only useful when a reverse channel to Dify is
	// configured; without one there is no way to confirm a sandbox is really
	// abandoned, so it answers 501.
	mux.HandleFunc("POST /v1/orphans/reclaim", g.auth(g.handleReclaim))

	mux.HandleFunc("/proxy/", g.auth(g.handleProxy))

	return recoverMiddleware(g.log, mux)
}

// auth accepts the token in either header upstream sends it in: control-plane
// calls carry X-Inner-Api-Key, proxied calls carry both that and a bearer.
func (g *Gateway) auth(next http.HandlerFunc) http.HandlerFunc {
	want := []byte(g.cfg.Token)
	return func(w http.ResponseWriter, r *http.Request) {
		got := r.Header.Get(headerInnerAPIKey)
		if got == "" {
			got = strings.TrimPrefix(r.Header.Get("Authorization"), "Bearer ")
		}
		if subtle.ConstantTimeCompare([]byte(got), want) != 1 {
			writeError(w, http.StatusUnauthorized, reasonUnauthorized, "invalid or missing gateway token")
			return
		}
		next(w, r)
	}
}

func (g *Gateway) handleHealthz(w http.ResponseWriter, _ *http.Request) {
	writeJSON(w, http.StatusOK, map[string]any{
		"status":    "ok",
		"sandboxes": g.mgr.Count(),
		"capacity":  g.cfg.MaxSandboxes,
	})
}

func recoverMiddleware(log *slog.Logger, next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		defer func() {
			if rec := recover(); rec != nil {
				// http.ErrAbortHandler is the documented way to abandon a
				// response mid-stream; re-panic so the server handles it.
				if rec == http.ErrAbortHandler {
					panic(rec)
				}
				log.Error("panic serving request", "path", r.URL.Path, "panic", rec)
				writeError(w, http.StatusInternalServerError, reasonInternal, "internal error")
			}
		}()
		next.ServeHTTP(w, r)
	})
}
