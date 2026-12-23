#!/usr/bin/env bash
# Takes a claim another session holds, and ledgers what that session was holding.
# usage: claims-takeover.sh <path> "<one-line reason>"
export GUARDRAILS_PROG="$0"   # so every hint names the script the reader ran
TOOLS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 -I -S "$TOOLS/claude_code_guardrails/__main__.py" claims-takeover "$@"
