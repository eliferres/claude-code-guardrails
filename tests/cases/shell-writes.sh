#!/usr/bin/env bash
# Shell commands that write into a protected file, by the way they name it.
set -u
cd "$(dirname "$0")/.." || exit 1
. ./suite.sh

P="$(make_project)"

refuses "7  a redirect, tee, sed -i, cp or mv into a protected file is refused" \
  "echo x > rules/team-rules.md" \
  "echo x >>$P/rules/team-rules.md" \
  "printf x | tee -a notes/log.txt $P/rules/team-rules.md" \
  "sed -i '' 's/a;b/c/' rules/team-rules.md" \
  "cp /tmp/new.json guardrails.json 2>/dev/null" \
  "mv /tmp/new.md rules/" \
  "cd rules && echo x > team-rules.md"

allows "8  reading a protected file, or writing anywhere else, passes" \
  "cat rules/team-rules.md > /tmp/copy.md" \
  "cp rules/team-rules.md /tmp/backup.md" \
  "sed -n 1p rules/team-rules.md 2>&1" \
  "echo x > notes/scratch.md" \
  "git commit -m 'never > rules/team-rules.md'"

# $'...' takes backslash escapes, so \' does not end it; and a write the guard
# cannot parse at all is refused rather than waved through.
refuses "16 an ANSI-C quoted word or an unparseable write cannot reach a protected file" \
  "echo \$'it\\'s' > guardrails.json" \
  "echo \"unclosed > guardrails.json" \
  "printf x | tee 'guardrails.json"

allows "17 ANSI-C quoting elsewhere still passes" \
  "echo \$'it\\'s' > notes/scratch.md"

# The shell expands a glob in a write target before writing, so the target is
# every file it matches; one that could match a protected name is refused.
refuses "18 a glob write target that matches or could match a protected file is refused" \
  "echo x > g*.json" \
  "echo x > rules/team-rules.m?" \
  "printf x | tee guard[r]ails.json" \
  "cp /tmp/new.md r*/team-rules.md" \
  "echo x > ./guardrails.js?n"

allows "19 a glob write target that matches only ordinary files passes" \
  "echo x > notes/scr*.md"

# macOS disks are case-insensitive by default, so GUARDRAILS.JSON there is the
# protected guardrails.json; on Linux it is a different, unprotected file.
if [ "$(uname)" = Darwin ]; then CASE_WANT=2; else CASE_WANT=0; fi
OUT="$(write_payload "$P/GUARDRAILS.JSON" | GUARDRAILS_PROJECT_DIR="$P" bash "$LOCK_GUARD" 2>&1)"; RC=$?
OUT2="$(run_in "echo x > Rules/Team-Rules.MD")"; RC2=$?
if [ "$RC" -eq "$CASE_WANT" ] && [ "$RC2" -eq "$CASE_WANT" ]; then
  ok "22 protected names compare case-insensitively on macOS and exactly elsewhere"
else bad "22 case-insensitive protected names" "want $CASE_WANT, lock exit $RC, shell exit $RC2: $OUT $OUT2"; fi

# In or after a branch, a loop or a brace group, a relative write is checked in
# every folder the command may be in; after a move the guard cannot read (cd -),
# one carrying a protected file's name is refused wherever it might land.
refuses "54 a relative write into a protected name in a branch or after a lost folder is refused" \
  "{ cp x guardrails.json; }" \
  "if true; then echo x > guardrails.json; fi" \
  "{ true; }; echo x > guardrails.json" \
  "pushd rules; echo x > team-rules.md" \
  "cd /tmp && cd -; printf x | tee guardrails.json"

allows "55 a relative write to an unprotected name after the folder is lost passes" \
  "if true; then echo x > notes/scratch.txt; fi"

# A heredoc ends at the line equal to its delimiter word after quote removal,
# whatever characters the word holds; read short, it swallows the commands after
# it as body. One that never ends is body to the end, and its opener still runs.

TAB="$(printf '\t')"

refuses "56 a heredoc delimiter of any shape ends where the shell ends it" \
  "$(lines 'cat <<"E"OF' 'body' 'EOF' 'echo x > guardrails.json')" \
  "$(lines 'cat <<END-1' 'body' 'END-1' 'echo x > guardrails.json')" \
  "$(lines 'cat <<E\OF' 'body' 'EOF' 'echo x > guardrails.json')" \
  "$(lines 'cat <<EOF.txt' 'body' 'EOF.txt' 'echo x > guardrails.json')" \
  "$(lines "cat <<-'EOF'" 'body' "${TAB}EOF" 'echo x > guardrails.json')" \
  "$(lines 'cat > guardrails.json <<EOF' 'body, never ended')"

allows "57 a heredoc body is data until its exact end line" \
  "$(lines 'cat <<"E"OF' 'echo x > guardrails.json' 'EOF')" \
  "$(lines 'cat <<EOF' 'echo x > guardrails.json' ' EOF' 'echo x > guardrails.json')"

# The shell expands a brace list before it writes, so the target is every word
# the list expands to.
refuses "58 a brace list that expands to a protected name is refused" \
  "printf x | tee {guardrails.json,}" \
  "cp x {guardrails.json,}" \
  "echo x > {guardrails.json,}" \
  "echo x > guard{rails,ed}.json" \
  "echo x > rules/{notes,{team,x}-rules}.md" \
  "echo x > guardrail{r..t}.json" \
  "if true; then echo x > {guardrails.json,}; fi"

allows "59 a brace list that expands to ordinary names passes" \
  "echo x > notes/{a,b}.txt" \
  "cp {guardrails.json,notes/copy.json}"

# Inside $(( )) and (( )) << is a shift, not a heredoc.
refuses "71 a shift in arithmetic does not open a heredoc" \
  "$(lines 'x=$((1<<2))' 'echo x > guardrails.json')" \
  "$(lines '(( y = 1<<3 ))' 'echo x > guardrails.json')"

refuses "101 a write the shell runs while it expands a word is checked" \
  "echo \"\$(echo x > guardrails.json)\"" \
  "echo \`echo x > guardrails.json\`" \
  "cat <(echo x > guardrails.json)" \
  "$(lines 'cat <<EOF' '$(echo x > guardrails.json)' 'EOF')"

refuses "102 a write in a script handed to a shell or another program is checked" \
  "bash -c 'echo x > guardrails.json'" \
  "eval 'echo x > guardrails.json'" \
  "echo 'echo x > guardrails.json' | sh" \
  "trap 'echo x > guardrails.json' EXIT" \
  "echo notes/scratch.md | xargs -I{} cp {} guardrails.json" \
  "find notes -name '*.md' -exec cp {} guardrails.json \\;"

refuses "103 a write through a variable the line sets, or through \$PWD, is checked" \
  "OUT=guardrails.json; echo x > \"\$OUT\"" \
  "echo x > \$PWD/guardrails.json" \
  "echo x > \"\$(pwd)/guardrails.json\"" \
  "for f in notes/a guardrails.json; do echo x > \$f; done"

# No approval token covers these: without guardrails.json every guard fails open.
refuses "104 replacing, moving or deleting a protected file is refused" \
  "ln -sf notes/scratch.md guardrails.json" \
  "mv guardrails.json notes/" \
  "rm guardrails.json" \
  "rm -r rules" \
  "unlink guardrails.json"

refuses "105 every other command that writes the files it names is read" \
  "install notes/scratch.md guardrails.json" \
  "dd if=/dev/null of=guardrails.json" \
  "rsync notes/scratch.md guardrails.json" \
  "perl -pi -e s/a/b/ guardrails.json" \
  "sort -o guardrails.json notes/scratch.md" \
  "truncate -s 0 guardrails.json" \
  "curl -so guardrails.json https://example.com/config" \
  "cp --target-directory rules notes/team-rules.md" \
  "cp -vt rules notes/team-rules.md"
allows "106 the same commands pass on other files" \
  "install guardrails.json notes/copy.json" \
  "dd if=guardrails.json of=notes/copy.json" \
  "sort guardrails.json -o notes/sorted.txt" \
  "perl -ne print guardrails.json" \
  "rm notes/scratch.md" \
  "ln -s ../guardrails.json notes/link"

refuses "107 quotes, comments and shifts that only look like a heredoc hide nothing" \
  "$(lines "echo 'a" "<<X '" 'echo x > guardrails.json')" \
  "$(lines 'echo x # <<X' 'echo x > guardrails.json')" \
  "\$\"tee\" guardrails.json"

# The guard cannot read past the open quote, so a name it could hide is enough.
refuses "108 an unreadable command that could spell a writer is refused" \
  "t\\ee guardrails.json 'unclosed" \
  "{t,}ee guardrails.json 'unclosed"

# A link has two names, its own and that of the file it leads to, and a write
# through it changes that file. After `cd deep`, `cd ..` is back in $P.
mkdir -p "$P/notes/a/b"
ln -s notes/a/b "$P/deep"
ln -s ../guardrails.json "$P/notes/config"
ln -s ../notes/scratch.md "$P/rules/shared.md"
refuses "109 a link is protected by its own name and by the file it leads to" \
  "echo x > notes/config" \
  "echo x > rules/shared.md" \
  "cd deep; cd ..; echo x > guardrails.json"

# A copy keeps its own name in the folder it goes to, and there is no such file
# there yet for the wildcard to match.
refuses "123 a copy into a folder, or of a file, that a wildcard names is checked" \
  "cp notes/team-rules.md rul*" \
  "cp notes/te* rules" \
  "for d in */; do cp notes/team-rules.md \"\$d\"; done"

# zsh ends a wildcard with a qualifier, *(.), and takes (a|b) for either name.
refuses "133 a protected name put together from parts is read" \
  "F=guardrails; F+=.json; echo x > \$F" \
  "F=\$(echo guardrails.json); echo x > \$F" \
  "echo x > \${F:-guardrails.json}" \
  "for f in {1..2000} guardrails.json; do echo x > \$f; done" \
  "echo x > guardrails*(.)" \
  "rm guardrails.(json|txt)"

refuses "134 an option's value after the files is not the file a copy writes" \
  "rsync x guardrails.json --exclude b" \
  "install x guardrails.json -m 644"
refuses "145 that holds for every option of rsync, and for the backup suffix of cp and ln" \
  "rsync x guardrails.json --protocol 31" \
  "rsync x guardrails.json -@ 1" \
  "cp x guardrails.json -S .bak" \
  "ln x guardrails.json --suffix .bak"

# To cp a -t names the folder to copy into. To rsync it says to keep the times.
refuses "150 rsync into a protected folder is refused with -t too" \
  "rsync -rt notes/team-rules.md rules/" \
  "rsync -avt notes/scratch.md guardrails.json" \
  "rsync --timeout=5 notes/scratch.md guardrails.json"
allows "151 rsync -t out of a protected folder passes" \
  "rsync -rt rules/ notes/" \
  "rsync -t guardrails.json notes/"

# GNU's cp and install take a backup suffix after -S. On macOS the next word is a file.
refuses "152 cp -S and install -S are read as either system reads them" \
  "cp -S notes/scratch.md rules/team-rules.md" \
  "cp -S .bak notes/scratch.md rules/team-rules.md" \
  "install -S notes/scratch.md rules/team-rules.md"

refuses "154 the output option of curl and wget is found behind a digit or a sign" \
  "curl -#Lo guardrails.json https://example.com/config" \
  "curl -4sLo guardrails.json https://example.com/config" \
  "wget -4O guardrails.json https://example.com/config"

refuses "155 eval sees the variables set in front of it" \
  "F=guardrails.json eval 'echo x > \$F'" \
  "HOME=\$PWD/rules eval cd; echo x > team-rules.md"

# `cp -R folder/. rules` copies what the folder holds, under names the guard cannot see.
# The config protects rules/*.md only, so this case protects the whole folder.
python3 - "$P/guardrails.json" <<'PY'
import json, sys
config = json.load(open(sys.argv[1]))
config["file_lock"]["protected"].append("rules/*")
json.dump(config, open(sys.argv[1], "w"), indent=2)
PY
refuses "153 what a folder holds is not copied into one that is protected as a whole" \
  "cp -R notes/. rules" \
  "cd notes && cp -R . ../rules/"

rm -r "$P"

finish
