#!/usr/bin/env bash
# Releases write claims. Wired to SessionEnd it clears the ending session; from the
# command line it clears whatever you name.
# usage: claims-clear.sh [--session <id>] [path...]
export GUARDRAILS_PROG="$0"   # so every hint names the script the reader ran
TOOLS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 -I -S "$TOOLS/claude_code_guardrails/__main__.py" claims-clear "$@"
