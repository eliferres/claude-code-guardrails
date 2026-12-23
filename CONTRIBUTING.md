# Contributing

Welcome things:

- New command shapes, with the incident that motivated them in one line.
- Red cases for shapes that are blocked but under-tested.
- Fixes to anything the README claims that turns out not to be true.

**Every new guard, and every new rule, ships with a red case.** A red case is a
bash script that drives exactly one blocked shape through `$GUARD` and exits 0 only
if the guard refused it. Copy one from `tests/red/`: it is a project, a payload and
what the refusal must say. List it under its guard in `guardrails.json`, and check
`tools/liveness.sh` before you push: it runs your case twice, once against the real
guard and once against a stub that allows everything, and fails if the case passes
both times.

**A fix ships with a numbered case.** Add it to the file for its topic in
`tests/cases/` under the next free number, and never renumber: `docs/what-slipped.md`
cites them.

CI also lints, type-checks and holds branch coverage of the Python at 100%. The same
checks here, with the pinned tools (`python3 -m pip install --group dev`, which needs
Python 3.11 and pip 25.1 or newer):

```bash
ruff check . && ruff format --check . && mypy
coverage run -m unittest && coverage report
```

Ground rules: bash and the Python standard library only, `tests/run-tests.sh`
and `tools/liveness.sh` both green, and no guard that cannot explain its refusal
in a sentence a person can act on. Shape lists are deliberately a starting set.
If your proposal is a whole new category of guard, open an issue first.
