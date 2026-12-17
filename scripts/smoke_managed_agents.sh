#!/usr/bin/env bash
# End-to-end smoke test for Managed Agents, against a real deployment.
#
# The unit tests cover the state machine, the budget arithmetic and the payload shapes against
# fakes. This is the other half, and the standard is the sandbox gateway's own smoke.sh: a real
# API, a real worker, a real sandbox, and the failure paths taken for real rather than asserted
# about. It is the P3 acceptance in §7 of docs/staffos/managed-agents-comparison.md executed --
# a third party holding only a token runs a scheduled job and is stopped by a budget.
#
# Everything it creates is named after this run and removed on the way out, including on
# failure. It never deletes anything it did not create, because it is expected to be pointed at
# the demo deployment where other people's sessions are live.
#
# Usage:
#   BASE=https://studio.example.com \
#   ADMIN_EMAIL=admin@example.com ADMIN_PASSWORD=secret \
#   ./scripts/smoke_managed_agents.sh
#
#   # or skip the console half by bringing your own token
#   BASE=... MANAGED_TOKEN=sfsk-... AGENT_ID=<uuid> ./scripts/smoke_managed_agents.sh
#
# Options:
#   AGENT_ID=<uuid>        the agent to run. Default: the first active one the console lists.
#   API_PREFIX=/staffos/api   must match STAFFOS_API_URL_PREFIX.
#   TURN_TIMEOUT=180       seconds to wait for one turn to finish.
#   SMOKE_SKIP_TRIGGER=1   skip the scheduled-firing check (it waits out a poll interval).
#   SMOKE_DOCKER=1         also assert a real sandbox container exists while a turn runs.
#                          Only meaningful when run ON the deployment host.
#
# Requires: bash, curl, python3. The deployment needs STAFFOS_MANAGED_AGENTS_ENABLED and
# STAFFOS_MANAGED_PUBLIC_API_ENABLED on, a worker consuming the turn queue, and celery beat
# running if the trigger check is not skipped.
set -euo pipefail

BASE="${BASE:?set BASE to the deployment origin, e.g. https://studio.example.com}"
API_PREFIX="${API_PREFIX:-/staffos/api}"
API="$BASE$API_PREFIX/v1/managed"
CONSOLE="$BASE/console/api"
TURN_TIMEOUT="${TURN_TIMEOUT:-180}"
RUN="smoke-$(date +%Y%m%d-%H%M%S)-$$"

MANAGED_TOKEN="${MANAGED_TOKEN:-}"
CONSOLE_TOKEN=""
TOKEN_ID=""
AGENT_ID="${AGENT_ID:-}"
ENVIRONMENT_ID=""
TRIGGER_ID=""
SESSION_IDS=()

say() { printf '\n\033[1m==> %s\033[0m\n' "$1"; }
note() { printf '    %s\n' "$1"; }
skip() { printf '\033[33m    skipped: %s\033[0m\n' "$1"; }
fail() { printf '\n\033[31mFAILED: %s\033[0m\n' "$1" >&2; exit 1; }

command -v python3 >/dev/null || fail "python3 is required to read the JSON this API returns"

# ---------------------------------------------------------------------------- json + http

# jget <json> <key|index>...  -- prints the value, or an empty line when the path is absent.
jget() {
  local json="$1"
  shift
  printf '%s' "$json" | python3 -c '
import json, sys

value = json.load(sys.stdin)
for key in sys.argv[1:]:
    if value is None:
        break
    value = value[int(key)] if key.lstrip("-").isdigit() else value.get(key)
print("" if value is None else value)
' "$@"
}

# jseqs <events-json> -- the seq column, in the order the server returned it.
jseqs() {
  printf '%s' "$1" | python3 -c '
import json, sys

print(" ".join(str(event["seq"]) for event in json.load(sys.stdin)["data"]))
'
}

# jtypes <events-json> -- the type column.
jtypes() {
  printf '%s' "$1" | python3 -c '
import json, sys

print(" ".join(event["type"] for event in json.load(sys.stdin)["data"]))
'
}

api() { # method path [json-body]
  local method="$1" path="$2" body="${3:-}"
  if [[ -n "$body" ]]; then
    curl -fsS -X "$method" "$API$path" \
      -H "Authorization: Bearer $MANAGED_TOKEN" \
      -H 'Content-Type: application/json' -d "$body"
  else
    curl -fsS -X "$method" "$API$path" -H "Authorization: Bearer $MANAGED_TOKEN"
  fi
}

# api_try prints "<status>\n<body>" and never fails the script: the failure paths below are
# checks, not accidents, and -f would turn each of them into an exit before it can be asserted.
api_try() { # method path [json-body] [token-override]
  local method="$1" path="$2" body="${3:-}" token="${4-$MANAGED_TOKEN}"
  # An array, not an interpolated string: "${token:+-H "Authorization: ..."}" splits on the
  # space inside the header and curl receives "Authorization:" as the whole argument.
  local args=(-s -w '\n%{http_code}' -X "$method" "$API$path" -H 'Content-Type: application/json')
  [[ -n "$token" ]] && args+=(-H "Authorization: Bearer $token")
  [[ -n "$body" ]] && args+=(-d "$body")
  local out
  out=$(curl "${args[@]}")
  printf '%s\n%s' "$(printf '%s' "$out" | tail -n1)" "$(printf '%s' "$out" | sed '$d')"
}

code_of() { printf '%s' "$1" | head -n1; }
body_of() { printf '%s' "$1" | tail -n +2; }

expect_reason() { # description expected-code expected-reason response
  local what="$1" want_code="$2" want_reason="$3" response="$4"
  local code reason
  code=$(code_of "$response")
  reason=$(jget "$(body_of "$response")" reason)
  [[ "$code" == "$want_code" ]] || fail "$what: expected HTTP $want_code, got $code -- $(body_of "$response")"
  [[ "$reason" == "$want_reason" ]] || fail "$what: expected reason $want_reason, got '$reason'"
  note "$what -> $code $reason"
}

console() { # method path [json-body]
  local method="$1" path="$2" body="${3:-}"
  if [[ -n "$body" ]]; then
    curl -fsS -X "$method" "$CONSOLE$path" \
      -H "Authorization: Bearer $CONSOLE_TOKEN" \
      -H 'Content-Type: application/json' -d "$body"
  else
    curl -fsS -X "$method" "$CONSOLE$path" -H "Authorization: Bearer $CONSOLE_TOKEN"
  fi
}

cleanup() {
  local code=$?
  say "cleaning up everything this run created"
  for session_id in ${SESSION_IDS[@]+"${SESSION_IDS[@]}"}; do
    api POST "/sessions/$session_id/archive" >/dev/null 2>&1 || true
  done
  if [[ -n "$TRIGGER_ID" ]]; then
    api DELETE "/triggers/$TRIGGER_ID" >/dev/null 2>&1 || true
  fi
  if [[ -n "$ENVIRONMENT_ID" ]]; then
    api POST "/environments/$ENVIRONMENT_ID/archive" >/dev/null 2>&1 || true
  fi
  # Last, because revoking the token takes the API away from the lines above.
  if [[ -n "$TOKEN_ID" && -n "$CONSOLE_TOKEN" ]]; then
    console POST "/staffos/managed/tokens/$TOKEN_ID/revoke" >/dev/null 2>&1 || true
  fi
  exit $code
}
trap cleanup EXIT

# ---------------------------------------------------------------------------- credentials

if [[ -z "$MANAGED_TOKEN" ]]; then
  say "signing in to the console and minting a token"
  : "${ADMIN_EMAIL:?set ADMIN_EMAIL and ADMIN_PASSWORD, or bring your own MANAGED_TOKEN}"
  : "${ADMIN_PASSWORD:?set ADMIN_EMAIL and ADMIN_PASSWORD, or bring your own MANAGED_TOKEN}"
  LOGIN=$(curl -fsS -X POST "$CONSOLE/login" -H 'Content-Type: application/json' \
    -d "{\"email\":$(printf '%s' "$ADMIN_EMAIL" | python3 -c 'import json,sys; print(json.dumps(sys.stdin.read()))'),\"password\":$(printf '%s' "$ADMIN_PASSWORD" | python3 -c 'import json,sys; print(json.dumps(sys.stdin.read()))'),\"language\":\"zh-Hans\"}")
  CONSOLE_TOKEN=$(jget "$LOGIN" data access_token)
  [[ -n "$CONSOLE_TOKEN" ]] || fail "no access_token in the login response: $LOGIN"

  # This is the console path the Token page drives, so the smoke exercises it too.
  MINTED=$(console POST /staffos/managed/tokens "{\"name\":\"$RUN\",\"expires_in_days\":1}")
  MANAGED_TOKEN=$(jget "$MINTED" token)
  TOKEN_ID=$(jget "$MINTED" id)
  [[ -n "$MANAGED_TOKEN" ]] || fail "the mint response carried no plaintext token: $MINTED"
  note "minted $(jget "$MINTED" prefix)… (id $TOKEN_ID)"
else
  say "using the token from MANAGED_TOKEN"
fi

if [[ -z "$AGENT_ID" ]]; then
  [[ -n "$CONSOLE_TOKEN" ]] || fail "set AGENT_ID when bringing your own token: it cannot be discovered without a console session"
  AGENTS=$(console GET '/agent?page=1&limit=1&sort_by=last_modified')
  AGENT_ID=$(jget "$AGENTS" data 0 id)
  [[ -n "$AGENT_ID" ]] || fail "this workspace has no agent to run: $AGENTS"
  note "running agent $(jget "$AGENTS" data 0 name) ($AGENT_ID)"
fi

# ---------------------------------------------------------------------------- auth

say "the public surface is switched on"
# A deployment with the feature off answers 404 to everything, deliberately: it should look
# like one that never had it. Distinguished here so an operator reads "turn it on" rather than
# watching the first assertion fail on a perfectly healthy deployment.
PREFLIGHT=$(api_try GET /sessions '' '')
case "$(code_of "$PREFLIGHT")" in
  401) note "reachable, and asking for a token" ;;
  404) fail "$API answers 404 -- set STAFFOS_MANAGED_AGENTS_ENABLED and STAFFOS_MANAGED_PUBLIC_API_ENABLED, or fix API_PREFIX (currently $API_PREFIX)" ;;
  *) fail "unexpected answer from $API: $(code_of "$PREFLIGHT") $(body_of "$PREFLIGHT")" ;;
esac

say "a request with no token is refused, and says how to authenticate"
NO_TOKEN=$(api_try GET /sessions '' '')
[[ "$(code_of "$NO_TOKEN")" == "401" ]] || fail "expected 401 without a token, got $(code_of "$NO_TOKEN")"
# A 401 without this header is not a well-formed 401, and clients that follow the spec will not
# know what to present. It rides on the error object, so it cannot be dropped on one surface.
curl -sS -o /dev/null -D - "$API/sessions" 2>/dev/null | grep -qi '^www-authenticate:' ||
  fail "the 401 carried no WWW-Authenticate header"

expect_reason "a token that was never issued" 401 invalid_token \
  "$(api_try GET /sessions '' 'sfsk-definitely-not-a-real-token')"

say "the token works"
api GET /sessions >/dev/null || fail "the minted token cannot read its own sessions"

# ---------------------------------------------------------------------------- environments

say "creating an environment"
ENVIRONMENT=$(api POST /environments "{\"name\":\"$RUN env\",\"description\":\"created by the managed agents smoke\",\"config\":{\"networking\":{\"mode\":\"limited\",\"allowed_hosts\":[]}}}")
ENVIRONMENT_ID=$(jget "$ENVIRONMENT" id)
[[ -n "$ENVIRONMENT_ID" ]] || fail "no id in: $ENVIRONMENT"
note "environment $ENVIRONMENT_ID"

say "an image this deployment never registered is refused at write time"
# The point of validating on write: the caller learns from the request that made the mistake,
# instead of from a session that will not start minutes later.
expect_reason "an unregistered image" 400 image_not_allowed \
  "$(api_try POST /environments "{\"name\":\"$RUN rejected\",\"config\":{\"image\":\"example.invalid/nothing:0\"}}")"

say "a host outside the deployment's egress allowlist is refused"
if [[ -n "$CONSOLE_TOKEN" ]]; then
  POLICY=$(console GET /staffos/managed/environments/policy)
  ALLOWED_COUNT=$(printf '%s' "$POLICY" | python3 -c 'import json,sys; print(len(json.load(sys.stdin)["egress_allowed_hosts"]))')
  if [[ "$ALLOWED_COUNT" == "0" ]]; then
    # Documented behaviour, not a hole: with no deployment allowlist there is nothing to be a
    # subset of, and refusing everything would break every environment on an upgrade.
    skip "this deployment restricts no egress, so there is no allowlist to fall outside of"
  else
    expect_reason "a host outside the allowlist" 400 egress_host_not_allowed \
      "$(api_try POST /environments "{\"name\":\"$RUN rejected\",\"config\":{\"networking\":{\"mode\":\"limited\",\"allowed_hosts\":[\"smoke.not-allowed.invalid\"]}}}")"
  fi
else
  skip "no console session, so the deployment's allowlist cannot be read to make this check meaningful"
fi

# ---------------------------------------------------------------------------- one real turn

wait_for_idle() { # session-id
  local session_id="$1" waited=0 status
  while ((waited < TURN_TIMEOUT)); do
    status=$(jget "$(api GET "/sessions/$session_id")" status)
    [[ "$status" == "idle" || "$status" == "terminated" ]] && { printf '%s' "$status"; return 0; }
    sleep 3
    waited=$((waited + 3))
  done
  fail "session $session_id was still $status after ${TURN_TIMEOUT}s -- is a worker consuming the turn queue?"
}

say "creating a session that starts work in the same call"
SESSION=$(api POST /sessions "{\"agent_id\":\"$AGENT_ID\",\"environment_id\":\"$ENVIRONMENT_ID\",\"title\":\"$RUN\",\"metadata\":{\"smoke\":\"$RUN\"},\"initial_events\":[{\"type\":\"user.message\",\"content\":[{\"type\":\"text\",\"text\":\"运行 uname -a，把输出原样贴回来。不要解释。\"}]}]}")
SESSION_ID=$(jget "$SESSION" id)
[[ -n "$SESSION_ID" ]] || fail "no id in: $SESSION"
SESSION_IDS+=("$SESSION_ID")
[[ "$(jget "$SESSION" status)" == "running" ]] ||
  fail "a session created with an initial message should be running, got $(jget "$SESSION" status)"
note "session $SESSION_ID"

if [[ "${SMOKE_DOCKER:-0}" == "1" ]]; then
  say "a real sandbox container is up while the turn runs"
  if ! command -v docker >/dev/null; then
    skip "no docker on this host -- run this on the deployment host for the container check"
  else
    FOUND=0
    for _ in $(seq 1 40); do
      if [[ -n "$(docker ps -q --filter 'label=staffos.sandbox=1' 2>/dev/null)" ]]; then
        FOUND=1
        break
      fi
      sleep 3
    done
    [[ "$FOUND" == "1" ]] || fail "no sandbox container appeared while a turn was running"
    note "sandbox containers: $(docker ps -q --filter 'label=staffos.sandbox=1' | wc -l)"
  fi
fi

say "a second message while the first turn is in flight is refused"
expect_reason "sending into a running session" 409 session_busy \
  "$(api_try POST "/sessions/$SESSION_ID/events" '{"events":[{"type":"user.message","content":[{"type":"text","text":"再来一句"}]}]}')"

say "an event type only the platform may emit is refused"
# Accepting this would let a caller forge history: an agent.message the agent never produced is
# indistinguishable from a real one once it is in the table.
expect_reason "a forged agent message" 400 event_type_not_accepted \
  "$(api_try POST "/sessions/$SESSION_ID/events" '{"events":[{"type":"agent.message","content":[{"type":"text","text":"我没说过这句"}]}]}')"

say "waiting for the turn to finish"
STATUS=$(wait_for_idle "$SESSION_ID")
[[ "$STATUS" == "idle" ]] || fail "the session ended up $STATUS rather than idle"
STOP_REASON=$(jget "$(api GET "/sessions/$SESSION_ID")" stop_reason)
[[ "$STOP_REASON" == "end_turn" ]] || fail "expected stop_reason end_turn, got '$STOP_REASON'"
note "idle, stop_reason=$STOP_REASON"

say "the ledger records a real run, not just the status changes"
EVENTS=$(api GET "/sessions/$SESSION_ID/events?limit=100")
TYPES=$(jtypes "$EVENTS")
printf '%s' "$TYPES" | grep -q 'session.status_running' || fail "no session.status_running in: $TYPES"
printf '%s' "$TYPES" | grep -q 'session.status_idle' || fail "no session.status_idle in: $TYPES"
# The execution plane actually produced something. Without this the checks above would pass on a
# deployment whose worker does nothing but flip the status column.
printf '%s' "$TYPES" | grep -q 'agent\.' || fail "the agent produced no events at all: $TYPES"
if printf '%s' "$TYPES" | grep -q 'agent.tool_use'; then
  note "the agent used tools, so the sandbox really ran a command"
else
  note "no tool call in this run -- the agent answered from the model alone"
fi

# ---------------------------------------------------------------------------- the cursor

say "the cursor is dense and paging from it loses nothing"
ALL_SEQS=$(jseqs "$EVENTS")
LAST_SEQ=${ALL_SEQS##* }
FIRST_SEQ=${ALL_SEQS%% *}
[[ "$FIRST_SEQ" == "1" ]] || fail "the first event of a session should be seq 1, got $FIRST_SEQ"
EXPECTED=$(python3 -c "print(' '.join(str(n) for n in range(1, $LAST_SEQ + 1)))")
[[ "$ALL_SEQS" == "$EXPECTED" ]] || fail "the cursor has a gap: $ALL_SEQS"

# Paged one at a time, asking from the last seq actually received -- the rule the SDKs and the
# console both follow. A page shorter than asked for must not make the next request skip.
PAGED=""
CURSOR=0
while :; do
  PAGE=$(api GET "/sessions/$SESSION_ID/events?after=$CURSOR&limit=1")
  PAGE_SEQS=$(jseqs "$PAGE")
  [[ -z "$PAGE_SEQS" ]] && break
  PAGED="$PAGED $PAGE_SEQS"
  CURSOR=${PAGE_SEQS##* }
done
[[ "${PAGED# }" == "$ALL_SEQS" ]] || fail "paging by one lost or repeated events: ${PAGED# }"

say "asking for what comes after the last event returns nothing, not the last page again"
TAIL=$(jseqs "$(api GET "/sessions/$SESSION_ID/events?after=$LAST_SEQ")")
[[ -z "$TAIL" ]] || fail "after=$LAST_SEQ returned $TAIL"

say "the stream resumes from Last-Event-ID without a gap or a repeat"
MID=$((LAST_SEQ / 2))
((MID >= 1)) || MID=1
STREAMED=$(curl -sS -N --max-time 60 "$API/sessions/$SESSION_ID/events/stream" \
  -H "Authorization: Bearer $MANAGED_TOKEN" -H "Last-Event-ID: $MID" |
  sed -n 's/^id: //p' | tr '\n' ' ' | sed 's/ $//')
EXPECTED_TAIL=$(python3 -c "print(' '.join(str(n) for n in range($MID + 1, $LAST_SEQ + 1)))")
[[ "$STREAMED" == "$EXPECTED_TAIL" ]] ||
  fail "resuming at $MID should have replayed $EXPECTED_TAIL, got '$STREAMED'"
note "resumed at $MID and received $(printf '%s' "$STREAMED" | wc -w) events, in order"

# ---------------------------------------------------------------------------- interrupting

say "cancelling a running turn puts the session back to idle, and says why"
# Cancelled the moment the turn is observed running, not after a fixed sleep: a turn that
# finishes faster than the sleep would make the cancel a no-op, and the check would go red on a
# deployment where nothing is wrong. Long prompt for the same reason -- it buys the window.
INTERRUPT_PROMPT='{"events":[{"type":"user.message","content":[{"type":"text","text":"从 1 数到 10000，每个数字单独一行。"}]}]}'
STOP_REASON=""
for attempt in 1 2; do
  api POST "/sessions/$SESSION_ID/events" "$INTERRUPT_PROMPT" >/dev/null
  for _ in $(seq 1 20); do
    [[ "$(jget "$(api GET "/sessions/$SESSION_ID")" status)" == "running" ]] && break
    sleep 0.5
  done
  api POST "/sessions/$SESSION_ID/cancel" >/dev/null
  STATUS=$(wait_for_idle "$SESSION_ID")
  [[ "$STATUS" == "idle" ]] || fail "a cancelled session should be idle, got $STATUS"
  STOP_REASON=$(jget "$(api GET "/sessions/$SESSION_ID")" stop_reason)
  [[ "$STOP_REASON" == "interrupted" ]] && break
  note "attempt $attempt: the turn finished before the cancel landed (stop_reason=$STOP_REASON)"
done
if [[ "$STOP_REASON" == "interrupted" ]]; then
  note "idle, stop_reason=$STOP_REASON"
else
  # Not a failure: the run ended the way it was going to end anyway, and the interrupt had
  # nothing left to interrupt. It does mean this path went unexercised, which is worth saying.
  skip "every turn finished before the interrupt landed, so cancellation was never exercised"
fi

say "cancelling again is not an error -- it is the same answer"
CANCEL_AGAIN=$(api_try POST "/sessions/$SESSION_ID/cancel")
[[ "$(code_of "$CANCEL_AGAIN")" == "200" ]] ||
  fail "a second cancel returned $(code_of "$CANCEL_AGAIN"): $(body_of "$CANCEL_AGAIN")"

say "the session is still usable after being interrupted"
api POST "/sessions/$SESSION_ID/events" '{"events":[{"type":"user.message","content":[{"type":"text","text":"只回复 ok。"}]}]}' >/dev/null
wait_for_idle "$SESSION_ID" >/dev/null
note "it accepted another turn"

# ---------------------------------------------------------------------------- budget

say "a session whose budget is already spent refuses to start work"
# Zero minor units, so this does not depend on what the deployment charges for a turn: the
# limit is reached before anything is spent, which is the same branch a real overspend takes.
SPENT=$(api POST /sessions "{\"agent_id\":\"$AGENT_ID\",\"title\":\"$RUN budget\",\"budget\":{\"type\":\"limit\",\"max_list_cost\":{\"amount\":\"0\",\"currency\":\"USD\"}}}")
SPENT_ID=$(jget "$SPENT" id)
[[ -n "$SPENT_ID" ]] || fail "no id in: $SPENT"
SESSION_IDS+=("$SPENT_ID")
expect_reason "sending into a session with no budget left" 409 budget_reached \
  "$(api_try POST "/sessions/$SPENT_ID/events" '{"events":[{"type":"user.message","content":[{"type":"text","text":"这一轮不该跑起来"}]}]}')"
[[ "$(jget "$(api GET "/sessions/$SPENT_ID")" status)" == "idle" ]] ||
  fail "a session that refused a turn should still be idle, not running"

say "a refused create leaves no session behind"
# Validation is all-or-nothing across create and the initial events, so a caller never has to
# clean up a session that exists but never started.
expect_reason "creating with a spent budget and an initial message" 409 budget_reached \
  "$(api_try POST /sessions "{\"agent_id\":\"$AGENT_ID\",\"title\":\"$RUN never-created\",\"budget\":{\"type\":\"limit\",\"max_list_cost\":{\"amount\":\"0\",\"currency\":\"USD\"}},\"initial_events\":[{\"type\":\"user.message\",\"content\":[{\"type\":\"text\",\"text\":\"这个会话不该存在\"}]}]}")"
# Looked up by this run's title rather than by counting the workspace: the deployment this runs
# against has other people's sessions arriving while the check is in flight.
ORPHANED=$(printf '%s' "$(api GET /sessions)" | python3 -c '
import json, sys

title = sys.argv[1]
print(sum(1 for row in json.load(sys.stdin)["data"] if row.get("title") == title))
' "$RUN never-created")
[[ "$ORPHANED" == "0" ]] || fail "the refused create left $ORPHANED session(s) behind"

say "an unknown session is a 404, not somebody else's session"
expect_reason "a session id that is not ours" 404 session_not_found \
  "$(api_try GET /sessions/00000000-0000-4000-8000-000000000000)"

# ---------------------------------------------------------------------------- the schedule

if [[ "${SMOKE_SKIP_TRIGGER:-0}" == "1" ]]; then
  say "scheduled firing"
  skip "SMOKE_SKIP_TRIGGER=1"
else
  say "a cron trigger fires by itself and starts a session"
  # The minute after this one, in UTC. Worst-case lateness is one poll interval, which is why
  # the wait below is generous: STAFFOS_MANAGED_TRIGGER_POLL_INTERVAL_MINUTES defaults to 1.
  CRON=$(python3 -c '
import datetime

when = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=1)
print(f"{when.minute} {when.hour} * * *")
')
  note "cron: $CRON (UTC)"
  TRIGGER=$(api POST /triggers "{\"name\":\"$RUN trigger\",\"agent_id\":\"$AGENT_ID\",\"cron_expression\":\"$CRON\",\"timezone\":\"UTC\",\"metadata\":{\"smoke\":\"$RUN\"},\"events\":[{\"type\":\"user.message\",\"content\":[{\"type\":\"text\",\"text\":\"只回复 scheduled-ok。\"}]}]}")
  TRIGGER_ID=$(jget "$TRIGGER" id)
  [[ -n "$TRIGGER_ID" ]] || fail "no id in: $TRIGGER"
  [[ -n "$(jget "$TRIGGER" next_run_at)" ]] || fail "an enabled trigger must know when it fires next: $TRIGGER"

  say "waiting for it to fire (up to 4 minutes)"
  FIRED=""
  for _ in $(seq 1 48); do
    CURRENT=$(api GET "/triggers/$TRIGGER_ID")
    FIRED=$(jget "$CURRENT" last_run_at)
    [[ -n "$FIRED" ]] && break
    sleep 5
  done
  [[ -n "$FIRED" ]] || fail "the trigger never fired -- is celery beat running the poll task?"
  LAST_ERROR=$(jget "$CURRENT" last_error)
  [[ -z "$LAST_ERROR" ]] || fail "the trigger fired but failed: $LAST_ERROR"
  FIRED_SESSION=$(jget "$CURRENT" last_session_id)
  [[ -n "$FIRED_SESSION" ]] || fail "the trigger fired but recorded no session: $CURRENT"
  SESSION_IDS+=("$FIRED_SESSION")
  note "fired at $FIRED, session $FIRED_SESSION"

  say "the session it started is a real one that runs to completion"
  STATUS=$(wait_for_idle "$FIRED_SESSION")
  [[ "$STATUS" == "idle" ]] || fail "the scheduled session ended up $STATUS"
  FIRED_TYPES=$(jtypes "$(api GET "/sessions/$FIRED_SESSION/events?limit=100")")
  printf '%s' "$FIRED_TYPES" | grep -q 'agent\.' ||
    fail "the scheduled session produced no agent events: $FIRED_TYPES"

  say "the next firing was recomputed rather than left in the past"
  NEXT=$(jget "$(api GET "/triggers/$TRIGGER_ID")" next_run_at)
  [[ -n "$NEXT" && "$NEXT" > "$FIRED" ]] || fail "next_run_at ($NEXT) is not after the firing ($FIRED)"

  say "deleting the trigger, then deleting it again"
  DELETED=$(api_try DELETE "/triggers/$TRIGGER_ID")
  [[ "$(code_of "$DELETED")" == "200" ]] || fail "delete returned $(code_of "$DELETED")"
  # Not idempotent, deliberately: a trigger leaves no tombstone, so the second delete is a
  # request about something that does not exist and says so.
  expect_reason "deleting it twice" 404 trigger_not_found "$(api_try DELETE "/triggers/$TRIGGER_ID")"
  TRIGGER_ID=""
fi

# ---------------------------------------------------------------------------- teardown paths

say "archiving an environment keeps it readable for the sessions that reference it"
# Archiving is how an environment leaves the list, and the row has to survive it: a finished
# session still names the environment it ran in, and a dangling id makes that history unreadable.
ARCHIVED=$(api_try POST "/environments/$ENVIRONMENT_ID/archive")
[[ "$(code_of "$ARCHIVED")" == "200" ]] ||
  fail "archive returned $(code_of "$ARCHIVED"): $(body_of "$ARCHIVED")"
[[ -n "$(jget "$(api GET "/environments/$ENVIRONMENT_ID")" archived_at)" ]] ||
  fail "the environment reports no archived_at after being archived"
[[ "$(jget "$(api GET "/sessions/$SESSION_ID")" environment_id)" == "$ENVIRONMENT_ID" ]] ||
  fail "the session lost the environment it ran in when that environment was archived"
ENVIRONMENT_ID=""

say "archiving the sessions this run created, while the token still works"
for session_id in ${SESSION_IDS[@]+"${SESSION_IDS[@]}"}; do
  api POST "/sessions/$session_id/archive" >/dev/null
done
note "archived ${#SESSION_IDS[@]} session(s)"
SESSION_IDS=()

say "a revoked token stops working immediately"
# Last on purpose: this is the check that takes the API away, so everything this run has to put
# back is already back. The trap stays as the net for the paths that fail before here.
if [[ -n "$TOKEN_ID" && -n "$CONSOLE_TOKEN" ]]; then
  console POST "/staffos/managed/tokens/$TOKEN_ID/revoke" >/dev/null
  expect_reason "a revoked token" 401 invalid_token "$(api_try GET /sessions)"
  TOKEN_ID=""
else
  skip "no token was minted by this run, so revoking is not ours to do"
fi

say "ALL MANAGED AGENTS SMOKE CHECKS PASSED"
