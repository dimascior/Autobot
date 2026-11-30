"""C8 (D-TF-74, B26, after pilot 4's revision 7): every correction carried
by construction.

Pilot 4's revisions 2 to 4 were told less than their reviews had asked for,
and later instructions carried the rest only in paraphrase, which nothing
could check. A revision's instruction is now the Delegator's words followed
by a ledger of every finding of every examined review that judged REJECT,
each naming its review, and the REVISE_UNIT records the ledger's
provenance. The scripted Delegator here writes instructions that name no
correction at all.

One sentence per test; runs are driven on the fake transport, as in
test_stuck_units and test_completed_units.
"""

import hashlib
import json

from intelligence import outcomes as units

from test_completed_units import _on, _rejecting_review
from test_stuck_units import _CATALOG, _Case, _Delegator, _result, _review
from test_terminal_lease import _StagingTransport


def _sha(text):
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _noting_review(statement):
    review = _review(judgment="ACCEPT_WITH_NOTES")
    review["findings"] = [{
        "finding_class": "documentation_mismatch",
        "affected_component": "catalog.md:9", "statement": statement,
        "significance": "low", "confidence": "high",
        "relation_to_requirement": "within", "suggested_follow_up": "",
        "evidence_refs": ["catalog.md:9"]}]
    return review


class CorrectionLedgerTests(_Case):

    def setUp(self):
        _Case.setUp(self)
        self.transport = _StagingTransport()

    def _drive_two_rejections(self):
        """Two rejections and an acceptance; the Delegator's words name no
        correction (as B23's CumulativeRevisionTests drives it)."""
        revisions = []

        def revise(outcome):
            revisions.append(outcome)
            return {"class": "REVISE_UNIT", "node_key": outcome["node_key"],
                    "description": "Read the catalog (revision %d)."
                                   % len(revisions),
                    "rationale": "its review found gaps"}
        self._drive(_Delegator(_CATALOG, _on("O15", revise)), {
            "investigator": [_result(b"first result\n"),
                             _result(b"second result\n"),
                             _result(b"third result\n")],
            "reviewer": [
                _rejecting_review(follow_up="Separate the two counts."),
                _rejecting_review("The capture times lack their dates."),
                _review()]}, halt=False)
        return revisions

    def _revisions(self):
        # Insertion order: the manual clock gives both the same time.
        rows = self.plan.conn.execute(
            "SELECT body FROM proposals WHERE class = 'REVISE_UNIT' AND"
            " status = 'APPLIED' ORDER BY rowid").fetchall()
        return [json.loads(r["body"]) for r in rows]

    def _node(self, key):
        return self.plan.orchestration_node(self._nodes()[key]["node_id"])

    def test_a_revision_is_told_every_correction_its_words_omit(self):
        self._drive_two_rejections()
        description = self._node("catalog")["description"]
        self.assertTrue(description.startswith(
            "Read the catalog (revision 2)."), description)
        self.assertIn(units.LEDGER_HEADING, description)
        for text in ("The count conflates occurrences with resolutions.",
                     "Follow-up: Separate the two counts.",
                     "The capture times lack their dates.",
                     "[catalog-review, binding 1,",
                     "[catalog-review, binding 2,"):
            self.assertIn(text, description)

    def test_each_revision_carries_every_rejecting_review_before_it(self):
        self._drive_two_rejections()
        first, second = self._revisions()
        self.assertEqual([c["review_binding"] for c in first["effect"][
            "corrections"]["corrections"]], [1])
        self.assertEqual([c["review_binding"] for c in second["effect"][
            "corrections"]["corrections"]], [1, 2])

    def test_each_correction_names_the_review_that_raised_it(self):
        self._drive_two_rejections()
        review_bindings = {b["sequence_id"]: b["binding_ordinal"]
                           for b in self._bindings("catalog-review")}
        for entry in self._revisions()[-1]["effect"]["corrections"][
                "corrections"]:
            row = self.plan.conn.execute(
                "SELECT * FROM findings WHERE finding_id = ?",
                (entry["finding_id"],)).fetchone()
            self.assertEqual(row["sequence_id"], entry["review_sequence_id"])
            self.assertEqual(review_bindings[entry["review_sequence_id"]],
                             entry["review_binding"])
            self.assertEqual(_sha(row["statement"]), entry["statement_sha256"])

    def test_the_delegators_words_and_the_instruction_stay_apart(self):
        self._drive_two_rejections()
        body = self._revisions()[-1]
        words = "Read the catalog (revision 2)."
        self.assertEqual(body["decision"]["description"], words)
        provenance = body["effect"]["corrections"]
        self.assertEqual(provenance["delegator_description_sha256"],
                         _sha(words))
        self.assertEqual(provenance["instruction_sha256"],
                         _sha(self._node("catalog")["description"]))

    def test_the_engineer_is_asked_about_the_whole_instruction(self):
        self._drive_two_rejections()
        node = self._node("catalog")
        question = self.plan.conn.execute(
            "SELECT question FROM orchestration_engineering_bindings WHERE"
            " node_id = ? ORDER BY created_utc DESC, rowid DESC LIMIT 1",
            (node["node_id"],)).fetchone()["question"]
        self.assertEqual(question, node["description"].strip())
        self.assertIn("The capture times lack their dates.", question)

    def test_the_ledger_is_the_same_from_the_same_records(self):
        self._drive_two_rejections()
        node = self._node("catalog")
        once, twice = (units.correction_ledger(self.plan, node),
                       units.correction_ledger(self.plan, node))
        self.assertEqual(once, twice)
        self.assertEqual(units.render_ledger(once), units.render_ledger(twice))
        recorded = self._revisions()[-1]["effect"]["corrections"]
        self.assertEqual([c["finding_id"] for c in once],
                         [c["finding_id"] for c in recorded["corrections"]])

    def test_an_accepting_reviews_notes_are_no_corrections(self):
        revisions = []

        def revise(outcome):
            revisions.append(outcome)
            return {"class": "REVISE_UNIT", "node_key": outcome["node_key"],
                    "description": "Read the catalog again.",
                    "rationale": "its review found gaps"}
        self._drive(_Delegator(_CATALOG, _on("O15", revise)), {
            "investigator": [_result(b"first\n"), _result(b"second\n")],
            "reviewer": [_rejecting_review(follow_up="Separate the counts."),
                         _noting_review("A note on wording, not a defect.")]},
            halt=False)
        self.assertEqual(self._run()["status"], "COMPLETED", self._snapshot())
        ledger = units.correction_ledger(self.plan, self._node("catalog"))
        self.assertEqual([c["review_binding"] for c in ledger], [1])
        self.assertNotIn("A note on wording",
                         units.render_ledger(ledger))
