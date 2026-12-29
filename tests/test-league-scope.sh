#!/usr/bin/env bash
# Rivals/history sources follow the selected team league, not a fixed scope.
set -euo pipefail

IMPORT="${1:?usage: test-league-scope.sh football_import.py}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

export HOME="$TMP/home"
mkdir -p "$HOME/.cache"
export FIXTURES="$ROOT/tests/fixtures"
export PATH="$ROOT/tests/bin:$PATH"
export MOCK_LOG="$TMP/curl.log"

pass() { printf 'PASS %s\n' "$1"; }
meta_ok() { [ -s "$1" ] && jq -e '.v == 1 and .ttl > 0 and .exp > .at' "$1" >/dev/null 2>&1; }
fail() {
  printf 'FAIL %s\n' "$1"
  tail -8 "$TMP"/*.err 2>/dev/null || true
  exit 1
}
run() { python3 "$IMPORT" "$@" >"$TMP/out.json" 2>"$TMP/err"; }

run extra --want-lg ned.1 || fail "extra should succeed with a fixture"
jq -e 'any(.[]; .league == "ned.1" and .tag == "NED" and .state != "pre")' "$TMP/out.json" >/dev/null 2>&1 ||
  fail "extra follows a Dutch club into ned.1"
meta_ok "$HOME/.cache/espn-extra-base.json.meta" || fail "extra base cache lacks metadata"
meta_ok "$HOME/.cache/espn-extra.json.meta" || fail "extra output cache lacks metadata"
pass "extra follows a Dutch club into ned.1"

run nextup --want-lg ned.1 || fail "nextup should succeed with a fixture"
jq -e 'any(.[]; .league == "ned.1" and .tag == "NED" and .state == "pre")' "$TMP/out.json" >/dev/null 2>&1 ||
  fail "nextup follows a Dutch club into ned.1"
meta_ok "$HOME/.cache/espn-nextup.json.meta" || fail "nextup cache lacks metadata"
pass "nextup follows a Dutch club into ned.1"

run histfull --want-lg ned.1 || fail "histfull should succeed with a fixture"
jq -e 'has("ned.1") and (.["ned.1"] | length) > 0' "$TMP/out.json" >/dev/null 2>&1 ||
  fail "histfull follows a Dutch club into ned.1"
meta_ok "$HOME/.cache/espn-history.json.meta" || fail "history output cache lacks metadata"
pass "histfull follows a Dutch club into ned.1"

: >"$MOCK_LOG"
run extra --want-lg foo.1 || fail "extra should ignore an unsupported league"
if grep -q 'soccer/foo.1/' "$MOCK_LOG"; then fail "unsupported league must not be requested"; fi
jq -e 'any(.[]; .league == "foo.1") | not' "$TMP/out.json" >/dev/null 2>&1 ||
  fail "unsupported league must not reach the output"
pass "unsupported league is ignored"

printf 'ALL LEAGUE SCOPE TESTS PASSED\n'
