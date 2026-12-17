// Command gateway serves the Enterprise Gateway contract for dify-agent,
// backing each Agent Binding with its own Docker container.
package main

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"net"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"

	"github.com/staff-os/staffos-agent-studio/staffos-sandbox-gateway/internal/config"
	"github.com/staff-os/staffos-agent-studio/staffos-sandbox-gateway/internal/dockerapi"
	"github.com/staff-os/staffos-agent-studio/staffos-sandbox-gateway/internal/gateway"
	"github.com/staff-os/staffos-agent-studio/staffos-sandbox-gateway/internal/reconcile"
	"github.com/staff-os/staffos-agent-studio/staffos-sandbox-gateway/internal/sandbox"
	"github.com/staff-os/staffos-agent-studio/staffos-sandbox-gateway/internal/snapstore"
)

func main() {
	log := slog.New(slog.NewJSONHandler(os.Stderr, &slog.HandlerOptions{Level: slog.LevelInfo}))
	slog.SetDefault(log)

	if err := run(log); err != nil {
		log.Error("gateway exited", "error", err)
		os.Exit(1)
	}
}

func run(log *slog.Logger) error {
	cfg, err := config.Load()
	if err != nil {
		return err
	}

	docker, err := dockerapi.New(cfg.DockerHost)
	if err != nil {
		return err
	}

	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()

	pingCtx, cancel := context.WithTimeout(ctx, 10*time.Second)
	err = docker.Ping(pingCtx)
	cancel()
	if err != nil {
		return errors.Join(errors.New("cannot reach the Docker daemon"), err)
	}

	mgr := sandbox.New(docker, cfg, sandbox.HTTPReadyProbe(), log)
	if cfg.StateFile != "" {
		mgr = mgr.WithStore(sandbox.FileStore{Path: cfg.StateFile})
	}
	if cfg.SnapshotEnabled {
		// Fail at startup rather than on the first capture: a snapshot
		// directory that cannot be written is a deployment mistake, and one
		// that would otherwise only surface as a failed Binding archive.
		if err := os.MkdirAll(cfg.SnapshotDir, 0o750); err != nil {
			return fmt.Errorf("snapshot directory %s: %w", cfg.SnapshotDir, err)
		}
		mgr = mgr.WithSnapshots(snapstore.FileStore{Root: cfg.SnapshotDir})
	}
	if cfg.ReconcileURL != "" {
		mgr = mgr.WithReconciler(reconcile.New(cfg.ReconcileURL, cfg.ReconcileToken))
	}

	// Fail loudly now rather than on every create. A missing network is a
	// deployment mistake, and one that is invisible from the health check.
	netCtx, cancel := context.WithTimeout(ctx, 15*time.Second)
	err = mgr.VerifyNetworks(netCtx)
	cancel()
	if err != nil {
		return err
	}

	// Make sure the image exists before any Binding asks for a sandbox: the
	// Engine API does not pull implicitly, so without this every create on a
	// fresh host fails with "no such image".
	pullCtx, cancel := context.WithTimeout(ctx, 15*time.Minute)
	err = mgr.EnsureImage(pullCtx)
	cancel()
	if err != nil {
		return err
	}

	// Re-adopt sandboxes that outlived a previous gateway process. Without
	// this their containers keep running with nothing able to route to them.
	adoptCtx, cancel := context.WithTimeout(ctx, 30*time.Second)
	adopted, err := mgr.Adopt(adoptCtx)
	cancel()
	if err != nil {
		return err
	}
	log.Info("gateway starting",
		"listen", cfg.Listen,
		"image", cfg.SandboxImage,
		"network", cfg.Network,
		"adopted", adopted,
		"stateFile", cfg.StateFile,
		"capacity", cfg.MaxSandboxes,
		"warmPool", cfg.PoolSize,
		"snapshots", cfg.SnapshotEnabled,
		"reconcile", cfg.ReconcileURL != "",
		"reclaim", mgr.ReclaimEnabled(),
	)
	if cfg.Reclaim && !mgr.ReclaimEnabled() {
		// Configuration validation already rejects reclaim without a URL, so
		// reaching here means the reconciler refused itself. Saying so beats
		// silently degrading to report-only.
		log.Warn("reclaiming was requested but no usable reverse channel to Dify was built")
	}

	go mgr.RunSweeper(ctx)
	go mgr.RunOrphanScanner(ctx)
	// Fills once immediately, so a gateway that has just restarted is warm
	// before the first request rather than after it. Inert when PoolSize is 0.
	go mgr.RunPoolFiller(ctx)

	srv := &http.Server{
		Addr:    cfg.Listen,
		Handler: gateway.New(mgr, cfg, log).Handler(),
		// No WriteTimeout: /v1/jobs/{id}/wait is a long poll and the sandbox,
		// not the gateway, decides how long it may take.
		ReadHeaderTimeout: 15 * time.Second,
		BaseContext:       func(net.Listener) context.Context { return context.Background() },
	}

	errCh := make(chan error, 1)
	go func() {
		if err := srv.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
			errCh <- err
		}
	}()

	select {
	case err := <-errCh:
		return err
	case <-ctx.Done():
		log.Info("shutting down")
		// Last write wins over the periodic one: without it the final sweep
		// interval of activity is lost and idle clocks come back stale.
		mgr.Persist()
		shutdownCtx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
		defer cancel()
		// Sandboxes deliberately outlive the gateway: they belong to Bindings
		// that Dify still owns, and Adopt picks them back up on restart.
		return srv.Shutdown(shutdownCtx)
	}
}
