#!/usr/bin/env bash
# Fast suite: owl check, shell guards and offline data fixtures.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WIDGET="${WIDGET:-$HOME/.config/omalauncher/widgets/20-my-matches.owl}"
[ -f "$WIDGET" ] || WIDGET="$ROOT/widget/my-match.optimized.owl"
IMPORT="${IMPORT:-$HOME/.config/omalauncher/widgets/football_import.py}"
[ -f "$IMPORT" ] || IMPORT="$ROOT/scripts/football_import.py"
OWL_JAR="${OWL_JAR:-/tmp/opencode/owl.jar}"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

if [ -f "$OWL_JAR" ]; then
  java -jar "$OWL_JAR" check "$WIDGET"
  echo "PASS owl check"
else
  echo "SKIP owl check (set OWL_JAR to the owl checker jar)"
fi

bash -n "$ROOT/scripts/nat-crests.sh"
for f in "$IMPORT" "$ROOT/tests/test-audit-improvements.py"; do
  case "$f" in *.py) python3 -m py_compile "$f" ;; esac
done

bash "$ROOT/tests/test-games.sh" "$IMPORT"
bash "$ROOT/tests/test-league-scope.sh" "$IMPORT"
bash "$ROOT/tests/test-cache-meta.sh" "$IMPORT"
bash "$ROOT/tests/test-h2h.sh" "$IMPORT"
bash "$ROOT/tests/test-prefetch.sh" "$IMPORT"
python3 "$ROOT/tests/test-audit-improvements.py"
