package dockerapi

import (
	"bufio"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"strings"
)

// IsForbidden reports a 403, which is what docker-socket-proxy returns for an
// endpoint it was not configured to expose. That is a statement about the
// proxy, not about the daemon or the object, so callers must not read it as
// "missing".
func IsForbidden(err error) bool {
	return hasStatus(err, http.StatusForbidden)
}

// InspectImage reports whether an image is present on the host. A 404 means it
// is not.
func (c *Client) InspectImage(ctx context.Context, ref string) error {
	return c.do(ctx, http.MethodGet, "/images/"+url.PathEscape(ref)+"/json", nil, nil, nil)
}

// PullImage fetches an image and blocks until the transfer has finished.
//
// The trap here is the same shape as the snapshot trailer (see
// internal/sandbox/snapshot.go): the daemon answers 200 immediately and then
// streams progress as newline-delimited JSON, and a failure — bad credentials,
// unknown tag, registry unreachable — arrives as an "error" object partway
// through that stream. A caller that only checks the status code concludes a
// failed pull succeeded, and the failure resurfaces later as "no such image"
// on every single container create.
func (c *Client) PullImage(ctx context.Context, ref string) error {
	image, tag := splitImageRef(ref)
	q := url.Values{"fromImage": []string{image}}
	if tag != "" {
		q.Set("tag", tag)
	}

	req, err := http.NewRequestWithContext(ctx, http.MethodPost,
		c.base+"/images/create?"+q.Encode(), nil)
	if err != nil {
		return err
	}
	resp, err := c.http.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close() //nolint:errcheck

	if resp.StatusCode >= 400 {
		raw, _ := io.ReadAll(io.LimitReader(resp.Body, 8<<10))
		return &StatusError{Status: resp.StatusCode, Message: decodeDaemonMessage(raw)}
	}
	return scanPullStream(resp.Body, ref)
}

// scanPullStream drains the progress stream, failing on the first error object.
//
// The stream is drained even after an error is seen only to the extent the
// reader allows; the caller closes the body, which aborts the transfer.
func scanPullStream(body io.Reader, ref string) error {
	scanner := bufio.NewScanner(body)
	// Progress lines are small, but a registry can emit long status strings;
	// give the scanner room rather than failing the pull on a long line.
	scanner.Buffer(make([]byte, 0, 64<<10), 1<<20)

	for scanner.Scan() {
		line := strings.TrimSpace(scanner.Text())
		if line == "" {
			continue
		}
		var msg struct {
			Error       string `json:"error"`
			ErrorDetail struct {
				Message string `json:"message"`
			} `json:"errorDetail"`
		}
		if err := json.Unmarshal([]byte(line), &msg); err != nil {
			// A line we cannot parse is not grounds for failing a pull that the
			// daemon may well be completing; keep reading.
			continue
		}
		if detail := msg.ErrorDetail.Message; detail != "" {
			return fmt.Errorf("pull %s: %s", ref, detail)
		}
		if msg.Error != "" {
			return fmt.Errorf("pull %s: %s", ref, msg.Error)
		}
	}
	if err := scanner.Err(); err != nil {
		// The stream ended early, so the layers are incomplete. Reporting
		// success here would leave the same "no such image" surprise for later.
		return fmt.Errorf("pull %s: stream ended early: %w", ref, err)
	}
	return nil
}

// splitImageRef separates an image reference into the name and tag the
// /images/create query expects.
//
// The colon in a registry host ("registry.example:5000/img") is not a tag
// separator, so only a colon after the last slash counts. A digest reference
// ("img@sha256:...") is passed through whole, because fromImage carries it.
func splitImageRef(ref string) (image, tag string) {
	if at := strings.LastIndex(ref, "@"); at >= 0 {
		return ref, ""
	}
	colon := strings.LastIndex(ref, ":")
	if colon < 0 || colon < strings.LastIndex(ref, "/") {
		// No tag at all. Being explicit beats relying on the daemon defaulting,
		// and it keeps the log line honest about what was fetched.
		return ref, "latest"
	}
	return ref[:colon], ref[colon+1:]
}
