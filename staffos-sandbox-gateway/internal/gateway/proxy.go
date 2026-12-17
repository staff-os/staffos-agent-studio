package gateway

import (
	"bytes"
	"context"
	"errors"
	"io"
	"log"
	"net/http"
	"net/http/httputil"
	"strings"

	"github.com/staff-os/staffos-agent-studio/staffos-sandbox-gateway/internal/sandbox"
)

// maxReplayBody bounds how much of a request body is buffered so the call can
// be retried after waking a sandbox. shellctl's requests are small (a script,
// an offset); anything larger is forwarded straight through and simply is not
// retried.
const maxReplayBody = 1 << 20

// handleProxy forwards one shellctl call into its sandbox.
//
// The hard rule here (design §3.3 ①): a sandbox that exists but is not running
// must never produce a 404 or a "not_found" reason. Upstream's
// _is_missing_sandbox turns either into BindingLostError, which it treats as
// confirmed data loss and acts on by retiring the user's Workspace. A sandbox
// we could not wake is a 503.
func (g *Gateway) handleProxy(w http.ResponseWriter, r *http.Request) {
	id := r.Header.Get(headerSandboxID)
	if id == "" {
		writeError(w, http.StatusBadRequest, reasonBadRequest, headerSandboxID+" is required")
		return
	}
	if !sandbox.ValidID(id) {
		writeError(w, http.StatusBadRequest, reasonBadRequest, "malformed sandbox id")
		return
	}

	body, replayable, err := bufferBody(r)
	if err != nil {
		writeError(w, http.StatusBadRequest, reasonBadRequest, "could not read request body")
		return
	}

	sb, err := g.mgr.Ensure(r.Context(), id)
	if err != nil {
		g.writeSandboxError(w, id, err)
		return
	}
	if forwarded, ferr := g.forward(w, r, sb, body); forwarded {
		return
	} else if !replayable {
		g.log.Warn("proxy failed and request was too large to retry", "sandbox", id, "error", ferr)
		writeError(w, http.StatusServiceUnavailable, reasonUnavailable, "sandbox is not reachable")
		return
	}

	// The sandbox looked running but would not accept a connection: something
	// moved it out from under us (an external pause, a daemon restart). Take
	// the slow path once, then give up.
	g.log.Info("sandbox unreachable; re-checking with Docker", "sandbox", id)
	sb, err = g.mgr.EnsureFresh(r.Context(), id)
	if err != nil {
		g.writeSandboxError(w, id, err)
		return
	}
	if forwarded, ferr := g.forward(w, r, sb, body); !forwarded {
		g.log.Warn("sandbox still unreachable after refresh", "sandbox", id, "error", ferr)
		writeError(w, http.StatusServiceUnavailable, reasonUnavailable, "sandbox is not reachable")
	}
}

// writeSandboxError maps a manager error onto the wire, keeping 404 for the
// one case that genuinely means the sandbox is gone.
func (g *Gateway) writeSandboxError(w http.ResponseWriter, id string, err error) {
	switch {
	case errors.Is(err, sandbox.ErrNotFound):
		writeError(w, http.StatusNotFound, reasonSandboxNotFound, "sandbox does not exist")
	case errors.Is(err, context.Canceled), errors.Is(err, context.DeadlineExceeded):
		// The caller went away mid-wake; nothing useful to say to it.
		writeError(w, http.StatusServiceUnavailable, reasonUnavailable, "sandbox wake-up was interrupted")
	default:
		g.log.Warn("could not make sandbox ready", "sandbox", id, "error", err)
		writeError(w, http.StatusServiceUnavailable, reasonUnavailable, err.Error())
	}
}

// forward proxies the request. It reports whether a response was produced; a
// false return means nothing has been written yet and the caller may retry.
func (g *Gateway) forward(w http.ResponseWriter, r *http.Request, sb *sandbox.Sandbox, body []byte) (bool, error) {
	_, addr, _ := sb.Snapshot()
	if addr == "" {
		return false, errors.New("sandbox has no address")
	}

	if body != nil {
		r.Body = io.NopCloser(bytes.NewReader(body))
	}

	var transportErr error
	proxy := &httputil.ReverseProxy{
		Rewrite: func(pr *httputil.ProxyRequest) {
			pr.Out.URL.Scheme = "http"
			pr.Out.URL.Host = addr
			pr.Out.URL.Path = shellctlPath(pr.In.URL.Path)
			pr.Out.URL.RawPath = ""
			pr.Out.Host = addr

			// Swap the gateway-wide credential for this sandbox's own token.
			// Without this every sandbox would accept every other sandbox's
			// bearer (design §7).
			pr.Out.Header.Set("Authorization", "Bearer "+sb.Token)
			pr.Out.Header.Del(headerInnerAPIKey)
			pr.Out.Header.Del(headerSandboxID)
		},
		// Record the failure without writing a response, so the caller can
		// still retry. ReverseProxy only reaches here when the round trip
		// failed outright, which is before any response bytes are produced.
		ErrorHandler: func(_ http.ResponseWriter, _ *http.Request, err error) {
			transportErr = err
		},
		// The gateway logs proxy failures itself, with the sandbox id attached;
		// ReverseProxy's own line would just be a second, less useful copy.
		ErrorLog: log.New(io.Discard, "", 0),
	}
	proxy.ServeHTTP(w, r)
	if transportErr != nil {
		return false, transportErr
	}
	return true, nil
}

// shellctlPath strips the /proxy mount point. ShellctlClient is handed a base
// URL of "{gateway}/proxy/" and requests paths like "/v1/jobs/run", which httpx
// merges into "/proxy/v1/jobs/run".
func shellctlPath(in string) string {
	out := strings.TrimPrefix(in, "/proxy")
	if out == "" || !strings.HasPrefix(out, "/") {
		out = "/" + out
	}
	return out
}

// bufferBody reads a small request body into memory so it can be replayed on
// retry. Oversized bodies are left streaming and reported as non-replayable.
func bufferBody(r *http.Request) (body []byte, replayable bool, err error) {
	if r.Body == nil || r.ContentLength == 0 {
		return nil, true, nil
	}
	if r.ContentLength > maxReplayBody {
		return nil, false, nil
	}
	buf, err := io.ReadAll(io.LimitReader(r.Body, maxReplayBody+1))
	if err != nil {
		return nil, false, err
	}
	if len(buf) > maxReplayBody {
		// Unknown length that turned out to be large: hand back what we read
		// plus the rest of the stream, and do not offer a retry.
		r.Body = io.NopCloser(io.MultiReader(bytes.NewReader(buf), r.Body))
		return nil, false, nil
	}
	return buf, true, nil
}
