#!/usr/bin/env bash
# Aggregate cache metadata, fallback and expiry semantics.
set -euo pipefail

IMPORT="${1:?usage: test-cache-meta.sh football_import.py}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

export HOME="$TMP/home"
mkdir -p "$HOME/.cache"
export FIXTURES="$ROOT/tests/fixtures"
export PATH="$ROOT/tests/bin:$PATH"
export MOCK_LOG="$TMP/curl.log"

CACHE="$HOME/.cache/espn-standings.json"
META="$CACHE.meta"
pass() { printf 'PASS %s\n' "$1"; }
fail() {
  printf 'FAIL %s\n' "$1"
  tail -8 "$TMP"/err 2>/dev/null || true
  exit 1
}
run() { python3 "$IMPORT" standings --want LYON --want-lg fra.1 >"$TMP/out.json" 2>"$TMP/err"; }

run || fail "standings should succeed with fixtures"
jq -e 'length > 0' "$TMP/out.json" >/dev/null 2>&1 || fail "standings fixture produced no table"
[ -s "$META" ] || fail "cache metadata was not written"
jq -e '.v == 1 and .ttl > 0 and .exp > .at' "$META" >/dev/null 2>&1 || fail "cache metadata is incomplete"
AT1=$(jq -r '.at' "$META")
pass "standings cache carries schema and expiry"

: >"$MOCK_LOG"
if ! MOCK_INVALID=1 run; then fail "fresh valid cache should cover a failed fetch"; fi
[ "$AT1" = "$(jq -r '.at' "$META")" ] || fail "cache-only hit refreshed fetchedAt"
[ ! -s "$MOCK_LOG" ] || fail "fresh valid cache still hit the network"
jq -e 'length > 0' "$TMP/out.json" >/dev/null 2>&1 || fail "cache hit lost the table"
pass "cache-only fallback keeps fetchedAt"

rm -f "$META"
MOCK_INVALID=1 run || fail "cache without metadata should be rebuilt from raw cache"
jq -e 'length > 0' "$TMP/out.json" >/dev/null 2>&1 || fail "rebuild lost the table"
jq -e '.v == 1 and .exp > .at' "$META" >/dev/null 2>&1 || fail "rebuild did not write metadata"
pass "legacy cache metadata is rebuilt"

printf '{"v":0,"at":0,"ttl":0,"exp":0}' >"$META"
run || fail "standings should migrate an old cache"
jq -e '.v == 1 and .exp > .at' "$META" >/dev/null 2>&1 || fail "old cache was not migrated"
jq -e 'length > 0' "$TMP/out.json" >/dev/null 2>&1 || fail "migration lost the data"
pass "old cache schema is migrated"

printf '{"v":1,"at":%s,"ttl":1,"exp":1}' "$(date +%s)" >"$META"
rm -rf "$HOME/.cache/football-raw"
if MOCK_INVALID=1 run; then fail "an expired cache must not hide a failed refresh"; fi
pass "expired cache does not hide a failed refresh"

run || fail "standings should recover after the expired failure"
jq -e 'length > 0' "$TMP/out.json" >/dev/null 2>&1 || fail "recovery lost the table"
pass "standings recovers after an expired failure"

printf 'ALL CACHE META TESTS PASSED\n'
