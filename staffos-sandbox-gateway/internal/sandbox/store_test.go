package sandbox

import (
	"context"
	"os"
	"path/filepath"
	"testing"
	"time"
)

func TestFileStoreRoundTrip(t *testing.T) {
	path := filepath.Join(t.TempDir(), "state.json")
	store := FileStore{Path: path}

	first := time.Date(2026, 9, 1, 10, 0, 0, 0, time.UTC)
	last := time.Date(2026, 9, 14, 12, 30, 0, 0, time.UTC)
	want := map[string]Record{
		strings32("a"): {TenantID: "tenant-1", FirstSeen: first, LastSeen: last},
	}
	if err := store.Save(want); err != nil {
		t.Fatalf("Save: %v", err)
	}

	got, err := store.Load()
	if err != nil {
		t.Fatalf("Load: %v", err)
	}
	rec, ok := got[strings32("a")]
	if !ok {
		t.Fatal("record did not come back")
	}
	if !rec.LastSeen.Equal(last) || !rec.FirstSeen.Equal(first) || rec.TenantID != "tenant-1" {
		t.Fatalf("record came back wrong: %+v", rec)
	}
}

// A first start has no state file, and that is not an error.
func TestFileStoreLoadsNothingWhenAbsent(t *testing.T) {
	store := FileStore{Path: filepath.Join(t.TempDir(), "missing.json")}
	got, err := store.Load()
	if err != nil {
		t.Fatalf("Load: %v", err)
	}
	if len(got) != 0 {
		t.Fatalf("want an empty map, got %d records", len(got))
	}
}

func TestFileStoreRejectsGarbage(t *testing.T) {
	path := filepath.Join(t.TempDir(), "state.json")
	if err := os.WriteFile(path, []byte("{not json"), 0o644); err != nil {
		t.Fatalf("seed: %v", err)
	}
	if _, err := (FileStore{Path: path}).Load(); err == nil {
		t.Fatal("want an error for an unparseable state file")
	}
}

// Saving repeatedly must leave exactly one state file — the temp files used for
// the atomic replace must not pile up in the state directory.
func TestFileStoreLeavesNoTempFilesBehind(t *testing.T) {
	dir := t.TempDir()
	store := FileStore{Path: filepath.Join(dir, "state.json")}
	for i := 0; i < 3; i++ {
		if err := store.Save(map[string]Record{strings32("a"): {LastSeen: time.Now()}}); err != nil {
			t.Fatalf("Save #%d: %v", i, err)
		}
	}
	entries, err := os.ReadDir(dir)
	if err != nil {
		t.Fatalf("ReadDir: %v", err)
	}
	if len(entries) != 1 || entries[0].Name() != "state.json" {
		var names []string
		for _, e := range entries {
			names = append(names, e.Name())
		}
		t.Fatalf("want only state.json, got %v", names)
	}
}

func TestFileStoreCreatesItsDirectory(t *testing.T) {
	path := filepath.Join(t.TempDir(), "nested", "deeper", "state.json")
	if err := (FileStore{Path: path}).Save(map[string]Record{}); err != nil {
		t.Fatalf("Save: %v", err)
	}
	if _, err := os.Stat(path); err != nil {
		t.Fatalf("state file was not created: %v", err)
	}
}

// The whole point of the store: a restarted gateway must not reset idle clocks,
// because "idle for a week" is the only orphan signal it has.
func TestAdoptRestoresLastSeenAcrossARestart(t *testing.T) {
	m, docker, clock := newTestManager(t, nil)
	path := filepath.Join(t.TempDir(), "state.json")
	m.WithStore(FileStore{Path: path})

	sb, err := m.Create(context.Background(), "tenant-1", "")
	if err != nil {
		t.Fatalf("Create: %v", err)
	}
	createdAt := *clock

	// Time passes with no activity, then the gateway writes state and dies.
	*clock = clock.Add(3 * time.Hour)
	m.Persist()

	// A fresh process comes up two hours later.
	restartAt := clock.Add(2 * time.Hour)
	fresh := New(docker, testConfig(), func(context.Context, string) error { return nil }, quietLogger())
	fresh.now = func() time.Time { return restartAt }
	fresh.WithStore(FileStore{Path: path})
	if _, err := fresh.Adopt(context.Background()); err != nil {
		t.Fatalf("Adopt: %v", err)
	}

	adopted := findByID(t, fresh, sb.ID)
	_, _, lastSeen := adopted.Snapshot()
	if lastSeen.Equal(restartAt) {
		t.Fatal("idle clock was reset to the restart time; the store did not take effect")
	}
	if !lastSeen.Equal(createdAt) {
		t.Fatalf("want the persisted lastSeen %s, got %s", createdAt, lastSeen)
	}
	if !adopted.FirstSeen().Equal(createdAt) {
		t.Fatalf("firstSeen should have survived too, got %s", adopted.FirstSeen())
	}
}

// A store that cannot be read must not stop the gateway from serving.
func TestAdoptSurvivesAnUnreadableStore(t *testing.T) {
	m, docker, _ := newTestManager(t, nil)
	path := filepath.Join(t.TempDir(), "state.json")
	if err := os.WriteFile(path, []byte("{not json"), 0o644); err != nil {
		t.Fatalf("seed: %v", err)
	}

	if _, err := m.Create(context.Background(), "tenant-1", ""); err != nil {
		t.Fatalf("Create: %v", err)
	}
	fresh := New(docker, testConfig(), func(context.Context, string) error { return nil }, quietLogger())
	fresh.WithStore(FileStore{Path: path})

	adopted, err := fresh.Adopt(context.Background())
	if err != nil {
		t.Fatalf("Adopt must tolerate a corrupt store, got: %v", err)
	}
	if adopted != 1 {
		t.Fatalf("want the sandbox adopted anyway, got %d", adopted)
	}
}

// Destroyed sandboxes must not linger in the state file forever.
func TestPersistDropsDestroyedSandboxes(t *testing.T) {
	m, _, _ := newTestManager(t, nil)
	path := filepath.Join(t.TempDir(), "state.json")
	store := FileStore{Path: path}
	m.WithStore(store)

	sb, err := m.Create(context.Background(), "tenant-1", "")
	if err != nil {
		t.Fatalf("Create: %v", err)
	}
	m.Persist()
	if err := m.Destroy(context.Background(), sb.ID); err != nil {
		t.Fatalf("Destroy: %v", err)
	}
	m.Persist()

	got, err := store.Load()
	if err != nil {
		t.Fatalf("Load: %v", err)
	}
	if _, still := got[sb.ID]; still {
		t.Fatal("a destroyed sandbox is still in the state file")
	}
}

func TestNopStoreIsTheDefault(t *testing.T) {
	m, _, _ := newTestManager(t, nil)
	if _, err := m.Create(context.Background(), "tenant-1", ""); err != nil {
		t.Fatalf("Create: %v", err)
	}
	// Must not panic or error without a store configured.
	m.Persist()
}

func findByID(t *testing.T, m *Manager, id string) *Sandbox {
	t.Helper()
	for _, sb := range m.List() {
		if sb.ID == id {
			return sb
		}
	}
	t.Fatalf("sandbox %s not in the table", id)
	return nil
}
