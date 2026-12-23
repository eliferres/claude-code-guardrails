# What every file in cases/ shares. Sourced, with tests/ as the working folder.
# Each case runs a real guard against a real payload in a throwaway project: no
# mocks, so a guard that quietly stops blocking fails here.
. ./fixture.sh

ROOT="$(cd .. && pwd)"
CMD_GUARD="$ROOT/tools/command-guard.sh"
LOCK_GUARD="$ROOT/tools/file-lock-guard.sh"
CLAIMS_GUARD="$ROOT/tools/claims-guard.sh"
SYNTAX_GUARD="$ROOT/tools/syntax-guard.sh"
PASSED=0
FAILED=0

ok()    { PASSED=$((PASSED + 1)); printf '  ok    %s\n' "$1"; }
bad()   { FAILED=$((FAILED + 1)); printf '  FAIL  %s\n        %s\n' "$1" "$2"; }
has()   { case "$2" in *"$1"*) return 0 ;; esac; return 1; }
lines() { printf '%s\n' "$@"; }

# run_in <command>: what the command guard says of a command run in the project $P.
run_in() { bash_payload_cwd "$1" "$P" | GUARDRAILS_PROJECT_DIR="$P" bash "$CMD_GUARD" 2>&1; }

# refuses <label> <command>... and allows <label> <command>...: the verdict every
# one of the commands must get. Each miss is reported.
refuses() { every_exit 2 "$@"; }
allows()  { every_exit 0 "$@"; }

every_exit() {
  local want="$1" label="$2" cmd out rc missed=0
  shift 2
  for cmd in "$@"; do
    out="$(run_in "$cmd")"; rc=$?
    [ "$rc" -eq "$want" ] || { missed=1; bad "$label" "$cmd -> exit $rc: $out"; }
  done
  [ "$missed" -eq 0 ] && ok "$label"
}

# finish: the last line of every file, its counts and its exit code.
finish() {
  printf '  %d passed, %d failed\n' "$PASSED" "$FAILED"
  [ "$FAILED" -eq 0 ]
}
