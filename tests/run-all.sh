#!/usr/bin/env bash
# Full gate: the fast suite plus slow source/degraded/concurrency tests.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
IMPORT="${IMPORT:-$HOME/.config/omalauncher/widgets/football_import.py}"
[ -f "$IMPORT" ] || IMPORT="$ROOT/scripts/football_import.py"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

"$ROOT/tests/run.sh"

bash "$ROOT/tests/test-sources.sh" "$IMPORT"
bash "$ROOT/tests/test-degraded.sh" "$IMPORT"
bash "$ROOT/tests/test-cache-concurrency.sh" "$IMPORT"
python3 "$ROOT/tests/test-xg-cache.py"

printf 'ALL SLOW SOURCE TESTS PASSED\n'
