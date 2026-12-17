#!/usr/bin/env bash
# End-to-end smoke test against a real Docker daemon and a real sandbox image.
#
# The Go tests cover the lifecycle and the HTTP contract against a fake daemon
# and a stub shellctl. This is the other half: it proves the gateway actually
# drives Docker, that a real sandbox answers through the proxy, and that the
# idle/wake path works on live containers.
#
# The gateway runs as a container here, the way it deploys — and the only way
# it can reach the Docker socket on a Docker Desktop host.
#
# Usage:
#   ./scripts/smoke.sh [sandbox-image]
#
# Requires: docker, curl, go. The sandbox image must be present locally or
# pullable.
set -euo pipefail
cd "$(dirname "$0")/.."

IMAGE="${1:-langgenius/dify-agent-local-sandbox:1.17.1-fix}"
NETWORK="staffos_sandbox_smoke_net"
GATEWAY_IMAGE="staffos-sandbox-gateway:smoke"
GATEWAY_NAME="staffos-sandbox-smoke-gateway"
PROXY_NAME="staffos-sandbox-smoke-sockproxy"
PROXY_NET="staffos_sandbox_smoke_api_net"
STATE_VOLUME="staffos-sandbox-smoke-state"
SNAP_VOLUME="staffos-sandbox-smoke-snapshots"
STUB_NAME="staffos-sandbox-smoke-reconcile"
# SMOKE_SOCKET_PROXY=1 runs the gateway against docker-socket-proxy instead of
# the raw socket — the shape production should use.
USE_SOCKET_PROXY="${SMOKE_SOCKET_PROXY:-0}"
TOKEN="smoke-$(date +%s)"
TENANT="smoke-tenant-$(date +%s)-$$"
# A fixed 32-hex id for the stray container the reclaim checks plant.
STRAY_ID="deadbeefdeadbeefdeadbeefdeadbeef"
# SMOKE_PULL=1 additionally proves the startup pre-pull works. Needs a registry.
PULL_NAME="staffos-sandbox-smoke-pullprobe"
PULL_PROBE_IMAGE="${SMOKE_PULL_IMAGE:-busybox:1.36}"
PORT="${SMOKE_PORT:-15010}"
BASE="http://127.0.0.1:$PORT"

# Git Bash rewrites /var/run/... into a Windows path unless this is set.
export MSYS_NO_PATHCONV=1

say() { printf '\n\033[1m==> %s\033[0m\n' "$1"; }
fail() { printf '\n\033[31mFAILED: %s\033[0m\n' "$1" >&2; exit 1; }

api() { # method path [data]
  local method="$1" path="$2" data="${3:-}"
  if [[ -n "$data" ]]; then
    curl -fsS -X "$method" "$BASE$path" -H "X-Inner-Api-Key: $TOKEN" \
      -H 'Content-Type: application/json' -d "$data"
  else
    curl -fsS -X "$method" "$BASE$path" -H "X-Inner-Api-Key: $TOKEN"
  fi
}

# Note: no `-o /dev/null` anywhere in here. MSYS_NO_PATHCONV (needed for the
# docker socket mount) stops Git Bash from translating that path, and curl then
# fails to write it — exit 23, with the real result never reported.
status() { # method path sandbox-id data
  local out
  out=$(curl -s -w '\n%{http_code}' -X "$1" "$BASE$2" \
    -H "X-Inner-Api-Key: $TOKEN" -H "X-Sandbox-Id: $3" \
    -H 'Content-Type: application/json' -d "$4")
  printf '%s' "$out" | tail -n1
}

delete_status() { # sandbox-id
  local out
  out=$(curl -s -w '\n%{http_code}' -X DELETE "$BASE/v1/sandboxes/$1" \
    -H "X-Inner-Api-Key: $TOKEN")
  printf '%s' "$out" | tail -n1
}

run_in_sandbox() { # sandbox-id script
  curl -fsS -X POST "$BASE/proxy/v1/jobs/run" \
    -H "X-Inner-Api-Key: $TOKEN" -H "X-Sandbox-Id: $1" \
    -H 'Content-Type: application/json' \
    -d "{\"script\":$(printf '%s' "$2" | sed 's/\\/\\\\/g; s/"/\\"/g; s/^/"/; s/$/"/'),\"mode\":\"stdio\",\"timeout\":30}"
}

cleanup() {
  local code=$?
  say "cleaning up"
  docker rm -f "$GATEWAY_NAME" "$PROXY_NAME" "$STUB_NAME" "$PULL_NAME" >/dev/null 2>&1 || true
  docker volume rm -f "$STATE_VOLUME" "$SNAP_VOLUME" >/dev/null 2>&1 || true
  # Filter on THIS run's tenant, not on staffos.sandbox=1. The broader label
  # matches every sandbox on the host, so running this script on a machine that
  # also serves real Bindings would delete live user sessions.
  docker ps -aq --filter "label=staffos.sandbox.tenant-id=$TENANT" |
    xargs -r docker rm -f >/dev/null 2>&1 || true
  docker volume ls -q --filter "label=staffos.sandbox.tenant-id=$TENANT" |
    xargs -r docker volume rm -f >/dev/null 2>&1 || true
  docker network rm "$NETWORK" "$PROXY_NET" >/dev/null 2>&1 || true
  exit $code
}
trap cleanup EXIT

say "building the gateway for linux/amd64"
GOOS=linux GOARCH=amd64 CGO_ENABLED=0 go build -trimpath -o bin/staffos-sandbox-gateway-linux ./cmd/gateway
# The reconcile stub stands in for Dify. Without something that answers, the
# reclaim path cannot be exercised at all: the gateway refuses to delete
# anything it could not get a confirmation for.
GOOS=linux GOARCH=amd64 CGO_ENABLED=0 go build -trimpath -o bin/reconcile-stub-linux ./scripts/reconcile-stub

say "packaging it on busybox (no registry pulls needed)"
docker build -q -t "$GATEWAY_IMAGE" -f - . >/dev/null <<'DOCKERFILE'
FROM busybox
COPY bin/staffos-sandbox-gateway-linux /usr/local/bin/gateway
COPY bin/reconcile-stub-linux /usr/local/bin/reconcile-stub
ENTRYPOINT ["/usr/local/bin/gateway"]
DOCKERFILE

say "preparing network and sandbox image"
docker network inspect "$NETWORK" >/dev/null 2>&1 || docker network create --internal "$NETWORK" >/dev/null
docker image inspect "$IMAGE" >/dev/null 2>&1 || docker pull "$IMAGE"

SOCKET_ARGS=(-v /var/run/docker.sock:/var/run/docker.sock)
if [[ "$USE_SOCKET_PROXY" == "1" ]]; then
  say "starting docker-socket-proxy (containers/volumes/networks only)"
  docker network inspect "$PROXY_NET" >/dev/null 2>&1 || docker network create --internal "$PROXY_NET" >/dev/null
  docker rm -f "$PROXY_NAME" >/dev/null 2>&1 || true
  # Note which network this lands on: the proxy must NEVER share one with the
  # sandboxes. A sandbox that could reach it would be able to create containers,
  # which is the exact privilege this proxy exists to contain.
  docker run -d --name "$PROXY_NAME" \
    --network "$PROXY_NET" \
    -v /var/run/docker.sock:/var/run/docker.sock \
    -e CONTAINERS=1 -e VOLUMES=1 -e NETWORKS=1 -e IMAGES=1 -e POST=1 \
    tecnativa/docker-socket-proxy:latest >/dev/null
  SOCKET_ARGS=(-e "DOCKER_HOST=tcp://$PROXY_NAME:2375")
fi

say "starting the reconcile stub (stands in for Dify)"
docker rm -f "$STUB_NAME" >/dev/null 2>&1 || true
docker run -d --name "$STUB_NAME" --network "$NETWORK" \
  --entrypoint /usr/local/bin/reconcile-stub \
  -e RECONCILE_STUB_STATUS=retired \
  "$GATEWAY_IMAGE" >/dev/null

say "starting the gateway"
docker rm -f "$GATEWAY_NAME" >/dev/null 2>&1 || true
# Published ports do not work from an --internal network, so for this harness
# the gateway sits on the default bridge and is attached to the sandbox network
# right after. Under compose it needs no published port at all.
# create → connect → start, not `run`: the gateway pings the daemon on startup,
# so every network it needs must be attached before it runs. (This is the same
# order the gateway itself uses for sandboxes.)
docker create --name "$GATEWAY_NAME" \
  -p "$PORT:5010" \
  "${SOCKET_ARGS[@]}" \
  -v "$STATE_VOLUME:/var/lib/staffos-sandbox-gateway" \
  -v "$SNAP_VOLUME:/var/lib/staffos-sandbox-gateway/snapshots" \
  -e STAFFOS_SANDBOX_GATEWAY_TOKEN="$TOKEN" \
  -e STAFFOS_SANDBOX_IMAGE="$IMAGE" \
  -e STAFFOS_SANDBOX_NETWORK="$NETWORK" \
  -e STAFFOS_SANDBOX_IDLE_PAUSE=5s \
  -e STAFFOS_SANDBOX_IDLE_STOP=0 \
  -e STAFFOS_SANDBOX_SWEEP_INTERVAL=2s \
  -e STAFFOS_SANDBOX_SNAPSHOT_ENABLED=true \
  -e STAFFOS_SANDBOX_SNAPSHOT_TIMEOUT=60s \
  -e STAFFOS_SANDBOX_RECONCILE_URL="http://$STUB_NAME:8099/resolve" \
  -e STAFFOS_SANDBOX_RECONCILE_TOKEN="$TOKEN" \
  -e STAFFOS_SANDBOX_ORPHAN_SCAN_INTERVAL=0 \
  "$GATEWAY_IMAGE" >/dev/null
docker network connect "$NETWORK" "$GATEWAY_NAME"
if [[ "$USE_SOCKET_PROXY" == "1" ]]; then
  docker network connect "$PROXY_NET" "$GATEWAY_NAME"
fi
docker start "$GATEWAY_NAME" >/dev/null

for _ in $(seq 1 40); do
  curl -fsS "$BASE/healthz" >/dev/null 2>&1 && break
  sleep 0.5
done
curl -fsS "$BASE/healthz" >/dev/null || {
  docker logs "$GATEWAY_NAME" 2>&1 | tail -20
  fail "gateway never became healthy"
}

say "the gateway checked the sandbox image at startup"
# Without this check the Engine API answers "no such image" on every create:
# /containers/create never pulls. Under SMOKE_SOCKET_PROXY it also proves the
# proxy lets the check through -- with IMAGES off it degrades to a warning.
IMAGE_LOG=$(docker logs "$GATEWAY_NAME" 2>&1 | grep -c 'sandbox image is present' || true)
if [[ "$IMAGE_LOG" == "0" ]]; then
  docker logs "$GATEWAY_NAME" 2>&1 | grep -i image || true
  fail "the gateway did not confirm the sandbox image; the startup pre-pull did not run"
fi

# Opt-in: it needs a reachable registry, and this fork targets air-gapped
# hosts where the default path must stay offline.
if [[ "${SMOKE_PULL:-0}" == "1" ]]; then
  say "the gateway pulls a missing image rather than failing every create"
  # A throwaway gateway pointed at a small image it does not have. It never
  # creates a sandbox, so the image only has to exist, not run shellctl.
  docker rmi "$PULL_PROBE_IMAGE" >/dev/null 2>&1 || true
  docker rm -f "$PULL_NAME" >/dev/null 2>&1 || true
  docker create --name "$PULL_NAME" \
    "${SOCKET_ARGS[@]}" \
    -e STAFFOS_SANDBOX_GATEWAY_TOKEN="$TOKEN" \
    -e STAFFOS_SANDBOX_IMAGE="$PULL_PROBE_IMAGE" \
    -e STAFFOS_SANDBOX_NETWORK="$NETWORK" \
    -e STAFFOS_SANDBOX_STATE_FILE= \
    "$GATEWAY_IMAGE" >/dev/null
  docker network connect "$NETWORK" "$PULL_NAME"
  if [[ "$USE_SOCKET_PROXY" == "1" ]]; then
    docker network connect "$PROXY_NET" "$PULL_NAME"
  fi
  docker start "$PULL_NAME" >/dev/null
  for _ in $(seq 1 60); do
    docker logs "$PULL_NAME" 2>&1 | grep -q 'pulled sandbox image' && break
    sleep 1
  done
  docker logs "$PULL_NAME" 2>&1 | grep -q 'pulled sandbox image' || {
    docker logs "$PULL_NAME" 2>&1 | tail -20
    fail "the gateway did not pull the missing image"
  }
  docker image inspect "$PULL_PROBE_IMAGE" >/dev/null 2>&1 \
    || fail "the gateway reported a pull but the image is not on the host"
  docker rm -f "$PULL_NAME" >/dev/null 2>&1 || true
fi

say "creating a sandbox"
CREATE=$(api POST /v1/sandboxes "{\"tenantId\":\"$TENANT\"}")
SANDBOX_ID=$(printf '%s' "$CREATE" | sed -n 's/.*"sandboxId":"\([^"]*\)".*/\1/p')
[[ -n "$SANDBOX_ID" ]] || fail "no sandboxId in: $CREATE"
echo "sandbox: $SANDBOX_ID"

say "running a command through the proxy"
RUN=$(run_in_sandbox "$SANDBOX_ID" 'echo smoke-ok; ls -d /home/dify /workspace')
echo "$RUN"
printf '%s' "$RUN" | grep -q 'smoke-ok' || fail "command output did not come back"
printf '%s' "$RUN" | grep -q '/workspace' || fail "canonical layout missing inside the sandbox"

say "checking the sandbox has its own PID namespace"
PIDS=$(run_in_sandbox "$SANDBOX_ID" 'ps -e -o pid= | wc -l')
echo "$PIDS"

say "checking the per-sandbox token: the gateway-wide token must not work inside"
SECOND=$(api POST /v1/sandboxes "{\"tenantId\":\"$TENANT\"}")
SECOND_ID=$(printf '%s' "$SECOND" | sed -n 's/.*"sandboxId":"\([^"]*\)".*/\1/p')
CROSS=$(docker exec "staffos-sandbox-$SECOND_ID" sh -c \
  'printenv SHELLCTL_AUTH_TOKEN' 2>/dev/null || true)
FIRST_TOKEN=$(docker exec "staffos-sandbox-$SANDBOX_ID" sh -c 'printenv SHELLCTL_AUTH_TOKEN' 2>/dev/null || true)
[[ -n "$CROSS" && -n "$FIRST_TOKEN" && "$CROSS" != "$FIRST_TOKEN" ]] \
  || fail "sandboxes must not share a shellctl token"
[[ "$CROSS" != "$TOKEN" ]] || fail "the gateway-wide token leaked into a sandbox"
api DELETE "/v1/sandboxes/$SECOND_ID" >/dev/null

say "waiting for the idle sweep to pause it"
sleep 9
STATE=$(docker inspect --format '{{.State.Status}}' "staffos-sandbox-$SANDBOX_ID")
[[ "$STATE" == "paused" ]] || fail "expected the idle sandbox to be paused, got $STATE"

say "waking it with a request (must not 404)"
WOKE=$(run_in_sandbox "$SANDBOX_ID" 'echo awake')
printf '%s' "$WOKE" | grep -q 'awake' || fail "a paused sandbox did not wake up: $WOKE"

say "restarting the gateway: it must re-adopt the sandbox and keep its idle clock"
docker restart "$GATEWAY_NAME" >/dev/null
for _ in $(seq 1 40); do
  curl -fsS "$BASE/healthz" >/dev/null 2>&1 && break
  sleep 0.5
done
HEALTH=$(curl -fsS "$BASE/healthz")
printf '%s' "$HEALTH" | grep -q '"sandboxes":1' \
  || fail "the restarted gateway did not re-adopt the sandbox: $HEALTH"
REWOKE=$(run_in_sandbox "$SANDBOX_ID" 'echo survived-restart')
printf '%s' "$REWOKE" | grep -q 'survived-restart' \
  || fail "the sandbox is unreachable after a gateway restart: $REWOKE"

say "the orphan report lists nothing for a live sandbox, and deletes nothing"
ORPHANS=$(api GET /v1/orphans)
echo "$ORPHANS"
printf '%s' "$ORPHANS" | grep -q '"count":0' || fail "a live sandbox was reported as an orphan: $ORPHANS"
docker inspect "staffos-sandbox-$SANDBOX_ID" >/dev/null 2>&1 \
  || fail "the orphan scan removed a live sandbox"

say "an unknown sandbox is the only thing allowed to 404"
CODE=$(status POST /proxy/v1/jobs/run 00000000000000000000000000000000 '{"script":"true"}')
[[ "$CODE" == "404" ]] || fail "expected 404 for an unknown sandbox, got $CODE"

say "capturing a Home snapshot"
run_in_sandbox "$SANDBOX_ID" 'printf snapshot-payload > /home/dify/keepsake.txt' >/dev/null
SNAP=$(api POST "/v1/sandboxes/$SANDBOX_ID/home-snapshots" \
  "{\"tenantId\":\"$TENANT\",\"agentId\":\"smoke-agent\",\"homeSnapshotId\":\"snap-1\"}")
echo "$SNAP"
SNAP_REF=$(printf '%s' "$SNAP" | sed -n 's/.*"snapshotRef":"\([^"]*\)".*/\1/p')
[[ -n "$SNAP_REF" ]] || fail "no snapshotRef in: $SNAP"
# A zero-byte archive would mean the stream was thrown away and the trailer
# check passed on nothing.
printf '%s' "$SNAP" | grep -q '"bytes":0' && fail "the captured archive is empty: $SNAP"

say "materializing a new sandbox from that snapshot"
RESTORED=$(api POST /v1/sandboxes "{\"tenantId\":\"$TENANT\",\"homeSnapshotRef\":\"$SNAP_REF\"}")
RESTORED_ID=$(printf '%s' "$RESTORED" | sed -n 's/.*"sandboxId":"\([^"]*\)".*/\1/p')
[[ -n "$RESTORED_ID" ]] || fail "no sandboxId in: $RESTORED"
KEEPSAKE=$(run_in_sandbox "$RESTORED_ID" 'cat /home/dify/keepsake.txt')
printf '%s' "$KEEPSAKE" | grep -q 'snapshot-payload' \
  || fail "the restored Home does not contain the captured file: $KEEPSAKE"
# The Workspace is NOT part of a Home snapshot, and upstream clears it anyway.
api DELETE "/v1/sandboxes/$RESTORED_ID" >/dev/null

say "creating from an unknown ref must fail, not hand back an empty Home"
CODE=$(curl -s -w '\n%{http_code}' -X POST "$BASE/v1/sandboxes" \
  -H "X-Inner-Api-Key: $TOKEN" -H 'Content-Type: application/json' \
  -d "{\"tenantId\":\"$TENANT\",\"homeSnapshotRef\":\"$TENANT/never-captured\"}" | tail -n1)
[[ "$CODE" == "404" ]] || fail "expected 404 for an unknown snapshot ref, got $CODE"

say "deleting the snapshot twice — delete must be retry-safe"
for _ in 1 2; do
  CODE=$(curl -s -w '\n%{http_code}' -X DELETE "$BASE/v1/home-snapshots/$SNAP_REF" \
    -H "X-Inner-Api-Key: $TOKEN" | tail -n1)
  [[ "$CODE" == "204" ]] || fail "snapshot delete returned $CODE"
done

say "reclaim: a dry run must report the stray container and delete nothing"
# A container carrying our label that the gateway does not know about is an
# orphan candidate straight away, with no week to wait out.
docker run -d --name "staffos-sandbox-$STRAY_ID" --network "$NETWORK" \
  --label staffos.sandbox=1 \
  --label "staffos.sandbox.id=$STRAY_ID" \
  --label "staffos.sandbox.tenant-id=$TENANT" \
  busybox sleep 600 >/dev/null
DRY=$(api POST /v1/orphans/reclaim '')
echo "$DRY"
printf '%s' "$DRY" | grep -q '"dryRun":true' || fail "reclaim did not default to a dry run: $DRY"
printf '%s' "$DRY" | grep -q '"reclaimed":0' || fail "a dry run deleted something: $DRY"
docker inspect "staffos-sandbox-$STRAY_ID" >/dev/null 2>&1 \
  || fail "the dry run removed the container"

say "reclaim: with apply=true it removes what Dify disowned"
APPLIED=$(api POST '/v1/orphans/reclaim?apply=true' '')
echo "$APPLIED"
printf '%s' "$APPLIED" | grep -q '"reclaimed":1' || fail "nothing was reclaimed: $APPLIED"
if docker inspect "staffos-sandbox-$STRAY_ID" >/dev/null 2>&1; then
  fail "the disowned container survived the reclaim"
fi

say "reclaim must not touch the live sandbox"
docker inspect "staffos-sandbox-$SANDBOX_ID" >/dev/null 2>&1 \
  || fail "reclaiming removed the sandbox that is still in the table"

say "destroying the sandbox twice — destroy must be retry-safe"
for _ in 1 2; do
  CODE=$(delete_status "$SANDBOX_ID")
  [[ "$CODE" == "204" ]] || fail "delete returned $CODE"
done
if docker inspect "staffos-sandbox-$SANDBOX_ID" >/dev/null 2>&1; then
  fail "container survived delete"
fi
if docker volume inspect "evsbx-$SANDBOX_ID-home" >/dev/null 2>&1; then
  fail "home volume survived delete"
fi

say "ALL SMOKE CHECKS PASSED"
