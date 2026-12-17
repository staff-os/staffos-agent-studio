// Package reconcile asks Dify whether a sandbox still belongs to a live Agent
// Binding.
//
// The gateway cannot answer that question on its own. "Idle for a week" is the
// only signal it has, and it cannot tell an abandoned Binding from a user who
// is on holiday — which is why phase two only ever reported orphans. This is
// the missing half: Dify holds the Binding rows, so Dify is asked, and only a
// sandbox it explicitly disowns may be reclaimed.
//
// The Dify side is api/controllers/staffos/sandbox_bindings.py.
package reconcile

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"time"
)

// Status is Dify's verdict on one sandbox id.
type Status string

const (
	// StatusActive means a live Binding still points at this sandbox. Never
	// reclaim one.
	StatusActive Status = "active"

	// StatusRetired means the Binding exists but has been retired: Dify is
	// done with this sandbox.
	StatusRetired Status = "retired"

	// StatusUnknown means Dify has no row for this ref at all. On its own that
	// is not proof of abandonment — a sandbox created seconds ago has no row
	// yet either — so callers must combine it with an age threshold.
	StatusUnknown Status = "unknown"
)

// Reclaimable reports whether Dify has disowned the sandbox.
func (s Status) Reclaimable() bool {
	return s == StatusRetired || s == StatusUnknown
}

// Client talks to the Dify reconcile endpoint.
type Client struct {
	URL   string
	Token string
	HTTP  *http.Client
}

// New builds a client. A zero URL is valid and means reconciliation is off;
// callers check Enabled before using it.
func New(url, token string) *Client {
	return &Client{
		URL:   url,
		Token: token,
		HTTP:  &http.Client{Timeout: 30 * time.Second},
	}
}

// Enabled reports whether this client can be used at all.
func (c *Client) Enabled() bool { return c != nil && c.URL != "" }

// maxRefsPerCall bounds one request so a host holding hundreds of sandboxes
// does not put an unbounded IN-clause in front of Dify's database.
const maxRefsPerCall = 200

type resolveRequest struct {
	Refs []string `json:"refs"`
}

type resolveResponse struct {
	Bindings map[string]Status `json:"bindings"`
}

// Resolve asks Dify about each ref, in batches.
//
// Any transport or protocol failure aborts the whole call rather than
// returning a partial map: a caller acting on a partial answer would treat
// every unanswered sandbox as unknown, which is exactly the direction that
// deletes live data.
func (c *Client) Resolve(ctx context.Context, refs []string) (map[string]Status, error) {
	if !c.Enabled() {
		return nil, fmt.Errorf("reconciliation is not configured")
	}
	out := make(map[string]Status, len(refs))
	for start := 0; start < len(refs); start += maxRefsPerCall {
		end := min(start+maxRefsPerCall, len(refs))
		batch, err := c.resolveBatch(ctx, refs[start:end])
		if err != nil {
			return nil, err
		}
		for k, v := range batch {
			out[k] = v
		}
	}
	return out, nil
}

func (c *Client) resolveBatch(ctx context.Context, refs []string) (map[string]Status, error) {
	body, err := json.Marshal(resolveRequest{Refs: refs})
	if err != nil {
		return nil, err
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, c.URL, bytes.NewReader(body))
	if err != nil {
		return nil, err
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("X-Inner-Api-Key", c.Token)

	client := c.HTTP
	if client == nil {
		client = http.DefaultClient
	}
	resp, err := client.Do(req)
	if err != nil {
		return nil, fmt.Errorf("ask Dify about %d sandboxes: %w", len(refs), err)
	}
	defer resp.Body.Close() //nolint:errcheck

	raw, err := io.ReadAll(io.LimitReader(resp.Body, 1<<20))
	if err != nil {
		return nil, fmt.Errorf("read reconcile response: %w", err)
	}
	if resp.StatusCode != http.StatusOK {
		return nil, fmt.Errorf("reconcile endpoint returned %d: %s", resp.StatusCode, truncate(raw))
	}

	var decoded resolveResponse
	if err := json.Unmarshal(raw, &decoded); err != nil {
		return nil, fmt.Errorf("decode reconcile response: %w", err)
	}
	if decoded.Bindings == nil {
		return nil, fmt.Errorf("reconcile response carried no bindings map")
	}
	// A ref Dify left out is not "unknown" — it is unanswered, and guessing in
	// that direction deletes data. Treat the whole answer as unusable.
	for _, ref := range refs {
		status, ok := decoded.Bindings[ref]
		if !ok {
			return nil, fmt.Errorf("reconcile response omitted sandbox %s", ref)
		}
		switch status {
		case StatusActive, StatusRetired, StatusUnknown:
		default:
			return nil, fmt.Errorf("reconcile response gave sandbox %s an unrecognised status %q", ref, status)
		}
	}
	return decoded.Bindings, nil
}

func truncate(raw []byte) string {
	const limit = 256
	if len(raw) > limit {
		return string(raw[:limit]) + "..."
	}
	return string(raw)
}
