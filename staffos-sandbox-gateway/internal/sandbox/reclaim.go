package sandbox

import (
	"context"
	"fmt"
	"time"

	"github.com/staff-os/staffos-agent-studio/staffos-sandbox-gateway/internal/reconcile"
)

// Reconciler answers whether a sandbox still belongs to a live Binding.
type Reconciler interface {
	Enabled() bool
	Resolve(ctx context.Context, refs []string) (map[string]reconcile.Status, error)
}

// WithReconciler attaches the reverse confirmation channel to Dify. Without
// one the orphan scan stays a report and nothing is ever reclaimed.
func (m *Manager) WithReconciler(r Reconciler) *Manager {
	if r != nil && r.Enabled() {
		m.reconciler = r
	}
	return m
}

// ReclaimDecision records what reconciliation concluded about one candidate.
type ReclaimDecision struct {
	SandboxID   string           `json:"sandboxId"`
	ContainerID string           `json:"containerId"`
	TenantID    string           `json:"tenantId,omitempty"`
	Reason      OrphanReason     `json:"reason"`
	IdleFor     string           `json:"idleFor,omitempty"`
	Status      reconcile.Status `json:"difyStatus"`
	Reclaimed   bool             `json:"reclaimed"`
	Error       string           `json:"error,omitempty"`
}

// Reclaim destroys sandboxes Dify has confirmed it no longer owns.
//
// Three guards stand between a quiet sandbox and deletion, and all three must
// agree:
//
//  1. it is already on the orphan report, so it has been untouched for at
//     least OrphanAfter (a week by default) or has no id label at all;
//  2. Dify was asked and answered for that exact id;
//  3. the answer disowned it — retired, or no Binding row at all.
//
// Anything else keeps the sandbox. A failed or partial reconcile reclaims
// nothing: the cost of keeping a dead container is disk, and the cost of
// deleting a live one is a user's files.
//
// dryRun runs every step except the destroy, which is what the operator
// endpoint uses to show what reclaiming would do.
func (m *Manager) Reclaim(ctx context.Context, dryRun bool) ([]ReclaimDecision, error) {
	if m.reconciler == nil {
		return nil, ErrReconcileUnavailable
	}
	orphans, err := m.ScanOrphans(ctx)
	if err != nil {
		return nil, err
	}

	candidates := make([]Orphan, 0, len(orphans))
	refs := make([]string, 0, len(orphans))
	for _, o := range orphans {
		// A container with no id label cannot be asked about, so it can never
		// be confirmed dead. It stays on the report for a human.
		if o.SandboxID == "" {
			continue
		}
		candidates = append(candidates, o)
		refs = append(refs, o.SandboxID)
	}
	if len(refs) == 0 {
		return nil, nil
	}

	statuses, err := m.reconciler.Resolve(ctx, refs)
	if err != nil {
		return nil, fmt.Errorf("reconcile with Dify: %w", err)
	}

	decisions := make([]ReclaimDecision, 0, len(candidates))
	for _, o := range candidates {
		status := statuses[o.SandboxID]
		d := ReclaimDecision{
			SandboxID:   o.SandboxID,
			ContainerID: o.ContainerID,
			TenantID:    o.TenantID,
			Reason:      o.Reason,
			IdleFor:     o.IdleFor,
			Status:      status,
		}
		if !status.Reclaimable() {
			decisions = append(decisions, d)
			continue
		}
		if dryRun {
			decisions = append(decisions, d)
			continue
		}
		if err := m.Destroy(ctx, o.SandboxID); err != nil {
			d.Error = err.Error()
			m.log.Warn("failed to reclaim sandbox Dify disowned",
				"sandbox", o.SandboxID, "status", string(status), "error", err)
		} else {
			d.Reclaimed = true
			m.log.Info("reclaimed sandbox Dify no longer owns",
				"sandbox", o.SandboxID,
				"tenant", o.TenantID,
				"status", string(status),
				"reason", string(o.Reason),
				"idleFor", o.IdleFor,
			)
		}
		decisions = append(decisions, d)
	}
	return decisions, nil
}

// ReclaimEnabled reports whether the scanner will act on its own findings.
func (m *Manager) ReclaimEnabled() bool {
	return m.reconciler != nil && m.cfg.Reclaim
}

// runReclaim is the scanner's automatic pass. It is deliberately quiet when
// nothing is reclaimable, since that is the normal state.
func (m *Manager) runReclaim(ctx context.Context) {
	decisions, err := m.Reclaim(ctx, false)
	if err != nil {
		// Keeping everything is the safe outcome, so this is a warning and the
		// scan simply runs again next interval.
		m.log.Warn("could not reconcile abandoned sandboxes; nothing was reclaimed", "error", err)
		return
	}
	reclaimed, kept := 0, 0
	for _, d := range decisions {
		if d.Reclaimed {
			reclaimed++
		} else {
			kept++
		}
	}
	if reclaimed > 0 {
		m.log.Info("reclaim pass finished", "reclaimed", reclaimed, "kept", kept)
	}
}

// reclaimTimeout bounds one automatic pass so a hung Dify cannot keep the
// scanner goroutine busy until the next tick.
const reclaimTimeout = 5 * time.Minute
