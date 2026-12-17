#!/usr/bin/env bash
# [staffos] Unit test for the sandbox egress allowlist generator.
#
# Sources the real generator rather than restating it. The neighbouring upstream
# test copies the function it tests, which passes forever once the two drift;
# here the whole risk is in the exact text emitted into a Squid config, so a
# copy would test a copy.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT

ALLOW_PRIVATE_CONF="$WORK_DIR/dify_allow_private.conf"
export ALLOW_PRIVATE_CONF

# shellcheck source=./staffos-egress-allowlist.sh
. "$ROOT_DIR/staffos-egress-allowlist.sh"

generate() {
    : > "$ALLOW_PRIVATE_CONF"
    staffos_write_egress_allowlist
}

fail() {
    echo "FAIL: $1" >&2
    echo "--- generated ---" >&2
    cat "$ALLOW_PRIVATE_CONF" >&2 || true
    exit 1
}

assert_contains() {
    grep -Fq "$1" "$ALLOW_PRIVATE_CONF" || fail "expected to contain: $1"
}

assert_empty() {
    [ ! -s "$ALLOW_PRIVATE_CONF" ] || fail "expected nothing to be generated"
}

# Unset: every deployment that predates this file. Emitting a deny here would
# take their sandboxes offline on an upgrade that changed no configuration.
unset STAFFOS_SANDBOX_EGRESS_ALLOWED_HOSTS
generate
assert_empty

# Set but blank counts as unset, so a compose default of "" is harmless.
STAFFOS_SANDBOX_EGRESS_ALLOWED_HOSTS="   "
generate
assert_empty

# Comma-separated, which is how every other list in .env.staffos is written.
STAFFOS_SANDBOX_EGRESS_ALLOWED_HOSTS=".github.com,pypi.org"
generate
assert_contains "acl staffos_egress_allowed dstdomain .github.com pypi.org"
assert_contains "http_access allow staffos_egress_allowed"

# The closing deny is the whole point: without it the allow adds nothing,
# because upstream's own `http_access allow all` follows this include.
assert_contains "http_access deny all"

# And the private-network deny has to come BEFORE our allow, or an allowlisted
# name that resolves into a private range turns the allowlist into an SSRF path.
private_line="$(grep -n 'http_access deny to_private_networks' "$ALLOW_PRIVATE_CONF" | head -1 | cut -d: -f1)"
allow_line="$(grep -n 'http_access allow staffos_egress_allowed' "$ALLOW_PRIVATE_CONF" | head -1 | cut -d: -f1)"
[ -n "$private_line" ] || fail "the private-network deny is missing"
[ "$private_line" -lt "$allow_line" ] || fail "the private-network deny must precede the allowlist allow"

# Whitespace- and newline-separated forms, because an operator writing a long
# list in a .env file will wrap it.
STAFFOS_SANDBOX_EGRESS_ALLOWED_HOSTS=".github.com
 pypi.org  files.pythonhosted.org"
generate
assert_contains "acl staffos_egress_allowed dstdomain .github.com pypi.org files.pythonhosted.org"

echo "OK: staffos egress allowlist generator"
