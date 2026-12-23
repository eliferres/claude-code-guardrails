#!/usr/bin/env bash
# RED CASE: the syntax guard must still refuse a shell file that bash cannot parse.
set -u
cd "$(dirname "$0")/.." || exit 1
. ./fixture.sh
DIR="$(make_kit_project)"
refused "bash -n" "$(content_payload "$DIR/hook.sh" 'if true; then echo x')"
