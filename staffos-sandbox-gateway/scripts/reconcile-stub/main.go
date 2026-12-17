// Command reconcile-stub stands in for Dify's reverse confirmation endpoint
// during the smoke test.
//
// It is not part of the gateway. The smoke test needs something on the sandbox
// network that answers "this sandbox is retired" so the reclaim path can be
// exercised against a real daemon, and a static file server cannot do that:
// the gateway rejects any answer that does not name every ref it asked about.
//
// The verdict is fixed by RECONCILE_STUB_STATUS (default "retired").
package main

import (
	"encoding/json"
	"log"
	"net/http"
	"os"
)

func main() {
	status := os.Getenv("RECONCILE_STUB_STATUS")
	if status == "" {
		status = "retired"
	}
	addr := os.Getenv("RECONCILE_STUB_LISTEN")
	if addr == "" {
		addr = ":8099"
	}

	http.HandleFunc("POST /resolve", func(w http.ResponseWriter, r *http.Request) {
		var req struct {
			Refs []string `json:"refs"`
		}
		if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
			http.Error(w, err.Error(), http.StatusBadRequest)
			return
		}
		bindings := make(map[string]string, len(req.Refs))
		for _, ref := range req.Refs {
			bindings[ref] = status
		}
		log.Printf("resolve %d refs as %q", len(req.Refs), status)
		w.Header().Set("Content-Type", "application/json")
		if err := json.NewEncoder(w).Encode(map[string]any{"bindings": bindings}); err != nil {
			log.Printf("encode: %v", err)
		}
	})

	log.Printf("reconcile stub listening on %s, answering %q", addr, status)
	if err := http.ListenAndServe(addr, nil); err != nil { //nolint:gosec
		log.Fatal(err)
	}
}
