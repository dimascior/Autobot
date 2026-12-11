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

    def test_cli_help_flags(self):
        src_dir = os.path.join(REPO_ROOT, "src")
        env = dict(os.environ)
        env["PYTHONPATH"] = src_dir
        result = subprocess.run(
            [sys.executable, "-s", "-m", "intelligence.cli", "engineer", "--help"],
            capture_output=True, text=True, env=env, timeout=30,
        )
        stdout = result.stdout
        self.assertIn("--authorize-publication", stdout)
        self.assertIn("SEQUENCE", stdout)
        self.assertIn("--operator-word", stdout)
        self.assertIn("TEXT", stdout)


if __name__ == "__main__":
    unittest.main()
