#!/usr/bin/env python3
"""Contract tests for the scripts-against-chapter-IX lint.

Two promises: every script under `hooks/` that is not a test has its name on
the chapter's page, and every name the page lists is a file there. The last
test holds the committed tree to both.
"""

import shutil
import tempfile
import unittest
from pathlib import Path

import handbook_hooks

REPO = Path(__file__).resolve().parent.parent


def listing(*names):
    return "".join(f'<tr><td><span class="name">{name}</span></td><td>x</td></tr>' for name in names)


class ProblemsTest(unittest.TestCase):
    def test_a_script_the_page_never_lists_is_reported(self):
        expected = ["beta.py: chapter IX has no row naming it"]
        actual = handbook_hooks.problems(["alpha.sh", "beta.py"], listing("alpha"))
        self.assertEqual(expected, actual)

    def test_a_listed_name_with_no_file_is_reported(self):
        expected = ["chapter IX names gone, which is no file under hooks/"]
        actual = handbook_hooks.problems(["alpha.sh"], listing("alpha", "gone"))
        self.assertEqual(expected, actual)

    def test_a_script_met_only_in_prose_is_reported(self):
        expected = ["beta.py: chapter IX has no row naming it"]
        actual = handbook_hooks.problems(["alpha.sh", "beta.py"], listing("alpha") + "<p>see <code>beta.py</code></p>")
        self.assertEqual(expected, actual)

    def test_a_hyphen_does_not_stand_for_an_underscore(self):
        expected = [
            "skill_edges.py: chapter IX has no row naming it",
            "chapter IX names skill-edges, which is no file under hooks/",
        ]
        actual = handbook_hooks.problems(["skill_edges.py"], listing("skill-edges"))
        self.assertEqual(expected, actual)


class CoverageTest(unittest.TestCase):
    def test_one_name_covers_the_shell_and_python_files_that_share_it(self):
        expected = []
        actual = handbook_hooks.problems(["imladris.sh", "imladris.py"], listing("imladris"))
        self.assertEqual(expected, actual)

    def test_a_starred_name_covers_its_family(self):
        expected = []
        actual = handbook_hooks.problems(["cleanup-dev-report.sh", "cleanup-dev-execute.sh"], listing("cleanup-dev-*"))
        self.assertEqual(expected, actual)

    def test_a_test_needs_no_row(self):
        expected = []
        actual = handbook_hooks.problems(["alpha.sh", "alpha.test.sh", "test_alpha.py"], listing("alpha"))
        self.assertEqual(expected, actual)

    def test_a_data_file_needs_no_row_but_may_have_one(self):
        expected = []
        actual = handbook_hooks.problems(["board-index.html", "pulse-rubric.json"], listing("pulse-rubric.json"))
        self.assertEqual(expected, actual)


class MainTest(unittest.TestCase):
    def _tree(self, page_text):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        (root / "hooks").mkdir()
        (root / "hooks" / "alpha.sh").write_text("", encoding="utf-8")
        (root / "hooks.html").write_text(page_text, encoding="utf-8")
        return [str(root / "hooks"), str(root / "hooks.html")]

    def test_a_clean_tree_exits_zero(self):
        expected = 0
        actual = handbook_hooks.main(["x", *self._tree(listing("alpha"))])
        self.assertEqual(expected, actual)

    def test_a_drifted_tree_exits_one(self):
        expected = 1
        actual = handbook_hooks.main(["x", *self._tree("<p>nothing here</p>")])
        self.assertEqual(expected, actual)


class CommittedTreeTest(unittest.TestCase):
    def test_the_scripts_and_the_chapter_agree(self):
        expected = []
        actual = handbook_hooks.check(REPO / "hooks", REPO / "handbook" / "hooks.html")
        self.assertEqual(expected, actual)


if __name__ == "__main__":
    unittest.main()
