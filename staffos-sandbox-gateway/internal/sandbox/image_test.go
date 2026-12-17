package sandbox

import (
	"context"
	"errors"
	"strings"
	"testing"

	"github.com/staff-os/staffos-agent-studio/staffos-sandbox-gateway/internal/dockertest"
)

func TestEnsureImageDoesNothingWhenTheImageIsAlreadyThere(t *testing.T) {
	m, docker, _ := newTestManager(t, nil)

	if err := m.EnsureImage(context.Background()); err != nil {
		t.Fatalf("EnsureImage: %v", err)
	}
	// Air-gapped hosts load the image by hand and have no registry to reach,
	// so a present image must never be re-pulled.
	if docker.CallsFor("image-pull:") != 0 {
		t.Fatal("an image that was already present got pulled again")
	}
}

// The Engine API does not pull implicitly: without this step every create on a
// fresh host answers "no such image".
func TestEnsureImagePullsAMissingImage(t *testing.T) {
	m, docker, _ := newTestManager(t, nil)
	docker.RemoveImage("sandbox:test")

	if err := m.EnsureImage(context.Background()); err != nil {
		t.Fatalf("EnsureImage: %v", err)
	}
	if docker.CallsFor("image-pull:") != 1 {
		t.Fatalf("want exactly one pull, got %d", docker.CallsFor("image-pull:"))
	}

	// And the sandbox that follows can actually be created.
	if _, err := m.Create(context.Background(), "tenant-1", ""); err != nil {
		t.Fatalf("Create after pull: %v", err)
	}
}

func TestEnsureImageFailsWhenThePullFails(t *testing.T) {
	m, docker, _ := newTestManager(t, nil)
	docker.RemoveImage("sandbox:test")
	docker.FailNext("image-pull:sandbox:test", errors.New("manifest unknown"))

	err := m.EnsureImage(context.Background())
	if err == nil {
		t.Fatal("a failed pull must stop the gateway rather than fail every create later")
	}
	if !strings.Contains(err.Error(), "manifest unknown") {
		t.Fatalf("the daemon reason was lost: %v", err)
	}
}

// docker-socket-proxy with IMAGES off answers 403. That is a statement about
// the proxy, not about the image — the operator may well have pre-loaded it —
// so it must not be fatal, and it must not be mistaken for "missing".
func TestEnsureImageToleratesAProxyThatForbidsImageInspection(t *testing.T) {
	m, docker, _ := newTestManager(t, nil)
	docker.FailNext("image-inspect:sandbox:test", dockertest.Forbidden("images"))

	if err := m.EnsureImage(context.Background()); err != nil {
		t.Fatalf("a forbidden inspect must not stop the gateway: %v", err)
	}
	if docker.CallsFor("image-pull:") != 0 {
		t.Fatal("a forbidden inspect must not be read as missing and trigger a pull")
	}
}

// If the image really is absent and the proxy also forbids pulling, there is
// nothing the gateway can do but say so clearly at startup.
func TestEnsureImageFailsLoudlyWhenItCanNeitherFindNorFetchTheImage(t *testing.T) {
	m, docker, _ := newTestManager(t, nil)
	docker.RemoveImage("sandbox:test")
	docker.FailNext("image-pull:sandbox:test", dockertest.Forbidden("images"))

	err := m.EnsureImage(context.Background())
	if err == nil {
		t.Fatal("want an error when the image is absent and unfetchable")
	}
	if !strings.Contains(err.Error(), "docker load") {
		t.Fatalf("the message must tell an operator what to do, got: %v", err)
	}
}

func TestEnsureImageSurfacesAnUnexpectedInspectFailure(t *testing.T) {
	m, docker, _ := newTestManager(t, nil)
	docker.FailNext("image-inspect:sandbox:test", errors.New("daemon is shutting down"))

	if err := m.EnsureImage(context.Background()); err == nil {
		t.Fatal("an unexplained inspect failure must not be treated as success")
	}
}
