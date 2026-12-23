#!/usr/bin/env bash
# RED CASE: the command guard must still refuse a hard reset.
set -u
cd "$(dirname "$0")/.." || exit 1
. ./fixture.sh
DIR="$(make_kit_project)"
refused "[git-reset-hard]" "$(bash_payload_cwd "git reset --hard HEAD~1" "$DIR")"
