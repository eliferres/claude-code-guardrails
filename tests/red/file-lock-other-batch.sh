#!/usr/bin/env bash
# RED CASE: the file lock must still refuse a file that a live token does not name.
set -u
cd "$(dirname "$0")/.." || exit 1
. ./fixture.sh
DIR="$(make_kit_project)"
GUARDRAILS_PROJECT_DIR="$DIR" bash ../tools/lock-approve.sh "other work" "$DIR/rules" >/dev/null
refused "does not cover this file" "$(write_payload "$DIR/guardrails.json")"
