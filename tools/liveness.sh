#!/usr/bin/env bash
# Proves every installed guard can still go red. Run it in CI and on a schedule.
# usage: liveness.sh [--verbose]
export GUARDRAILS_PROG="$0"   # so every hint names the script the reader ran
TOOLS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 -I -S "$TOOLS/claude_code_guardrails/__main__.py" liveness "$@"
