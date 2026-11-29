"""The CODEAPI terminals the Taskforce lends, and how a session writes a gate
file (B21, 2026-11-28: "Yes, build all four", after pilot 3).

DEC-43: run 2 and pilot 3 left ten terminals open, one per session; closing
one can take the window's extension host down with every terminal in it.
A session reports the terminal it used, and the Taskforce lends it to the
next governed read-only assignment, one holder at a time. DEC-42: pilot 3's
execution_layer session wrote its gate file at /c/Users/... paths its
sandbox refused; every contract now names the refusal's Windows path.

One sentence per test.
"""

import sqlite3
import tempfile
import unittest
from pathlib import Path

from intelligence import PlanStore, prompts, terminals
from intelligence.findings import extract_terminal

from test_stuck_units import (
    _CATALOG,
    _Case,
    _Delegator,
    _Transport,
    _complete_when_done,
    _result,
    _review,
)

NOW = "2026-11-28T18:00:00.000Z"


def _compose(finalization_class="READ_ONLY", **kwargs):
    return prompts.compose_specialist_prompt(
        "Do the work.", finalization_class, allowed_paths=["docs/x.md"],
        **kwargs)


class TerminalLineTests(unittest.TestCase):
    """The terminal a session used is read from one fixed line."""

    def test_a_port_and_a_terminal_id_are_read(self):
        self.assertEqual(extract_terminal(
            "done\nAUTOBOT_TERMINAL: 47338 tmx0ddv1o9\n"),
            (47338, "tmx0ddv1o9"))

    def test_anything_else_reads_as_nothing(self):
        for text in ("AUTOBOT_TERMINAL: <port> <terminal id>",
                     "AUTOBOT_TERMINAL: 47338",
                     "AUTOBOT_TERMINAL: 127.0.0.1:47338 tmx0ddv1o9",
                     "AUTOBOT_TERMINAL: 47338 tmx0aaaa1\n"
                     "AUTOBOT_TERMINAL: 47338 tmx0bbbb2"):
            self.assertIsNone(extract_terminal(text), text)


class ContractTests(unittest.TestCase):
    """DEC-42, DEC-43: what the contracts say."""

    def test_every_contract_names_the_refusals_windows_path(self):
        for prompt in (_compose(), _compose(governed=True),
                       _compose("SOURCE_MODIFYING")):
            self.assertIn("full Windows path that begins with its drive"
                          " letter", prompt)
            self.assertIn("with its shell value exactly as printed", prompt)

    def test_governed_work_reports_its_terminal_and_reads_the_lent_one(self):
        prompt = _compose(governed=True)
        flat = prompt.replace("\n", " ")
        self.assertIn("AUTOBOT_TERMINAL: <port> <terminal id>", flat)
        self.assertIn("it names the terminal and the port of the window that"
                      " holds it in .autobot/inputs/TERMINAL.md", flat)
        self.assertNotIn("operator closes", flat)
        # Work with no predecessors is pointed at the inputs folder for its
        # terminal only.
        self.assertEqual(flat.count(".autobot/inputs/"),
                         flat.count(".autobot/inputs/TERMINAL.md"))

    def test_the_lent_terminal_is_read_where_the_session_starts(self):
        # Pilot 4: an investigator looked for TERMINAL.md in the
        # repository's own checkout, not the one it was started in.
        flat = _compose(governed=True).replace("\n", " ")
        self.assertIn("in your working directory (the directory your session"
                      " starts in; read the file by that path, relative to"
                      " that directory)", flat)

    def test_the_contract_names_the_lent_terminals_file_exactly(self):
        # B24, after pilot 4: "under .autobot" sent synthesis 4 and reviews
        # 2, 4 and 5 to .autobot/TERMINAL.md, beside the file.
        flat = _compose(governed=True).replace("\n", " ")
        self.assertIn(".autobot/inputs/TERMINAL.md", flat)
        self.assertNotIn("under .autobot", flat)

    def test_the_engineer_names_the_lent_terminal_in_the_sessions_directory(
            self):
        from intelligence.engineer import GOVERNED_READ_ONLY_CONSTRAINTS
        from intelligence.policy import ASSESSMENT_INSTRUCTIONS
        flat = ASSESSMENT_INSTRUCTIONS.replace("\n  ", " ")
        self.assertIn("The organization lends it a terminal, named in"
                      " .autobot/inputs/TERMINAL.md", flat)
        self.assertIn("Name those files by their path relative to the"
                      " session's working directory", flat)
        self.assertNotIn("open a visible terminal of its own", flat)
        (bridge,) = [c for c in GOVERNED_READ_ONLY_CONSTRAINTS
                     if "CODEAPI terminal bridge" in c]
        self.assertIn("the one lent to the session (named in"
                      " .autobot/inputs/TERMINAL.md in its working"
                      " directory)", bridge)


class LedgerTests(unittest.TestCase):
    """DEC-43: lending, one holder at a time; reports refresh or retire."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.plan = PlanStore(Path(self.tmp.name) / "intelligence.db")
        self.ro = sqlite3.connect(":memory:")
        self.ro.execute("CREATE TABLE attempts (attempt_id TEXT, state TEXT)")

    def tearDown(self):
        self.plan.close()
        self.ro.close()
        self.tmp.cleanup()

    def _attempt(self, attempt_id, state="RUNNING"):
        self.ro.execute("DELETE FROM attempts WHERE attempt_id = ?",
                        (attempt_id,))
        self.ro.execute("INSERT INTO attempts VALUES (?, ?)",
                        (attempt_id, state))

    def test_a_terminal_has_one_live_holder_at_a_time(self):
        terminals.adopt(self.plan, 47338, "tmx0aaaa01", NOW)
        self._attempt("at_a")
        self._attempt("at_b")
        lent = terminals.lend(self.plan, self.ro, "at_a", NOW)
        self.assertEqual(lent["terminal_id"], "tmx0aaaa01")
        self.assertIsNone(terminals.lend(self.plan, self.ro, "at_b", NOW))
        self._attempt("at_a", "VERIFIED")
        self.assertEqual(terminals.lend(self.plan, self.ro, "at_b", NOW)[
            "terminal_id"], "tmx0aaaa01")

    def test_the_lent_terminal_is_lent_again_to_its_own_attempt(self):
        terminals.adopt(self.plan, 47338, "tmx0aaaa01", NOW)
        self._attempt("at_a")
        first = terminals.lend(self.plan, self.ro, "at_a", NOW)
        self.assertEqual(terminals.lend(self.plan, self.ro, "at_a", NOW),
                         first)

    def test_a_report_of_another_terminal_retires_the_lent_one(self):
        terminals.adopt(self.plan, 47338, "tmx0aaaa01", NOW)
        self._attempt("at_a")
        terminals.lend(self.plan, self.ro, "at_a", NOW)
        change = terminals.report(self.plan, "at_a", (47338, "tmx0bbbb02"),
                                  NOW)
        self.assertEqual(change["retired"]["terminal_id"], "tmx0aaaa01")
        rows = {r["terminal_id"]: r for r in terminals.ledger(self.plan)}
        self.assertIsNotNone(rows["tmx0aaaa01"]["retired_utc"])
        self.assertIsNone(rows["tmx0bbbb02"]["retired_utc"])
        self.assertIsNone(rows["tmx0bbbb02"]["holder_attempt"])

    def test_a_report_of_the_lent_terminal_ends_the_lease(self):
        terminals.adopt(self.plan, 47338, "tmx0aaaa01", NOW)
        self._attempt("at_a")
        terminals.lend(self.plan, self.ro, "at_a", NOW)
        change = terminals.report(self.plan, "at_a", (47338, "tmx0aaaa01"),
                                  NOW)
        self.assertNotIn("retired", change)
        (row,) = terminals.ledger(self.plan)
        self.assertIsNone(row["holder_attempt"])
        self.assertEqual(row["last_reported_by"], "at_a")

    def test_a_terminal_id_must_look_like_one(self):
        with self.assertRaises(terminals.TerminalError):
            terminals.adopt(self.plan, 47338, "not a terminal", NOW)
        with self.assertRaises(terminals.TerminalError):
            terminals.adopt(self.plan, 0, "tmx0aaaa01", NOW)


class _StagingTransport(_Transport):
    """Keeps what each call was handed for its working directory."""

    def __init__(self):
        _Transport.__init__(self)
        self.staged = {}

    def stage_inputs(self, call_id, files):
        self.staged[call_id] = list(files)


class LendingFlowTests(_Case):
    """DEC-43 in a run: the lent terminal is named in the working
    directory, and the session's report returns it to the ledger."""

    def setUp(self):
        _Case.setUp(self)
        self.transport = _StagingTransport()

    def test_a_governed_unit_is_lent_a_terminal_and_its_report_frees_it(self):
        terminals.adopt(self.plan, 47338, "tmx0lent001", NOW)
        report = b"research output\n\nAUTOBOT_TERMINAL: 47338 tmx0lent001\n"
        self._drive(_Delegator(_CATALOG, _complete_when_done),
                    {"investigator": [_result(report)],
                     "reviewer": [_review()]}, halt=False)
        self.assertEqual(self._run()["status"], "COMPLETED", self._snapshot())
        notes = [data for files in self.transport.staged.values()
                 for name, data in files if name == prompts.TERMINAL_NOTE]
        self.assertTrue(notes, self.transport.staged)
        self.assertIn(b"tmx0lent001", notes[0])
        (row,) = terminals.ledger(self.plan)
        self.assertIsNone(row["holder_attempt"])
        self.assertIsNone(row["retired_utc"])
        self.assertTrue(row["last_reported_by"].startswith("at_"))


if __name__ == "__main__":
    unittest.main()
