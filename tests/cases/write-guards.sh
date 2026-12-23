#!/usr/bin/env bash
# The guards on the write tools: the protected-file lock, the claims and the syntax guard.
set -u
cd "$(dirname "$0")/.." || exit 1
. ./suite.sh

# ---------------------------------------------------------------- protected-file lock

P="$(make_project)"
TARGET="$P/rules/team-rules.md"
OUT="$(write_payload "$TARGET" | GUARDRAILS_PROJECT_DIR="$P" bash "$LOCK_GUARD" 2>&1)"; RC=$?
if [ "$RC" -eq 2 ] && has "lock-approve.sh" "$OUT" && has "$TARGET" "$OUT"; then
  ok "23 a protected write with no token is refused, and the refusal names the mint command"
else bad "23 a protected write with no token is refused" "exit $RC: $OUT"; fi

GUARDRAILS_PROJECT_DIR="$P" bash "$ROOT/tools/lock-approve.sh" "rules refresh" "$TARGET" >/dev/null
OUT="$(write_payload "$TARGET" | GUARDRAILS_PROJECT_DIR="$P" bash "$LOCK_GUARD" 2>&1)"; RC=$?
if [ "$RC" -eq 0 ]; then
  ok "24 a minted token lets the named file through"
else bad "24 a minted token lets the named file through" "exit $RC: $OUT"; fi

OUT="$(write_payload "$P/guardrails.json" | GUARDRAILS_PROJECT_DIR="$P" bash "$LOCK_GUARD" 2>&1)"; RC=$?
if [ "$RC" -eq 2 ] && has "does not cover this file" "$OUT"; then
  ok "25 a live token does not cover a file outside its batch"
else bad "25 a live token does not cover a file outside its batch" "exit $RC: $OUT"; fi

printf 'batch: yesterday\nexpires: 1000000000\nfiles:\n%s\n' "$TARGET" > "$P/.guardrails/lock-approval.token"
OUT="$(write_payload "$TARGET" | GUARDRAILS_PROJECT_DIR="$P" bash "$LOCK_GUARD" 2>&1)"; RC=$?
if [ "$RC" -eq 2 ] && has "expired" "$OUT"; then
  ok "26 an expired token is refused and says so"
else bad "26 an expired token is refused and says so" "exit $RC: $OUT"; fi
rm -r "$P"

# ---------------------------------------------------------------- cross-session claims

P="$(make_project)"
SHARED="$P/notes/scratch.md"
claim() { write_payload "$SHARED" "$1" | GUARDRAILS_PROJECT_DIR="$P" bash "$CLAIMS_GUARD" 2>&1; }

claim session-alpha >/dev/null
OUT="$(claim session-beta)"; RC=$?
GUARDRAILS_PROJECT_DIR="$P" bash "$ROOT/tools/claims-clear.sh" --session session-alpha >/dev/null </dev/null
AFTER="$(claim session-beta)"; AFTER_RC=$?
if [ "$RC" -eq 2 ] && has "session-alpha" "$OUT" && has "minutes ago" "$OUT" && [ "$AFTER_RC" -eq 0 ]; then
  ok "27 the second session is refused naming the holder and its age, and clearing releases it"
else bad "27 collision is refused with holder and age, then cleared" "exit $RC / after $AFTER_RC: $OUT$AFTER"; fi
rm -r "$P"

P="$(make_project)"
SHARED="$P/notes/scratch.md"
claim session-alpha >/dev/null
GUARDRAILS_PROJECT_DIR="$P" GUARDRAILS_SESSION_ID=session-beta \
  bash "$ROOT/tools/claims-takeover.sh" "$SHARED" "release is blocked on this file" >/dev/null
OUT="$(claim session-beta)"; RC=$?
LEDGER="$(cat "$P/.guardrails/takeover-ledger.jsonl" 2>&1)"
if [ "$RC" -eq 0 ] && has '"displaced_session": "session-alpha"' "$LEDGER" \
   && has "release is blocked on this file" "$LEDGER"; then
  ok "28 a takeover lets the winner write and ledgers what the loser was holding"
else bad "28 a takeover ledgers the displaced session" "exit $RC; ledger: $LEDGER"; fi
rm -r "$P"

# ---------------------------------------------------------------- syntax guard

P="$(make_project)"
SYNTAX_GUARD="$ROOT/tools/syntax-guard.sh"
write_file() { content_payload "$P/$1" "$2" | GUARDRAILS_PROJECT_DIR="$P" bash "$SYNTAX_GUARD" 2>&1; }

OUT="$(write_file hook.sh "$(printf '#!/usr/bin/env bash\nif true; then\n  echo ok\n')")"; RC=$?
OUT2="$(write_file hook.py "$(printf 'def check(:\n    pass\n')")"; RC2=$?
if [ "$RC" -eq 2 ] && has "bash -n" "$OUT" && [ "$RC2" -eq 2 ] && has "python line 1" "$OUT2"; then
  ok "29 a shell or Python file that would not parse is refused before it is written"
else bad "29 an unparseable shell or Python write is refused" "exit $RC/$RC2: $OUT $OUT2"; fi

# The shape that motivated this guard: an apostrophe in a comment inside a
# single-quoted python3 -c body. The quote count stays even, so bash -n passes
# and the Python runs cut off at the apostrophe.
# (Written to files first: bash 3.2 misreads a quote in a heredoc inside $(...).)
cat > "$P/apostrophe.sh" <<'BODY'
#!/usr/bin/env bash
python3 -c '
import sys
# the hook's payload isn't trusted, so read it once
print(sys.stdin.read())
'
BODY
cat > "$P/heredoc.sh" <<'BODY'
#!/usr/bin/env bash
python3 - <<'PY'
def check(:
    pass
PY
BODY
APOSTROPHE="$(cat "$P/apostrophe.sh")"
HEREDOC="$(cat "$P/heredoc.sh")"
bash -n "$P/apostrophe.sh"; BASH_N=$?
OUT="$(write_file hook.sh "$APOSTROPHE")"; RC=$?
OUT2="$(write_file hook.sh "$HEREDOC")"; RC2=$?
if [ "$BASH_N" -eq 0 ] && [ "$RC" -eq 2 ] && has "apostrophe" "$OUT" && [ "$RC2" -eq 2 ] && has "heredoc PY" "$OUT2"; then
  ok "30 Python embedded in a shell file is checked: a cut-off -c body and a broken heredoc are refused"
else bad "30 embedded Python is checked" "bash -n $BASH_N, exit $RC/$RC2: $OUT $OUT2"; fi

printf '#!/usr/bin/env bash\necho one\n' > "$P/hook.sh"
SYNTAX_OK=1
for CASE in ok-write ok-edit outside-scope; do
  case "$CASE" in
    ok-write) OUT="$(write_file good.py "$(printf 'def check():\n    return 1\n')")"; RC=$? ;;
    ok-edit) OUT="$(edit_payload "$P/hook.sh" "echo one" "echo two" | GUARDRAILS_PROJECT_DIR="$P" bash "$SYNTAX_GUARD" 2>&1)"; RC=$? ;;
    outside-scope) OUT="$(write_file notes/todo.txt "if then (")"; RC=$? ;;
  esac
  [ "$RC" -eq 0 ] || { SYNTAX_OK=0; bad "31 parseable or out-of-scope writes pass" "$CASE -> exit $RC: $OUT"; break; }
done
OUT="$(edit_payload "$P/hook.sh" "echo one" "if true; then" | GUARDRAILS_PROJECT_DIR="$P" bash "$SYNTAX_GUARD" 2>&1)"; RC=$?
if [ "$SYNTAX_OK" -eq 1 ] && [ "$RC" -eq 2 ] && has "Edit would leave" "$OUT"; then
  ok "31 a parseable write passes, and an Edit is judged by the whole file it would leave"
elif [ "$SYNTAX_OK" -eq 1 ]; then bad "31 an Edit that breaks the file is refused" "exit $RC: $OUT"; fi

# The syntax guard applies a MultiEdit's edits in order and parses the file they
# leave together: this pair parses only whole, so its first edit alone is refused.
# The file lock reads a MultiEdit's file_path like any other write.
printf '#!/usr/bin/env bash\necho one\necho two\n' > "$P/multi.sh"
OUT="$(multiedit_payload "$P/multi.sh" "echo one" "if true; then echo a" "echo two" "fi" \
  | GUARDRAILS_PROJECT_DIR="$P" bash "$SYNTAX_GUARD" 2>&1)"; RC=$?
OUT2="$(multiedit_payload "$P/multi.sh" "echo one" "if true; then echo a" \
  | GUARDRAILS_PROJECT_DIR="$P" bash "$SYNTAX_GUARD" 2>&1)"; RC2=$?
OUT3="$(multiedit_payload "$P/rules/team-rules.md" "team" "our" \
  | GUARDRAILS_PROJECT_DIR="$P" bash "$LOCK_GUARD" 2>&1)"; RC3=$?
if [ "$RC" -eq 0 ] && [ "$RC2" -eq 2 ] && has "MultiEdit would leave" "$OUT2" \
   && [ "$RC3" -eq 2 ] && has "no approval token" "$OUT3"; then
  ok "79 a MultiEdit is parsed as the file all its edits leave, and the lock refuses one on a protected path"
else bad "79 a MultiEdit is parsed whole and needs a token on a protected path" "exit $RC/$RC2/$RC3: $OUT $OUT2 $OUT3"; fi

# A versioned interpreter name runs the same cut-off body, and a zsh script is
# parsed by zsh: its glob qualifiers are not bash syntax errors.
sed 's/python3 -c/python3.11 -c/' "$P/apostrophe.sh" > "$P/versioned.sh"
cat > "$P/zsh-ok.sh" <<'BODY'
#!/bin/zsh
for f in *(N); do print -r -- $f; done
BODY
OUT="$(write_file hook.sh "$(cat "$P/versioned.sh")")"; RC=$?
OUT2="$(write_file hook.sh "$(cat "$P/zsh-ok.sh")")"; RC2=$?
ZSH_RC=2
if command -v zsh >/dev/null; then
  OUT3="$(write_file hook.sh "$(printf '#!/bin/zsh\nif true; then\n')")"; ZSH_RC=$?
fi
if [ "$RC" -eq 2 ] && has "apostrophe" "$OUT" && [ "$RC2" -eq 0 ] && [ "$ZSH_RC" -eq 2 ]; then
  ok "32 python3.X -c bodies are checked, and a zsh script is parsed by zsh"
else bad "32 versioned python and zsh scripts" "exit $RC/$RC2/$ZSH_RC: $OUT $OUT2 ${OUT3:-}"; fi

# << inside quotes is text, not a heredoc: it must neither hide the next
# command from the shell-write check nor turn real heredoc bodies into code.
OUT="$(bash_payload_cwd "$(printf 'echo "<<X"\necho x > guardrails.json')" "$P" \
  | GUARDRAILS_PROJECT_DIR="$P" bash "$CMD_GUARD" 2>&1)"; RC=$?
cat > "$P/quoted.sh" <<'BODY'
#!/usr/bin/env bash
echo "a heredoc starts with <<EOF"
cat > "$TMPDIR/example.sh" <<'DATA'
python3 -c '
# the user's own text, kept as data
'
DATA
BODY
OUT2="$(write_file hook.sh "$(cat "$P/quoted.sh")")"; RC2=$?
if [ "$RC" -eq 2 ] && [ "$RC2" -eq 0 ]; then
  ok "33 << inside quotes is not a heredoc for the command guard or the syntax guard"
else bad "33 quoted << is text" "exit $RC/$RC2: $OUT $OUT2"; fi

rm -r "$P"
# ---------------------------------------------------------------- the lock and the claims, after 1.2.0

P="$(make_project)"
TARGET="$P/rules/team-rules.md"
LABEL="$(lines refresh "expires: 99999999999" "files:" "$P/guardrails.json")"
GUARDRAILS_PROJECT_DIR="$P" bash "$ROOT/tools/lock-approve.sh" "$LABEL" "$TARGET" >/dev/null
OUT="$(write_payload "$P/guardrails.json" | GUARDRAILS_PROJECT_DIR="$P" bash "$LOCK_GUARD" 2>&1)"; RC=$?
if [ "$RC" -eq 2 ] && has "does not cover this file" "$OUT"; then
  ok "114 a batch label cannot add a file or a later expiry to its token"
else bad "114 a batch label stays a label" "exit $RC: $OUT"; fi
rm -r "$P"

P="$(make_project)"
SHARED="$P/notes/scratch.md"
for N in 1 2 3 4 5 6 7 8; do
  { claim "session-$N" >/dev/null && printf '%s\n' "$N" >> "$P/winners"; } &
done
wait
WINNERS="$(wc -l < "$P/winners" | tr -d ' ')"
if [ "$WINNERS" -eq 1 ]; then
  ok "115 of eight sessions claiming one file at the same moment, one gets it"
else bad "115 one session gets a file claimed by eight at once" "$WINNERS got it"; fi
rm -r "$P"

# The config may name a folder, with a slash after it or without one.
P="$(make_project)"
MISSED=""
for LISTED in rules rules/ ./rules/; do
  python3 - "$P/guardrails.json" "$LISTED" <<'PY'
import json, sys
config = json.load(open(sys.argv[1]))
config["file_lock"]["protected"] = [sys.argv[2]]
json.dump(config, open(sys.argv[1], "w"), indent=2)
PY
  write_payload "$P/rules/new.txt" | GUARDRAILS_PROJECT_DIR="$P" bash "$LOCK_GUARD" >/dev/null 2>&1
  [ $? -eq 2 ] || MISSED="$MISSED a write with $LISTED;"
  run_in "echo x > rules/new.txt" >/dev/null
  [ $? -eq 2 ] || MISSED="$MISSED a redirect with $LISTED;"
done
if [ -z "$MISSED" ]; then ok "158 a protected folder covers every file in it, for both guards"
else bad "158 a protected folder covers every file in it" "passed:$MISSED"; fi
rm -r "$P"

P="$(make_project)"
SHARED="$P/notes/scratch.md"
mkdir -p "$P/.guardrails"
printf 'not a time\tsession-old\t%s/x\n%s\tsession-alpha\t%s\n' "$P" "$(date +%s)" "$SHARED" \
  > "$P/.guardrails/claims.tsv"
OUT="$(claim session-beta)"; RC=$?
if [ "$RC" -eq 2 ] && has "session-alpha" "$OUT"; then
  ok "116 a claim still holds when a row before it cannot be read"
else bad "116 a bad row does not drop the claims after it" "exit $RC: $OUT"; fi
rm -r "$P"

P="$(make_project)"
SHARED="$P/notes/scratch.md"
claim session-alpha >/dev/null
GUARDRAILS_PROJECT_DIR="$P" GUARDRAILS_SESSION_ID=session-beta \
  bash "$ROOT/tools/claims-takeover.sh" "$SHARED" "release is blocked on this file" >/dev/null
OUT="$(claim session-alpha)"; RC=$?
claim session-beta >/dev/null; RC2=$?
OUT3="$(claim session-alpha)"; RC3=$?
if [ "$RC" -eq 2 ] && has "took over" "$OUT" && [ "$RC2" -eq 0 ] && [ "$RC3" -eq 2 ] && has "session-beta" "$OUT3"; then
  ok "117 after a takeover the displaced session is refused, before and after the winner writes"
else bad "117 a takeover keeps the displaced session out" "exit $RC/$RC2/$RC3: $OUT $OUT3"; fi

# Only `python3 -` and a bare `python3` run their input. To a script it is data.
cat > "$P/data.sh" <<'BODY'
#!/usr/bin/env bash
python3 tool.py <<'ROWS'
one row of data
ROWS
BODY
OUT="$(write_file hook.sh "$(cat "$P/data.sh")")"; RC=$?
if [ "$RC" -eq 0 ]; then
  ok "118 a heredoc that a Python script reads as data is not parsed as Python"
else bad "118 data for a Python script is not Python" "exit $RC: $OUT"; fi

OUT="$(write_file hook.sh "python3 -c 'print(1)  # done'")"; RC=$?
if [ "$RC" -eq 0 ]; then
  ok "141 a python3 -c body that ends in a comment is accepted"
else bad "141 a comment may end a python3 -c body" "exit $RC: $OUT"; fi

OUT="$(write_file hook.sh "python3 -c 'print(1)  # args' a 'b c'")"; RC=$?
if [ "$RC" -eq 0 ]; then
  ok "148 so are arguments after such a body"
else bad "148 arguments may follow a comment that ends the body" "exit $RC: $OUT"; fi
rm -r "$P"

P="$(make_project)"
SHARED="$P/notes/scratch.md"
claim session-alpha >/dev/null
for _ in 1 2; do
  GUARDRAILS_PROJECT_DIR="$P" GUARDRAILS_SESSION_ID=session-beta \
    bash "$ROOT/tools/claims-takeover.sh" "$SHARED" "release is blocked on this file" >/dev/null
done
OUT="$(claim session-alpha)"; RC=$?
OUT2="$(claim session-beta)"; RC2=$?
if [ "$RC" -eq 2 ] && has "took over" "$OUT" && [ "$RC2" -eq 0 ]; then
  ok "142 a takeover made twice still keeps the displaced session out, not the winner"
else bad "142 a second takeover changes nothing" "exit $RC/$RC2: $OUT $OUT2"; fi
rm -r "$P"

finish
