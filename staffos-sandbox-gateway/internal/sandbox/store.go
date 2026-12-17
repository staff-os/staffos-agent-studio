package sandbox

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"time"
)

// Record is the part of a sandbox's state that Docker cannot tell us.
//
// Ids live on a container label and the shellctl token in its environment, so
// both survive a restart on their own. Activity does not: without it every
// gateway restart resets the idle clocks, which is what keeps orphan cleanup
// from being safe to automate.
type Record struct {
	TenantID  string    `json:"tenantId"`
	FirstSeen time.Time `json:"firstSeen"`
	LastSeen  time.Time `json:"lastSeen"`
}

// Store persists sandbox activity across gateway restarts.
type Store interface {
	Load() (map[string]Record, error)
	Save(map[string]Record) error
}

// NopStore keeps nothing. It is the default, and it is what a deployment with
// no state volume falls back to.
type NopStore struct{}

func (NopStore) Load() (map[string]Record, error) { return map[string]Record{}, nil }
func (NopStore) Save(map[string]Record) error     { return nil }

// FileStore keeps one JSON document on disk.
//
// Writes go through a temporary file and a rename, so a crash mid-write leaves
// the previous state intact rather than a truncated file that would fail to
// parse on the next start.
type FileStore struct {
	Path string
}

type stateDocument struct {
	Version   int               `json:"version"`
	SavedAt   time.Time         `json:"savedAt"`
	Sandboxes map[string]Record `json:"sandboxes"`
}

const stateVersion = 1

// Load reads the state file. A missing file is not an error — that is simply a
// first start.
func (s FileStore) Load() (map[string]Record, error) {
	raw, err := os.ReadFile(s.Path)
	if err != nil {
		if os.IsNotExist(err) {
			return map[string]Record{}, nil
		}
		return nil, fmt.Errorf("read state file: %w", err)
	}
	var doc stateDocument
	if err := json.Unmarshal(raw, &doc); err != nil {
		return nil, fmt.Errorf("parse state file: %w", err)
	}
	if doc.Version != stateVersion {
		return nil, fmt.Errorf("state file has version %d, want %d", doc.Version, stateVersion)
	}
	if doc.Sandboxes == nil {
		doc.Sandboxes = map[string]Record{}
	}
	return doc.Sandboxes, nil
}

func (s FileStore) Save(records map[string]Record) error {
	if err := os.MkdirAll(filepath.Dir(s.Path), 0o755); err != nil {
		return fmt.Errorf("create state directory: %w", err)
	}
	raw, err := json.MarshalIndent(stateDocument{
		Version:   stateVersion,
		SavedAt:   time.Now().UTC(),
		Sandboxes: records,
	}, "", "  ")
	if err != nil {
		return err
	}

	tmp, err := os.CreateTemp(filepath.Dir(s.Path), ".state-*.tmp")
	if err != nil {
		return fmt.Errorf("create temp state file: %w", err)
	}
	tmpName := tmp.Name()
	defer func() { _ = os.Remove(tmpName) }() // no-op once the rename succeeds

	if _, err := tmp.Write(raw); err != nil {
		_ = tmp.Close()
		return fmt.Errorf("write temp state file: %w", err)
	}
	// Flush before renaming: a rename of an unsynced file can land while its
	// contents have not, which is the one failure mode this whole dance exists
	// to avoid.
	if err := tmp.Sync(); err != nil {
		_ = tmp.Close()
		return fmt.Errorf("sync temp state file: %w", err)
	}
	if err := tmp.Close(); err != nil {
		return fmt.Errorf("close temp state file: %w", err)
	}
	if err := os.Rename(tmpName, s.Path); err != nil {
		return fmt.Errorf("replace state file: %w", err)
	}
	return nil
}
