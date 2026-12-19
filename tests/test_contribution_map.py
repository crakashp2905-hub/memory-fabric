from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs/research/CONTRIBUTION_MAP.md"


class ContributionMap(unittest.TestCase):
    def test_each_direction_has_a_falsifier_and_existing_baseline_credit(self) -> None:
        text = DOC.read_text(encoding="utf-8")
        for phrase in ("Correction-aware decision continuity", "Proof-carrying evidence sufficiency",
                       "Provenance-preserving consolidation", "falsified by", "falsifier",
                       "predates the study", "answerability", "action certificates",
                       "Context Map", "global literature"):
            self.assertIn(phrase.lower(), text.lower())

    def test_prior_mechanism_references_exist(self) -> None:
        for path in ("src/memorygovfabric/lineage.py", "src/memorygovfabric/certificates.py",
                     "tests/test_transitive_retraction.py", "src/memorygovfabric/answerability.py",
                     "src/memorygovfabric/actions.py", "tests/test_certificates.py",
                     "src/memorygovfabric/context_map.py", "tests/test_context_map.py"):
            self.assertTrue((ROOT / path).is_file(), path)

    def test_decision_repair_claim_is_preregistered_and_remains_not_proven(self) -> None:
        prereg = ROOT / "docs/research/prereg/n1-10-decision-repair-novelty.md"
        text = prereg.read_text(encoding="utf-8")
        for phrase in (
            "PRE-REGISTERED / NOT RUN",
            "NOT_PROVEN",
            "governance_only",
            "blanket_invalidation",
            "decision_repair",
            "400 cases from 40 task families",
            "Equal budgets",
            "Unauthorized-effect count",
            "95% confidence intervals",
            "N1-09's five seeds",
        ):
            self.assertIn(phrase.lower(), text.lower())


if __name__ == "__main__":
    unittest.main()
