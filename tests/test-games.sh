#!/usr/bin/env bash
# Offline regression tests for the shared football importer (games path).
set -euo pipefail

IMPORT="${1:?usage: test-games.sh football_import.py}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
FIXTURES="$ROOT/tests/fixtures"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

export PATH="$ROOT/tests/bin:$PATH"
export FIXTURES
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
run_games() {
  local home=$1; shift
  HOME="$home" MOCK_LOG="$TMP/curl.log" python3 "$IMPORT" games "$@" >"$TMP/out.json" 2>"$TMP/err"
}
meta_ok() { [ -s "$1" ] && jq -e '.v == 1 and .ttl > 0 and .exp > .at' "$1" >/dev/null 2>&1; }
assert_match() {
  jq -e --arg a "$2" 'length > 0 and ([.[] | .home.abbr, .away.abbr] | index($a) != null)' "$TMP/out.json" >/dev/null 2>&1 ||
    fail "$1"
}

# --- static guards -----------------------------------------------------------
grep -q -- '--max-filesize' "$IMPORT" || fail "HTTP fetch must bound response size"
grep -q -- '--max-redirs' "$IMPORT" || fail "HTTP fetch must forbid redirects"
grep -q 'scoreboard_validator' "$IMPORT" || fail "scoreboard responses must be validated"
grep -q 'def key_lock' "$IMPORT" || fail "shared cache locks are missing"
pass "static guards"

# --- full league fallback and metadata --------------------------------------
H=$(new_home full)
: >"$TMP/curl.log"
run_games "$H" --want ARS || fail "games should succeed with the full league list"
assert_match "full list finds ARS" "ARS"
meta_ok "$H/.cache/espn-games.json.meta" || fail "games cache lacks metadata"
[ -s "$H/.cache/football-health.json" ] || fail "health metadata was not written"
if find "$H/.cache" -name '*.tmp' -print -quit | grep -q .; then fail "games left a temp file"; fi
pass "full list finds ARS"

# --- atomic crest download and stale cleanup --------------------------------
H=$(new_home crest)
LOGO="$H/.cache/espn-logos/soccer"
mkdir -p "$LOGO/.stale.lock"
touch -d '20 minutes ago' "$LOGO/.stale.lock"
printf 'x' >"$LOGO/.stale.tmp"
touch -d '20 minutes ago' "$LOGO/.stale.tmp"
MOCK_LOGO=1 MOCK_LOG="$TMP/curl.log" HOME="$H" python3 "$IMPORT" games --want ARS >"$TMP/out.json" 2>"$TMP/err" ||
  fail "games should download a crest"
find "$LOGO" -name '*.png' | grep -q . || fail "crest was not stored"
[ ! -e "$LOGO/.stale.lock" ] && [ ! -e "$LOGO/.stale.tmp" ] || fail "stale crest residue was not cleaned"
if find "$LOGO" \( -name '.*.tmp' -o -name '.*.lock' \) | grep -q .; then
  fail "crest download left a temp file or lock"
fi
pass "crests download atomically"

# --- dynamic league list -----------------------------------------------------
H=$(new_home dyn)
run_games "$H" --want LYON --want-lg fra.1 || fail "games with fra.1 failed"
assert_match "fra.1 finds LYON" "LYON"
run_games "$H" --want ARS --want-lg eng.1 || fail "games with eng.1 failed"
assert_match "eng.1 finds ARS" "ARS"
pass "dynamic league lists work"

# --- invalid responses never poison caches ----------------------------------
H=$(new_home invalid)
if MOCK_INVALID=1 run_games "$H" --want LYON --want-lg fra.1; then fail "invalid response must fail cold"; fi
if find "$H/.cache" -name 'espn-*.json' -print -quit | grep -q .; then fail "invalid response wrote an output cache"; fi
if find "$H/.cache" -name '*.tmp' -print -quit | grep -q .; then fail "invalid response left a temp file"; fi
run_games "$H" --want LYON --want-lg fra.1 || fail "valid response after invalid one should succeed"
assert_match "recovery after invalid response" "LYON"
pass "invalid response does not poison cache"

# --- transient failures cold => failure, no poisoned cache ------------------
for mode in 429 500 503 offline trunc big; do
  H=$(new_home "trans-$mode")
  if MOCK_MODE=$mode run_games "$H" --want LYON --want-lg fra.1; then fail "MOCK_MODE=$mode should fail cold"; fi
  if find "$H/.cache" -name 'espn-games.json*' -print -quit | grep -q .; then
    fail "MOCK_MODE=$mode wrote a games cache"
  fi
done
pass "429/5xx/offline/truncated/oversized fail cleanly"

# --- stale raw cache serves offline, health records fallback ----------------
H=$(new_home offline)
run_games "$H" --want LYON --want-lg fra.1 || fail "offline warm-up failed"
AT=$(jq -r '.at' "$H/.cache/espn-games.json.meta")
# expire output and raw metadata to force the fallback path
for f in "$H/.cache/espn-games.json.meta" "$H/.cache/football-raw/scoreboard"/*/*.json.meta; do
  [ -f "$f" ] && jq '.exp=1' "$f" >"$f.t" && mv "$f.t" "$f"
done
MOCK_MODE=offline run_games "$H" --want LYON --want-lg fra.1 || fail "offline must fall back to raw cache"
assert_match "offline serves stale cache" "LYON"
[ "$AT" = "$(jq -r '.at' "$H/.cache/espn-games.json.meta")" ] || fail "offline fallback refreshed output timestamp"
jq -e '.games.ok == true and .games.fallback == true and .games.stale == true' "$H/.cache/football-health.json" >/dev/null ||
  fail "health did not record cache fallback"
pass "offline cache fallback and health"

# --- fresh output cache avoids any network call -----------------------------
H=$(new_home cachehit)
run_games "$H" --want LYON --want-lg fra.1 || fail "cache-hit warm-up failed"
: >"$TMP/curl.log"
MOCK_MODE=offline run_games "$H" --want LYON --want-lg fra.1 || fail "fresh output cache should be served"
[ ! -s "$TMP/curl.log" ] || fail "fresh output cache still made network calls"
pass "output cache short-circuits network"

# --- raw month cache is shared and immutable for past months ---------------
H=$(new_home share)
: >"$TMP/curl.log"
run_games "$H" --want LYON --want-lg fra.1 || fail "raw warm-up failed"
N1=$(grep -c 'scoreboard' "$TMP/curl.log" || true)
: >"$TMP/curl.log"
run_games "$H" --want LYON --want-lg fra.1 || fail "raw second run failed"
N2=$(grep -c 'scoreboard' "$TMP/curl.log" || true)
[ "$N2" -le 1 ] || fail "second run refetched scoreboards ($N1 -> $N2)"
pass "shared raw scoreboard cache"

# --- SIG changes with league list -------------------------------------------
H=$(new_home sig)
run_games "$H" --want LYON --want-lg fra.1 || fail "sig run 1 failed"
SIG1=$(cat "$H/.cache/espn-games.sig")
run_games "$H" --want LYON --want-lg eng.1 || fail "sig run 2 failed"
SIG2=$(cat "$H/.cache/espn-games.sig")
[ "$SIG1" != "$SIG2" ] || fail "SIG must change with WANTLG"
jq -e --arg s "$SIG2" '.sig == $s' "$H/.cache/espn-games.json.meta" >/dev/null || fail "output meta lacks current signature"
pass "SIG tracks league list"

# --- CLI quoting: quotes in values cannot execute code ----------------------
H=$(new_home inject)
PWN="$TMP/pwned"
run_games "$H" --want "LYON'; touch $PWN; echo '" --want-lg fra.1 || true
[ ! -e "$PWN" ] || fail "favourite value was interpreted by a shell"
pass "values are not reinterpreted by a shell"

# --- live gate: no live match, no network call ------------------------------
H=$(new_home live)
mkdir -p "$H/.cache"
printf '[]' >"$H/.cache/espn-live-index.json"
: >"$TMP/curl.log"
HOME="$H" MOCK_LOG="$TMP/curl.log" python3 "$IMPORT" live --want LYON >"$TMP/live.json" 2>"$TMP/err" ||
  fail "live should exit 0 with no candidate"
if grep -q 'site.api.espn.com' "$TMP/curl.log"; then fail "live made a network call without candidate"; fi
jq -e '(.items // []) | length == 0' "$TMP/live.json" >/dev/null 2>&1 || fail "idle live output must be empty"
pass "live gate makes no call when idle"

printf 'ALL TESTS PASSED\n'
