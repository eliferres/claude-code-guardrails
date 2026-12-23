#!/usr/bin/env bash
# RED CASE: the command guard must still refuse a force-push to a protected branch.
set -u
cd "$(dirname "$0")/.." || exit 1
. ./fixture.sh
DIR="$(make_kit_project)"
refused "[force-push-protected]" "$(bash_payload_cwd "git push --force origin main" "$DIR")"
