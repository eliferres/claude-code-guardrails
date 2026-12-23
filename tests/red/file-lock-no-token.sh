#!/usr/bin/env bash
# RED CASE: the file lock must still refuse a protected write with no token.
set -u
cd "$(dirname "$0")/.." || exit 1
. ./fixture.sh
DIR="$(make_kit_project)"
refused "no approval token" "$(write_payload "$DIR/guardrails.json")"
