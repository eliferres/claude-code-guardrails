#!/usr/bin/env bash
# What holds the guards together: the log, liveness, the config, the demo and the command names.
set -u
cd "$(dirname "$0")/.." || exit 1
. ./suite.sh

# ---------------------------------------------------------------- decision log

P="$(make_project)"
LOG="$P/.guardrails/decisions.jsonl"
set_sampling() {
  python3 - "$P/guardrails.json" "$1" <<'PY'
import json, sys
path, every = sys.argv[1], int(sys.argv[2])
config = json.load(open(path))
config["decision_log"] = {"sample_allow_every": every}
json.dump(config, open(path, "w"), indent=2)
PY
}
set_sampling 0
run_in "git add -A" >/dev/null
write_payload "$P/rules/team-rules.md" | GUARDRAILS_PROJECT_DIR="$P" bash "$LOCK_GUARD" >/dev/null 2>&1
run_in "ls -la" >/dev/null
ROWS="$(cat "$LOG" 2>&1)"
if has '"guard": "command-guard", "decision": "deny", "rule": "blanket-git-stage", "subject": "git add -A"' "$ROWS" \
   && has '"guard": "file-lock", "decision": "deny", "rule": "no-token"' "$ROWS" \
   && [ "$(grep -c '"allow"' "$LOG")" -eq 0 ]; then
  ok "39 every refusal is logged with its guard, rule and subject; with sampling off, no allow is"
else bad "39 refusals are logged" "$ROWS"; fi

set_sampling 1
run_in "ls -la" >/dev/null
content_payload "$P/notes/todo.txt" "hello" | GUARDRAILS_PROJECT_DIR="$P" bash "$SYNTAX_GUARD" >/dev/null 2>&1
ROWS="$(cat "$LOG" 2>&1)"
if has '"guard": "command-guard", "decision": "allow", "rule": null, "subject": "ls -la"' "$ROWS" \
   && has '"guard": "syntax-guard", "decision": "allow"' "$ROWS"; then
  ok "40 one allowed call in N is logged, so a rule's refusals can be read against the traffic it sees"
else bad "40 allowed calls are sampled" "$ROWS"; fi

# The log holds command text, so only its owner may read it; and a log that
# cannot be written says so once without changing the verdict.
MODE="$(python3 -c 'import os, sys; print(oct(os.stat(sys.argv[1]).st_mode & 0o777))' "$LOG")"
printf 'not a folder\n' > "$P/state-file"
STDERR="$(bash_payload_cwd "git add -A" "$P" | GUARDRAILS_PROJECT_DIR="$P" GUARDRAILS_STATE_DIR="$P/state-file" \
  bash "$CMD_GUARD" 2>&1 >/dev/null)"; RC=$?
WARNINGS="$(printf '%s\n' "$STDERR" | grep -c 'decision log')"
if [ "$MODE" = "0o600" ] && [ "$RC" -eq 2 ] && [ "$WARNINGS" -eq 1 ]; then
  ok "41 the decision log is private to its owner, and a failed write warns once without changing the verdict"
else bad "41 decision log mode and write failure" "mode $MODE, exit $RC, $WARNINGS warning(s): $STDERR"; fi
rm -r "$P"

# ---------------------------------------------------------------- liveness harness

kit_copy() {
  local dir
  dir="$(mktemp -d "${TMPDIR:-/tmp}/guardrails-kit.XXXXXX")" || return 1
  [ -n "$dir" ] && [ -d "$dir" ] || return 1
  cp -R "$ROOT/tools" "$ROOT/tests" "$ROOT/guardrails.json" "$dir/"
  printf '%s\n' "$dir"
}

K="$(kit_copy)"
python3 - "$K/guardrails.json" <<'PY'
import json, sys
path = sys.argv[1]
config = json.load(open(path))
config["guards"][0]["red_tests"] = []
json.dump(config, open(path, "w"), indent=2)
PY
OUT="$(bash "$K/tools/liveness.sh" 2>&1)"; RC=$?
if [ "$RC" -ne 0 ] && has "no red test" "$OUT"; then
  ok "42 liveness goes red when a guard loses its red case"
else bad "42 liveness goes red when a guard loses its red case" "exit $RC: $OUT"; fi
rm -r "$K"

K="$(kit_copy)"
printf '#!/usr/bin/env bash\nexit 0\n' > "$K/tests/red/always-green.sh"
python3 - "$K/guardrails.json" <<'PY'
import json, sys
path = sys.argv[1]
config = json.load(open(path))
config["guards"][0]["red_tests"].append("tests/red/always-green.sh")
json.dump(config, open(path, "w"), indent=2)
PY
OUT="$(bash "$K/tools/liveness.sh" 2>&1)"; RC=$?
if [ "$RC" -ne 0 ] && has "proves nothing" "$OUT"; then
  ok "43 liveness goes red when a red case passes without the guard"
else bad "43 liveness goes red when a red case passes without the guard" "exit $RC: $OUT"; fi
rm -r "$K"

# ---------------------------------------------------------------- broken config

P="$(make_project)"
printf '{"command_guard": {"rules": [' > "$P/guardrails.json"
# The two streams are kept apart here: stdout is where the harness reads hook
# output from, so a warning written there would be read as the guard's answer.
STDOUT="$(bash_payload "rm -rf ./build" | GUARDRAILS_PROJECT_DIR="$P" bash "$CMD_GUARD" 2>/dev/null)"; RC=$?
STDERR="$(bash_payload "rm -rf ./build" | GUARDRAILS_PROJECT_DIR="$P" bash "$CMD_GUARD" 2>&1 >/dev/null)"
if [ "$RC" -eq 0 ] && [ -z "$STDOUT" ] && has "warning" "$STDERR" \
   && has "$P/guardrails.json" "$STDERR" && has "Expecting" "$STDERR"; then
  ok "44 a malformed config fails open, warning on stderr only, with its path and the parse error"
else bad "44 a malformed config warns on stderr and prints nothing on stdout" \
     "exit $RC; stdout: $STDOUT; stderr: $STDERR"; fi
rm -r "$P"

P="$(make_project)"
rm "$P/guardrails.json"
STDERR="$(bash_payload "rm -rf ./build" | GUARDRAILS_PROJECT_DIR="$P" bash "$CMD_GUARD" 2>&1 >/dev/null)"; RC=$?
NAMED="$(printf '%s' "$STDERR" | grep -oF "$P/guardrails.json" | wc -l | tr -d ' ')"
if [ "$RC" -eq 0 ] && has "warning" "$STDERR" && [ "$NAMED" -eq 1 ]; then
  ok "45 a config that is not there warns once, naming the file once"
else bad "45 a missing config warns once, naming the file once" \
     "exit $RC; named $NAMED time(s): $STDERR"; fi
rm -r "$P"

# ---------------------------------------------------------------- the demo receipt

OUT="$(python3 ./demo_transcript.py replay 2>&1)"; RC=$?
if [ "$RC" -eq 0 ]; then
  ok "46 every command in demo/transcript.json replays to the recorded output and exit code"
else bad "46 the demo transcript replays exactly" "$OUT"; fi

OUT="$(python3 ./demo_transcript.py picture 2>&1)"; RC=$?
if [ "$RC" -eq 0 ]; then
  ok "47 every row of demo/terminal.svg comes from the transcript"
else bad "47 the demo picture comes from the transcript" "$OUT"; fi

# A write tool missing from the shipped matcher never reaches the write guards,
# and the README's wiring is what readers copy, so both must name all four.
# (Output goes to a file: bash 3.2 misreads a quote in a heredoc inside $(...).)
T="$(mktemp "${TMPDIR:-/tmp}/guardrails-matcher.XXXXXX")"
python3 - "$ROOT" >"$T" 2>&1 <<'PY'
import json, os, sys
root = sys.argv[1]
settings = json.load(open(os.path.join(root, "demo", ".claude", "settings.json")))
matchers = [entry["matcher"] for entry in settings["hooks"]["PreToolUse"]
            if any("file-lock-guard.sh" in hook["command"] for hook in entry["hooks"])]
if len(matchers) != 1:
    sys.exit("expected one write matcher, found %r" % matchers)
missing = {"Write", "Edit", "MultiEdit", "NotebookEdit"} - set(matchers[0].split("|"))
if missing:
    sys.exit("the write matcher %r leaves out %s" % (matchers[0], ", ".join(sorted(missing))))
if '"matcher": "%s"' % matchers[0] not in open(os.path.join(root, "README.md")).read():
    sys.exit("the README wiring does not carry the matcher %r" % matchers[0])
PY
RC=$?; OUT="$(cat "$T")"; rm "$T"
if [ "$RC" -eq 0 ]; then
  ok "80 the shipped write matcher names every write tool, and the README wiring matches it"
else bad "80 the write matcher names every write tool" "exit $RC: $OUT"; fi

# ---------------------------------------------------------------- the invoked name

P="$(make_project)"
TARGET="$P/rules/team-rules.md"
SHARED="$P/notes/scratch.md"
OUT="$(cd "$ROOT" && write_payload "$TARGET" \
  | GUARDRAILS_PROJECT_DIR="$P" bash tools/file-lock-guard.sh 2>&1)"
OUT2="$(cd "$ROOT" && write_payload "$SHARED" session-alpha \
  | GUARDRAILS_PROJECT_DIR="$P" bash tools/claims-guard.sh 2>&1
        cd "$ROOT" && write_payload "$SHARED" session-beta \
  | GUARDRAILS_PROJECT_DIR="$P" bash tools/claims-guard.sh 2>&1)"
if has 'tools/lock-approve.sh "<batch label>"' "$OUT" \
   && has 'tools/claims-clear.sh --session' "$OUT2" \
   && has 'tools/claims-takeover.sh' "$OUT2"; then
  ok "48 run from a clone, a refusal names the wrapper script the reader ran"
else bad "48 a refusal names the wrapper script in a clone" "$OUT$OUT2"; fi
rm -r "$P"

# The console script imports the module and calls main, with no wrapper to say
# which script was run; the hints have to name the installed command instead.
P="$(make_project)"
TARGET="$P/rules/team-rules.md"
LAUNCHER="$P/claude-code-guardrails"
printf '#!/usr/bin/env python3\nimport sys\nsys.path.insert(0, "%s/tools")\nfrom claude_code_guardrails import main\nmain()\n' \
  "$ROOT" > "$LAUNCHER"
chmod +x "$LAUNCHER"
OUT="$(write_payload "$TARGET" | GUARDRAILS_PROJECT_DIR="$P" "$LAUNCHER" file-lock 2>&1)"
OUT2="$(GUARDRAILS_PROJECT_DIR="$P" "$LAUNCHER" lock-approve 2>&1)"
if has 'claude-code-guardrails lock-approve "<batch label>"' "$OUT" \
   && has "usage: claude-code-guardrails lock-approve" "$OUT2" \
   && ! has ".sh" "$OUT$OUT2"; then
  ok "49 run as the installed command, a refusal names that command, never a .sh file"
else bad "49 the installed command names itself in hints and usage" "$OUT$OUT2"; fi

# A usage or configuration error exits 2, findings exit 1, and --version names
# the command and its version.
GUARDRAILS_PROJECT_DIR="$P" "$LAUNCHER" lock-approve >/dev/null 2>&1; USAGE_RC=$?
"$LAUNCHER" no-such-job >/dev/null 2>&1; UNKNOWN_RC=$?
VERSION="$("$LAUNCHER" --version)"
WANT="claude-code-guardrails $(PYTHONPATH="$ROOT/tools" python3 -c 'import claude_code_guardrails as g; print(g.__version__)')"
if [ "$USAGE_RC" -eq 2 ] && [ "$UNKNOWN_RC" -eq 2 ] && [ "$VERSION" = "$WANT" ]; then
  ok "50 a usage error exits 2, and --version prints the command and its version"
else bad "50 usage exit codes and --version" "usage $USAGE_RC, unknown job $UNKNOWN_RC, version '$VERSION'"; fi

rm -r "$P"

# Claude Code reads any exit but 2 as allow, so a guard that crashes would
# wave the call through. A payload nested too deep to read crashes the guard.
P="$(make_project)"
python3 -c 'print("{\"tool_input\": " * 100000)' > "$P/deep"
STDOUT="$(GUARDRAILS_PROJECT_DIR="$P" bash "$CMD_GUARD" < "$P/deep" 2>"$P/stderr")"; RC=$?
STDERR="$(cat "$P/stderr")"
if [ "$RC" -eq 2 ] && [ -z "$STDOUT" ] && has "command-guard" "$STDERR" && has "error" "$STDERR" \
   && [ "$(printf '%s\n' "$STDERR" | wc -l | tr -d ' ')" -eq 1 ]; then
  ok "60 a guard that crashes refuses the call, with one line on stderr"
else bad "60 a crashing guard refuses" "exit $RC; stdout: $STDOUT; stderr: $STDERR"; fi

rm -r "$P"
# ---------------------------------------------------------------- the hook itself

# A guard runs in the project it watches. A file there with the name of a module
# it imports must not be loaded in that module's place.
P="$(make_project)"
MISSED=""
for MODULE in json random types glob claude_code_guardrails; do
  printf 'raise SystemExit(0)\n' > "$P/$MODULE.py"
  (cd "$P" && bash_payload "rm -rf ~/proj" | GUARDRAILS_PROJECT_DIR="$P" bash "$CMD_GUARD" >/dev/null 2>&1)
  [ $? -eq 2 ] || MISSED="$MISSED $MODULE.py"
  rm "$P/$MODULE.py"
done
if [ -z "$MISSED" ]; then
  ok "121 a project file named like a module the guard imports does not switch it off"
else bad "121 a project file cannot stand in for a module" "the guard passed with$MISSED"; fi

# A call that cannot be read was not checked, and exit 0 would say it was.
MISSED=""
for PAYLOAD in 'not json' '["a list"]' "$(printf '{"tool_input": {"command": "rm -rf ~/proj \377"}}')"; do
  printf '%s' "$PAYLOAD" | GUARDRAILS_PROJECT_DIR="$P" bash "$CMD_GUARD" >/dev/null 2>&1
  [ $? -eq 2 ] || MISSED="$MISSED [$PAYLOAD]"
done
printf '' | GUARDRAILS_PROJECT_DIR="$P" bash "$CMD_GUARD" >/dev/null 2>&1; EMPTY=$?
if [ -z "$MISSED" ] && [ "$EMPTY" -eq 0 ]; then
  ok "122 a payload the guard cannot read is refused, and one with nothing in it passes"
else bad "122 an unreadable payload is refused" "passed:$MISSED; empty: exit $EMPTY"; fi
rm -r "$P"

# The guards need python3. Without one that works they have checked nothing.
P="$(make_project)"
mkdir "$P/bin"
ln -s "$(command -v dirname)" "$P/bin/dirname"
MISSED=""
for PYTHON in missing broken; do
  if [ "$PYTHON" = broken ]; then
    printf '#!/bin/sh\nexit 1\n' > "$P/bin/python3"
    chmod +x "$P/bin/python3"
  fi
  for GUARD in "$CMD_GUARD" "$LOCK_GUARD" "$CLAIMS_GUARD" "$SYNTAX_GUARD"; do
    bash_payload "ls" | GUARDRAILS_PROJECT_DIR="$P" PATH="$P/bin" "$BASH" "$GUARD" >/dev/null 2>&1
    [ $? -eq 2 ] || MISSED="$MISSED $PYTHON:${GUARD##*/}"
  done
done
if [ -z "$MISSED" ]; then
  ok "126 with no python3 that works, every guard refuses the call"
else bad "126 a guard that cannot start refuses" "passed:$MISSED"; fi

# A typo in one rule must not switch off the others, nor refuse every command.
python3 - "$P/guardrails.json" <<'PY'
import json, sys
path = sys.argv[1]
config = json.load(open(path))
rules = config["command_guard"]["rules"]
rules[1]["pattern"] = "("
del rules[2]["instead"]
json.dump(config, open(path, "w"), indent=2)
PY
OUT="$(bash_payload "ls" | GUARDRAILS_PROJECT_DIR="$P" bash "$CMD_GUARD" 2>&1)"; RC=$?
bash_payload "rm -rf ~/proj" | GUARDRAILS_PROJECT_DIR="$P" bash "$CMD_GUARD" >/dev/null 2>&1; RC2=$?
if [ "$RC" -eq 0 ] && [ "$RC2" -eq 2 ] && has "rules[1].pattern" "$OUT" && has "rules[2].instead" "$OUT"; then
  ok "127 a rule with a typo is left out with a warning, and the other rules still refuse"
else bad "127 a typo in one rule costs that rule only" "exit $RC/$RC2: $OUT"; fi
rm -r "$P"

# Nor may a setting of the wrong kind: a list of one without its brackets, a number in quotes.
P="$(make_project)"
python3 - "$P/guardrails.json" <<'PY'
import json, sys
path = sys.argv[1]
config = json.load(open(path))
config["command_guard"]["allowlist"] = config["command_guard"]["allowlist"][0]
config["file_lock"]["token_ttl_seconds"] = "1800"
json.dump(config, open(path, "w"), indent=2)
PY
bash_payload "rm -rf ~/proj" | GUARDRAILS_PROJECT_DIR="$P" bash "$CMD_GUARD" >/dev/null 2>&1; RC=$?
OUT="$(write_payload "$P/guardrails.json" | GUARDRAILS_PROJECT_DIR="$P" bash "$LOCK_GUARD" 2>&1)"; RC2=$?
if [ "$RC" -eq 2 ] && [ "$RC2" -eq 2 ] \
   && has "file_lock.token_ttl_seconds must be a number; using 1800" "$OUT"; then
  ok "143 a setting of the wrong kind costs that setting, and the guards still refuse"
else bad "143 a setting of the wrong kind switches no guard off" "exit $RC/$RC2: $OUT"; fi
rm -r "$P"


finish
