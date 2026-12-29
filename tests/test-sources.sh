#!/usr/bin/env bash
# Offline shape and cache-fallback tests for the secondary sources.
set -euo pipefail

IMPORT="${1:?usage: test-sources.sh football_import.py}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

export FIXTURES="$ROOT/tests/fixtures"
export PATH="$ROOT/tests/bin:$PATH"
unset MOCK_MODE MOCK_INVALID MOCK_LOGO

pass() { printf 'PASS %s\n' "$1"; }
fail() {
  printf 'FAIL %s\n' "$1"
  tail -8 "$TMP"/err* 2>/dev/null || true
  exit 1
}
new_home() {
  local home="$TMP/$1"
  rm -rf "$home"
  mkdir -p "$home/.cache"
  printf '%s' "$home"
}
run() {
  local home=$1 out=$2; shift 2
  HOME="$home" MOCK_LOG="$TMP/curl.log" python3 "$IMPORT" "$@" >"$out" 2>"$TMP/err"
}
meta_ok() { [ -s "$1" ] && jq -e '.v == 1 and .ttl > 0 and .exp > .at' "$1" >/dev/null 2>&1; }

# --- scheds: 7 team-schedule responses -> rounds + anchors ------------------
H=$(new_home scheds)
: >"$TMP/curl.log"
run "$H" "$TMP/scheds.json" scheds || fail "scheds should succeed with fixtures"
jq -e '.rounds | type == "object" and length > 0' "$TMP/scheds.json" >/dev/null 2>&1 || fail "scheds output has no rounds"
jq -e '.anchors | type == "object" and length > 0' "$TMP/scheds.json" >/dev/null 2>&1 || fail "scheds output has no anchors"
jq -e '.anchors["fra.1"] | .jn > 0 and .at > 0' "$TMP/scheds.json" >/dev/null 2>&1 || fail "scheds anchor for fra.1 is incomplete"
jq -e '.rounds | to_entries | any(.key | startswith("fra.1:"))' "$TMP/scheds.json" >/dev/null 2>&1 || fail "scheds rounds do not carry fra.1 keys"
[ "$(grep -c -- '/schedule' "$TMP/curl.log" || true)" -eq 7 ] || fail "scheds did not request the seven schedule endpoints"
meta_ok "$H/.cache/espn-scheds.json.meta" || fail "scheds output cache lacks metadata"
pass "scheds builds rounds and anchors"

# --- teamsDb: catalogue shape, then cache fallback --------------------------
H=$(new_home teams)
run "$H" "$TMP/teams.json" teams || fail "teamsDb should succeed with a teams fixture"
jq -e 'type == "array" and length > 0' "$TMP/teams.json" >/dev/null 2>&1 || fail "teamsDb produced no catalogue"
jq -e 'any(.[]; .abbr == "LYON" and .league == "fra.1" and .tag == "L1" and .kind == "c" and .tid == "167")' \
  "$TMP/teams.json" >/dev/null 2>&1 || fail "teamsDb lost the LYON club entry"
jq -e 'any(.[]; .abbr == "LYON" and .league == "fra.1" and (.leagues | index("fra.1")) and (.leagues | index("uefa.europa")))' \
  "$TMP/teams.json" >/dev/null 2>&1 || fail "teamsDb lost a second league for LYON"
jq -e 'all(.[]; has("key") and has("name") and has("short") and has("abbr") and has("display") and has("logo") and has("league") and has("tag") and has("kind") and has("tid"))' \
  "$TMP/teams.json" >/dev/null 2>&1 || fail "teamsDb entry shape is incomplete"
meta_ok "$H/.cache/espn-teams.json.meta" || fail "teamsDb cache lacks metadata"
AT=$(jq -r '.at' "$H/.cache/espn-teams.json.meta")
MOCK_MODE=offline run "$H" "$TMP/teams-off.json" teams || fail "teamsDb should serve cache offline"
jq -e 'any(.[]; .abbr == "LYON" and .league == "fra.1")' "$TMP/teams-off.json" >/dev/null 2>&1 || fail "teamsDb offline fallback lost data"
[ "$AT" = "$(jq -r '.at' "$H/.cache/espn-teams.json.meta")" ] || fail "teamsDb fallback refreshed fetchedAt"
pass "teamsDb catalogue and offline fallback"

# --- extra: played matches, then offline fallback ---------------------------
H=$(new_home extra)
run "$H" "$TMP/extra.json" extra --want-lg ned.1 || fail "extra should succeed with fixtures"
jq -e 'any(.[]; .league == "ned.1" and .tag == "NED" and .state == "post" and .home.abbr == "AJAX")' \
  "$TMP/extra.json" >/dev/null 2>&1 || fail "extra lost the ned.1 played match"
meta_ok "$H/.cache/espn-extra-base.json.meta" || fail "extra base cache lacks metadata"
meta_ok "$H/.cache/espn-extra.json.meta" || fail "extra output cache lacks metadata"
AT=$(jq -r '.at' "$H/.cache/espn-extra.json.meta")
MOCK_MODE=offline run "$H" "$TMP/extra-off.json" extra --want-lg ned.1 || fail "extra should serve cache offline"
jq -e 'any(.[]; .league == "ned.1" and .state == "post")' "$TMP/extra-off.json" >/dev/null 2>&1 || fail "extra offline fallback lost data"
[ "$AT" = "$(jq -r '.at' "$H/.cache/espn-extra.json.meta")" ] || fail "extra fallback refreshed fetchedAt"
pass "extra output and offline fallback"

# --- knock: bracket shape, then empty-response cache fallback ---------------
H=$(new_home knock)
run "$H" "$TMP/knock.json" knock || fail "knock should succeed with UEFA fixtures"
jq -e 'type == "array" and length > 0' "$TMP/knock.json" >/dev/null 2>&1 || fail "knock produced no matches"
jq -e 'any(.[]; .league == "uefa.champions" and .tag == "C1" and (.home.abbr | length) > 0 and (.away.abbr | length) > 0)' \
  "$TMP/knock.json" >/dev/null 2>&1 || fail "knock match shape is incomplete"
jq -e 'any(.[]; .id == "uefa.champions:ucl-post-1" and .aggH == 3 and .aggA == 1 and .aggDone == true)' \
  "$TMP/knock.json" >/dev/null 2>&1 || fail "knock two-leg aggregate is missing"
meta_ok "$H/.cache/espn-knock.json.meta" || fail "knock cache lacks metadata"
AT=$(jq -r '.at' "$H/.cache/espn-knock.json.meta")
find "$H/.cache" -name '*.json.meta' -print0 | while IFS= read -r -d '' f; do
  jq '.exp=1' "$f" >"$f.t" && mv "$f.t" "$f"
done
mkdir -p "$TMP/empty"
FIXTURES="$TMP/empty" run "$H" "$TMP/knock-fb.json" knock || fail "knock should keep cache on empty response"
jq -e 'any(.[]; .id == "uefa.champions:ucl-post-1")' "$TMP/knock-fb.json" >/dev/null 2>&1 || fail "knock cache fallback lost data"
[ "$AT" = "$(jq -r '.at' "$H/.cache/espn-knock.json.meta")" ] || fail "knock fallback refreshed fetchedAt"
FIXTURES="$ROOT/tests/fixtures"
pass "knock bracket and cache fallback"

# --- nextup: upcoming matches, then empty-response cache fallback -----------
H=$(new_home nextup)
run "$H" "$TMP/next.json" nextup --want-lg ned.1 || fail "nextup should succeed with fixtures"
jq -e 'any(.[]; .league == "ned.1" and .state == "pre" and .tag == "NED")' "$TMP/next.json" >/dev/null 2>&1 || fail "nextup shape is incomplete"
meta_ok "$H/.cache/espn-nextup.json.meta" || fail "nextup cache lacks metadata"
AT=$(jq -r '.at' "$H/.cache/espn-nextup.json.meta")
find "$H/.cache" -name '*.json.meta' -print0 | while IFS= read -r -d '' f; do
  jq '.exp=1' "$f" >"$f.t" && mv "$f.t" "$f"
done
mkdir -p "$TMP/empty"
FIXTURES="$TMP/empty" run "$H" "$TMP/next-fb.json" nextup --want-lg ned.1 || fail "nextup should keep cache on empty response"
jq -e 'any(.[]; .state == "pre")' "$TMP/next-fb.json" >/dev/null 2>&1 || fail "nextup fallback lost fixtures"
[ "$AT" = "$(jq -r '.at' "$H/.cache/espn-nextup.json.meta")" ] || fail "nextup fallback refreshed fetchedAt"
FIXTURES="$ROOT/tests/fixtures"
pass "nextup fixtures and cache fallback"

# --- histfull: grouped history, then offline fallback -----------------------
H=$(new_home hist)
run "$H" "$TMP/hist.json" histfull --want-lg ned.1 || fail "histfull should succeed with fixtures"
jq -e 'has("ned.1") and (.["ned.1"] | length) > 0' "$TMP/hist.json" >/dev/null 2>&1 || fail "histfull produced no ned.1 history"
jq -e --arg lg "ned.1" '.[$lg][] | has("id") and has("league") and has("at") and has("home") and has("away")' \
  "$TMP/hist.json" >/dev/null 2>&1 || fail "histfull match shape is incomplete"
meta_ok "$H/.cache/espn-history.json.meta" || fail "histfull cache lacks metadata"
AT=$(jq -r '.at' "$H/.cache/espn-history.json.meta")
MOCK_MODE=offline run "$H" "$TMP/hist-off.json" histfull --want-lg ned.1 || fail "histfull should serve cache offline"
jq -e 'has("ned.1") and (.["ned.1"] | length) > 0' "$TMP/hist-off.json" >/dev/null 2>&1 || fail "histfull fallback lost data"
[ "$AT" = "$(jq -r '.at' "$H/.cache/espn-history.json.meta")" ] || fail "histfull fallback refreshed fetchedAt"
pass "histfull grouping and offline fallback"

printf 'ALL SOURCES TESTS PASSED\n'
