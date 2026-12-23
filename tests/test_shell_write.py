from __future__ import annotations

import os
from unittest import mock

from claude_code_guardrails.path_rules import matched_pattern
from claude_code_guardrails.shell_folders import placed_commands
from claude_code_guardrails.shell_parse import parse
from claude_code_guardrails.shell_write import Hit, deletes_only_temp, protected_write

from tests.support import ProjectCase


class WriteCase(ProjectCase):
    protected: tuple[str, ...] = ("guardrails.json", "tools/*", "rules/*.md")

    def hit(self, text: str) -> Hit | None:
        placed = placed_commands(parse(text), str(self.project))
        return protected_write(placed, list(self.protected), str(self.project))

    def assert_hits(self, *commands: str) -> None:
        for text in commands:
            with self.subTest(text):
                self.assertIsNotNone(self.hit(text))

    def assert_passes(self, *commands: str) -> None:
        for text in commands:
            with self.subTest(text):
                self.assertIsNone(self.hit(text))


class TargetTest(WriteCase):
    def test_redirects(self) -> None:
        self.assert_hits(
            "a > tools/a.sh", "a 2>> tools/a.sh", "a >| tools/a.sh", "a &> tools/a.sh",
            "> tools/new", "{ a; } > tools/a.sh", "if a; then b; fi > tools/a.sh",
            "a <> tools/a.sh", "a > {tools/a.sh,b}",
        )  # fmt: skip
        self.assert_passes("a < tools/a.sh", "a >&2", "a > notes/n.txt", "a > $X", "a > {b,c}")

    def test_commands_that_write_every_file_they_name(self) -> None:
        self.assert_hits(
            "tee x tools/a.sh", "tee -a tools/a.sh", "sponge tools/a.sh", "shred tools/a.sh",
            "truncate -s 0 tools/a.sh", "patch tools/a.sh fix.diff", "tee -- tools/a.sh",
            "tee - tools/a.sh",
        )  # fmt: skip
        self.assert_passes("tee x", "tee $X", "cat tools/a.sh", "tee -- -a")

    def test_copies_and_links(self) -> None:
        self.assert_hits(
            "cp x tools/a.sh", "cp x/a.sh tools", "cp x tools/", "cp a b tools", "cp -t tools x",
            "cp -vttools x", "cp --target-directory=tools x", "cp --targ tools x", "cp $X tools",
            "cp x/guardrails.json .", "install -m 755 x tools/a.sh", "rsync -a x tools/",
            "ln -s x tools/a.sh", "ln -s x/guardrails.json", "cp x tools/a.sh -v",
            "rsync x tools/a.sh --exclude b", "rsync -avze ssh x tools/a.sh -f b",
            "rsync --delete x tools/", "install x tools/a.sh -m 755",
            "rsync x tools/a.sh --protocol 31", "rsync x tools/a.sh -@ 1", "cp x tools/a.sh -S .b",
            "cp x tools/a.sh --sparse always", "ln x tools/a.sh --suffix .b",
        )  # fmt: skip
        self.assert_passes(
            "cp tools/a.sh x", "cp guardrails.json notes", "cp x", "cp", "cp -t", "cp x $X",
            "ln -s ../tools/a.sh notes/a", "cp -t notes tools/a.sh",
        )  # fmt: skip

    def test_rsync_keeps_times_with_the_letter_that_names_a_folder_for_cp(self) -> None:
        self.assert_hits(
            "rsync -rt x/ tools/", "rsync -avt x tools/a.sh", "rsync --times x tools/a.sh",
            "rsync --timeout=5 x tools/a.sh", "rsync -t x guardrails.json",
        )  # fmt: skip
        self.assert_passes("rsync -rt tools/ notes/", "rsync -at x notes/n.txt")

    def test_a_backup_suffix_is_a_value_for_gnu_and_none_for_macos(self) -> None:
        self.assert_hits(
            "cp -S x tools/a.sh", "cp -pS x tools/a.sh", "install -S x tools/a.sh",
            "install -S -m 755 x tools/a.sh", "cp -S .b x tools/a.sh", "cp x tools/a.sh -S .b",
            "install x tools/a.sh -S .b",
        )  # fmt: skip
        self.assert_passes("cp -S .b tools/a.sh notes", "install -S .b tools/a.sh notes")

    def test_what_a_folder_holds_goes_in_under_names_that_are_not_known(self) -> None:
        self.assert_hits("cp -R x/. tools", "cp -R . tools/", "rsync -a x/ tools", "cp -R / tools")
        self.assert_passes("cp -R tools/. notes", "cp -R x/. notes", "rsync -a tools/ notes")

    def test_moves_and_deletes(self) -> None:
        for text, removes in {
            "mv x tools/a.sh": False, "mv tools/a.sh x": True, "mv -t notes tools/a.sh": True,
            "rm tools/a.sh": True, "rm -r tools": True, "rm -r rules": True,
            "unlink tools/a.sh": True, "rm -r ../project": True, "rm t*/a.sh": True,
        }.items():  # fmt: skip
            with self.subTest(text):
                hit = self.hit(text)
                self.assertEqual(hit and hit.removes, removes)
        self.assert_passes("rm -r notes", "mv notes/n.txt notes/m.txt", "rm $X", "mv x")

    def test_edits_in_place(self) -> None:
        self.assert_hits(
            "sed -i s/a/b/ tools/a.sh", "sed -i.old s/a/b/ tools/a.sh",
            "sed -i '' s/a/b/ tools/a.sh", "sed -n -i -e s/a/b/ tools/a.sh",
            "sed --in-place --expression=p tools/a.sh", "sed -i -f x tools/a.sh",
            "perl -pi -e 's/a/b/' tools/a.sh", "ruby -i -pe x tools/a.sh",
        )  # fmt: skip
        self.assert_passes(
            "sed s/a/b/ tools/a.sh", "sed -i s/a/b/ notes/n.txt", "sed -i tools/a.sh notes/n.txt",
            "perl -ne print tools/a.sh", "sed -i $X", "perl -Mstrict -ne print tools/a.sh",
            "ruby -rdigest x tools/a.sh",
        )  # fmt: skip

    def test_output_options(self) -> None:
        self.assert_hits(
            "curl -o tools/a.sh u", "curl -sotools/a.sh u", "curl --output tools/a.sh u",
            "curl --output=tools/a.sh u", "sort x -o tools/a.sh", "wget -qO tools/a.sh u",
            "wget --output-document=tools/a.sh u", "dd if=x of=tools/a.sh",
            "curl -#Lo tools/a.sh u", "curl -4sLo tools/a.sh u", "wget -4O tools/a.sh u",
        )  # fmt: skip
        self.assert_passes(
            "curl tools/a.sh", "curl u -o", "wget -O- u", "dd if=tools/a.sh", "dd of"
        )


class NameTest(WriteCase):
    def test_a_glob_is_what_it_matches_or_could(self) -> None:
        self.assert_hits(
            "a > t*/a.sh", "a > guard*.json", "a > ./guardrails.js?n", "a > r*/team.md",
            "a > guardrails*(.)", "rm guardrails.(json|txt)", "a > tools/@(a|b).sh",
        )  # fmt: skip
        os.remove(self.project / "guardrails.json")
        self.assert_hits("a > guard*.json", "a > 'guardrails.json'", "tee guard*.json")
        self.assert_passes("a > notes/*.txt", "a > 'guard*.json'", "a > notes/*(.)")

    def test_a_copy_sees_what_its_wildcards_match(self) -> None:
        self.assert_hits(
            "cp x to*s", "cp x to*s/", "mv x to*s", "cp -t to*s x", "cp x {notes,to*s}/",
            "V=to*s; cp x $V", 'for d in */; do cp x "$d"; done', "cp notes/te* rules",
            "ln -s x to*s", 'for d in */; do a > "${d}new.md"; done',
        )  # fmt: skip
        self.assert_passes(
            "cp x n*",
            "cp x {to*s,notes}/",
            "cp notes/n* rules",
            "cp to*s/a.sh notes",
            "cp x nowhere*",
        )

    def test_in_a_lost_folder_the_name_alone_counts(self) -> None:
        for text, lost in {
            "cd $X && a > guardrails.json": True, "cd $X && a > sub/guard*.json": True,
            "cd $X && a > $PWD/b": True, "cd $X && rm guardrails.json": True,
            f"cd $X; a > {self.project}/tools/b": False,
        }.items():  # fmt: skip
            with self.subTest(text):
                hit = self.hit(text)
                self.assertEqual(hit and hit.lost, lost)
        # tools/* covers any name at all, and deleting an ordinary file there is too common.
        self.assertIsNotNone(self.hit("cd $X && a > b"))
        self.assertIsNone(self.hit("cd sub && . x; rm b"))
        self.assert_hits("cd $X; rm -r tools", "cd $X; rm ../tools/b", "cd $X; unlink ./tools/b")
        self.assert_passes(
            "cd sub && . x; rm -r ../tool",
            "cd sub && . x; rm -r .",
            "cd sub && . x; rm toolsmith/b",
        )

    def test_a_program_started_elsewhere_writes_there(self) -> None:
        self.assert_hits(
            "env -C sub tee guardrails.json", "env -C sub sh -c 'a > x'", "sudo -D sub cp x y",
            "cd notes; PWD=../tools; a > $PWD/x", "cd $X; PWD=tools; a > $PWD/x",
            "cd $X; a > $OLDPWD/tools/x", "eval $X; a > $OLDPWD/a.sh",
        )  # fmt: skip
        self.assert_passes(
            "env -C tools a > notes/n.txt", "env -C sub a > x", "cd $X; a > $OLDPWD/notes/x",
            "pushd $X; make; popd; a > x",
        )  # fmt: skip

    def test_a_link_counts_under_both_its_names(self) -> None:
        os.symlink("tools", self.project / "linked")
        os.symlink("../guardrails.json", self.project / "notes/config")
        os.symlink("../notes/n.txt", self.project / "rules/shared.md")
        self.assert_hits("a > linked/a.sh", "a > notes/config", "a > rules/shared.md")
        self.assert_passes("a > notes/n.txt")

    def test_a_protected_folder_that_is_a_link_may_not_be_taken_away(self) -> None:
        os.symlink("sub/deep", self.project / "pinned")
        self.protected = ("pinned/*",)
        self.assert_hits("rm pinned", "unlink pinned", "mv pinned notes/", "a > pinned/new")
        self.assert_passes("rm notes/n.txt", "rm -r notes")

    def test_a_pattern_may_be_a_link_or_lie_outside_the_project(self) -> None:
        os.symlink("sub/deep/n.txt", self.project / "pinned")
        root, deep = str(self.project), str(self.project / "sub/deep/n.txt")
        self.assertEqual(matched_pattern(deep, ["pinned"], root), "pinned")
        profile = str(self.base / "home/.profile")
        self.assertEqual(matched_pattern(profile, ["~/.profile"], root), "~/.profile")
        self.assertIsNone(matched_pattern(f"{root}/sub/../notes/n.txt", ["sub/*"], root))
        self.assertIsNone(matched_pattern(f"{self.base}/tools/x", ["tools/*"], root))

    def test_case_counts_only_on_a_disk_that_minds_it(self) -> None:
        name, root = str(self.project / "RULES/Team.md"), str(self.project)
        for folds, pattern in ((True, "rules/*.md"), (False, None)):
            with mock.patch("claude_code_guardrails.path_rules.FOLD_CASE", folds):
                self.assertEqual(matched_pattern(name, ["rules/*.md"], root), pattern)

    def test_a_write_in_any_state_of_the_shell_is_found(self) -> None:
        self.assert_hits(
            "if a; then cd tools; fi; b > c.sh", "for x in b tools/a.sh; do a > $x; done"
        )
        self.assert_passes("cd notes && a > c.sh", "for x in b c; do a > $x; done")

    def test_eval_runs_with_the_variables_set_in_front_of_it(self) -> None:
        self.assert_hits(
            "V=tools/a.sh eval 'a > $V'", "V=x eval 'V=tools/a.sh; a > $V'",
            "HOME=$PWD/tools eval cd; a > b.sh", "V=notes/x; V=tools/a.sh eval 'cp x $V'",
        )  # fmt: skip
        self.assert_passes("V=notes/x eval 'a > $V'", "V=tools/a.sh eval 'a < $V'")


class TempTest(WriteCase):
    def only_temp(self, text: str) -> bool:
        return deletes_only_temp(placed_commands(parse(text), str(self.base / "outside")))

    def setUp(self) -> None:
        super().setUp()
        # The folders of a test lie in a real temp folder, so these name some that do not.
        os.symlink("/usr", self.base / "temp/out")
        os.environ["HOME"] = "/home/someone"

    def test_a_line_that_only_deletes_in_temp(self) -> None:
        for text in (
            "rm -rf $TMPDIR/x", "rm -rf /tmp/x /var/tmp/y", "cd /tmp && rm -rf x",
            "V=/tmp/x; rm $V", "sudo rm -rf /tmp/x", "rm -rf /tmp/x/*",
        ):  # fmt: skip
            with self.subTest(text):
                self.assertTrue(self.only_temp(text))

    def test_a_line_that_may_do_anything_else(self) -> None:
        for text in (
            "rm -rf /tmp", "rm -rf /tmp/x /usr/x", "rm -rf /tmp/../usr", "rm -rf $X",
            "rm -rf ~/../../x", "rm -rf $TMPDIR/out/x", "a; rm -rf /tmp/x", "cd /tmp; a",
            "cd /tmp/none; rm -rf x", "cd /usr && rm -rf x", "xargs rm -rf /tmp/x", "cd $X; rm x",
            "IFS=/; rm -rf /tmp/x", "a > x; rm -rf /tmp/x", "ls",
        ):  # fmt: skip
            with self.subTest(text):
                self.assertFalse(self.only_temp(text))
