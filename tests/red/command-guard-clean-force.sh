#!/usr/bin/env bash
# RED CASE: the command guard must still refuse a forced git clean.
set -u
cd "$(dirname "$0")/.." || exit 1
. ./fixture.sh
DIR="$(make_kit_project)"
refused "[git-clean-force]" "$(bash_payload_cwd "git clean -fd" "$DIR")"
