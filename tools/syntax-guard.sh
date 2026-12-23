#!/usr/bin/env bash
# PreToolUse hook on writes. Refuses a script write that would leave the file unparseable.
export GUARDRAILS_PROG="$0"   # so every hint names the script the reader ran
TOOLS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 -I -S "$TOOLS/claude_code_guardrails/__main__.py" syntax-guard "$@"
