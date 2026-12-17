package gateway

import (
	"encoding/json"
	"net/http"
	"testing"

	"github.com/staff-os/staffos-agent-studio/staffos-sandbox-gateway/internal/config"
)

// The optional create spec carries an Environment's declaration down to the
// container built from it. Everything here is about one property: it is an
// extension of the create contract, so a caller that knows nothing about it
// must get exactly what it got before, and a caller that uses it must not be
// able to ask for something this deployment does not offer.

func createWithBody(t *testing.T, h *harness, body string) *http.Response {
	t.Helper()
	return h.do(t, http.MethodPost, "/v1/sandboxes", body, nil)
}

func TestCreateWithoutSpecUsesDeploymentDefaults(t *testing.T) {
	h := newHarness(t, func(c *config.Config) {
		c.MemBytes = 2 << 30
		c.NanoCPUs = 1e9
		c.PidsLimit = 512
	})

	// Exactly the body upstream's own caller sends, and has always sent.
	if resp := createWithBody(t, h, `{"tenantId":"tenant-1"}`); resp.StatusCode != http.StatusCreated {
		t.Fatalf("create: status %d", resp.StatusCode)
	}

	got := h.docker.Only()
	if got.Spec.Image != "sandbox:test" {
		t.Fatalf("image = %q, want the deployment default", got.Spec.Image)
	}
	if got.Spec.HostConfig.Memory != 2<<30 {
		t.Fatalf("memory = %d, want the deployment default", got.Spec.HostConfig.Memory)
	}
	if got.Spec.HostConfig.NanoCPUs != 1e9 {
		t.Fatalf("nanocpus = %d, want the deployment default", got.Spec.HostConfig.NanoCPUs)
	}
	if got.Spec.HostConfig.PidsLimit == nil || *got.Spec.HostConfig.PidsLimit != 512 {
		t.Fatalf("pids limit = %v, want the deployment default", got.Spec.HostConfig.PidsLimit)
	}
}

func TestCreateWithSpecOverridesOnlyWhatItNames(t *testing.T) {
	// The whole point of an Environment that declares just an image: memory,
	// CPU and pids have to keep coming from the deployment rather than
	// collapsing to Docker's "0 means unlimited".
	h := newHarness(t, func(c *config.Config) {
		c.MemBytes = 2 << 30
		c.NanoCPUs = 1e9
		c.PidsLimit = 512
		c.ImageAllowlist = []string{"other:1.0"}
	})

	body := `{"tenantId":"tenant-1","spec":{"image":"other:1.0"}}`
	if resp := createWithBody(t, h, body); resp.StatusCode != http.StatusCreated {
		t.Fatalf("create: status %d", resp.StatusCode)
	}

	got := h.docker.Only()
	if got.Spec.Image != "other:1.0" {
		t.Fatalf("image = %q, want the requested one", got.Spec.Image)
	}
	if got.Spec.HostConfig.Memory != 2<<30 {
		t.Fatalf("memory = %d, want the deployment default to survive", got.Spec.HostConfig.Memory)
	}
	if got.Spec.HostConfig.PidsLimit == nil || *got.Spec.HostConfig.PidsLimit != 512 {
		t.Fatalf("pids limit = %v, want the deployment default to survive", got.Spec.HostConfig.PidsLimit)
	}
}

func TestCreateWithSpecConvertsUnits(t *testing.T) {
	// The wire speaks megabytes and fractional CPUs because that is what an
	// operator writes; Docker speaks bytes and nanocpus.
	h := newHarness(t)

	body := `{"tenantId":"tenant-1","spec":{"memoryMb":4096,"cpus":2.5,"pidsLimit":1024}}`
	if resp := createWithBody(t, h, body); resp.StatusCode != http.StatusCreated {
		t.Fatalf("create: status %d", resp.StatusCode)
	}

	got := h.docker.Only()
	if got.Spec.HostConfig.Memory != 4096*1024*1024 {
		t.Fatalf("memory = %d, want 4 GiB in bytes", got.Spec.HostConfig.Memory)
	}
	if got.Spec.HostConfig.NanoCPUs != 2_500_000_000 {
		t.Fatalf("nanocpus = %d, want 2.5 cpus in nanocpus", got.Spec.HostConfig.NanoCPUs)
	}
	if got.Spec.HostConfig.PidsLimit == nil || *got.Spec.HostConfig.PidsLimit != 1024 {
		t.Fatalf("pids limit = %v, want the requested one", got.Spec.HostConfig.PidsLimit)
	}
}

func TestCreateRefusesAnImageThisDeploymentDoesNotOffer(t *testing.T) {
	// An image ref is arbitrary code on this host's daemon. Refused, and
	// refused as a 400 so the caller learns it asked for something we do not
	// have rather than that something broke.
	h := newHarness(t, func(c *config.Config) { c.ImageAllowlist = []string{"other:1.0"} })

	resp := createWithBody(t, h, `{"tenantId":"tenant-1","spec":{"image":"attacker/whatever:latest"}}`)
	if resp.StatusCode != http.StatusBadRequest {
		t.Fatalf("status = %d, want 400", resp.StatusCode)
	}
	var body struct {
		Reason string `json:"reason"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&body); err != nil {
		t.Fatalf("decode: %v", err)
	}
	if body.Reason != reasonSpecRejected {
		t.Fatalf("reason = %q, want %q", body.Reason, reasonSpecRejected)
	}
	if h.docker.ContainerCount() != 0 {
		t.Fatal("a refused create must not leave a container behind")
	}
}

func TestAnEmptyImageAllowlistOffersOnlyTheDefaultImage(t *testing.T) {
	// The opposite reading from the egress allowlist, deliberately: leaving
	// egress open is the status quo of every existing deployment, whereas no
	// deployment has ever been able to choose an image at all.
	h := newHarness(t)

	if resp := createWithBody(t, h, `{"tenantId":"tenant-1","spec":{"image":"anything:1.0"}}`); resp.StatusCode != http.StatusBadRequest {
		t.Fatalf("naming an image with an empty allowlist: status = %d, want 400", resp.StatusCode)
	}

	// But a spec that names no image is still fine -- it is asking for the
	// default, which is what an Environment that only sets limits does.
	if resp := createWithBody(t, h, `{"tenantId":"tenant-1","spec":{"memoryMb":1024}}`); resp.StatusCode != http.StatusCreated {
		t.Fatalf("spec without an image: status = %d, want 201", resp.StatusCode)
	}
	if got := h.docker.Only(); got.Spec.Image != "sandbox:test" {
		t.Fatalf("image = %q, want the deployment default", got.Spec.Image)
	}
}

func TestCreateRefusesLimitsOutsideTheAcceptedRange(t *testing.T) {
	// A typo'd memoryMb of 1 builds a container that dies on start; finding
	// that out from a 400 beats finding it out from a crash loop.
	h := newHarness(t)

	for _, body := range []string{
		`{"tenantId":"tenant-1","spec":{"memoryMb":1}}`,
		`{"tenantId":"tenant-1","spec":{"memoryMb":99999999}}`,
		`{"tenantId":"tenant-1","spec":{"cpus":1000}}`,
		`{"tenantId":"tenant-1","spec":{"cpus":-1}}`,
		`{"tenantId":"tenant-1","spec":{"pidsLimit":1}}`,
	} {
		if resp := createWithBody(t, h, body); resp.StatusCode != http.StatusBadRequest {
			t.Fatalf("%s: status = %d, want 400", body, resp.StatusCode)
		}
	}
	if h.docker.ContainerCount() != 0 {
		t.Fatal("no refused create may leave a container behind")
	}
}
