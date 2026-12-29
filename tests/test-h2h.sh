#!/usr/bin/env bash
# Hero summary extracts head-to-head form, odds and caches high-res banner logos.
set -euo pipefail

IMPORT="${1:?usage: test-h2h.sh football_import.py}"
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

python3 "$IMPORT" odds --league fra.2 --id fra.2:401876708 --at 1793386800 --state pre --tid 6994 --habbr GRE \
  >"$TMP/out.json" 2>"$TMP/err" || fail "hero summary command failed"
jq -e '.hv == 1 and .h2h != null' "$TMP/out.json" >/dev/null 2>&1 || fail "no head-to-head object"
jq -e '.h2h.n == 5 and .h2h.w == 3 and .h2h.d == 1 and .h2h.l == 1' "$TMP/out.json" >/dev/null 2>&1 ||
  fail "wrong head-to-head form (expected 3W 1D 1L over 5)"
jq -e '.h2h.last.hs == "2" and .h2h.last.as == "1" and .h2h.last.won == true' "$TMP/out.json" >/dev/null 2>&1 ||
  fail "wrong last head-to-head result (expected 2-1 win)"
jq -e '.sv == 3 and .info.venue == "Stade des Alpes" and (.stats|length) == 2 and (.events|length) == 3 and (.lineups|length) == 2 and (.news|length) == 1' \
  "$TMP/out.json" >/dev/null 2>&1 || fail "match centre fields are incomplete"
jq -e '.odds.ho != null and .odds.h != null and (.h2h.list|length) == 5' "$TMP/out.json" >/dev/null 2>&1 ||
  fail "odds movement or H2H list is incomplete"
[ -s "$HOME/.cache/espn-odds/fra.2-401876708.json" ] || fail "summary cache file was not written"
pass "head-to-head form is 3W 1D 1L over 5"

MOCK_LOGO=1 python3 "$IMPORT" banner --logos "soccer-500-167.png soccer-500-168.png" >"$TMP/banner.out" 2>"$TMP/err" ||
  fail "banner logo source failed"
[ -s "$HOME/.cache/espn-logos/banner/soccer-500-167.png" ] || fail "home banner logo was not downloaded"
[ -s "$HOME/.cache/espn-logos/banner/soccer-500-168.png" ] || fail "away banner logo was not downloaded"
if find "$HOME/.cache/espn-logos" -name '.*.tmp' -print -quit | grep -q .; then fail "banner download left a temp file"; fi
pass "banner logos are cached at high resolution"

printf 'ALL H2H TESTS PASSED\n'
