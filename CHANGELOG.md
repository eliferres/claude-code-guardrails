# Changelog

Versions match the git tags.

## Unreleased

### Added
- Added the rest of the common writers to the shell-write check: `rm`, `unlink`, `ln`, `install`, `rsync`, `dd`, `truncate`, `shred`, `patch`, `sponge`, `perl -i`, `ruby -i`, `cp -t`, and the output option of `curl`, `wget` and `sort`.
- Added red cases, 16 where there were 8: one for every shipped rule, a token from another batch, a session displaced by a takeover, and shell and Python that do not parse. They run with the kit's own `guardrails.json`, so a pattern that goes loose there turns liveness red ([#6](https://github.com/eliferres/claude-code-guardrails/issues/6)).
- Added a check of the guard against real shells: random scripts run under bash and zsh, and none that changes a protected file may have been let through.
- Added type information for code that imports the package (`py.typed`).

### Changed
- Rewrote the command reader. One parser now builds the whole command as a tree, and the rules, the temp allowance, the shell-write check and the syntax guard all read that tree. [What slipped](docs/what-slipped.md) lists each shape this closed.
- Changed three shipped rules. `force-push-protected` also refuses `--mirror`, a forced push of every branch and the deletion of `main` or `master`; `blanket-git-stage` also refuses `..`; `curl-pipe-to-shell` also knows `csh`, `tcsh`, `fish`, `ash` and `mksh`. If you copied the kit, take the new patterns from `guardrails.json`.
- Changed what a guard does with a payload it cannot read, with no `python3` that works, or with no verdict after 8 seconds: it refuses, where it used to let the call through or wait for the harness to give up.
- Changed what a typo in `guardrails.json` costs. A rule with a mistake is left out and a setting of the wrong kind keeps its default, each with a warning, and the rest still holds; a list of one needs no brackets. A pattern that did not compile used to refuse every command, and `"file_lock": []` switched the lock off without a word.
- Changed what a rule sees of the commands that it names: no longer an argument that holds a space. A rule of your own such as `\bpsql\b.*DROP\s+TABLE` now lets `psql -c 'DROP TABLE x'` pass; written as `psql.*DROP\s+TABLE` it reads whole commands.
- Changed what follows a takeover: the displaced session is kept off that file for `takeover_ttl_seconds`, instead of taking it back with its next write.
- Changed the test suite to run its topics side by side; `tests/run-tests.sh folders` runs one of them.

### Fixed
- Fixed a `cd` after `&&` being followed as if it ran, so that `false && cd sub; echo x > guardrails.json` passed: a write is now checked in both folders ([#3](https://github.com/eliferres/claude-code-guardrails/issues/3)).
- Fixed script text handed to a shell being matched as it was typed, or not at all: a here-string, a heredoc, `echo '...' | sh`, `{ echo '...'; } | sh`, `bash <(echo '...')`, `env -S '...'`, `trap '...' EXIT` and commands run by `xargs` or `find -exec` are now read like `sh -c` ([#5](https://github.com/eliferres/claude-code-guardrails/issues/5)).
- Fixed writes passing unread under a name that holds a variable the command sets, `$PWD`, `$(pwd)` or `$(echo ...)`, copies into a folder that a wildcard names (`cp x rul*`), and copies with an option after the files (`rsync x guardrails.json --exclude b`).
- Fixed git's own shorthands hiding an option or a branch from the rules: `--del`, `-4f`, `reset --har`, `heads/main`, `refs/heads/*`.
- Fixed refusals of harmless commands: a force-push to a branch that only has `main` in its name (`fix/main-nav`), a write in a folder the line has just made (`mkdir -p out && cd out && ...`), a delete of a temp path that the line puts in a variable (`D=/tmp/x; rm -rf "$D"`), and text about a delete on the input of a program that is no shell (`cat <<< 'rm -rf x'`). A loop that reads such text and runs it now passes as well (`while read -r l; do eval "$l"; done`).
- Fixed a folder in the config covering no file: `tools`, `tools/` and `./tools/*` now all stand for everything in `tools`.
- Fixed one rule that names no command making the other rules read what a command only prints or records, so that a commit message about `rm -rf` was refused.
- Fixed a batch label with line breaks adding files, or a later expiry, to its own approval token.
- Fixed two sessions that claim one file at the same moment both getting it, a bad row in the claims file dropping the claims after it, a takeover made twice letting the displaced session back in, and a fresh claim shown as `-1 minutes` old.
- Fixed the syntax guard refusing a Python file that opens with a byte order mark, a heredoc that a Python script reads as its data, and a `python3 -c` body that ends in a comment.
- Fixed the secret scan missing a key in a file with an odd name (`say "hi"`), in one with old Mac line ends, in one that git takes for binary (UTF-16 too), in a line that a merge itself adds, and in a commit that `git replace` hides. It also knows the form that the tokens of GitHub apps have had since October 2026.
- Fixed a `json.py` or `types.py` in the watched project being imported in place of Python's own, which switched every guard off.
- Closed three shipped rule gaps: `wide-chmod` now checks the mode position for leading-zero/special-bit octal modes (`0777`, `4777`, `2777`, `1777`, any ending in `2`/`3`/`6`/`7`), combined symbolic modes (`a+rwx`, `ugo+w`, `go+w`, `o+r-x+w`), and `-Rf` (while fixing false refusals on filenames like `chmod 644 777` and `chmod 644 a+w.txt`); `blanket-git-stage` now refuses `:/`, `:/*`/`*`, `./*`, `**`, `**/*`, and quoted `'*'`/`"*"`; `curl-pipe-to-shell` now refuses multi-stage pipes (`| tee x | sh`), stdin interpreters (`python`, `python3`, `node`, `perl`, `ruby`), and process substitution (`bash <(curl ...)`, `source <(curl ...)`, `. <(wget ...)`), with an optional `commands` key in `guardrails.json` keeping unparseable-command matching scoped to `curl`/`wget`.
- Fixed the shipped write matcher, which left out MultiEdit: if you copied the 1.2.0 wiring, add MultiEdit to its write matcher, or a MultiEdit walks past the file lock, the claims guard and the syntax guard.

## [1.2.0](https://github.com/eliferres/claude-code-guardrails/releases/tag/v1.2.0) - 2026-10-04

### Added
- Added shell-write protection: the command guard refuses a redirect, `tee`, `sed -i`, `cp` or `mv` into a file the protected-file lock covers, a route that walked past the lock because it only checks the Write and Edit tools.
- Added spelling-proof matching for the command word: a refused command written as `'rm'`, `r\m`, `$'rm'`, `/bin/Rm`, `/bin/r[m]`, `env bash`, `command rm`, `RM`, with `$IFS` separators, inside `sh -c` or `eval`, or through an alias defined in the same command is refused like the plain spelling.
- Added argument parsing for `rm` and `git push`: flags in any order, cluster or long form (`-r --force`, `-rv -f`, `--recursive -f`), git's global options (`-c k=v`, `-C dir`) and every way of forcing a push (`-f`, `-fu`, a `+main` refspec) match the shipped rules.
- Added temp-safe deletes: a recursive `rm` whose every path resolves inside `$TMPDIR`, `/tmp` or `/var/tmp` passes, switched on per rule with `"allow_in_temp": true` and on in the shipped recursive-delete rule.
- Added the syntax guard (`tools/syntax-guard.sh`, `claude-code-guardrails syntax-guard`): a Write or Edit that would leave a shell or Python file unparseable is refused before it lands, parsed by bash, zsh (by shebang, when zsh is installed) or Python, including Python embedded in a shell file under any `python3.X` name, where an apostrophe in a single-quoted `python3 -c` body passes `bash -n` and runs cut off.
- Added an optional git pre-push secret scan (`tools/pre-push-secret-scan.sh`, `claude-code-guardrails secret-scan`): a push whose commits add a vendor-prefixed key or token (cloud, code host, chat, payment, AI, package registry), a Slack webhook URL, a private key block or a generic `name = secret` literal is refused, naming the file and shape but never the value; fixture paths go in `.secret-scan-allow`.
- Added a decision log: every refusal by a guard is appended to `.guardrails/decisions.jsonl` with its rule id and subject, and one allowed call in `decision_log.sample_allow_every` (default 10) is logged too, so a rule that only ever fires on safe commands can be found and retired. The log is readable by its owner only, and a row that cannot be written prints one warning instead of failing silently.
- Added `pyproject.toml`, so `pipx install git+https://github.com/eliferres/claude-code-guardrails` installs a `claude-code-guardrails` command with `--version` and its nine jobs as subcommands.

### Changed
- Changed usage and configuration errors from `lock-approve`, `claims-clear`, `claims-takeover` and an unknown job to exit 2 instead of 1, so 1 always means findings.
- Listed the command guard's rules in a README table: each rule's id, what it refuses and why.
- Added license, Python and dependency badges beside the CI badge.
- Gave liveness and the file list their own README sections, put install first, and renamed the wiring section, so the reading order is install, guards, liveness, wiring, walkthrough.
- Moved `tools/guardrails.py` into the package `tools/claude_code_guardrails/`, split into modules, so an install cannot shadow the `guardrails` package from guardrails-ai.
- Reworded the README's shell-write section to say the command guard narrows the shell route to protected files rather than closing it, and listed in Limitations the shapes that still pass: script text fed to a shell on its input, `env -S`, `coproc`, `function` bodies, and `timeout`, `xargs` and `find -exec`.

### Fixed
- Fixed the protected-file lock missing a protected file written in other letter case on macOS (`GUARDRAILS.JSON` for `guardrails.json`); on a Mac protected names now match without case.
- Fixed every hint and usage line naming a `tools/*.sh` script, which an installed user's project does not have: run from a clone they still name the script you ran, and run as the installed command they say `claude-code-guardrails lock-approve` and so on.
- Fixed guards going quiet on a `guardrails.json` that is missing, unreadable or malformed: they still let the call through, but now print one warning naming the config once and saying what was wrong with it.
- Re-rendered the demo image at a smaller type size, so the same session fits without rows running to the edge.
- Fixed the demo image check accepting a picture with output rows missing or out of order: it now walks the transcript in order, rebuilds each command from its rows, and requires every output line to be its own row.
- Fixed `demo/transcript.json`, which recorded exit code 1 for two commands that exit 0 and had an `exit` line typed into their output; it is now regenerated from a real run, and a test replays every entry and checks every row of the demo image against it.
- Fixed the README opener, which called liveness the fourth guard: the four guards are the command guard, the protected-file lock, the claims guard and the syntax guard, and liveness is a separate check that proves they still block.
- Fixed the command guard reading a reserved word as the command name, so `{ git push origin +main; }`, `if true; then ...; fi` and `! git push origin +main` hid the command after `{`, `then` or `!` from every rule.
- Fixed a relative write passing unread after a branch, loop or brace group, where a `cd` may or may not have run (`if true; then echo x > guardrails.json; fi`, `{ cd tools; }; echo x > a.sh`): a `cd` or `pushd` the guard can read is followed there too, and the write is checked in every folder the command may be in. After a move it cannot read (`cd -`, a variable, `CDPATH`, `pushd +N`, `eval`, `source`, a `cd`, `pushd` or `popd` anywhere in a loop from its `for`, `while`, `until` or `select` to the end of its body, which may run it many times, or one inside a function definition, which leaves the folder unknown for the rest of the command) a relative write whose name matches the last part of a protected pattern is refused, a bare `*` (`tools/*`) matching any name.
- Fixed a `cd` after `||` being followed as if it ran (`true || cd sub; echo x > guardrails.json`): it runs only when what came before failed, so a write after it is checked in the folder before it and the one after.
- Fixed a `cd` in a pipeline being followed (`cd sub | true; echo x > guardrails.json`): piped into another command it runs in a subshell and moves nothing, and at the end of a pipeline, where bash runs it in a subshell and zsh in the shell, a write after it is checked in both folders.
- Fixed brace ranges passing unread (`tool{s..s}/a.sh`, `rm -{r..r}f`): a range of numbers or letters is now expanded to its values, with zero padding and a step as bash writes them.
- Fixed `pushd <folder>` losing the folder: it is now followed like `cd`, and `popd` returns to the folder before the matching `pushd`, so `pushd tools; echo x > a.sh` is read as a write into `tools/a.sh`. A `pushd` or `popd` with no folder, `+N`, `-N` or `-n` still leaves the folder unknown.
- Fixed heredoc delimiters that are not plain identifiers (`<<"E"OF`, `<<END-1`, `<<E\OF`, `<<EOF.txt`) never ending, which hid every command after the real end line: the delimiter is now the whole word with quotes removed, and the body ends only at a line exactly equal to it, as in bash.
- Fixed an unreadable command hiding a ruled command name in a brace expression (`{r,}m -r ~/x -f` after a brace list too long to read): when the careful reading fails, an unquoted brace list or range in the raw text also keeps the refusal.
- Fixed a shift inside `$(( ))` or `(( ))` (`x=$((1<<2))`) being read as a heredoc opener, which swallowed every later line as its body: `<<` inside arithmetic is no longer a heredoc.
- Fixed brace lists passing unread in write targets (`tee {guardrails.json,}`, `echo x > {guardrails.json,}`), in `rm` and `git` arguments (`-{r,f}`, `{+main,}`) and in the command word (`{rm,-rf,~/proj}`): all are now brace-expanded before they are checked.
- Fixed a command the guard could not parse being checked against its raw text only, so `rm -r ~/x -f` after a brace list too long to read, or after a `$'...'` word that threw off the heredoc reading, passed: when the careful reading fails, a command any rule names anywhere in the raw text is refused.
- Fixed a guard that crashed exiting 1, which Claude Code reads as allow: any error inside a guard now refuses the call with one line on stderr.
- Fixed shortened rm long options (`--rec -f`, `--recursiv --forc`) passing the recursive-delete rule: an unambiguous prefix now reads as the option it names, as GNU rm reads it.

## [1.1.0](https://github.com/eliferres/claude-code-guardrails/releases/tag/v1.1.0) - 2026-09-03

### Added
- Added a terminal demo to the README's first screen, showing command-guard blocking a recursive force-delete, clearing the one allowlisted build-cache path, and still blocking a neighbour path.
- Added CI runs on macos-latest alongside ubuntu-latest, which is what would have caught the fixture bug below.

### Changed
- Added full type hints to all 27 functions in guardrails.py, with no behavior change.
- Split `liveness()` from one 57-line function into read-manifest, check-guard, and print-report phases.

### Fixed
- Fixed fixture paths to resolve through realpath so the test suite passes on macOS, where test 7 compared an unresolved mktemp path against the guard's already-resolved target and never matched.

## [1.0.0](https://github.com/eliferres/claude-code-guardrails/releases/tag/v1.0.0) - 2026-08-31

First public release.
