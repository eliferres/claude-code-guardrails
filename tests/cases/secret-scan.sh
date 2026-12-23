#!/usr/bin/env bash
# The pre-push secret scan, in a real repository that pushes to a real bare remote.
set -u
cd "$(dirname "$0")/.." || exit 1
. ./suite.sh

# make_remote: a repository with a bare remote and the scan as its pre-push hook.
# Its own config outranks any global hook path or signing setting. Every fake key
# below is put together at run time, so no key-shaped line is ever in this tree.
make_remote() {
  local dir work
  dir="$(mktemp -d "${TMPDIR:-/tmp}/guardrails-git.XXXXXX")" || return 1
  work="$dir/work"
  git init -q --bare "$dir/remote.git" && git init -q "$work" || return 1
  mkdir -p "$dir/hooks" "$work/tests/fixtures"
  ln -s "$ROOT/tools/pre-push-secret-scan.sh" "$dir/hooks/pre-push"
  git -C "$work" config user.name test
  git -C "$work" config user.email test@example.com
  git -C "$work" config commit.gpgsign false
  git -C "$work" config core.hooksPath "$dir/hooks"
  git -C "$work" remote add origin "$dir/remote.git"
  printf '%s\n' "$dir"
}
gitq() { git -C "$G/work" "$@"; }
push() { gitq push -q origin HEAD:refs/heads/main 2>&1; }
commit() { gitq add -- "$1" && gitq commit -q -m "$2"; }

G="$(make_remote)"
printf 'print("hello")\n' > "$G/work/app.py"; commit app.py "clean start"
OUT="$(push)"; CLEAN_RC=$?
AWS_KEY="AKIA""$(printf 'Q%.0s' 1 2 3 4)7XWZ2MPLE3AB"
printf 'AWS_ACCESS_KEY_ID = "%s"\n' "$AWS_KEY" > "$G/work/settings.py"; commit settings.py "add settings"
printf 'print("hello")\n' > "$G/work/settings.py"; commit settings.py "drop the key again"
OUT="$(push)"; RC=$?
if [ "$CLEAN_RC" -eq 0 ] && [ "$RC" -ne 0 ] && has "settings.py" "$OUT" && has "aws-access-key" "$OUT" \
   && ! has "$AWS_KEY" "$OUT"; then
  ok "34 a push adding a key is refused, naming the file and shape, never the value, even if a later commit removed it"
else bad "34 a push adding a key is refused" "clean $CLEAN_RC, exit $RC: $OUT"; fi

gitq reset -q --hard HEAD~2
PEM_HEAD="-----BEGIN ""RSA PRIVATE KEY-----"
printf '%s\nMIIEowIBAAKCAQEA\n' "$PEM_HEAD" > "$G/work/tests/fixtures/server.pem"; commit tests/fixtures/server.pem "add a fixture key"
OUT="$(push)"; RC=$?
printf '# fixtures hold fake keys on purpose\ntests/fixtures/*\n' > "$G/work/.secret-scan-allow"; commit .secret-scan-allow "allow the fixtures"
OUT2="$(push)"; RC2=$?
if [ "$RC" -ne 0 ] && has "private-key" "$OUT" && [ "$RC2" -eq 0 ]; then
  ok "35 a fixture path listed in .secret-scan-allow is skipped; unlisted, the same key is refused"
else bad "35 the allow-path file skips fixtures" "exit $RC/$RC2: $OUT $OUT2"; fi

TOKEN_VALUE="Zx81""Qm42Lp07Rt55Vw"
printf 'api_key: "%s"\nendpoint: "https://example.com"\npassword: "${DB_PASSWORD}"\n' "$TOKEN_VALUE" > "$G/work/config.yml"
commit config.yml "add config"
OUT="$(push)"; RC=$?
gitq reset -q --hard HEAD~1
printf 'password: "${DB_PASSWORD}"\napi_key: "your-api-key-here"\n' > "$G/work/config.yml"; commit config.yml "add config template"
OUT2="$(push)"; RC2=$?
if [ "$RC" -ne 0 ] && has "generic-secret" "$OUT" && [ "$RC2" -eq 0 ]; then
  ok "36 a generic key=value secret is refused; a variable reference or a placeholder is not"
else bad "36 the generic key=value shape" "exit $RC/$RC2: $OUT $OUT2"; fi

# A commit already on another remote is still new to this one: a key that
# reached a private mirror must not ride along to a public remote unread.
git init -q --bare "$G/mirror.git"
gitq remote add mirror "$G/mirror.git"
printf 'AWS_ACCESS_KEY_ID = "%s"\n' "$AWS_KEY" > "$G/work/deploy.py"; commit deploy.py "add deploy settings"
gitq -c core.hooksPath=/dev/null push -q mirror HEAD:refs/heads/release 2>/dev/null
OUT="$(gitq push -q origin HEAD:refs/heads/release 2>&1)"; RC=$?
if [ "$RC" -ne 0 ] && has "deploy.py" "$OUT"; then
  ok "37 commits already on a different remote are still scanned on the way to this one"
else bad "37 commits on another remote are scanned" "exit $RC: $OUT"; fi
rm -r "$G"

# The shapes themselves, line by line. Each fake value is joined from pieces
# here, so no key-shaped line is ever in this tree.
OUT="$(PYTHONPATH="$ROOT/tools" python3 - <<'PY'
from claude_code_guardrails.secret_scan import secret_shape
expected = {
    "slack-webhook": "url = 'https://hooks.slack.com/services/" + "T0123ABCD/B0123ABCD/" + "a1b2" * 6 + "'",
    "sendgrid-key": "key = " + "SG" + "." + ("Ab12" * 6)[:22] + "." + ("Cd34" * 11)[:43],
    "huggingface-token": "HF = " + "hf" + "_" + ("AbCd" * 9)[:34],
    "pypi-token": "password = " + "pypi-" + "AgEIcHlwaS5vcmc" + ("Ab1_" * 15)[:60],
    "stripe-webhook-secret": "secret: " + "whsec" + "_" + "Ab12" * 8,
    None: "token = base64.b64encode(raw).decode()",
}
expected["none-call"] = "password = get_password_from_vault_v2()"
problems = []
for rule, line in expected.items():
    want = None if rule in (None, "none-call") else rule
    got = secret_shape(line)
    if got != want:
        problems.append(f"{line[:48]!r} -> {got}, wanted {want}")
print("\n".join(problems))
PY
)"
if [ -z "$OUT" ]; then
  ok "38 webhook, SendGrid, Hugging Face, PyPI and webhook-secret shapes are caught; a call or expression is not a secret"
else bad "38 the added shapes and the generic value check" "$OUT"; fi

# git quotes an odd file name and marks a merge's own lines with a + per parent;
# a carriage return ends a line for the reader but not for git.
G="$(make_remote)"
printf 'clean\n' > "$G/work/a.txt"; commit a.txt "clean start"; push >/dev/null
ODD="$(printf 'say "hi"\tnow.py')"
printf 'KEY = "%s"\n' "$AWS_KEY" > "$G/work/$ODD"; commit "$ODD" "add an oddly named file"
OUT="$(push)"; RC=$?
gitq reset -q --hard HEAD~1
printf '# notes\rKEY = "%s"\r' "$AWS_KEY" > "$G/work/old-mac.py"; commit old-mac.py "add a file with old line ends"
OUT2="$(push)"; RC2=$?
if [ "$RC" -eq 1 ] && has 'say "hi"' "$OUT" && [ "$RC2" -eq 1 ] && has "old-mac.py" "$OUT2"; then
  ok "119 a key is found in a file with an odd name or old line ends"
else bad "119 odd names and line ends are scanned" "exit $RC/$RC2: $OUT $OUT2"; fi

gitq reset -q --hard HEAD~1
gitq checkout -q -b side
printf 'side\n' > "$G/work/a.txt"; commit a.txt "change it on a branch"
gitq checkout -q -
printf 'main\n' > "$G/work/a.txt"; commit a.txt "change it here too"
gitq merge -q side >/dev/null 2>&1
printf 'KEY = "%s"\n' "$AWS_KEY" > "$G/work/a.txt"; commit a.txt "merge side"
OUT="$(push)"; RC=$?
if [ "$RC" -eq 1 ] && has "a.txt" "$OUT"; then
  ok "120 a key that a merge commit itself adds is found"
else bad "120 a merge's own lines are scanned" "exit $RC: $OUT"; fi

# git shows no lines of a file it takes for binary, and shows the replacement of a
# commit that has one. The push sends the file and the commit as they are.
gitq reset -q --hard HEAD~1
printf 'KEY = "%s"\n\0' "$AWS_KEY" > "$G/work/dump.sql"; commit dump.sql "add a dump"
OUT="$(push)"; RC=$?
gitq reset -q --hard HEAD~1
printf 'KEY = "%s"\n' "$AWS_KEY" > "$G/work/b.txt"; commit b.txt "add a key"
gitq replace HEAD HEAD~1
OUT2="$(push)"; RC2=$?
if [ "$RC" -eq 1 ] && has "dump.sql" "$OUT" && [ "$RC2" -eq 1 ] && has "b.txt" "$OUT2"; then
  ok "140 a key is found in a file git takes for binary, and in a commit git replace hides"
else bad "140 binary files and replaced commits are scanned" "exit $RC/$RC2: $OUT $OUT2"; fi

# Since October 2026 the token of a GitHub app, Actions' own included, has a JWT in it.
gitq reset -q --hard HEAD~1
APP_TOKEN="gh""s_123456_eyJ""$(printf 'aB3_%.0s' {1..20}).eyJ$(printf 'cD4-%.0s' {1..60})"
printf 'run with %s\n' "$APP_TOKEN" > "$G/work/notes.md"; commit notes.md "add notes"
OUT="$(push)"; RC=$?
if [ "$RC" -eq 1 ] && has "notes.md  (github-token" "$OUT"; then
  ok "149 the new form of a GitHub app token is found"
else bad "149 the new form of a GitHub app token is found" "exit $RC: $OUT"; fi
rm -r "$G"

finish
