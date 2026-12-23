#!/usr/bin/env bash
# Which folder a write lands in, after every kind of move a script can make.
set -u
cd "$(dirname "$0")/.." || exit 1
. ./suite.sh

# With the shipped config, which protects tools/*. A relative write after the
# folder is lost is placed in the last folder the guard knew, and a pattern
# ending in a bare * is matched against the path as written, not its name
# alone, so ordinary writes after a branch pass.
P="$(make_project)"
cp "$ROOT/guardrails.json" "$P/guardrails.json"
mkdir -p "$P/tools"

allows "64 with the shipped config, an ordinary relative write after a branch passes" \
  "if true; then echo x > notes/out.txt; fi"

refuses "65 with the shipped config, a protected relative write after a branch is refused" \
  "if true; then echo x > tools/x.py; fi" \
  "{ true; }; echo x > guardrails.json" \
  "cd tools && if true; then echo x > a.sh; fi"

# pushd names its folder, so it is followed like cd, and popd returns to the
# folder before the matching pushd.
refuses "68 a write after pushd lands in the folder pushd named" \
  "pushd tools; echo x > a.sh" \
  "pushd notes; pushd ../tools; popd; popd; echo x > tools/b.sh" \
  "pushd notes; popd; popd; echo x > guardrails.json"

allows "69 a write after pushd or popd into an ordinary folder passes" \
  "pushd notes; echo x > out.txt" \
  "pushd tools; popd; echo x > a.sh"

# A cd the guard can read is followed even inside a group or a branch, where
# it may or may not run, so a write after it is checked in every folder the
# command may be in. A move it cannot read loses the folder, and then a write
# is matched by name alone, where tools/* takes any name.
refuses "72 a write after a readable move in a branch, or after an unreadable move, is checked" \
  "{ cd tools; }; echo x > a.sh" \
  "if true; then cd tools; fi; echo x > a.sh" \
  "cd tools && cd .. && cd - && echo x > a.sh" \
  "pushd -n tools; pushd; echo x > a.sh" \
  "pushd tools; pushd ..; pushd +1; echo x > a.sh" \
  "CDPATH=. cd tools; echo x > a.sh" \
  "echo x > tool{s..s}/a.sh"

allows "73 ordinary writes in and after groups, branches and loops pass" \
  "if [ -f x ]; then echo ok > notes/a.txt; fi" \
  "for f in *.md; do cat \"\$f\" > out/\$f; done" \
  "{ echo a; echo b; } > build.log" \
  "if true; then echo x > out/settings.json; fi" \
  "if true; then echo x > out/tools/a.sh; fi" \
  "git push origin main" \
  "rm -rf /tmp/build-xyz"

# A loop body runs any number of times, so a cd in it can land anywhere.
mkdir -p "$P/sub/deep"

refuses "74 a cd inside a loop or a function loses the folder" \
  "cd sub/deep; while :; do cd ..; done; echo x > guardrails.json" \
  "cd sub/deep; for d in a b; do cd ..; done; echo x > guardrails.json" \
  "cd sub/deep; for d in a b; { cd ..; }; echo x > guardrails.json" \
  "cd sub/deep; for ((i=0;i<2;i++)) { cd ..; }; echo x > guardrails.json" \
  "cd sub/deep; f(){ cd ..; }; f; f; echo x > guardrails.json" \
  "cd sub/deep; function f { cd ..; }; f; f; echo x > guardrails.json" \
  "cd sub/deep; while [ ! -f guardrails.json ] && cd ..; do :; done; echo x > guardrails.json" \
  "cd sub/deep; f(){ cd ..; [ -f guardrails.json ] || f; }; f; echo x > guardrails.json"

# A cd after || runs only when what came before it failed, so a write after it
# may land in the folder before the cd or the one after.
refuses "75 a cd after || may not run" \
  "true || cd sub; echo x > guardrails.json"

# A cd in a pipeline runs in a subshell in bash, so it does not move the shell;
# zsh runs the last element in the shell itself, where it may.
refuses "76 a cd in a pipeline does not move the folder" \
  "cd sub | true; echo x > guardrails.json" \
  "true | cd sub; echo x > guardrails.json"

# A cd after && did not run when what came before it failed, so the write may
# land in the folder before the cd too.
refuses "78 a cd after && may not run" \
  "false && cd sub; echo x > guardrails.json"

refuses "110 a cd that runs in a copy of the shell, or in another program, does not move it" \
  "cd sub & echo x > guardrails.json" \
  "(cd sub); echo x > guardrails.json" \
  "env cd sub; echo x > guardrails.json" \
  "bash -c 'cd sub'; echo x > guardrails.json"

# A function writes in the folder it is called from, not where it was defined.
refuses "111 a function runs where it is called" \
  "f(){ echo x > a.sh; }; cd tools; f" \
  "f(){ cd tools; }; f; echo x > a.sh"

mkdir -p "$P/notes"
allows "112 a folder the line makes, or a cd that must have worked, is followed" \
  "mkdir -p out && cd out && echo x > a.sh" \
  "cd notes && echo x > a.sh" \
  "cd notes || exit 1; echo x > a.sh" \
  "cd tools && cd ../notes && echo x > a.sh"

refuses "113 a cd to a folder the line may have removed or replaced may fail or lead elsewhere" \
  "rm -r sub; cd sub; echo x > guardrails.json" \
  "ln -sfn . sub; cd sub; echo x > guardrails.json"

allows "124 a loop with many rounds does not lose the folder" \
  "for i in {1..60}; do curl -so notes/\$i.html https://example.com/\$i; done; echo x > a.sh" \
  "while read -r row; do ALL=\$ALL,\$row; done < notes/rows; echo x > a.sh"

refuses "125 a delete that names the protected folder is refused wherever the shell may be" \
  "cd \"\$WHERE\"; rm -r tools" \
  "cd \"\$WHERE\" && rm ../tools/a.sh"

refuses "135 a trap, an exit or a replaced cd does not hide where a write lands" \
  "trap 'echo x > a.sh' EXIT; cd tools" \
  "(cd notes; exit); echo x > guardrails.json" \
  "for f in *.none; do exit; done; echo x > guardrails.json" \
  "cd() { :; }; builtin cd tools; echo x > a.sh"

# bash's `command cd` moves the shell and zsh's does not. After a pipe, `time cd` is
# the reverse.
refuses "136 a move that only one of the two shells makes counts both ways" \
  "command cd tools; echo x > a.sh" \
  "command cd notes; echo x > guardrails.json" \
  "true | time cd tools; echo x > a.sh" \
  "true | time cd notes; echo x > guardrails.json"

refuses "137 a program that a wrapper starts in another folder writes there" \
  "env -C tools tee a.sh" \
  "sudo -D tools sh -c 'echo x > a.sh'"

allows "138 the way back from a folder the guard does not know is followed" \
  "pushd \"\$WHERE\"; make; popd; echo x > a.sh" \
  "cd \"\$WHERE\" && make && cd - && echo x > a.sh"

refuses "146 a cd with no argument goes where the command sets HOME for it" \
  "HOME=tools cd; echo x > a.sh" \
  "HOME=\$PWD cd; echo x > guardrails.json"

allows "147 a new temp folder with a prefix or a template of its own is followed" \
  "cd \"\$(mktemp -d /tmp/x.XXXX)\" && echo x > a.sh" \
  "D=\$(mktemp -d -t x); cd \"\$D\" && echo x > a.sh"

rm -r "$P"

finish
