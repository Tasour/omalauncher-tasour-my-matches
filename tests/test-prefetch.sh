#!/usr/bin/env bash
# Prefetch caches the next match summary before it becomes hero.
set -euo pipefail

IMPORT="${1:?usage: test-prefetch.sh football_import.py}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

export HOME="$TMP/home"
mkdir -p "$HOME/.cache"
export FIXTURES="$ROOT/tests/fixtures"
export PATH="$ROOT/tests/bin:$PATH"
export MOCK_LOG="$TMP/curl.log"

pass() { printf 'PASS %s\n' "$1"; }
fail() {
  printf 'FAIL %s\n' "$1"
  tail -8 "$TMP/err" 2>/dev/null || true
  exit 1
}

python3 "$IMPORT" prefetch --items 'fra.2|fra.2:401876708|1793386800|GRE' >"$TMP/out" 2>"$TMP/err" ||
  fail "prefetch command failed"
F="$HOME/.cache/espn-odds/fra.2-401876708.json"
[ -s "$F" ] || fail "prefetch did not write the summary cache"
jq -e '.hv == 1 and .h2h != null and .h2h.n == 5' "$F" >/dev/null 2>&1 || fail "prefetched cache lacks H2H"
: >"$MOCK_LOG"
python3 "$IMPORT" prefetch --items 'fra.2|fra.2:401876708|1793386800|GRE' >"$TMP/out2" 2>"$TMP/err" ||
  fail "second prefetch failed"
[ ! -s "$MOCK_LOG" ] || fail "fresh prefetched summary was fetched again"
pass "next-match summary is prefetched with H2H"

printf 'ALL PREFETCH TESTS PASSED\n'
