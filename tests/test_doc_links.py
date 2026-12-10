"""Every relative link in the repository's Markdown points at a file that exists."""

from __future__ import annotations

import re
import subprocess
import unittest
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")

# Research documents are split between docs/ (write-ups) and research/ (data, plus the
# documents frozen code reads by path). The documents below are byte-frozen: an experiment
# manifest or preregistration record holds their SHA-256. Each link listed was written when
# the document and its target sat side by side, and editing it would break the recorded
# hash. The test checks each target at the counterpart location instead: under research/
# for a document now in docs/, and under docs/ for a document still in research/.
FROZEN_LINKS = {
    "docs/research/results/grand-50-agent-suite-v1.md -> grand-50-agent-suite-v1.json",
    "docs/research/results/l1-long-running.md -> l1-long-running.json",
    "docs/research/results/p3b-agent-teams.md -> ../prereg/p3b-agent-teams.md",
    "docs/research/results/phase-a-prime-attribution.md -> ../prereg/phase-a-prime-attribution.md",
    "docs/research/results/phase-a-prime-attribution.md -> phase-a-prime-decisions.json",
    "docs/research/results/phase-a-prime-attribution.md -> phase-a-prime-mechanism.txt",
    "docs/research/results/phase-a-prime-attribution.md -> phase-a-prime-run.txt",
    "docs/research/results/phase-a-real-agent-benchmark.md -> ../prereg/phase-a-prime-attribution.md",
    "docs/research/results/phase-a-real-agent-benchmark.md -> ../prereg/phase-a-real-agent-benchmark.md",
    "docs/research/results/phase-a-real-agent-benchmark.md -> phase-a-decisions.json",
    "docs/research/results/phase-a-real-agent-benchmark.md -> phase-a-mechanism.txt",
    "docs/research/results/phase-a-real-agent-benchmark.md -> phase-a-pilot.txt",
    "docs/research/results/phase-a-real-agent-benchmark.md -> phase-a-run.txt",
    "docs/research/results/phase-b-federated-agents.md -> ../../docs/AUDIT.md",
    "docs/research/results/phase-b-federated-agents.md -> ../../docs/PROTOCOL.md",
    "docs/research/results/phase-b-federated-agents.md -> ../prereg/phase-b-federated-agents.md",
    "docs/research/results/phase-b-federated-agents.md -> phase-b-abandoned-run.txt",
    "docs/research/results/phase-b-federated-agents.md -> phase-b-decisions.json",
    "docs/research/results/phase-b-federated-agents.md -> phase-b-run.txt",
    "docs/research/results/phase-c-memory-ecology.md -> ../prereg/phase-c-memory-ecology.md",
    "docs/research/results/phase-c-memory-ecology.md -> phase-c-decisions.json",
    "docs/research/results/phase-c-memory-ecology.md -> phase-c-run.txt",
    "docs/research/results/r6-downstream.md -> ../prereg/r6-downstream-retrieval.md",
    "docs/research/results/r6-downstream.md -> r6-dev-raw.json",
    "docs/research/results/r6-downstream.md -> r6-test-raw.json",
    "docs/research/results/x4-governed-vs-pooled.md -> x4-run.json",
    "research/prereg/n5-10-false-consensus-recovery-v1.md -> ../results/h4-topology-and-diversity.md",
    "research/prereg/n5-10-false-consensus-recovery-v1.md -> h4-topology-and-diversity.md",
    "research/prereg/n5-10-followup-false-consensus-recovery-v1.md -> h4-topology-and-diversity.md",
    "research/prereg/phase-a-prime-attribution.md -> ../PRIOR_ART.md",
    "research/prereg/phase-a-prime-attribution.md -> ../results/phase-a-real-agent-benchmark.md",
    "research/prereg/phase-b-federated-agents.md -> ../results/phase-a-real-agent-benchmark.md",
}


def tracked_markdown() -> list[Path]:
    out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "*.md"], capture_output=True, text=True, cwd=ROOT)
    # docs/ci-evidence holds frozen snapshots of docs from an earlier commit; their
    # relative links point at that commit's root, so they are evidence, not live docs.
    return [ROOT / p for p in out.stdout.split() if p and not p.startswith("archive/docs/ci-evidence/")]


def broken() -> list[str]:
    bad = []
    for doc in tracked_markdown():
        text = re.sub(r"```.*?```", "", doc.read_text(encoding="utf-8"), flags=re.S)
        for target in LINK.findall(text):
            if target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            path = unquote(target.split("#", 1)[0])
            if not path:
                continue
            found = f"{doc.relative_to(ROOT).as_posix()} -> {target}"
            if found in FROZEN_LINKS:
                rel = doc.parent.relative_to(ROOT)
                counterpart = (ROOT / rel.relative_to("docs") if rel.parts[0] == "docs"
                               else ROOT / "docs" / rel)
                if not (counterpart / path).exists():
                    bad.append(found + " (frozen; target missing at the counterpart location)")
            elif not (doc.parent / path).exists():
                bad.append(found)
    return bad


class DocLinks(unittest.TestCase):
    def test_no_broken_relative_links(self) -> None:
        self.assertEqual(broken(), [])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
