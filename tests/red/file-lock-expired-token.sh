#!/usr/bin/env bash
# RED CASE: the file lock must still refuse a token that has run out.
set -u
cd "$(dirname "$0")/.." || exit 1
. ./fixture.sh
DIR="$(make_kit_project)"
mkdir "$DIR/.guardrails"
printf 'batch: yesterday\nexpires: 1000000000\nfiles:\n%s\n' "$DIR/guardrails.json" \
  > "$DIR/.guardrails/lock-approval.token"
refused "expired" "$(write_payload "$DIR/guardrails.json")"
