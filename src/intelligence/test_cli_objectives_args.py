"""Tests that cmd_objectives reads its optional arguments with getattr.

Before the fix, calling cmd_objectives with an argparse.Namespace that
lacks supersede_sequence, close or force raises AttributeError.  After,
getattr supplies the parser's default and the call completes normally.
"""

import argparse
import io
import os
import sys
import tempfile
import unittest

import autobot
import intelligence.cli


class TestCmdObjectivesArgs(unittest.TestCase):

    def _make_root(self, tmpdir):
        """Create the authority database the command expects."""
        db_path = os.path.join(tmpdir, "autobot.db")
        db = autobot.Database(db_path)
        db.close()
        return tmpdir

    def test_bare_root_no_optional_args(self):
        """Namespace with only root: returns 0, no AttributeError."""
        with tempfile.TemporaryDirectory() as tmpdir:
            self._make_root(tmpdir)
            args = argparse.Namespace(root=tmpdir)
            result = intelligence.cli.cmd_objectives(args)
            self.assertEqual(result, 0)

    def test_close_nonexistent_objective(self):
        """Namespace with root and close naming a missing objective:
        returns 1, stderr says there is no such objective."""
        with tempfile.TemporaryDirectory() as tmpdir:
            self._make_root(tmpdir)
            args = argparse.Namespace(root=tmpdir,
                                      close="nonexistent_objective_xyz")
            captured = io.StringIO()
            old_stderr = sys.stderr
            sys.stderr = captured
            try:
                result = intelligence.cli.cmd_objectives(args)
            finally:
                sys.stderr = old_stderr
            self.assertEqual(result, 1)
            self.assertIn("no objective", captured.getvalue())


if __name__ == "__main__":
    unittest.main()
