package snapstore

import (
	"errors"
	"io"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestRoundTrip(t *testing.T) {
	s := FileStore{Root: t.TempDir()}
	ref := Ref("tenant-1", "snap-a")

	w, err := s.Begin(ref)
	if err != nil {
		t.Fatalf("Begin: %v", err)
	}
	if _, err := w.Write([]byte("archive-bytes")); err != nil {
		t.Fatalf("Write: %v", err)
	}
	want := Meta{Ref: ref, TenantID: "tenant-1", SnapshotID: "snap-a", Bytes: 13, SHA256: "abc", CreatedAt: time.Now().UTC()}
	if err := w.Commit(want); err != nil {
		t.Fatalf("Commit: %v", err)
	}

	stream, got, err := s.Open(ref)
	if err != nil {
		t.Fatalf("Open: %v", err)
	}
	defer stream.Close()
	body, err := io.ReadAll(stream)
	if err != nil {
		t.Fatalf("read: %v", err)
	}
	if string(body) != "archive-bytes" {
		t.Fatalf("archive came back as %q", body)
	}
	if got.SHA256 != want.SHA256 || got.Bytes != want.Bytes || got.TenantID != want.TenantID {
		t.Fatalf("metadata came back wrong: %+v", got)
	}
}

// A capture that dies halfway must leave nothing a later restore could pick
// up: a truncated archive is a snapshot that can never be restored, and it
// would look exactly like a good one.
func TestAbortPublishesNothing(t *testing.T) {
	root := t.TempDir()
	s := FileStore{Root: root}
	ref := Ref("tenant-1", "snap-a")

	w, err := s.Begin(ref)
	if err != nil {
		t.Fatalf("Begin: %v", err)
	}
	if _, err := w.Write([]byte("half an archive")); err != nil {
		t.Fatalf("Write: %v", err)
	}
	w.Abort()

	if _, _, err := s.Open(ref); !errors.Is(err, ErrNotFound) {
		t.Fatalf("want ErrNotFound after an abort, got %v", err)
	}
	assertNoLeftovers(t, filepath.Join(root, "tenant-1"))
}

func TestAbortAfterCommitIsHarmless(t *testing.T) {
	s := FileStore{Root: t.TempDir()}
	ref := Ref("tenant-1", "snap-a")

	w, err := s.Begin(ref)
	if err != nil {
		t.Fatalf("Begin: %v", err)
	}
	if _, err := w.Write([]byte("x")); err != nil {
		t.Fatalf("Write: %v", err)
	}
	if err := w.Commit(Meta{Ref: ref}); err != nil {
		t.Fatalf("Commit: %v", err)
	}
	w.Abort()

	stream, _, err := s.Open(ref)
	if err != nil {
		t.Fatalf("the committed snapshot should still be there, got %v", err)
	}
	_ = stream.Close()
}

func TestCommitLeavesNoTempFiles(t *testing.T) {
	root := t.TempDir()
	s := FileStore{Root: root}
	for _, id := range []string{"snap-a", "snap-b"} {
		w, err := s.Begin(Ref("tenant-1", id))
		if err != nil {
			t.Fatalf("Begin: %v", err)
		}
		if _, err := w.Write([]byte("bytes")); err != nil {
			t.Fatalf("Write: %v", err)
		}
		if err := w.Commit(Meta{Ref: Ref("tenant-1", id)}); err != nil {
			t.Fatalf("Commit: %v", err)
		}
	}
	assertNoLeftovers(t, filepath.Join(root, "tenant-1"))
}

func TestDeleteIsIdempotent(t *testing.T) {
	s := FileStore{Root: t.TempDir()}
	ref := Ref("tenant-1", "snap-a")

	w, _ := s.Begin(ref)
	_, _ = w.Write([]byte("bytes"))
	if err := w.Commit(Meta{Ref: ref}); err != nil {
		t.Fatalf("Commit: %v", err)
	}
	// Upstream retries deletion while destroying a Binding, so the second call
	// must succeed exactly like the first.
	for i := 0; i < 2; i++ {
		if err := s.Delete(ref); err != nil {
			t.Fatalf("Delete #%d: %v", i, err)
		}
	}
	if _, _, err := s.Open(ref); !errors.Is(err, ErrNotFound) {
		t.Fatalf("want ErrNotFound after delete, got %v", err)
	}
}

func TestStatReportsMissingSnapshots(t *testing.T) {
	s := FileStore{Root: t.TempDir()}
	if _, err := s.Stat(Ref("tenant-1", "never-made")); !errors.Is(err, ErrNotFound) {
		t.Fatalf("want ErrNotFound, got %v", err)
	}
}

// The ref comes straight off the URL with its slashes intact, so this is the
// only thing standing between a crafted ref and an arbitrary path on the host.
func TestRefsCannotClimbOutOfTheRoot(t *testing.T) {
	s := FileStore{Root: t.TempDir()}
	for _, ref := range []string{
		"../escape",
		"tenant-1/../../escape",
		"/etc/passwd",
		"tenant-1/..",
		"..",
		".",
		"",
		"   ",
		".hidden/snap",
		"tenant-1/.ssh",
		"tenant\x00/snap",
		`tenant-1\..\escape`,
	} {
		if _, err := s.Begin(ref); err == nil {
			t.Errorf("Begin(%q) was accepted", ref)
		}
		if _, _, err := s.Open(ref); err == nil {
			t.Errorf("Open(%q) was accepted", ref)
		}
		if err := s.Delete(ref); err == nil {
			t.Errorf("Delete(%q) was accepted", ref)
		}
	}
}

func TestCleanRefKeepsMultiSegmentRefs(t *testing.T) {
	// Upstream quotes the ref with the slash left unescaped, so a ref is
	// allowed to be a path. That is the shape this gateway hands out.
	got, err := CleanRef("tenant-1/snap-a")
	if err != nil {
		t.Fatalf("CleanRef: %v", err)
	}
	if got != "tenant-1/snap-a" {
		t.Fatalf("want the ref unchanged, got %q", got)
	}
	// Not normalized, rejected: two spellings of one path would let one
	// Binding overwrite another archive.
	for _, ref := range []string{"tenant-1//snap-a", "./tenant-1/snap-a", "tenant-1/snap-a/"} {
		if _, err := CleanRef(ref); err == nil {
			t.Errorf("CleanRef(%q) should have been rejected, not cleaned", ref)
		}
	}
}

func assertNoLeftovers(t *testing.T, dir string) {
	t.Helper()
	entries, err := os.ReadDir(dir)
	if err != nil {
		if os.IsNotExist(err) {
			return
		}
		t.Fatalf("ReadDir: %v", err)
	}
	for _, e := range entries {
		if strings.HasPrefix(e.Name(), ".") {
			t.Fatalf("temp file %s was left behind in %s", e.Name(), dir)
		}
	}
}
