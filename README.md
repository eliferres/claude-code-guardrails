# claude-code-guardrails

Four guards for Claude Code that refuse dangerous commands, protected writes, colliding sessions or unparseable scripts before they run, and say what to do instead. No model in the loop.

Bash and Python 3.9+, nothing else.

[![ci](https://github.com/eliferres/claude-code-guardrails/actions/workflows/ci.yml/badge.svg)](https://github.com/eliferres/claude-code-guardrails/actions/workflows/ci.yml)
![license: MIT](https://img.shields.io/badge/license-MIT-blue.svg)
![python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue.svg)
![dependencies: none](https://img.shields.io/badge/dependencies-none-brightgreen.svg)

<img src="demo/terminal.svg" width="660" alt="Terminal session showing command-guard blocking a recursive force-delete, allowing the one allowlisted build-cache path, and still blocking a neighbour path one directory deeper.">

The [fde-agent-skills](https://github.com/eliferres/fde-agent-skills) library documents the working methods behind this tool and its sibling tools as agent skills.

## Install

Install the command (from GitHub; it is not on PyPI):

```bash
pipx install git+https://github.com/eliferres/claude-code-guardrails
```

Or work from a clone:

```bash
git clone https://github.com/eliferres/claude-code-guardrails.git
cd claude-code-guardrails
tools/liveness.sh          # every installed guard, proved to still block
bash tests/run-tests.sh    # the full suite, hermetic, no network
```

Installed, each script in `tools/` is a subcommand of one command:
`claude-code-guardrails command-guard` does what `tools/command-guard.sh` does
(the others are `file-lock`, `lock-approve`, `claims-guard`, `claims-clear`,
`claims-takeover`, `syntax-guard`, `secret-scan` and `liveness`). It reads `guardrails.json` from
`$GUARDRAILS_PROJECT_DIR`, then `$CLAUDE_PROJECT_DIR`, then the current
directory. `liveness` also needs the kit's `tools/` and `tests/`, so run it
inside a clone. An editable install (`pip install -e`) is the exception: the
module still sits in the checkout, so it reads that checkout's `guardrails.json`
and runs liveness against that kit, wherever you call it from.

To put the kit in a project without installing anything, copy `tools/`,
`guardrails.json` and `demo/.claude/settings.json` into your project root, then
edit `guardrails.json`: the rules, the protected paths and the allowlist are all
yours. Add `.guardrails/` to your project's `.gitignore`: the guards keep their
state and decision log there, and this kit's own ignore file does not travel
with the copy. The walkthrough below runs every guard against the fictional
workspace in `demo/`, no install needed.

## The guards

**Command guard.** A PreToolUse hook on Bash. It matches the command against a
list of shapes you configure (recursive force-delete, blanket `git add -A`,
world-writable or recursive `chmod`, force-push to a protected branch,
curl-piped-into-a-shell, `git reset --hard`, `git clean -f`) and refuses with
the shape it caught and the safe way to do the same job. One exact command can
be allowlisted; a shape cannot.

The guard reads the command the way the shell would, as a tree of pipelines,
groups, branches, loops and functions, and writes it back in one plain spelling
for the rules to match. All of these read as `rm -fr x`:

| Hidden by | For example |
| --- | --- |
| quotes, escapes, `$IFS`, braces or a glob | `'rm' -rf x`, `$'\162m' -rf x`, `rm$IFS-rf${IFS}x`, `{rm,-rf,x}`, `/bin/r[m] -rf x` |
| the order or spelling of its options | `rm x -r --force`, `rm --rec -f x` |
| a path, another letter case, an alias, a variable set in front | `/bin/RM -rf x`, `alias d='rm -rf'` on the line before `d x`, `A=1 rm -rf x` |
| a wrapper and its own options | `sudo -u bob`, `env -i A=1`, `env -S '...'`, `timeout 5`, `nice -n 5`, `xargs`, `nohup`, `exec`, `time` |
| where it stands | `{ ...; }`, `if`, `while`, `for`, `case`, a function, `coproc`, `$(...)`, backticks, `<(...)`, a heredoc body |
| being handed to a shell, up to three deep | `sh -c`, `eval`, `trap`, `bash <<< '...'`, `bash <<EOF`, `bash <(echo '...')`, `echo '...' \| sh`, `ssh host '...'`, `find -exec` |

`git` gets the same treatment: its global options (`-c k=v`, `-C dir`) are left
out, and an option counts in every spelling git takes. A push that forces (`-fu`,
`-4f`, a `+main` refspec) or deletes (`-d`, `--del`, `:main`) reads as `--force` or
`--delete`. The arguments of commands no rule covers are left out too, so
`echo rm -rf x` and a commit message about `rm -rf` are not taken for the real thing.

A rule covers the commands that its pattern opens with (`\brm\s+`), or those its
`commands` list names. It does not see an argument that holds a space or a sign such
as `;`, since that is mostly text: `\bpsql\b.*DROP\s+TABLE` lets
`psql -c 'DROP TABLE x'` pass. A rule with neither, such as `psql.*DROP\s+TABLE`,
covers every command and reads all of it, what it prints or records included.

A command the guard cannot read (an unclosed quote, a brace list of more than 1024
words) is refused when its text names a command some rule covers, or holds a brace
list that could spell one (`{r,}m`).

A rule with `"allow_in_temp": true` (the shipped recursive-delete rule has it)
lets a delete through when the command does nothing but delete inside the system
temp folders (`$TMPDIR`, `/tmp`, `/var/tmp`). Scratch work there is routine and
safe to lose. Only `rm`, a `cd` into temp and plain assignments qualify, and every
path must lie strictly inside once its links are followed. Any other command in the
line keeps the refusal, since an `ln -s` or `mv` could repoint a temp path before
`rm` gets to it. So do `/tmp` itself, a `..` or a link that leads out, and a path
the guard cannot work out.

| Rule | Refuses | Why |
| --- | --- | --- |
| `recursive-force-delete` | `rm -rf` and its flag spellings, outside the temp folders | removes a tree with no confirmation and no undo |
| `blanket-git-stage` | `git add -A`, `--all`, `.`, `./`, `..`, `:/`, `'*'`, `*`, `**`, `**/*`, `./*`, `:/*` | sweeps up secrets, local state files and unrelated edits |
| `wide-chmod` | `chmod -R` / `--recursive`, octal modes ending in `2`, `3`, `6`, `7` (`0777`, `4777`, `2777`, `1777`, `666`), symbolic `a` or `o` granting `w` (`a+rwx`, `ugo+w`, `o+w`) | quietly opens up files to everyone or a whole tree |
| `force-push-protected` | a `git push` that forces or deletes `main` or `master`, forces every branch (`--force --all`) or is a `--mirror`; not `--force-with-lease` | rewrites history other people have already pulled |
| `curl-pipe-to-shell` | `curl` or `wget` piped (even via `tee` or `cat`) or process-substituted (`<(...)`) into a shell, `eval`, `source`/`.`, or stdin `python`/`node`/`perl`/`ruby` | executes code nobody read |
| `git-reset-hard` | `git reset --hard` | throws away uncommitted work with no recovery path |
| `git-clean-force` | `git clean -f` | deletes untracked files git never had a copy of |
| `shell-write-protected` | a redirect, `cp`, `mv`, `rm`, `tee`, `sed -i` and [others](#what-the-shell-writes) on a file the lock protects | the lock sees the file tools only; a shell write would go around it |

**Protected-file lock.** A PreToolUse hook on writes. Files you list as
high-stakes (settings, hook scripts, the rules the agent reads every session)
are refused unless an approval token names them. An entry of `file_lock.protected`
is a path from the project's root, in which `*` stands for any text, slashes
included, and `?` and `[...]` work as in a shell (`app/[[]id]/*` for the folder
`app/[id]`). A folder stands for everything in it; end it with a `/` if it is not
there yet. The token covers one batch and
expires, and `lock-approve` mints it, for a person to run after seeing the change.
A live token from other work is not a yes for this one. On macOS, whose disks
ignore case by default, protected names match without case, so `GUARDRAILS.JSON` is
still `guardrails.json`.

The lock does not check who runs `lock-approve`. As shipped, an agent that runs it,
or writes the token file, has approved itself. To leave that to people, add
`.guardrails/*` to `file_lock.protected` and this rule to `command_guard.rules`:

```json
{
  "id": "lock-approve",
  "pattern": "\\block-approve\\.sh\\b|\\bclaude[-_]code[-_]guardrails\\b.*\\block-approve\\b",
  "blocks": "an agent approving its own change",
  "instead": "ask, and let a person run it in a terminal of their own"
}
```

It goes by the name alone, so it also refuses a command that only reads or mentions the
script, such as `cat tools/lock-approve.sh`.

<a id="what-the-shell-writes"></a>
The lock only sees the file tools, so the command guard narrows the shell route to
the same paths; it does not close it. It works out which files a command changes,
and refuses when one is protected, whatever token is open, pointing back to the
file tools:

- **What writes.** Redirects, `tee`, `cp`, `mv`, `ln`, `install`, `rsync`, `rm`,
  `unlink`, `truncate`, `shred`, `patch`, `sponge`, `dd of=`, `sed -i`, `perl -i`,
  `ruby -i`, `curl -o`, `wget -O` and `sort -o`.
- **In which folder.** `cd`, `pushd` and `popd` are followed through groups,
  branches, loops, functions, traps and subshells, and a relative write is checked in
  every folder the command may be in. A `cd` that may not have run (`make && cd tools`),
  or that only one of bash and zsh makes (`command cd tools`), counts both ways.
- **Under which name.** Quotes, braces and globs are expanded and links are followed.
  `~`, `$HOME`, `$PWD`, `$OLDPWD`, `$(pwd)`, `$(echo ...)`, `$(mktemp -d)`,
  `$(git rev-parse --show-toplevel)` and the variables the command itself sets are
  filled in. A name it cannot work out passes; [Limitations](#limitations) says which.

After a move it cannot read (a `cd` into a variable set elsewhere, `CDPATH`,
`pushd +N`, `source`) only the file's name is left to go by. A relative write is then
refused when the name fits the last part of a protected pattern, and a bare `*`
(`tools/*`) fits any name; a delete is let off that bare `*` unless it names the
protected path in full (`rm -r tools`). This refuses ordinary commands too: after
`cd "$PROJECT_DIR" && npm run build > build.log` the guard cannot see the folder, and
`tools/*` matches `build.log` by name.

**Cross-session write claims.** Two agent sessions on one file means the second
write silently eats the first. The first writer claims the file; a second
session is refused, told who holds it and for how long, and given two ways out:
release the claim, or take it over. A takeover is logged, and what the displaced
session was holding is written to a ledger so it gets picked up rather than lost. The
displaced session is kept off that file for the next ten minutes, so the two do not
take it back and forth.

**Syntax guard.** A PreToolUse hook on writes. A shell or Python file under the
paths in `syntax_check.paths` is rebuilt as the Write, Edit or MultiEdit would
leave it and parsed before it lands: `bash -n` for shell (`zsh -n` for a zsh
shebang, when zsh is installed), and Python's own parser for Python, also for the
Python a shell file embeds in a `python3 -c '...'` body (any `python3.X` name) or a
quoted heredoc. That last check exists because of one shape: an apostrophe
in a comment inside a single-quoted `-c` body ends the shell string early. With
an even quote count `bash -n` still passes and the Python runs cut off; it broke
three hooks in one day. Checking before the write matters for hooks in
particular, since a hook that does not parse refuses every call that runs it,
including the fix.

## Liveness: proving a guard still blocks

A liveness harness proves the four still block, months later.
Guards rot quietly: a refactor loosens a pattern, a test starts passing for the
wrong reason, and the wall has been open for a month. The manifest lists every
installed guard, every guard needs at least one red case proving it still
blocks, and the harness fails if an entry has no red case, if a red case stops
blocking, or if a red case still passes with the guard stubbed out. That last
check is the point: a test that passes without the guard was never testing the
guard. There is one red case for every shipped rule, and they run with the kit's own
`guardrails.json`, so a pattern that goes loose there turns liveness red.

Every bypass a review found, what closed it, and what is still open:
[docs/what-slipped.md](docs/what-slipped.md).

## The decision log: retiring a noisy rule

Liveness proves a rule still fires; the decision log tells you whether it
should. Every refusal is appended to `.guardrails/decisions.jsonl` with its
guard, rule id and the command or path, and one allowed call in
`decision_log.sample_allow_every` (default 10, `0` turns it off) is logged too,
so each guard's traffic can be estimated without logging all of it:

```bash
python3 - <<'PY'
import collections, json
every = 10  # decision_log.sample_allow_every
rows = [json.loads(line) for line in open(".guardrails/decisions.jsonl")]
calls = collections.Counter(r["guard"] for r in rows if r["decision"] == "allow")
denies = collections.Counter((r["guard"], r["rule"]) for r in rows if r["decision"] == "deny")
for (guard, rule), count in denies.most_common():
    seen = calls[guard] * every + sum(n for (g, _), n in denies.items() if g == guard)
    print(f"{guard:<14} {rule:<26} {count:5} refusals, {count / seen:.1%} of its calls")
PY
grep '"rule": "wide-chmod"' .guardrails/decisions.jsonl   # then read what one rule refused
```

A rule that fires often and whose refusals are all safe commands is costing more
than it protects: narrow its pattern, allowlist the exact commands, or delete it
together with its red case. In the setup these guards came from, two rules were
retired that way after 259 and 466 refusals in six days, none of them a real
catch. The log holds the commands as typed, so it is created readable by its
owner only (mode 600) and belongs in a git-ignored `.guardrails/` folder (see
the install note). A row that cannot be written costs one warning line on stderr
and never changes the verdict.

## Wiring it into Claude Code

This is the whole install, copied from `demo/.claude/settings.json` (that file
is the source of truth):

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Bash",
        "hooks": [
          { "type": "command", "command": "\"$CLAUDE_PROJECT_DIR\"/tools/command-guard.sh", "timeout": 10 }
        ]
      },
      {
        "matcher": "Write|Edit|MultiEdit|NotebookEdit",
        "hooks": [
          { "type": "command", "command": "\"$CLAUDE_PROJECT_DIR\"/tools/file-lock-guard.sh", "timeout": 10 },
          { "type": "command", "command": "\"$CLAUDE_PROJECT_DIR\"/tools/claims-guard.sh", "timeout": 10 },
          { "type": "command", "command": "\"$CLAUDE_PROJECT_DIR\"/tools/syntax-guard.sh", "timeout": 10 }
        ]
      }
    ],
    "SessionEnd": [
      {
        "hooks": [
          { "type": "command", "command": "\"$CLAUDE_PROJECT_DIR\"/tools/claims-clear.sh", "timeout": 10 }
        ]
      }
    ]
  }
}
```

Guards deny by exiting 2 with the reason on stderr: the PreToolUse contract
that cancels the tool call and hands the text back to the agent. Everything they
do not block exits 0 and is never seen again. The command-line jobs exit 2 on a
usage or configuration error, with one line on stderr naming what failed.

## Secret scan before a push

An optional git pre-push hook, separate from the agent guards: it reads every
line each pushed commit adds, in a binary file too, and refuses the push when one
looks like a credential, naming the file, the shape and the commit, never the value.
Each commit is read on its own, so a key added and then deleted before the push is
still caught; it would still be in the published history. Commit messages, tag
messages and file names are not read. Install it per repository from a clone of this
kit, or point it at the installed command:

```bash
ln -s /path/to/claude-code-guardrails/tools/pre-push-secret-scan.sh .git/hooks/pre-push
# or, installed:
printf '#!/bin/sh\nexec claude-code-guardrails secret-scan "$@"\n' > .git/hooks/pre-push && chmod +x .git/hooks/pre-push
```

The shapes follow the public gitleaks rules, kept to ones with a fixed vendor
prefix or frame so a hit is almost never wrong: `aws-access-key`, `github-token`,
`gitlab-token`, `slack-token`, `stripe-key`, `anthropic-key`, `openai-key`,
`google-api-key`, `npm-token`, `private-key`, `slack-webhook`, `sendgrid-key`,
`huggingface-token`, `pypi-token` and `stripe-webhook-secret`. One looser shape,
`generic-secret`, catches a name like `api_key` or `password` assigned a literal
of 16 or more characters mixing letters and digits (an unquoted call or dotted
name, such as `b64encode(raw)`, is code, not a literal); it is the one most
likely to fire on a test fixture. Paths listed in `.secret-scan-allow` at the top of the
repository (one glob per line, `#` for comments) are skipped, which is where
fake keys in fixtures belong. There is no override flag: a real key gets taken
out of the commits, not waved through.

## Walkthrough

Every command below runs from a fresh clone, against the demo workspace.

```bash
export GUARDRAILS_PROJECT_DIR="$PWD/demo"
```

**Try a blocked command.**

```bash
printf '{"tool_name":"Bash","tool_input":{"command":"rm -rf ./src"}}' | tools/command-guard.sh; echo "exit $?"
```

```
BLOCKED by command-guard [recursive-force-delete]: a recursive force-delete (rm -rf), which removes a tree with no confirmation and no undo
  command: rm -rf ./src
  instead: delete the named paths (rm path/one path/two), or move them to a trash directory you can inspect
  If this exact command is genuinely safe here, allowlist it in .../demo/guardrails.json under
  command_guard.allowlist: {"rule": "recursive-force-delete", "command": "^...$", "why": "..."}.
  The pattern must match the whole command, so an allowlist entry frees one
  command, never a shape.
exit 2
```

The config path in a real refusal is absolute; it is shortened here.

The demo config allowlists exactly one command (the generated build cache),
and the neighbour path is still refused, because an allowlist entry is a whole
anchored command, not a pattern:

```bash
printf '{"tool_name":"Bash","tool_input":{"command":"rm -rf ./build/cache"}}' | tools/command-guard.sh; echo "exit $?"
printf '{"tool_name":"Bash","tool_input":{"command":"rm -rf ./build/cache/objects"}}' | tools/command-guard.sh; echo "exit $?"
```

**Write to a protected file, get refused, mint a token, succeed.**

```bash
printf '{"tool_name":"Write","tool_input":{"file_path":"%s/rules/team-rules.md"}}' "$GUARDRAILS_PROJECT_DIR" \
  | tools/file-lock-guard.sh
echo "exit $?"   # 2 — no token, and the refusal prints the exact mint command

tools/lock-approve.sh "tighten the review rule" "$GUARDRAILS_PROJECT_DIR/rules/team-rules.md"

printf '{"tool_name":"Write","tool_input":{"file_path":"%s/rules/team-rules.md"}}' "$GUARDRAILS_PROJECT_DIR" \
  | tools/file-lock-guard.sh
echo "exit $?"   # 0 — the token names this file

printf '{"tool_name":"Write","tool_input":{"file_path":"%s/guardrails.json"}}' "$GUARDRAILS_PROJECT_DIR" \
  | tools/file-lock-guard.sh
echo "exit $?"   # 2 — the same live token does not cover a file outside its batch
```

**Collide two sessions on one file.**

```bash
printf '{"tool_name":"Write","tool_input":{"file_path":"%s/notes/scratch.md"},"session_id":"session-alpha"}' \
  "$GUARDRAILS_PROJECT_DIR" | tools/claims-guard.sh
echo "exit $?"   # 0 — alpha now holds the claim

printf '{"tool_name":"Write","tool_input":{"file_path":"%s/notes/scratch.md"},"session_id":"session-beta"}' \
  "$GUARDRAILS_PROJECT_DIR" | tools/claims-guard.sh
echo "exit $?"   # 2 — names session-alpha, its age, and both ways out

tools/claims-takeover.sh "$GUARDRAILS_PROJECT_DIR/notes/scratch.md" "the release note is blocked on this file"
cat demo/.guardrails/takeover-ledger.jsonl
```

**Watch liveness go red.** It passes on a healthy kit, then loses a red case:

```bash
tools/liveness.sh

python3 - <<'PY'
import json
config = json.load(open("guardrails.json"))
config["guards"][0]["red_tests"] = []          # the command guard loses its proof
json.dump(config, open("guardrails.json", "w"), indent=2)
PY

tools/liveness.sh
echo "exit $?"   # 1 — "no red test — a guard nobody proves can still block is a guard nobody can trust"
git checkout guardrails.json
```

Clean up the demo state when you are done: `rm -r demo/.guardrails`.

## Why deterministic guards

Prompt rules degrade: they compete for attention with everything else in the
context, and the failure is silent. You find out from the diff. A hook is
different in kind. It runs on every call, it has no memory of what it was asked
to overlook, and when it fires you get a refusal you can read. The tradeoff is
that a deny-list is never complete, which is exactly why the liveness harness
matters more than the rules: the value is not that these particular eight shapes
are blocked, it is that you can still prove, months later, that they are.

## What the guards enforce

1. **A dangerous shape is refused, not discouraged.** The check runs before the
   tool call, in code, whatever the model decided.
2. **Every refusal carries the fix.** The blocked shape, the exact command, the
   safe alternative, and how to allowlist it if it is genuinely fine here. A
   refusal an agent cannot act on just produces a workaround.
3. **Approval is scoped and expires.** A token names its files and its batch, so
   yesterday's yes cannot authorise today's edit.
4. **A losing session is deferred, never dropped.** Takeovers are logged with
   what the displaced session was holding.
5. **Every gate can still go red.** Proved on every CI run, including against a
   stubbed-out guard, so a test cannot pass for the wrong reason.

## Limitations

- The guards live in the harness's hook layer. A session run without hooks, a
  different tool that writes files, or a shell outside the agent bypasses them
  entirely. This is a seatbelt, not a sandbox.
- Shape lists are deny-lists and cannot be complete. `rm -rf` is caught,
  `find . -delete` is not until you add it. Treat the shipped rules as a
  starting set you extend from your own incidents.
- Single machine, single project. Claims are files in `.guardrails/`, so two
  sessions only see each other if they share a filesystem.
- A config typo must not brick the harness, so guards fail open on one. A rule with a
  mistake is left out, a setting of the wrong kind keeps its default, and the rest still
  holds; with a config that is missing or unreadable, every call passes. The guard warns
  on stderr, which you see only when it also refuses the call, so run liveness after you
  edit the config: it goes red when a shipped rule or a guard no longer blocks. Any other
  failure refuses the call, since Claude Code reads every exit but 2 as allow: a crash, a
  payload the guard cannot read, no `python3` that works, or no verdict within 8 seconds.
- Liveness proves that the guards and the shipped rules still block their red cases. It
  stays green when a setting goes looser where no red case looks: a path taken off
  `file_lock.protected`, one more allowlist entry or exempt path, a token that lives for
  a year.
- The command guard reads the command, not what it runs. These walk past it:
  - a program, its options or a script held in a variable, one that `read` fills
    included, or passed on by a function (`$CMD -rf x`, `rm $FLAGS x`, `eval "$X"`,
    `f() { rm "$@"; }`), and a name pieced together (`r$()m`);
  - a script file, a `make` target, a download that is saved first and run later, text
    another program decodes (`base64 -d | sh`), and code given to `python3 -c` or
    `perl -e`;
  - an alias from your shell profile, a git alias (`git -c alias.p=push p -f`), and a
    wrapper the guard does not know (`uv run`, `npx`);
  - what only macOS's own bash (3.2) runs: it finds the end of a `$(...)` or `<(...)` by
    counting brackets, those in the text of a heredoc included, and so runs on where
    every other shell sees text or stops.
- Options are parsed for `rm` and `git` only; every other rule matches its pattern
  against the plain spelling. A push passes when the command does not say that it goes
  to `main`: a bare `git push --force`, one to `HEAD` or `$BRANCH`, one with its
  refspec in `git -c`. So do `git send-pack` and a push with `--force-with-lease`, which
  rewrites even `main` unless someone has pushed to it since your last fetch. `git add`
  passes with a path that turns out to be the whole tree: `"$PWD"`, `sub/..`, `':!x'`.
- A protected file can still be changed by a program or an option that is not on the list
  above (a script, `touch`, `tar`, `git checkout`, `curl -D`, `rsync --log-file` or
  `--remove-source-files`), by a download that keeps its own name (`curl -O`, `wget URL`)
  or is sent to a folder by an option (`curl --output-dir`, `wget -P`), by `install` with
  an owner or group written against its letter (`install -oroot`), by copying a folder
  over the one that holds it, through a link made earlier in the same command, by the real
  path of a protected folder that is a link, and under a name the guard cannot see:
  - one another program supplies: `find -exec`, `xargs`, a `$(...)` that is not named
    above, the paths inside a diff given to `patch`;
  - an argument (`$1`), an array, a `${...}` other than `${F}` and one with a default
    (`${F:-name}`), a value that a changed `IFS` splits, a `~user` path, and a variable
    set outside the command, in front of a function call (`F=x f`), by arithmetic
    (`for ((i=0; ...))`), by `read`, by `printf -v` or by `${F:=name}`;
  - one that branches choose, once they allow more than 32 combinations.
- Claims cover the file tools. A shell command neither claims a file nor is stopped by
  a claim.
- Exercised with Claude Code. Any harness that can run a hook script and read an
  exit code can use these, but the payload shape is Claude Code's.

## Files

- `tools/command-guard.sh`: PreToolUse on Bash, refuses configured command shapes.
- `tools/file-lock-guard.sh`: PreToolUse on writes, protected paths need a token.
- `tools/syntax-guard.sh`: PreToolUse on writes, a script that would not parse is refused.
- `tools/lock-approve.sh`: mints the batch-scoped, expiring approval token.
- `tools/claims-guard.sh`: PreToolUse on writes, refuses a file another session holds.
- `tools/claims-clear.sh`: releases claims; wire it to SessionEnd.
- `tools/claims-takeover.sh`: takes a claim and ledgers what it displaced.
- `tools/liveness.sh`: proves every guard in the manifest still goes red.
- `tools/pre-push-secret-scan.sh`: optional git pre-push hook, refuses a push that adds a credential.
- `tools/claude_code_guardrails/`: the implementation every script above calls. Standard library only.
- `guardrails.json`: one config, holding the rules, allowlist, protected paths, claims and manifest.
- `demo/`: a fictional workspace and the hook wiring, for the walkthrough.
- `tests/run-tests.sh`: the whole suite, side by side; `tests/run-tests.sh folders` runs one topic.
- `tests/cases/`: the numbered cases, a file per topic. Each drives a real guard in a throwaway project, no mocks.
- `tests/red/`: one red case per blocked shape; liveness runs these.
- `tests/test_*.py`: every part on its own, and 150 random scripts under real bash and zsh: none the guard lets through may change a protected file.
- `tests/demo_transcript.py`: replays `demo/transcript.json` and checks the image against it.
- `docs/what-slipped.md`: every bypass a review found, what closed it, what is still open, and the test that pins it.

State lives in `.guardrails/` inside the project: the approval token, the claims
registry, the takeover ledger, the approval log and the decision log. Keep it
out of git (this repository ignores it; a project you copy the kit into needs
its own `.gitignore` line): these are local facts about one machine's sessions.
