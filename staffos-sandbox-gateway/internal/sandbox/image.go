package sandbox

import (
	"context"
	"fmt"

	"github.com/staff-os/staffos-agent-studio/staffos-sandbox-gateway/internal/dockerapi"
)

// EnsureImage makes sure the sandbox image is on this host before any Binding
// asks for one.
//
// Two reasons this is a startup step rather than part of Create, both from
// staffos-claw (design §5.4 item 4):
//
//  1. The Engine API does not pull implicitly. POST /containers/create against
//     a missing image answers 404 "no such image", so without this every
//     create on a fresh host fails — and fails in a way that reads like the
//     gateway is broken rather than like the image is absent.
//  2. A pull is hundreds of megabytes. Doing it inside the first create would
//     blow through the caller's create timeout, and the second caller would
//     start a second pull.
//
// An image that is already present is never re-pulled: air-gapped hosts load
// it with `docker load` and have no registry to reach.
func (m *Manager) EnsureImage(ctx context.Context) error {
	err := m.docker.InspectImage(ctx, m.cfg.SandboxImage)
	switch {
	case err == nil:
		m.log.Info("sandbox image is present", "image", m.cfg.SandboxImage)
		return nil
	case dockerapi.IsForbidden(err):
		// docker-socket-proxy with IMAGES off. That is a legitimate way to run
		// this — the operator pre-loads the image — so it must not be fatal.
		// What it must not do is claim the image was checked.
		m.log.Warn("not allowed to inspect images; skipping the pre-pull",
			"image", m.cfg.SandboxImage,
			"hint", "set IMAGES=1 on the docker socket proxy, or make sure the image is already loaded")
		return nil
	case !dockerapi.IsNotFound(err):
		return fmt.Errorf("check sandbox image %q: %w", m.cfg.SandboxImage, err)
	}

	m.log.Info("sandbox image is missing; pulling it now", "image", m.cfg.SandboxImage)
	if err := m.docker.PullImage(ctx, m.cfg.SandboxImage); err != nil {
		if dockerapi.IsForbidden(err) {
			return fmt.Errorf(
				"sandbox image %q is not on this host and pulling it is not permitted: %w "+
					"(load it with `docker load`, or set IMAGES=1 on the docker socket proxy)",
				m.cfg.SandboxImage, err)
		}
		return fmt.Errorf("pull sandbox image %q: %w", m.cfg.SandboxImage, err)
	}
	m.log.Info("pulled sandbox image", "image", m.cfg.SandboxImage)
	return nil
}
