"""`python -m claude_code_guardrails <job>`.

The tools/*.sh shims run this file by its path, with `python3 -I -S`. That way
nothing in the project the guard watches, a json.py or a types.py say, can be
imported in place of the standard library.
"""

import os
import sys

if not __package__:
    sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from claude_code_guardrails.cli import main

main()
