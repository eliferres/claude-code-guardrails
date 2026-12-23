#!/usr/bin/env bash
# PreToolUse hook on Write|Edit|MultiEdit|NotebookEdit. Refuses writes to protected paths
# unless a live approval token names the file.
export GUARDRAILS_PROG="$0"   # so every hint names the script the reader ran
TOOLS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
python3 -I -S "$TOOLS/claude_code_guardrails/__main__.py" file-lock "$@" || exit 2   # any other code would allow the call
