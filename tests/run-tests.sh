#!/usr/bin/env bash
# The whole suite: the numbered cases, one file of cases/ for each topic, and the
# Python tests of the parts. They run side by side and report in order.
# usage: run-tests.sh [topic...]   run-tests.sh folders runs cases/folders.sh alone
set -u
cd "$(dirname "$0")/.." || exit 1

RESULTS="$(mktemp -d "${TMPDIR:-/tmp}/guardrails-tests.XXXXXX")" || exit 1
if [ $# -eq 0 ]; then
  for FILE in tests/cases/*.sh; do set -- "$@" "$(basename "$FILE" .sh)"; done
  set -- "$@" python
fi

# run <topic>: leaves its report in $RESULTS, and its name in .failed if it failed.
run() {
  local command=(bash "tests/cases/$1.sh")
  [ "$1" = python ] && command=(python3 -m unittest)
  "${command[@]}" > "$RESULTS/$1" 2>&1 || printf '%s\n' "$1" >> "$RESULTS/.failed"
}

for TOPIC in "$@"; do run "$TOPIC" & done
wait
for TOPIC in "$@"; do
  printf '\n%s\n' "$TOPIC"
  cat "$RESULTS/$TOPIC"
done

FAILED="$(cat "$RESULTS/.failed" 2>/dev/null)"
rm -r "$RESULTS"
[ -z "$FAILED" ] || { printf '\nFAILED: %s\n' "$(printf '%s' "$FAILED" | tr '\n' ' ')"; exit 1; }
printf '\nevery topic passed\n'
