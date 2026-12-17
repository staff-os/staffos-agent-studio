package dockerapi

// ContainerSpec is the subset of the Engine's container-create body the
// gateway sets. Field names are the API's, not the Go SDK's — note NanoCpus,
// which the SDK spells NanoCPUs.
type ContainerSpec struct {
	Image      string            `json:"Image"`
	Env        []string          `json:"Env,omitempty"`
	Labels     map[string]string `json:"Labels,omitempty"`
	HostConfig HostConfig        `json:"HostConfig"`
	Networking *Networking       `json:"NetworkingConfig,omitempty"`
}

type HostConfig struct {
	Mounts        []Mount       `json:"Mounts,omitempty"`
	RestartPolicy RestartPolicy `json:"RestartPolicy"`
	NetworkMode   string        `json:"NetworkMode,omitempty"`
	Memory        int64         `json:"Memory,omitempty"`
	NanoCPUs      int64         `json:"NanoCpus,omitempty"`
	PidsLimit     *int64        `json:"PidsLimit,omitempty"`
}

type RestartPolicy struct {
	Name string `json:"Name"`
}

type Mount struct {
	Type   string `json:"Type"`
	Source string `json:"Source"`
	Target string `json:"Target"`
}

type Networking struct {
	EndpointsConfig map[string]struct{} `json:"EndpointsConfig"`
}

type ContainerJSON struct {
	ID    string `json:"Id"`
	State struct {
		Status  string `json:"Status"`
		Running bool   `json:"Running"`
		Paused  bool   `json:"Paused"`
	} `json:"State"`
	Config struct {
		Env    []string          `json:"Env"`
		Labels map[string]string `json:"Labels"`
	} `json:"Config"`
	NetworkSettings struct {
		Networks map[string]struct {
			IPAddress string `json:"IPAddress"`
		} `json:"Networks"`
	} `json:"NetworkSettings"`
}

// IPOn returns the container's address on one network, or "" when it is not
// attached (or has not been started yet — an unstarted container has no IP).
func (c *ContainerJSON) IPOn(network string) string {
	if c == nil {
		return ""
	}
	return c.NetworkSettings.Networks[network].IPAddress
}

// EnvValue reads one variable out of the container's recorded environment.
// Used to recover a sandbox's private shellctl token after a gateway restart.
func (c *ContainerJSON) EnvValue(key string) string {
	if c == nil {
		return ""
	}
	prefix := key + "="
	for _, kv := range c.Config.Env {
		if len(kv) > len(prefix) && kv[:len(prefix)] == prefix {
			return kv[len(prefix):]
		}
	}
	return ""
}

type ContainerSummary struct {
	ID     string            `json:"Id"`
	Names  []string          `json:"Names"`
	State  string            `json:"State"`
	Labels map[string]string `json:"Labels"`
}
