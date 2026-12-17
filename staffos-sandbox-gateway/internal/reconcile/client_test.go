package reconcile

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestResolveReturnsOneStatusPerRef(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var req resolveRequest
		if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
			t.Errorf("decode request: %v", err)
		}
		out := map[string]Status{}
		for i, ref := range req.Refs {
			switch i % 3 {
			case 0:
				out[ref] = StatusActive
			case 1:
				out[ref] = StatusRetired
			default:
				out[ref] = StatusUnknown
			}
		}
		writeBindings(t, w, out)
	}))
	defer srv.Close()

	got, err := New(srv.URL, "inner-key").Resolve(context.Background(), []string{"a", "b", "c"})
	if err != nil {
		t.Fatalf("Resolve: %v", err)
	}
	if got["a"] != StatusActive || got["b"] != StatusRetired || got["c"] != StatusUnknown {
		t.Fatalf("unexpected statuses: %v", got)
	}
}

func TestResolveSendsTheInnerAPIKey(t *testing.T) {
	var seen string
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		seen = r.Header.Get("X-Inner-Api-Key")
		writeBindings(t, w, map[string]Status{"a": StatusActive})
	}))
	defer srv.Close()

	if _, err := New(srv.URL, "inner-key").Resolve(context.Background(), []string{"a"}); err != nil {
		t.Fatalf("Resolve: %v", err)
	}
	if seen != "inner-key" {
		t.Fatalf("the endpoint saw key %q", seen)
	}
}

// A ref Dify left out is unanswered, not unknown. Treating the gap as "no
// Binding" is the one mistake here that deletes a live user Home, so the whole
// answer is rejected instead.
func TestResolveRejectsAnAnswerWithGaps(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		writeBindings(t, w, map[string]Status{"a": StatusActive})
	}))
	defer srv.Close()

	_, err := New(srv.URL, "k").Resolve(context.Background(), []string{"a", "b"})
	if err == nil || !strings.Contains(err.Error(), "omitted") {
		t.Fatalf("want a gap to be rejected, got %v", err)
	}
}

func TestResolveRejectsAnUnrecognisedStatus(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		writeBindings(t, w, map[string]Status{"a": Status("probably-gone")})
	}))
	defer srv.Close()

	if _, err := New(srv.URL, "k").Resolve(context.Background(), []string{"a"}); err == nil {
		t.Fatal("an unrecognised status must not be acted on")
	}
}

func TestResolveFailsOnAnErrorStatus(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusUnauthorized)
		_, _ = io.WriteString(w, "nope")
	}))
	defer srv.Close()

	if _, err := New(srv.URL, "k").Resolve(context.Background(), []string{"a"}); err == nil {
		t.Fatal("a 401 must not be read as an empty answer")
	}
}

func TestResolveFailsWhenTheBodyCarriesNoBindings(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		_, _ = io.WriteString(w, `{"ok":true}`)
	}))
	defer srv.Close()

	if _, err := New(srv.URL, "k").Resolve(context.Background(), []string{"a"}); err == nil {
		t.Fatal("a response with no bindings map must not be acted on")
	}
}

// Hundreds of sandboxes must not become one unbounded query.
func TestResolveBatchesLargeRequests(t *testing.T) {
	calls := 0
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls++
		var req resolveRequest
		_ = json.NewDecoder(r.Body).Decode(&req)
		if len(req.Refs) > maxRefsPerCall {
			t.Errorf("batch of %d exceeds the cap", len(req.Refs))
		}
		out := map[string]Status{}
		for _, ref := range req.Refs {
			out[ref] = StatusActive
		}
		writeBindings(t, w, out)
	}))
	defer srv.Close()

	refs := make([]string, maxRefsPerCall*2+1)
	for i := range refs {
		refs[i] = "sandbox-" + strings.Repeat("x", i%5) + itoa(i)
	}
	got, err := New(srv.URL, "k").Resolve(context.Background(), refs)
	if err != nil {
		t.Fatalf("Resolve: %v", err)
	}
	if len(got) != len(refs) {
		t.Fatalf("want %d answers, got %d", len(refs), len(got))
	}
	if calls != 3 {
		t.Fatalf("want 3 batches, got %d", calls)
	}
}

func TestDisabledClientRefusesToResolve(t *testing.T) {
	c := New("", "")
	if c.Enabled() {
		t.Fatal("a client with no URL must report itself disabled")
	}
	if _, err := c.Resolve(context.Background(), []string{"a"}); err == nil {
		t.Fatal("a disabled client must not pretend to answer")
	}
}

func TestOnlyDisownedStatusesAreReclaimable(t *testing.T) {
	if StatusActive.Reclaimable() {
		t.Fatal("an active Binding must never be reclaimable")
	}
	if !StatusRetired.Reclaimable() || !StatusUnknown.Reclaimable() {
		t.Fatal("retired and unknown are what the gateway acts on")
	}
}

func writeBindings(t *testing.T, w http.ResponseWriter, bindings map[string]Status) {
	t.Helper()
	w.Header().Set("Content-Type", "application/json")
	if err := json.NewEncoder(w).Encode(resolveResponse{Bindings: bindings}); err != nil {
		t.Errorf("encode response: %v", err)
	}
}

func itoa(n int) string {
	if n == 0 {
		return "0"
	}
	var buf []byte
	for n > 0 {
		buf = append([]byte{byte('0' + n%10)}, buf...)
		n /= 10
	}
	return string(buf)
}
