// Package snapstore persists captured Home archives on the gateway host.
//
// A snapshot ref is handed to Dify and stored there, so it outlives both the
// sandbox it came from and this gateway process. That is why the layout is a
// plain directory tree rather than anything in memory, and why a ref is
// readable: {tenantId}/{homeSnapshotId}. Upstream quotes the ref with
// safe='/', so the slash survives the URL intact — see
// docs/staffos/sandbox-gateway-design.md §3.1.
package snapstore

import (
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path"
	"path/filepath"
	"strings"
	"time"
)

// ErrNotFound means no such snapshot. Deleting one is still success.
var ErrNotFound = errors.New("snapshot not found")

const (
	archiveExt = ".tar.zst"
	metaExt    = ".json"
)

// Meta describes one stored archive. It is written next to the archive so a
// restore can verify it is handing shellctl the same bytes that were captured.
type Meta struct {
	Ref        string    `json:"ref"`
	TenantID   string    `json:"tenantId"`
	AgentID    string    `json:"agentId,omitempty"`
	SnapshotID string    `json:"homeSnapshotId"`
	Bytes      int64     `json:"bytes"`
	SHA256     string    `json:"sha256"`
	CreatedAt  time.Time `json:"createdAt"`
}

// Ref builds the canonical ref for one tenant's snapshot.
func Ref(tenantID, snapshotID string) string {
	return tenantID + "/" + snapshotID
}

// FileStore keeps archives under Root.
type FileStore struct {
	Root string
}

// Begin opens a writer for one ref. Nothing is visible under that ref until
// Commit succeeds, so a capture that dies halfway leaves no archive behind
// that a later restore could pick up.
func (s FileStore) Begin(ref string) (*Writer, error) {
	base, err := s.resolve(ref)
	if err != nil {
		return nil, err
	}
	if err := os.MkdirAll(filepath.Dir(base), 0o750); err != nil {
		return nil, fmt.Errorf("create snapshot directory: %w", err)
	}
	tmp, err := os.CreateTemp(filepath.Dir(base), ".capture-*")
	if err != nil {
		return nil, fmt.Errorf("create snapshot temp file: %w", err)
	}
	return &Writer{base: base, tmp: tmp}, nil
}

// Open returns the archive stream and its metadata.
func (s FileStore) Open(ref string) (io.ReadCloser, Meta, error) {
	base, err := s.resolve(ref)
	if err != nil {
		return nil, Meta{}, err
	}
	meta, err := readMeta(base + metaExt)
	if err != nil {
		return nil, Meta{}, err
	}
	f, err := os.Open(base + archiveExt)
	if err != nil {
		if os.IsNotExist(err) {
			return nil, Meta{}, ErrNotFound
		}
		return nil, Meta{}, err
	}
	return f, meta, nil
}

// Stat reports the metadata without opening the archive.
func (s FileStore) Stat(ref string) (Meta, error) {
	base, err := s.resolve(ref)
	if err != nil {
		return Meta{}, err
	}
	return readMeta(base + metaExt)
}

// Delete removes both files. Deleting something already gone is success:
// upstream retries deletion as part of destroying a Binding.
func (s FileStore) Delete(ref string) error {
	base, err := s.resolve(ref)
	if err != nil {
		return err
	}
	var errs []error
	for _, p := range []string{base + archiveExt, base + metaExt} {
		if err := os.Remove(p); err != nil && !os.IsNotExist(err) {
			errs = append(errs, err)
		}
	}
	if err := errors.Join(errs...); err != nil {
		return err
	}
	// An empty tenant directory is noise; failing to remove it is not an error
	// (a concurrent capture may have just put something in it).
	_ = os.Remove(filepath.Dir(base))
	return nil
}

// resolve maps a ref onto a path under Root, rejecting anything that could
// climb out of it. The ref reaches us straight off the URL, so this is the
// only thing standing between a crafted ref and an arbitrary file.
func (s FileStore) resolve(ref string) (string, error) {
	clean, err := CleanRef(ref)
	if err != nil {
		return "", err
	}
	return filepath.Join(s.Root, filepath.FromSlash(clean)), nil
}

// CleanRef validates a snapshot ref and returns it unchanged.
//
// Rejecting rather than normalizing is deliberate. Cleaning "../escape" down
// to "escape" would keep the write inside the root, but it also silently maps
// two different refs onto the same archive — so one Binding could overwrite
// another Binding Home by asking for a ref with the right number of dots in
// it. A ref that needed cleaning is a ref nothing in this system produced.
func CleanRef(ref string) (string, error) {
	if strings.TrimSpace(ref) == "" {
		return "", errors.New("snapshot ref is empty")
	}
	if strings.ContainsRune(ref, 0) || strings.ContainsAny(ref, "\\") {
		return "", fmt.Errorf("malformed snapshot ref %q", ref)
	}
	if ref != path.Clean(ref) || strings.HasPrefix(ref, "/") {
		return "", fmt.Errorf("malformed snapshot ref %q", ref)
	}
	for _, seg := range strings.Split(ref, "/") {
		if seg == "" || seg == "." || seg == ".." {
			return "", fmt.Errorf("malformed snapshot ref %q", ref)
		}
		// A leading dot would let a ref hide among the temp files this package
		// writes, and those are the ones it deletes without asking.
		if strings.HasPrefix(seg, ".") {
			return "", fmt.Errorf("malformed snapshot ref %q", ref)
		}
		if strings.TrimSpace(seg) != seg {
			return "", fmt.Errorf("malformed snapshot ref %q", ref)
		}
	}
	return ref, nil
}

func readMeta(p string) (Meta, error) {
	raw, err := os.ReadFile(p)
	if err != nil {
		if os.IsNotExist(err) {
			return Meta{}, ErrNotFound
		}
		return Meta{}, err
	}
	var meta Meta
	if err := json.Unmarshal(raw, &meta); err != nil {
		return Meta{}, fmt.Errorf("read snapshot metadata %s: %w", p, err)
	}
	return meta, nil
}

// Writer streams one capture to disk.
type Writer struct {
	base string
	tmp  *os.File
	done bool
}

func (w *Writer) Write(p []byte) (int, error) { return w.tmp.Write(p) }

// Commit makes the archive visible under its ref.
//
// The metadata file is written first and the archive renamed second, so a
// crash between the two leaves metadata with no archive — which Open reports
// as a missing archive — rather than an archive nothing can verify.
func (w *Writer) Commit(meta Meta) error {
	if w.done {
		return errors.New("snapshot writer already finished")
	}
	if err := w.tmp.Sync(); err != nil {
		return fmt.Errorf("flush snapshot: %w", err)
	}
	if err := w.tmp.Close(); err != nil {
		return fmt.Errorf("close snapshot: %w", err)
	}
	w.done = true

	raw, err := json.Marshal(meta)
	if err != nil {
		_ = os.Remove(w.tmp.Name())
		return err
	}
	if err := writeFileAtomic(w.base+metaExt, raw); err != nil {
		_ = os.Remove(w.tmp.Name())
		return err
	}
	if err := os.Rename(w.tmp.Name(), w.base+archiveExt); err != nil {
		_ = os.Remove(w.tmp.Name())
		_ = os.Remove(w.base + metaExt)
		return fmt.Errorf("publish snapshot: %w", err)
	}
	return nil
}

// Abort discards a partial capture. Safe to call after Commit.
func (w *Writer) Abort() {
	if w.done {
		return
	}
	w.done = true
	_ = w.tmp.Close()
	_ = os.Remove(w.tmp.Name())
}

func writeFileAtomic(dst string, data []byte) error {
	tmp, err := os.CreateTemp(filepath.Dir(dst), ".meta-*")
	if err != nil {
		return err
	}
	defer os.Remove(tmp.Name()) //nolint:errcheck
	if _, err := tmp.Write(data); err != nil {
		_ = tmp.Close()
		return err
	}
	if err := tmp.Sync(); err != nil {
		_ = tmp.Close()
		return err
	}
	if err := tmp.Close(); err != nil {
		return err
	}
	return os.Rename(tmp.Name(), dst)
}
