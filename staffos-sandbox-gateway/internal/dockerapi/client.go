// Package dockerapi is a minimal Docker Engine API client.
//
// The gateway needs eight calls, so it talks to the Engine's HTTP API directly
// instead of pulling in the official SDK and its dependency tree. That keeps
// the whole gateway on the standard library, which matters for the air-gapped
// builds this fork targets.
//
// API version is pinned at v1.41 (Docker 20.10+). Every field used here has
// existed since well before that.
package dockerapi

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"time"
)

const apiVersion = "v1.41"

// Client talks to one Docker daemon.
type Client struct {
	http *http.Client
	base string
}

// New builds a client for a DOCKER_HOST value. Both "unix:///path/to.sock" and
// "tcp://host:port" are supported; TLS-protected daemons are not (see README).
func New(dockerHost string) (*Client, error) {
	switch {
	case strings.HasPrefix(dockerHost, "unix://"):
		socket := strings.TrimPrefix(dockerHost, "unix://")
		return &Client{
			base: "http://docker/" + apiVersion,
			http: &http.Client{
				Transport: &http.Transport{
					DialContext: func(ctx context.Context, _, _ string) (net.Conn, error) {
						return (&net.Dialer{}).DialContext(ctx, "unix", socket)
					},
				},
			},
		}, nil
	case strings.HasPrefix(dockerHost, "tcp://"):
		host := strings.TrimPrefix(dockerHost, "tcp://")
		return &Client{
			base: "http://" + host + "/" + apiVersion,
			http: &http.Client{Transport: &http.Transport{}},
		}, nil
	default:
		return nil, fmt.Errorf("unsupported DOCKER_HOST %q: want unix:// or tcp://", dockerHost)
	}
}

// StatusError is a non-2xx reply from the daemon.
type StatusError struct {
	Status  int
	Message string
}

func (e *StatusError) Error() string {
	return fmt.Sprintf("docker api %d: %s", e.Status, e.Message)
}

// IsNotFound reports whether err is the daemon saying the object is gone.
// Deletion paths treat that as success, so this must not be confused with
// "the object exists but is unavailable".
func IsNotFound(err error) bool {
	return hasStatus(err, http.StatusNotFound)
}

// IsConflict reports a 409, which the daemon uses for "already in that state"
// (pausing a paused container, removing a volume still in use, ...).
func IsConflict(err error) bool {
	return hasStatus(err, http.StatusConflict)
}

func hasStatus(err error, status int) bool {
	var se *StatusError
	return errors.As(err, &se) && se.Status == status
}

func (c *Client) do(ctx context.Context, method, path string, query url.Values, body, out any) error {
	var reader io.Reader
	if body != nil {
		raw, err := json.Marshal(body)
		if err != nil {
			return err
		}
		reader = bytes.NewReader(raw)
	}
	u := c.base + path
	if len(query) > 0 {
		u += "?" + query.Encode()
	}
	req, err := http.NewRequestWithContext(ctx, method, u, reader)
	if err != nil {
		return err
	}
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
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
	if out == nil {
		_, _ = io.Copy(io.Discard, resp.Body)
		return nil
	}
	return json.NewDecoder(resp.Body).Decode(out)
}

func decodeDaemonMessage(raw []byte) string {
	var payload struct {
		Message string `json:"message"`
	}
	if err := json.Unmarshal(raw, &payload); err == nil && payload.Message != "" {
		return payload.Message
	}
	return strings.TrimSpace(string(raw))
}

// Ping verifies the daemon is reachable.
func (c *Client) Ping(ctx context.Context) error {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, c.base+"/_ping", nil)
	if err != nil {
		return err
	}
	resp, err := c.http.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close() //nolint:errcheck
	_, _ = io.Copy(io.Discard, resp.Body)
	if resp.StatusCode >= 400 {
		return &StatusError{Status: resp.StatusCode, Message: "ping failed"}
	}
	return nil
}

// CreateContainer creates a container and returns its id.
func (c *Client) CreateContainer(ctx context.Context, name string, spec ContainerSpec) (string, error) {
	var out struct {
		ID string `json:"Id"`
	}
	q := url.Values{"name": []string{name}}
	if err := c.do(ctx, http.MethodPost, "/containers/create", q, spec, &out); err != nil {
		return "", err
	}
	return out.ID, nil
}

func (c *Client) StartContainer(ctx context.Context, id string) error {
	return c.do(ctx, http.MethodPost, "/containers/"+id+"/start", nil, nil, nil)
}

func (c *Client) PauseContainer(ctx context.Context, id string) error {
	return c.do(ctx, http.MethodPost, "/containers/"+id+"/pause", nil, nil, nil)
}

func (c *Client) UnpauseContainer(ctx context.Context, id string) error {
	return c.do(ctx, http.MethodPost, "/containers/"+id+"/unpause", nil, nil, nil)
}

func (c *Client) StopContainer(ctx context.Context, id string, timeout time.Duration) error {
	q := url.Values{"t": []string{strconv.Itoa(int(timeout.Seconds()))}}
	return c.do(ctx, http.MethodPost, "/containers/"+id+"/stop", q, nil, nil)
}

// RemoveContainer force-removes a container. A missing container is success:
// destroy must be safe to retry.
func (c *Client) RemoveContainer(ctx context.Context, id string) error {
	q := url.Values{"force": []string{"1"}}
	err := c.do(ctx, http.MethodDelete, "/containers/"+id, q, nil, nil)
	if IsNotFound(err) {
		return nil
	}
	return err
}

func (c *Client) InspectContainer(ctx context.Context, id string) (*ContainerJSON, error) {
	var out ContainerJSON
	if err := c.do(ctx, http.MethodGet, "/containers/"+id+"/json", nil, nil, &out); err != nil {
		return nil, err
	}
	return &out, nil
}

// ListContainers returns every container — running or not — carrying the given
// label. This is how the gateway re-adopts its own sandboxes after a restart
// and how it finds orphans, so it must never be broadened to unlabeled ones.
func (c *Client) ListContainers(ctx context.Context, label string) ([]ContainerSummary, error) {
	filters, err := json.Marshal(map[string][]string{"label": {label}})
	if err != nil {
		return nil, err
	}
	q := url.Values{
		"all":     []string{"1"},
		"filters": []string{string(filters)},
	}
	var out []ContainerSummary
	if err := c.do(ctx, http.MethodGet, "/containers/json", q, nil, &out); err != nil {
		return nil, err
	}
	return out, nil
}

func (c *Client) CreateVolume(ctx context.Context, name string, labels map[string]string) error {
	body := map[string]any{"Name": name, "Labels": labels}
	return c.do(ctx, http.MethodPost, "/volumes/create", nil, body, nil)
}

// RemoveVolume deletes a volume; a missing volume is success.
func (c *Client) RemoveVolume(ctx context.Context, name string) error {
	q := url.Values{"force": []string{"1"}}
	err := c.do(ctx, http.MethodDelete, "/volumes/"+name, q, nil, nil)
	if IsNotFound(err) {
		return nil
	}
	return err
}

// InspectNetwork reports whether a network exists, returning a 404 StatusError
// when it does not.
func (c *Client) InspectNetwork(ctx context.Context, name string) error {
	return c.do(ctx, http.MethodGet, "/networks/"+name, nil, nil, nil)
}

// ConnectNetwork attaches an existing container to a second network.
func (c *Client) ConnectNetwork(ctx context.Context, network, containerID string) error {
	body := map[string]any{"Container": containerID}
	return c.do(ctx, http.MethodPost, "/networks/"+network+"/connect", nil, body, nil)
}
