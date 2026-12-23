"""The secret scan. Every fake key is put together here, so none is ever in this tree."""

from __future__ import annotations

import os
import subprocess
import unittest

from claude_code_guardrails.secret_scan import SECRET_SHAPES, Added, added_lines, secret_shape

from tests.support import ProjectCase, Ran

KEY = "AKIA" + "Q" * 4 + "7XWZ2MPLE3AB"
NO_COMMIT = "0" * 40


class ShapeTest(unittest.TestCase):
    def test_every_vendor_shape_is_known(self) -> None:
        examples = {
            "aws-access-key": KEY,
            "github-token": "gh" + "p_" + "aB3" * 12,
            "gitlab-token": "gl" + "pat-" + "aB3_" * 5,
            "slack-token": "xo" + "xb-" + "1234567890-ab",
            "stripe-key": "sk" + "_live_" + "aB3d" * 6,
            "anthropic-key": "sk-" + "ant-api03-" + "aB3_" * 20,
            "openai-key": "sk-" + "proj-" + "aB3_" * 10,
            "google-api-key": "AI" + "za" + "aB3_x" * 7,
            "npm-token": "np" + "m_" + "aB3" * 12,
            "private-key": "-----BEGIN " + "EC PRIVATE KEY-----",
            "slack-webhook": "https://hooks.slack" + ".com/services/" + "T0/B1/" + "aB3" * 9,
            "sendgrid-key": "SG" + "." + "aB" * 11 + "." + "cD3" * 14 + "e",
            "huggingface-token": "hf" + "_" + "aB" * 17,
            "pypi-token": "pypi-" + "AgEIcHlwaS5vcmc" + "aB3_x" * 10,
            "stripe-webhook-secret": "wh" + "sec_" + "aB3d" * 8,
        }
        self.assertEqual(list(examples), [name for name, _ in SECRET_SHAPES])
        for name, key in examples.items():
            with self.subTest(name):
                self.assertEqual(secret_shape(f"x {key} y"), name)

    def test_both_forms_of_an_app_token_are_known(self) -> None:
        for token in ("aB3" * 12, "123456_" + "eyJ" + "aB3_-" * 20 + ".eyJ" + "aB3_-" * 60):
            self.assertEqual(secret_shape("gh" + f"s_{token}"), "github-token")
        self.assertIsNone(secret_shape("ghs_2_columns_and_a_long_name_for_a_variable_of_mine"))

    def test_a_name_that_says_secret_with_a_value_like_a_key(self) -> None:
        value = "Zx81Qm42" + "Lp07Rt55Vw"
        for line in (
            f'api_key: "{value}"', f"API-KEY = {value}", f'"access_key": "{value}"',
            f"password='{value}'", f"DB_PASSWD={value};", f'token = "get.{value}"',
        ):  # fmt: skip
            with self.subTest(line):
                self.assertEqual(secret_shape(line), "generic-secret")

    def test_a_placeholder_a_reference_or_a_call_is_no_secret(self) -> None:
        for line in (
            'api_key: "your-api-key-here"', 'password: "${DB_PASSWORD}"', 'password = "short1"',
            "token = 1234567890123456", "token = b64encode(raw_bytes_2)",
            "secret = config_v2.api_token", "a = 'Zx81Qm42Lp07Rt55'",
            "token = vault_values_2[name]", "",
        ):  # fmt: skip
            with self.subTest(line):
                self.assertIsNone(secret_shape(line))


class ScanCase(ProjectCase):
    def setUp(self) -> None:
        super().setUp()
        for role in ("AUTHOR", "COMMITTER"):
            os.environ[f"GIT_{role}_NAME"] = "test"
            os.environ[f"GIT_{role}_EMAIL"] = "test@example.com"
        os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.project)
        self.git("init", "-q")
        self.start = self.commit("a.txt", "clean\n")

    def git(self, *args: str) -> str:
        return subprocess.check_output(["git", *args], text=True, stderr=subprocess.DEVNULL).strip()

    def commit(self, name: str, text: str) -> str:
        self.write(name, text)
        self.git("add", "--", name)
        self.git("commit", "-q", "-m", "x")
        return self.git("rev-parse", "HEAD")

    def push(self, tip: str = NO_COMMIT, local: str = "", remote: str = "origin") -> Ran:
        """What the hook says to a push of HEAD, or of `local`, to a remote now at `tip`."""
        refs = f"refs/heads/main {local or self.git('rev-parse', 'HEAD')} refs/heads/main {tip}\n"
        return self.job("secret-scan", remote, "url", stdin=refs.encode())


class PushTest(ScanCase):
    def test_a_push_that_adds_a_key_is_refused_without_showing_it(self) -> None:
        self.assertEqual(self.push(), Ran(0, "", ""))
        commit = self.commit("sub/settings.py", f"x\nKEY = '{KEY}'\n")
        self.commit("sub/settings.py", "x\n")  # taken out again, but still in the history
        ran = self.push()
        self.assertEqual((ran.code, ran.out), (1, ""))
        found = f"  refs/heads/main  sub/settings.py  (aws-access-key, commit {commit[:10]})\n"
        self.assertIn(found, ran.err)
        self.assertNotIn(KEY, ran.err)

    def test_a_file_git_takes_for_binary_is_read_too(self) -> None:
        self.start = self.commit(".gitattributes", "*.min binary\n*.lock -diff\n")
        key = f"KEY = '{KEY}'\n"
        for name, data in {
            "utf-16": key.encode("utf-16"),
            "null": b"\0\n" + key.encode(),
            "listed.min": key.encode(),
            "listed.lock": key.encode(),
        }.items():
            with self.subTest(name):
                (self.project / name).write_bytes(data)
                self.git("add", "--", name)
                self.git("commit", "-q", "-m", "x")
                self.assertIn(f"  {name}  (aws-access-key, ", self.push(self.start).err)

    def test_a_replaced_commit_is_read_as_it_is_pushed(self) -> None:
        pushed = self.commit("b", KEY)
        self.git("replace", pushed, self.start)
        self.assertEqual(self.push().code, 1)

    def test_only_what_the_remote_does_not_have_is_read(self) -> None:
        tip = self.commit("b", KEY)
        self.commit("c", "clean\n")
        self.assertEqual(self.push(tip).code, 0)
        self.assertEqual(self.push(self.start).code, 1)
        self.assertEqual(self.push("1" * 40).code, 1)  # a tip this clone has never seen
        self.git("update-ref", "refs/remotes/origin/main", tip)
        self.assertEqual(self.push().code, 1)  # origin is no remote of this clone yet
        self.git("remote", "add", "origin", "url")
        self.assertEqual(self.push().code, 0)
        self.assertEqual(self.push(remote="mirror").code, 1)

    def test_a_deleted_branch_publishes_nothing(self) -> None:
        self.commit("b", KEY)
        self.assertEqual(self.push(local=NO_COMMIT).code, 0)
        self.assertEqual(self.job("secret-scan", stdin=b"no ref\n").code, 0)

    def test_an_allowed_path_is_skipped(self) -> None:
        self.commit("fixtures/key", KEY)
        self.write(".secret-scan-allow", "# fake keys\n\n  fixtures/*\n")
        self.assertEqual(self.push().code, 0)
        self.commit("other/key", KEY)
        self.assertEqual(self.push().code, 1)

    def test_what_git_cannot_read_is_refused(self) -> None:
        ran = self.push(local="1" * 40)
        self.assertEqual(ran.code, 2)
        self.assertIn("cannot read the pushed commits: fatal: ", ran.err)
        os.chdir(self.base)
        ran = self.job("secret-scan", stdin=b"")
        self.assertEqual(ran.code, 2)
        self.assertIn("not inside a git repository", ran.err)


class AddedLinesTest(ScanCase):
    def added(self) -> list[Added]:
        return list(added_lines([f"{self.start}..HEAD"]))

    def test_a_line_comes_with_its_commit_and_file(self) -> None:
        commit = self.commit("a.txt", "clean\n++ more\n@@ x\ncommit y\n")
        added = [Added(commit, "a.txt", text) for text in ("++ more", "@@ x", "commit y")]
        self.assertEqual([each for each in self.added() if each.text], added)

    def test_an_odd_file_name_is_read_back(self) -> None:
        for name in (
            "a b",
            'say "hi"',
            "tab\there",
            "back\\slash",
            "caf\u00e9",
            "new\nline",
            "\x07",
        ):
            with self.subTest(name):
                self.start = self.git("rev-parse", "HEAD")
                self.commit(name, "x\n")
                self.assertEqual({each.path for each in self.added()}, {name})

    def test_a_carriage_return_ends_a_line_too(self) -> None:
        self.commit("b", "one\rtwo\r\nthree")
        texts = [each.text for each in self.added() if each.text]
        self.assertEqual(texts, ["one", "two", "three"])

    def test_a_merge_gives_only_the_lines_it_adds_itself(self) -> None:
        self.git("checkout", "-q", "-b", "side")
        self.commit("a.txt", "side\n")
        self.commit("gone", "side\n")
        self.git("checkout", "-q", "-")
        self.commit("a.txt", "main\n")
        self.commit("gone", "main\n")
        self.git("merge", "-q", "-s", "ours", "--no-commit", "side")
        self.git("rm", "-q", "-f", "gone")
        merge = self.commit("a.txt", "side\nmain\nmerged\n")
        added = [each for each in self.added() if each.commit == merge and each.text]
        self.assertEqual(added, [Added(merge, "a.txt", "merged")])
