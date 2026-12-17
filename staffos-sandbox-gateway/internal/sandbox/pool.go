package sandbox

import (
	"context"
	"errors"
	"time"
)

// The warm pool: sandboxes built before anybody asks for one.
//
// Creating a sandbox means creating two volumes, creating and starting a
// container, attaching a second network and then polling shellctl until it
// answers. That is seconds, and it is paid at the moment a caller is waiting
// on their first tool call. The pool moves that cost off the request path:
// claiming a warm sandbox is a map lookup and a label's worth of bookkeeping.
//
// Three properties keep this from being a source of surprises.
//
// **A pooled sandbox is an ordinary sandbox that nobody owns yet.** It lives in
// the same table, counts against the same capacity, is adopted by the same code
// on restart and is destroyed by the same code. What differs is a single flag,
// which excludes it from the two sweeps that would otherwise read "idle and
// attached to nothing" as a fault.
//
// **Only a default create may claim one.** A request that wants a Home restored
// from a snapshot, or a container built from a different image or with different
// limits, gets a purpose-built sandbox -- a pooled one is the wrong shape and
// pretending otherwise would hand somebody an environment they did not ask for.
//
// **Refilling yields to real work.** The pool is an optimisation; a create that
// would otherwise succeed must never fail because the refiller took the last
// slot. The refiller stops at the first capacity error and waits for the next
// tick, by which time a destroy may have freed room.

// claimPooled hands out a warm sandbox, or nil when none is eligible.
//
// Eligibility is deliberately strict -- see the file comment. The tenant is
// written under the manager's lock so two concurrent creates cannot be handed
// the same sandbox.
func (m *Manager) claimPooled(tenantID, homeSnapshotRef string, spec Spec) *Sandbox {
	if homeSnapshotRef != "" || spec != (Spec{}) || tenantID == "" {
		return nil
	}

	m.mu.Lock()
	defer m.mu.Unlock()
	for _, sb := range m.boxes {
		sb.mu.Lock()
		// StateRunning only: a pooled sandbox that somehow ended up paused or
		// stopped is no faster than building a new one, and handing it out
		// would make the claim path's "already answering" promise a lie.
		if !sb.pooled || sb.state != StateRunning {
			sb.mu.Unlock()
			continue
		}
		sb.pooled = false
		sb.TenantID = tenantID
		sb.lastSeen = m.now()
		sb.mu.Unlock()
		return sb
	}
	return nil
}

// PooledCount reports how many warm sandboxes are waiting to be claimed.
func (m *Manager) PooledCount() int {
	m.mu.RLock()
	defer m.mu.RUnlock()
	n := 0
	for _, sb := range m.boxes {
		if sb.Pooled() {
			n++
		}
	}
	return n
}

// Refill tops the pool back up to the configured size, one sandbox at a time.
//
// Returns how many were added. Stops early on any error: a capacity error means
// the host is full and the pool must yield, and any other error will still be
// there on the next tick, so hammering it only fills the log.
func (m *Manager) Refill(ctx context.Context) int {
	want := m.cfg.PoolSize
	if want <= 0 {
		return 0
	}

	added := 0
	for m.PooledCount() < want {
		if ctx.Err() != nil {
			return added
		}
		sb, err := m.create(ctx, "", "", Spec{}, true)
		if err != nil {
			if errors.Is(err, ErrCapacity) {
				m.log.Debug("warm pool paused: the host is at capacity",
					"pooled", m.PooledCount(), "target", want)
			} else {
				m.log.Warn("could not add a sandbox to the warm pool", "error", err)
			}
			return added
		}
		m.log.Info("added a sandbox to the warm pool", "sandbox", sb.ID)
		added++
	}
	return added
}

// RunPoolFiller keeps the pool topped up until the context is cancelled.
//
// Runs on the sweeper's own interval rather than a dedicated one: both are
// background maintenance, and a second knob to tune would be a second thing to
// get wrong. It fills once at startup so a gateway that has just been restarted
// is warm before the first request rather than after it.
func (m *Manager) RunPoolFiller(ctx context.Context) {
	if m.cfg.PoolSize <= 0 {
		return
	}
	interval := m.cfg.SweepMin
	if interval <= 0 {
		interval = 30 * time.Second
	}

	_ = m.Refill(ctx)
	ticker := time.NewTicker(interval)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
			_ = m.Refill(ctx)
		}
	}
}
