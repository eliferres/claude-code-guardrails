#!/usr/bin/env bash
# RED CASE: the command guard must still refuse a shell redirect into a protected file.
set -u
cd "$(dirname "$0")/.." || exit 1
. ./fixture.sh
DIR="$(make_kit_project)"
refused "[shell-write-protected]" "$(bash_payload_cwd "echo x > guardrails.json" "$DIR")"
