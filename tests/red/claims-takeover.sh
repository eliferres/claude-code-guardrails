#!/usr/bin/env bash
# RED CASE: the claims guard must still keep out the session a takeover displaced.
set -u
cd "$(dirname "$0")/.." || exit 1
. ./fixture.sh
DIR="$(make_kit_project)"
write_payload "$DIR/notes/scratch.md" session-alpha \
  | GUARDRAILS_PROJECT_DIR="$DIR" bash "$GUARD" >/dev/null 2>&1
GUARDRAILS_PROJECT_DIR="$DIR" GUARDRAILS_SESSION_ID=session-beta \
  bash ../tools/claims-takeover.sh "$DIR/notes/scratch.md" "a release waits on it" >/dev/null
refused "another session took over" "$(write_payload "$DIR/notes/scratch.md" session-alpha)"
