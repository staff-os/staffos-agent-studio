package sandbox

import (
	"context"
	"fmt"
	"sort"
	"time"
)

// OrphanReason says why a container was flagged.
type OrphanReason string

const (
	// ReasonUnadopted: the container carries our owner label but is not in the
	// table. Adoption skipped it (inspect failed, or it had no id label), or it
	// was created by a gateway whose state is long gone.
	ReasonUnadopted OrphanReason = "unadopted"

	// ReasonIdle: a known sandbox nobody has touched for longer than the orphan
	// threshold. Most likely Dify deleted the Binding while this gateway could
	// not be reached, so destroy_binding never arrived.
	ReasonIdle OrphanReason = "idle"
)

// Orphan is one container that looks abandoned.
type Orphan struct {
	SandboxID   string       `json:"sandboxId"`
	ContainerID string       `json:"containerId"`
	TenantID    string       `json:"tenantId,omitempty"`
	State       string       `json:"state"`
	Reason      OrphanReason `json:"reason"`
	LastSeen    *time.Time   `json:"lastSeen,omitempty"`
	IdleFor     string       `json:"idleFor,omitempty"`

	// idle is kept for ordering only; the JSON form carries IdleFor.
	idle time.Duration
}

// ScanOrphans reports containers that look abandoned. It never deletes
// anything.
//
// Deleting on this signal would be wrong today: "nobody touched it" is the only
// evidence the gateway has, and it cannot distinguish a Binding Dify forgot to
// destroy from one whose user is simply on holiday. Dify owns that answer, and
// the gateway has no way to ask. So this produces a list for an operator to act
// on, and the decision stays with a person. See design §11.
func (m *Manager) ScanOrphans(ctx context.Context) ([]Orphan, error) {
	// The owner label is the only thing keeping this off other people's
	// containers. Never widen it.
	found, err := m.docker.ListContainers(ctx, OwnerSelector)
	if err != nil {
		return nil, fmt.Errorf("list owned containers: %w", err)
	}

	now := m.now()
	var orphans []Orphan
	for _, summary := range found {
		id := summary.Labels[IDLabel]

		m.mu.RLock()
		sb, known := m.boxes[id]
		m.mu.RUnlock()

		if id == "" || !known {
			orphans = append(orphans, Orphan{
				SandboxID:   id,
				ContainerID: summary.ID,
				TenantID:    summary.Labels[TenantLabel],
				State:       summary.State,
				Reason:      ReasonUnadopted,
			})
			continue
		}

		// A pooled sandbox is unattached and idle on purpose -- that is what the
		// pool IS. Reporting it would fill the operator's list with the thing
		// they asked for, and the reclaim pass would ask Dify about a sandbox no
		// Binding has ever named and be told, correctly, that it is unknown.
		if sb.Pooled() {
			continue
		}

		if m.cfg.OrphanAfter <= 0 {
			continue
		}
		state, _, lastSeen := sb.Snapshot()
		idle := now.Sub(lastSeen)
		if idle < m.cfg.OrphanAfter {
			continue
		}
		seen := lastSeen
		orphans = append(orphans, Orphan{
			SandboxID:   id,
			ContainerID: summary.ID,
			TenantID:    sb.TenantID,
			State:       string(state),
			Reason:      ReasonIdle,
			LastSeen:    &seen,
			IdleFor:     idle.Round(time.Minute).String(),
			idle:        idle,
		})
	}

	sort.Slice(orphans, func(i, j int) bool {
		if orphans[i].idle != orphans[j].idle {
			return orphans[i].idle > orphans[j].idle
		}
		return orphans[i].SandboxID < orphans[j].SandboxID
	})
	return orphans, nil
}

// RunOrphanScanner logs an orphan report on a slow interval.
func (m *Manager) RunOrphanScanner(ctx context.Context) {
	if m.cfg.OrphanScanInterval <= 0 {
		return
	}
	ticker := time.NewTicker(m.cfg.OrphanScanInterval)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
			m.reportOrphans(ctx)
			if m.ReclaimEnabled() {
				passCtx, cancel := context.WithTimeout(ctx, reclaimTimeout)
				m.runReclaim(passCtx)
				cancel()
			}
		}
	}
}

func (m *Manager) reportOrphans(ctx context.Context) {
	orphans, err := m.ScanOrphans(ctx)
	if err != nil {
		m.log.Warn("orphan scan failed", "error", err)
		return
	}
	if len(orphans) == 0 {
		return
	}
	hint := "review and remove them by hand"
	if m.ReclaimEnabled() {
		hint = "reconciling with Dify; only sandboxes it disowns will be removed"
	}
	m.log.Warn("sandboxes look abandoned; "+hint,
		"count", len(orphans),
		"list", "GET /v1/orphans",
		"hint", "docker ps -a --filter label="+OwnerSelector,
	)
	for _, o := range orphans {
		m.log.Warn("abandoned sandbox",
			"sandbox", o.SandboxID,
			"container", o.ContainerID,
			"tenant", o.TenantID,
			"state", o.State,
			"reason", string(o.Reason),
			"idleFor", o.IdleFor,
		)
	}
}
