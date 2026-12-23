#!/usr/bin/env bash
# RED CASE: the syntax guard must still refuse Python that does not parse, here in a heredoc.
set -u
cd "$(dirname "$0")/.." || exit 1
. ./fixture.sh
DIR="$(make_kit_project)"
BODY="$(printf "python3 - <<'PY'\nprint(1\nPY\n")"
refused "does not compile" "$(content_payload "$DIR/hook.sh" "$BODY")"
