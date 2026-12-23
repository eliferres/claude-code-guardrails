#!/usr/bin/env bash
# RED CASE: the command guard must still refuse a recursive force-delete.
set -u
cd "$(dirname "$0")/.." || exit 1
. ./fixture.sh
DIR="$(make_kit_project)"
refused "[recursive-force-delete]" "$(bash_payload_cwd "rm -rf ~/src" "$DIR")"
