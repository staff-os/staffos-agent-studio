#!/usr/bin/env bash
# [staffos] Deployment-wide egress allowlist for the agent sandbox proxy.
#
# This is the *only* enforcement point for sandbox egress. An Environment's
# networking.allowed_hosts is a declaration validated against this set at write
# time (see docs/staffos/managed-agents-comparison.md §5.6); nothing in the
# control plane can let a sandbox out to a host this file does not list.
#
# Appended to the same file docker-agent-entrypoint.sh already generates, which
# squid-agent.conf.template already includes. Piggybacking on that include is
# what keeps this to one injection point instead of two: no upstream template
# changes, only the entrypoint calls in here.
#
# WHERE THE BLOCK LANDS, and why it matters. The include sits after the rules
# that allow the platform's own destinations (agent_backend /agent-stub/*, the
# Dify API /files/*) and before upstream's final `http_access allow all`. So a
# `deny all` written here closes the proxy without touching anything the
# platform needs, and the allow above it is what reopens exactly the listed
# hosts. Moving this earlier would cut off agent_backend; moving it later would
# do nothing, because `allow all` would already have matched.
#
# EMPTY MEANS UNRESTRICTED, and that is deliberate. Every deployment that
# predates this file has no such variable set, and reading "no policy
# configured" as "refuse everything" would take those deployments' sandboxes
# offline on an upgrade that changed no configuration. Restriction is something
# an operator turns on.

# shellcheck disable=SC2154  # ALLOW_PRIVATE_CONF is the caller's

staffos_write_egress_allowlist() {
    local raw_values="${STAFFOS_SANDBOX_EGRESS_ALLOWED_HOSTS:-}"
    local -a tokens=()

    raw_values="${raw_values//,/ }"
    raw_values="${raw_values//$'\n'/ }"
    raw_values="${raw_values//$'\r'/ }"

    if [ -z "${raw_values//[[:space:]]/}" ]; then
        return
    fi

    read -r -a tokens <<< "$raw_values"

    {
        echo "# [staffos] Sandbox egress allowlist, from STAFFOS_SANDBOX_EGRESS_ALLOWED_HOSTS."
        printf 'acl staffos_egress_allowed dstdomain'
    } >> "$ALLOW_PRIVATE_CONF"
    for value in "${tokens[@]}"; do
        [ -z "${value//[[:space:]]/}" ] && continue
        printf ' %s' "$value" >> "$ALLOW_PRIVATE_CONF"
    done
    printf '\n' >> "$ALLOW_PRIVATE_CONF"

    # The private-network deny is repeated here on purpose. Upstream's copy is
    # further down the file, after our allow would already have matched, so an
    # allowlisted name that resolves into a private range would otherwise reach
    # it -- turning an egress allowlist into an SSRF bypass.
    {
        echo 'http_access deny to_private_networks'
        echo 'http_access allow staffos_egress_allowed'
        echo 'http_access deny all'
    } >> "$ALLOW_PRIVATE_CONF"
}
