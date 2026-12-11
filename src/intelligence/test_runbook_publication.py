import os
import subprocess
import sys
import unittest


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RUNBOOK = os.path.join(REPO_ROOT, "docs", "architecture", "orchestration", "RUNBOOK.md")


class TestRunbookPublication(unittest.TestCase):

    def setUp(self):
        with open(RUNBOOK, encoding="utf-8") as f:
            self.text = f.read()

    def test_old_grant_language_removed(self):
        self.assertNotIn(
            "grants one publication permit to every sequence",
            self.text,
        )

    def test_authorize_publication_row_exists(self):
        self.assertIn("--authorize-publication", self.text)
        found = False
        for line in self.text.splitlines():
            if line.startswith("|") and "--authorize-publication" in line:
                found = True
                break
        self.assertTrue(found, "no table row for --authorize-publication")

    def test_operator_word_row_exists(self):
        found = False
        for line in self.text.splitlines():
            if line.startswith("|") and "--operator-word" in line:
                found = True
                break
        self.assertTrue(found, "no table row for --operator-word")

    def test_how_a_publication_is_authorized_heading(self):
        self.assertIn("#### How a publication is authorized", self.text)

    def _row(self, flag):
        """The flag table's row whose first cell names FLAG, or None."""
        for line in self.text.splitlines():
            if line.startswith("| `%s`" % flag):
                return line
        return None

    def test_decline_publication_row_exists(self):
        row = self._row("--decline-publication")
        self.assertIsNotNone(row, "no table row for --decline-publication")
        # One run either authorizes or declines.
        self.assertIn("--authorize-publication", row)

    def test_decline_reason_row_exists(self):
        self.assertIsNotNone(self._row("--decline-reason"),
                             "no table row for --decline-reason")

    def test_operator_word_row_names_both_uses(self):
        row = self._row("--operator-word")
        self.assertIsNotNone(row, "no table row for --operator-word")
        self.assertIn("--authorize-publication", row)
        self.assertIn("--decline-publication", row)

    def test_how_a_publication_is_declined_heading(self):
        self.assertIn("#### How a publication is declined", self.text)

    def test_cli_help_flags(self):
        src_dir = os.path.join(REPO_ROOT, "src")
        env = dict(os.environ)
        env["PYTHONPATH"] = src_dir
        result = subprocess.run(
            [sys.executable, "-s", "-m", "intelligence.cli", "engineer", "--help"],
            capture_output=True, text=True, env=env, timeout=30,
        )
        stdout = result.stdout
        # Each value name beside its own flag. argparse prints a list as
        # "[SEQUENCE [SEQUENCE ...]]" before Python 3.9, "[SEQUENCE ...]" after.
        for pattern in (r"--authorize-publication \[SEQUENCE",
                        r"--operator-word TEXT",
                        r"--decline-publication \[SEQUENCE",
                        r"--decline-reason TEXT"):
            self.assertRegex(stdout, pattern)


if __name__ == "__main__":
    unittest.main()
