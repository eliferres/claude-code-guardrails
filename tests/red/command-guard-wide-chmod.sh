#!/usr/bin/env bash
# RED CASE: the command guard must still refuse a mode that lets everyone write.
set -u
cd "$(dirname "$0")/.." || exit 1
. ./fixture.sh
DIR="$(make_kit_project)"
refused "[wide-chmod]" "$(bash_payload_cwd "chmod 777 notes" "$DIR")"
