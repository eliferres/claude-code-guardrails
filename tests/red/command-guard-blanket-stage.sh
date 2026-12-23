#!/usr/bin/env bash
# RED CASE: the command guard must still refuse blanket git staging.
set -u
cd "$(dirname "$0")/.." || exit 1
. ./fixture.sh
DIR="$(make_kit_project)"
refused "[blanket-git-stage]" "$(bash_payload_cwd "git add -A" "$DIR")"
