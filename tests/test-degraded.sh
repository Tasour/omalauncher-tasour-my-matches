#!/usr/bin/env bash
# Degraded network fixtures: cold failures never poison caches; warm stale
# raw caches serve fallback data without refreshing output timestamps.
set -euo pipefail

IMPORT="${1:?usage: test-degraded.sh football_import.py}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

export FIXTURES="$ROOT/tests/fixtures"
export PATH="$ROOT/tests/bin:$PATH"
unset MOCK_MODE MOCK_INVALID MOCK_LOGO
MODES="429 500 503 offline trunc big"

pass() { printf 'PASS %s\n' "$1"; }
fail() {
  printf 'FAIL %s\n' "$1"
  tail -8 "$TMP"/*.err 2>/dev/null || true
  exit 1
}
new_home() {
  local home="$TMP/$1"
  mkdir -p "$home/.cache"
  printf '%s' "$home"
}
run_mode() {
  local home=$1 mode=$2; shift 2
  HOME="$home" MOCK_MODE="$mode" MOCK_LOG="$TMP/curl.log" python3 "$IMPORT" "$@" >"$TMP/out.json" 2>"$TMP/err"
}
expire_cache() {
  local home=$1
  find "$home/.cache" -type f \( -name 'espn-*.json.meta' -o -name '*.json.meta' \) -print0 |
    while IFS= read -r -d '' f; do
      jq '.exp=1' "$f" >"$f.t" && mv "$f.t" "$f"
    done
  rm -f "$home/.cache/football-circuit.json"
}
json_tree_clean() {
  local home=$1 label=$2 found=0 f
  for f in "$home"/.cache/espn-*.json; do
    [ -e "$f" ] || continue
    found=1
    jq -e 'type == "object" or type == "array"' "$f" >/dev/null 2>&1 || fail "$label: invalid JSON $f"
    [ -s "$f.meta" ] || fail "$label: missing metadata for $f"
    jq -e '.v == 1 and .ttl > 0 and .at > 0 and (.exp == 1 or .exp > .at - .ttl)' "$f.meta" >/dev/null 2>&1 ||
      fail "$label: invalid metadata shape for $f"
  done
  [ "$found" -eq 1 ] || fail "$label: no aggregate cache left"
  if find "$home/.cache" -name '*.tmp' -print -quit | grep -q .; then fail "$label: temp file left behind"; fi
}
fallback_health() {
  jq -e --arg src "$2" '.[$src].ok == true and .[$src].fallback == true and .[$src].stale == true' "$1" >/dev/null 2>&1
}

# --- teamsDb: cold failure writes nothing, warm stale cache survives --------
for mode in $MODES; do
  H=$(new_home "teams-cold-$mode")
  if run_mode "$H" "$mode" teams; then fail "teamsDb cold should fail under MOCK_MODE=$mode"; fi
  if find "$H/.cache" -name 'espn-*.json*' -print -quit | grep -q .; then fail "teamsDb cold=$mode wrote a poisoned cache"; fi
  if find "$H/.cache" -name '*.tmp' -print -quit | grep -q .; then fail "teamsDb cold=$mode left a temp file"; fi
done
H=$(new_home teams-warm)
run_mode "$H" "" teams || fail "teamsDb warm-up failed"
AT=$(jq -r '.at' "$H/.cache/espn-teams.json.meta")
for mode in $MODES; do
  expire_cache "$H"
  run_mode "$H" "$mode" teams || fail "teamsDb must fall back under MOCK_MODE=$mode"
  jq -e 'any(.[]; .abbr == "LYON" and .league == "fra.1")' "$TMP/out.json" >/dev/null 2>&1 ||
    fail "teamsDb fallback lost LYON under $mode"
  [ "$AT" = "$(jq -r '.at' "$H/.cache/espn-teams.json.meta")" ] || fail "teamsDb fallback refreshed fetchedAt under $mode"
  fallback_health "$H/.cache/football-health.json" teamsDb || fail "teamsDb health does not flag fallback under $mode"
  json_tree_clean "$H" "teamsDb MOCK_MODE=$mode"
done
pass "teamsDb survives 429/5xx/offline/truncated/oversized"

# --- extra: stale fallback keeps old output ---------------------------------
H=$(new_home extra)
run_mode "$H" "" extra --want-lg ned.1 || fail "extra warm-up failed"
AT=$(jq -r '.at' "$H/.cache/espn-extra.json.meta")
for mode in 429 trunc big offline; do
  expire_cache "$H"
  run_mode "$H" "$mode" extra --want-lg ned.1 || fail "extra must fall back under MOCK_MODE=$mode"
  jq -e 'any(.[]; .league == "ned.1" and .state == "post")' "$TMP/out.json" >/dev/null 2>&1 ||
    fail "extra fallback lost data under $mode"
  [ "$AT" = "$(jq -r '.at' "$H/.cache/espn-extra.json.meta")" ] || fail "extra fallback refreshed fetchedAt under $mode"
  fallback_health "$H/.cache/football-health.json" extra || fail "extra health does not flag fallback under $mode"
  json_tree_clean "$H" "extra MOCK_MODE=$mode"
done
pass "extra keeps its cache on degraded responses"

# --- histfull: stale fallback keeps grouped history -------------------------
H=$(new_home hist)
run_mode "$H" "" histfull --want-lg ned.1 || fail "histfull warm-up failed"
AT=$(jq -r '.at' "$H/.cache/espn-history.json.meta")
for mode in 429 big offline; do
  expire_cache "$H"
  run_mode "$H" "$mode" histfull --want-lg ned.1 || fail "histfull must fall back under MOCK_MODE=$mode"
  jq -e 'has("ned.1") and (.["ned.1"] | length) > 0' "$TMP/out.json" >/dev/null 2>&1 ||
    fail "histfull fallback lost history under $mode"
  [ "$AT" = "$(jq -r '.at' "$H/.cache/espn-history.json.meta")" ] || fail "histfull fallback refreshed fetchedAt under $mode"
  fallback_health "$H/.cache/football-health.json" histfull || fail "histfull health does not flag fallback under $mode"
  json_tree_clean "$H" "histfull MOCK_MODE=$mode"
done
pass "histfull falls back on degraded responses"

# --- knock and nextup: warm stale fallback, cold failure clean --------------
for name in knock nextup; do
  H=$(new_home "$name")
  if [ "$name" = "nextup" ]; then run_mode "$H" "" nextup --want-lg ned.1; else run_mode "$H" "" knock; fi ||
    fail "$name warm-up failed"
  META="$H/.cache/espn-$name.json.meta"
  AT=$(jq -r '.at' "$META")
  for mode in trunc 429; do
    expire_cache "$H"
    if [ "$name" = "nextup" ]; then run_mode "$H" "$mode" nextup --want-lg ned.1; else run_mode "$H" "$mode" knock; fi ||
      fail "$name must fall back under MOCK_MODE=$mode"
    jq -e 'type == "array" and length > 0' "$TMP/out.json" >/dev/null 2>&1 || fail "$name fallback lost data under $mode"
    [ "$AT" = "$(jq -r '.at' "$META")" ] || fail "$name fallback refreshed fetchedAt under $mode"
    fallback_health "$H/.cache/football-health.json" "$name" || fail "$name health does not flag fallback under $mode"
    json_tree_clean "$H" "$name MOCK_MODE=$mode"
  done
  C=$(new_home "$name-cold")
  if [ "$name" = "nextup" ]; then
    if run_mode "$C" trunc nextup --want-lg ned.1; then fail "$name cold degraded run must fail"; fi
  else
    if run_mode "$C" trunc knock; then fail "$name cold degraded run must fail"; fi
  fi
  if find "$C/.cache" -name 'espn-*.json*' -print -quit | grep -q .; then fail "$name cold failure wrote a cache"; fi
done
pass "knock and nextup survive degraded responses"

# --- scheds has no aggregate fallback: cold degraded response fails cleanly -
for mode in trunc big offline; do
  H=$(new_home "scheds-$mode")
  if run_mode "$H" "$mode" scheds; then fail "scheds must fail cold under MOCK_MODE=$mode"; fi
  if find "$H/.cache" -name 'espn-*.json*' -print -quit | grep -q .; then fail "scheds wrote a cache under MOCK_MODE=$mode"; fi
  if find "$H/.cache" -name '*.tmp' -print -quit | grep -q .; then fail "scheds left a temp file under MOCK_MODE=$mode"; fi
done
pass "scheds fails cleanly on degraded responses"

printf 'ALL DEGRADED-NETWORK TESTS PASSED\n'
