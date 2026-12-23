#!/usr/bin/env bash
# RED CASE: the claims guard must still refuse a file another session is holding.
set -u
cd "$(dirname "$0")/.." || exit 1
. ./fixture.sh
DIR="$(make_kit_project)"
write_payload "$DIR/notes/scratch.md" session-alpha \
  | GUARDRAILS_PROJECT_DIR="$DIR" bash "$GUARD" >/dev/null 2>&1
refused "holder: session-alpha" "$(write_payload "$DIR/notes/scratch.md" session-beta)"
