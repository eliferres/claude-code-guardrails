#!/usr/bin/env bash
# RED CASE: the syntax guard must still refuse a shell file whose single-quoted
# python3 -c body is cut off by an apostrophe, which bash -n alone lets through.
set -u
cd "$(dirname "$0")/.." || exit 1
. ./fixture.sh
DIR="$(make_kit_project)"
BODY="$(printf "python3 -c '\n# the hook's input isn't trusted\nprint(1)\n'\n")"
refused "apostrophe" "$(content_payload "$DIR/hook.sh" "$BODY")"
