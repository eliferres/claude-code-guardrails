#!/usr/bin/env bash
# A recursive delete passes when everything it reaches lies inside a temp folder.
set -u
cd "$(dirname "$0")/.." || exit 1
. ./suite.sh

P="$(make_project)"

# Recursive deletes inside the system temp folders. $P itself lives under
# $TMPDIR, which is why the cases above aim at a home path instead.
export TMPDIR="${TMPDIR:-/tmp}"
allows "11 a recursive delete whose every target is inside a temp folder passes" \
  "rm -rf /tmp/guardrails-scratch" \
  "rm -rf \"\$TMPDIR/guardrails-scratch\" /tmp/second" \
  "cd /tmp && /bin/RM -rf guardrails-scratch" \
  "rm -rf notes"

LINK="$P/notes/home-link"
ln -s "$HOME" "$LINK"
refuses "12 temp itself, a mixed list, .., an unknown variable or a link out of temp stay refused" \
  "rm -rf /tmp" \
  "rm -rf /tmp/guardrails-scratch ~/projects/build" \
  "rm -rf /tmp/../etc/guardrails" \
  "rm -rf \"\$UNSET_DIR/build\"" \
  "rm -rf $LINK" \
  "echo 'rm -rf ~'; rm -rf ~/projects" \
  "rm -rf ~/projects/build -- /tmp/x" \
  "rm -rf /tmp/x; sh -c 'rm -rf ~/projects'" \
  "rm -rf /tmp/x; find ~/projects -exec rm -rf {} +" \
  "$(printf 'rm -rf /tmp/x; bash <<EOF\nrm -rf ~/projects\nEOF')" \
  "TMPDIR=\$HOME; rm -rf \"\$TMPDIR/projects\"" \
  "cd /tmp/guardrails-no-such-dir; rm -rf x" \
  "pushd ~; rm -rf projects" \
  "cd ~ && (cd /tmp) && rm -rf projects" \
  "rm -rf {/tmp/x,~/projects}" \
  "rm -rf ~root/projects"
rm "$LINK"

# zsh reads w(:h:h:h) as w with its last three path parts dropped, so a target
# that looks like temp can expand to /.
refuses "13 a target carrying a zsh glob qualifier keeps the refusal" \
  "mkdir -p /tmp/gr-q/w && rm -rf /tmp/gr-q/w(:h:h:h)" \
  "rm -rf /tmp/gr-q/w(:h:h:h)"

# A cd inside a brace group, an if, or run through eval or source still moves
# the shell, so after one the guard no longer knows the folder.
refuses "14 a cd the guard cannot follow leaves the folder unknown" \
  "cd /tmp && { cd ~; }; rm -rf build" \
  "cd /tmp && if true; then cd ~; fi; rm -rf zz" \
  "cd /tmp && eval cd ~ && rm -rf zz" \
  "cd /tmp && . ./elsewhere.sh && rm -rf zz"

# The guard resolves paths before the command runs, so anything earlier in the
# line can change what a temp path points at by the time rm reaches it.
refuses "15 the temp allowance needs a line of nothing but rm and cd into temp" \
  "ln -s ~ /tmp/gr-l; rm -rf /tmp/gr-l/" \
  "mv ~/projects /tmp/gr-dd; rm -rf /tmp/gr-dd" \
  "cd ~ && rm -rf /tmp/gr-x" \
  "rm -rf /tmp/gr-x; rm ~/projects/notes.txt"

refuses "52 a cd inside a branch still leaves the folder unknown for the temp allowance" \
  "cd ~ && if true; then cd /tmp; fi; rm -rf zz"

refuses "99 a zsh modifier on a variable counts as unknown" \
  "rm -rf \$TMPDIR:h:h"
allows "100 a temp path held in a variable the line sets passes" \
  "SCRATCH=/tmp/guardrails-scratch; rm -rf \"\$SCRATCH\""

refuses "139 an assigned \$PWD is not taken for the folder the shell is in" \
  "cd /tmp; PWD=~; rm -rf \$PWD/x"

rm -r "$P"

finish
