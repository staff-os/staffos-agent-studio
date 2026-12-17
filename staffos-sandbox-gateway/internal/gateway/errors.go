package gateway

import (
	"encoding/json"
	"log/slog"
	"net/http"
)

// errorBody is the shape upstream's _GatewayStatusError decodes: it reads
// "reason" and "message" and falls back to the raw text for anything else.
type errorBody struct {
	Reason  string `json:"reason"`
	Message string `json:"message"`
}

// Reasons the gateway emits. Only sandboxNotFound carries the "confirmed
// gone" meaning; everything else must stay clear of the words upstream's
// _is_missing_sandbox matches ("not_found", "sandbox_expired",
// "sandbox_not_found"), or a transient failure gets read as data loss.
const (
	reasonBadRequest      = "invalid_request"
	reasonUnauthorized    = "unauthorized"
	reasonSandboxNotFound = "sandbox_not_found"
	reasonUnavailable     = "sandbox_unavailable"
	reasonCapacity        = "capacity_reached"
	reasonSnapshot        = "home_snapshot_unsupported"
	reasonInternal        = "internal_error"

	// Snapshot failures get their own reasons so a log tells "this deployment
	// does not do snapshots" apart from "this one capture failed". None of them
	// may be spelled as one of the three codes above, and none may be returned
	// from the proxy path.
	reasonSnapshotMissing  = "home_snapshot_missing"
	reasonSnapshotBusy     = "home_snapshot_busy"
	reasonSnapshotTooLarge = "home_snapshot_too_large"

	reasonReconcile = "reconcile_unavailable"

	// A create whose optional spec asked for something this deployment does not
	// offer -- an unregistered image, a limit outside the accepted range. Its
	// own reason rather than invalid_request so a log distinguishes "the caller
	// sent nonsense" from "the caller asked for a thing we do not have".
	reasonSpecRejected = "sandbox_spec_rejected"
)

func writeError(w http.ResponseWriter, status int, reason, message string) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	if err := json.NewEncoder(w).Encode(errorBody{Reason: reason, Message: message}); err != nil {
		slog.Default().Warn("failed to write error body", "error", err)
	}
}

func writeJSON(w http.ResponseWriter, status int, payload any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	if err := json.NewEncoder(w).Encode(payload); err != nil {
		slog.Default().Warn("failed to write response body", "error", err)
	}
}
