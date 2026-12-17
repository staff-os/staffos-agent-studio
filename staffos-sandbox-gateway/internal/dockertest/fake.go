// Package dockertest provides an in-memory stand-in for the Docker Engine API.
//
// It implements just enough of the daemon's behaviour to drive the sandbox
// lifecycle in tests: container states, volumes, network attachment, and
// injectable failures.
package dockertest

import (
	"context"
	"fmt"
	"net/http"
	"strings"
	"sync"
	"time"

	"github.com/staff-os/staffos-agent-studio/staffos-sandbox-gateway/internal/dockerapi"
)

// Container is one fake container.
type Container struct {
	ID      string
	Name    string
	Labels  map[string]string
	Env     []string
	Running bool
	Paused  bool
	IP      string
	Nets    map[string]bool

	// Spec is what the manager actually asked Docker to build. Kept whole
	// rather than as a handful of extracted fields: the per-sandbox overrides
	// are exactly the part of it a test needs to see, and copying them out one
	// by one would mean the fake has to learn a new field every time one is
	// added.
	Spec dockerapi.ContainerSpec
}

// HasEnv reports whether the container carries an exact KEY=VALUE pair.
func (c *Container) HasEnv(kv string) bool {
	for _, got := range c.Env {
		if got == kv {
			return true
		}
	}
	return false
}

// Fake is a fake Docker daemon.
type Fake struct {
	mu         sync.Mutex
	containers map[string]*Container
	volumes    map[string]bool
	calls      []string
	fail       map[string]error
	hiddenIPs  map[string]bool
	networks   map[string]bool
	images     map[string]bool
	nextIP     int
	forcedIP   string
}

func New() *Fake {
	return &Fake{
		containers: map[string]*Container{},
		volumes:    map[string]bool{},
		fail:       map[string]error{},
		hiddenIPs:  map[string]bool{},
		networks:   map[string]bool{},
		// The sandbox image is present by default, because "the image is
		// already there" is the normal state and every lifecycle test would
		// otherwise have to say so.
		images: map[string]bool{"sandbox:test": true},
	}
}

// NewWithIP makes every container it creates report the same address, so tests
// can point the gateway at a stub shellctl listening on localhost.
func NewWithIP(ip string) *Fake {
	f := New()
	f.forcedIP = ip
	return f
}

// NotFound builds the error the daemon returns for a missing object.
func NotFound(what string) error {
	return &dockerapi.StatusError{Status: http.StatusNotFound, Message: "no such " + what}
}

// Forbidden is what docker-socket-proxy answers for an endpoint it was not
// configured to expose. It means "not allowed to ask", never "not there".
func Forbidden(what string) error {
	return &dockerapi.StatusError{Status: http.StatusForbidden, Message: "access to " + what + " is denied"}
}

// FailNext makes the next call of the named operation fail. Operation names
// are "create", "start", "pause", "unpause", "stop", "remove", "inspect",
// "list", "volume-create", "volume-remove", "connect", "image-inspect:<ref>"
// and "image-pull:<ref>".
func (f *Fake) FailNext(op string, err error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.fail[op] = err
}

// CallsFor counts recorded calls whose record starts with prefix.
func (f *Fake) CallsFor(prefix string) int {
	f.mu.Lock()
	defer f.mu.Unlock()
	n := 0
	for _, c := range f.calls {
		if strings.HasPrefix(c, prefix) {
			n++
		}
	}
	return n
}

// Add injects a container that the gateway did not create, for adoption and
// ownership tests.
func (f *Fake) Add(c *Container) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if c.Nets == nil {
		c.Nets = map[string]bool{}
	}
	f.containers[c.ID] = c
}

// HideIP makes inspect report the container without an address, the way an
// unstarted or detached container looks.
func (f *Fake) HideIP(containerID string) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.hiddenIPs[containerID] = true
}

// SetIP overrides the address inspect reports for a container.
func (f *Fake) SetIP(containerID, ip string) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if c := f.find(containerID); c != nil {
		c.IP = ip
	}
}

func (f *Fake) VolumeCount() int {
	f.mu.Lock()
	defer f.mu.Unlock()
	return len(f.volumes)
}

func (f *Fake) ContainerCount() int {
	f.mu.Lock()
	defer f.mu.Unlock()
	return len(f.containers)
}

// Only returns the single container, for tests that create exactly one.
func (f *Fake) Only() *Container {
	f.mu.Lock()
	defer f.mu.Unlock()
	for _, c := range f.containers {
		return c
	}
	return nil
}

// Get returns one container by id or name.
func (f *Fake) Get(ref string) *Container {
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.find(ref)
}

func (f *Fake) find(ref string) *Container {
	if c, ok := f.containers[ref]; ok {
		return c
	}
	for _, c := range f.containers {
		if c.Name == ref {
			return c
		}
	}
	return nil
}

func (f *Fake) take(op string) error {
	if err, ok := f.fail[op]; ok {
		delete(f.fail, op)
		return err
	}
	return nil
}

func (f *Fake) CreateContainer(_ context.Context, name string, spec dockerapi.ContainerSpec) (string, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.calls = append(f.calls, "create:"+name)
	if err := f.take("create"); err != nil {
		return "", err
	}
	f.nextIP++
	ip := f.forcedIP
	if ip == "" {
		ip = fmt.Sprintf("10.0.0.%d", f.nextIP)
	}
	nets := map[string]bool{}
	if spec.Networking != nil {
		for n := range spec.Networking.EndpointsConfig {
			nets[n] = true
		}
	}
	id := "ctr-" + name
	f.containers[id] = &Container{
		ID:     id,
		Name:   name,
		Labels: spec.Labels,
		Env:    spec.Env,
		IP:     ip,
		Nets:   nets,
		Spec:   spec,
	}
	return id, nil
}

func (f *Fake) StartContainer(_ context.Context, id string) error {
	return f.transition(id, "start", func(c *Container) { c.Running, c.Paused = true, false })
}

func (f *Fake) PauseContainer(_ context.Context, id string) error {
	return f.transition(id, "pause", func(c *Container) { c.Paused = true })
}

func (f *Fake) UnpauseContainer(_ context.Context, id string) error {
	return f.transition(id, "unpause", func(c *Container) { c.Paused = false })
}

func (f *Fake) StopContainer(_ context.Context, id string, _ time.Duration) error {
	return f.transition(id, "stop", func(c *Container) { c.Running, c.Paused = false, false })
}

func (f *Fake) transition(id, op string, apply func(*Container)) error {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.calls = append(f.calls, op+":"+id)
	if err := f.take(op); err != nil {
		return err
	}
	c := f.find(id)
	if c == nil {
		return NotFound("container")
	}
	apply(c)
	return nil
}

func (f *Fake) RemoveContainer(_ context.Context, id string) error {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.calls = append(f.calls, "remove:"+id)
	if err := f.take("remove"); err != nil {
		return err
	}
	if c := f.find(id); c != nil {
		delete(f.containers, c.ID)
	}
	return nil
}

func (f *Fake) InspectContainer(_ context.Context, id string) (*dockerapi.ContainerJSON, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.calls = append(f.calls, "inspect:"+id)
	if err := f.take("inspect"); err != nil {
		return nil, err
	}
	c := f.find(id)
	if c == nil {
		return nil, NotFound("container")
	}
	out := &dockerapi.ContainerJSON{ID: c.ID}
	out.State.Running = c.Running
	out.State.Paused = c.Paused
	out.State.Status = statusOf(c)
	out.Config.Env = c.Env
	out.Config.Labels = c.Labels
	out.NetworkSettings.Networks = map[string]struct {
		IPAddress string `json:"IPAddress"`
	}{}
	if !f.hiddenIPs[c.ID] {
		for n := range c.Nets {
			out.NetworkSettings.Networks[n] = struct {
				IPAddress string `json:"IPAddress"`
			}{IPAddress: c.IP}
		}
	}
	return out, nil
}

func statusOf(c *Container) string {
	switch {
	case c.Paused:
		return "paused"
	case c.Running:
		return "running"
	default:
		return "exited"
	}
}

func (f *Fake) ListContainers(_ context.Context, label string) ([]dockerapi.ContainerSummary, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.calls = append(f.calls, "list:"+label)
	if err := f.take("list"); err != nil {
		return nil, err
	}
	key, value, _ := strings.Cut(label, "=")
	var out []dockerapi.ContainerSummary
	for _, c := range f.containers {
		if c.Labels[key] != value {
			continue
		}
		out = append(out, dockerapi.ContainerSummary{
			ID:     c.ID,
			Names:  []string{"/" + c.Name},
			Labels: c.Labels,
			State:  statusOf(c),
		})
	}
	return out, nil
}

func (f *Fake) CreateVolume(_ context.Context, name string, _ map[string]string) error {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.calls = append(f.calls, "volume-create:"+name)
	if err := f.take("volume-create"); err != nil {
		return err
	}
	f.volumes[name] = true
	return nil
}

func (f *Fake) RemoveVolume(_ context.Context, name string) error {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.calls = append(f.calls, "volume-remove:"+name)
	if err := f.take("volume-remove"); err != nil {
		return err
	}
	delete(f.volumes, name)
	return nil
}

// InspectNetwork reports a network as present once any container has been
// attached to it, plus any name registered with AddNetwork.
// AddImage marks an image as present on the fake host.
func (f *Fake) AddImage(ref string) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.images[ref] = true
}

// RemoveImage marks an image as absent, which is what a fresh host looks like.
func (f *Fake) RemoveImage(ref string) {
	f.mu.Lock()
	defer f.mu.Unlock()
	delete(f.images, ref)
}

func (f *Fake) InspectImage(_ context.Context, ref string) error {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.calls = append(f.calls, "image-inspect:"+ref)
	if err := f.fail["image-inspect:"+ref]; err != nil {
		delete(f.fail, "image-inspect:"+ref)
		return err
	}
	if f.images[ref] {
		return nil
	}
	return NotFound("image")
}

func (f *Fake) PullImage(_ context.Context, ref string) error {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.calls = append(f.calls, "image-pull:"+ref)
	if err := f.fail["image-pull:"+ref]; err != nil {
		delete(f.fail, "image-pull:"+ref)
		return err
	}
	f.images[ref] = true
	return nil
}

func (f *Fake) InspectNetwork(_ context.Context, name string) error {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.calls = append(f.calls, "network-inspect:"+name)
	if f.networks[name] {
		return nil
	}
	for _, c := range f.containers {
		if c.Nets[name] {
			return nil
		}
	}
	return NotFound("network")
}

// AddNetwork registers a network as existing.
func (f *Fake) AddNetwork(names ...string) {
	f.mu.Lock()
	defer f.mu.Unlock()
	for _, n := range names {
		f.networks[n] = true
	}
}

func (f *Fake) ConnectNetwork(_ context.Context, network, containerID string) error {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.calls = append(f.calls, "connect:"+network)
	if err := f.take("connect"); err != nil {
		return err
	}
	c := f.find(containerID)
	if c == nil {
		return NotFound("container")
	}
	c.Nets[network] = true
	return nil
}
