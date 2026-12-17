package sandbox

import (
	"context"
	"fmt"
	"io"
	"net"
	"net/http"
	"time"
)

// HTTPReadyProbe checks shellctl's unauthenticated /healthz endpoint.
//
// A container reporting "running" only means its PID 1 is alive; the two-layer
// check (container state, then service probe) comes from staffos-claw, where
// skipping it produced instances that looked healthy and failed every call.
func HTTPReadyProbe() ReadyProbe {
	client := &http.Client{
		Transport: &http.Transport{
			DialContext:         (&net.Dialer{Timeout: 2 * time.Second}).DialContext,
			DisableKeepAlives:   true,
			TLSHandshakeTimeout: 2 * time.Second,
		},
	}
	return func(ctx context.Context, addr string) error {
		if addr == "" {
			return fmt.Errorf("sandbox has no address")
		}
		req, err := http.NewRequestWithContext(ctx, http.MethodGet, "http://"+addr+"/healthz", nil)
		if err != nil {
			return err
		}
		resp, err := client.Do(req)
		if err != nil {
			return err
		}
		defer resp.Body.Close() //nolint:errcheck
		_, _ = io.Copy(io.Discard, io.LimitReader(resp.Body, 4<<10))
		if resp.StatusCode != http.StatusOK {
			return fmt.Errorf("shellctl health check returned %d", resp.StatusCode)
		}
		return nil
	}
}
