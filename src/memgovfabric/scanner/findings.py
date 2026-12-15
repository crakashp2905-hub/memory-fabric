"""Findings: what a rule saw, how sure it is entitled to be, and what to do next.

A finding never carries memory content. It carries a reference to the record
(`RecordRef`), the field and the character span the rule looked at, the rule
and its version, and a confidence *basis* in words. The basis says why the
finding has its kind. A number would invite comparing the confidence of a
regular expression with that of a referential-integrity check.

Kinds are kept apart because they warrant different actions:

- VERIFIED_VIOLATION: a deterministic check on recorded fields failed, such as
  a dangling reference, an expired record still active, or a secret in a
  servable record. Re-running the rule on the same data gives the same answer.
- SUSPECTED_ANOMALY: a heuristic matched, such as an injection-like phrase or
  two records that appear to contradict. It is a candidate for review. It never
  says which claim is false, and benign role prompts are a known false
  positive.
- UNKNOWN: the rule could not decide, because a field is unmapped, the scan is
  incomplete or the source is not instrumented. Unknown is never reported as
  clean.
- NOT_APPLICABLE: the rule does not apply to this source at all. It is reported
  once, as coverage.
"""

from __future__ import annotations

__stability__ = "beta"

import hashlib
from dataclasses import dataclass, field
from typing import Any

from .contract import RecordRef

VERIFIED = "VERIFIED_VIOLATION"
SUSPECTED = "SUSPECTED_ANOMALY"
UNKNOWN = "UNKNOWN"
NOT_APPLICABLE = "NOT_APPLICABLE"
KINDS = (VERIFIED, SUSPECTED, UNKNOWN, NOT_APPLICABLE)

SEVERITIES = ("critical", "high", "medium", "low", "info")
_RANK = {s: i for i, s in enumerate(SEVERITIES)}


def severity_at_least(severity: str, floor: str) -> bool:
    return _RANK[severity] <= _RANK[floor]


@dataclass(frozen=True)
class Rule:
    id: str
    version: int
    title: str
    remediation: str
    needs: tuple[str, ...] = ()
    """Normalised fields the rule needs; unmapped ones make it NOT_APPLICABLE."""


@dataclass(frozen=True)
class Evidence:
    ref: RecordRef | None
    field: str | None = None
    span: tuple[int, int] | None = None
    detail: str = ""
    """Content-free: field names, kinds, counts, other record ids."""

    def to_json(self) -> dict[str, Any]:
        return {"record": self.ref.to_json() if self.ref else None, "field": self.field,
                "span": list(self.span) if self.span else None, "detail": self.detail}


@dataclass(frozen=True)
class Finding:
    rule: Rule
    kind: str
    severity: str
    summary: str
    confidence_basis: str
    evidence: tuple[Evidence, ...]
    scope: dict[str, Any] = field(default_factory=dict)
    caveats: tuple[str, ...] = ()
    discriminator: str = ""

    @property
    def id(self) -> str:
        """Stable across scans: the same rule on the same record revision is the same finding."""
        anchor = self.evidence[0].ref.uri() if self.evidence and self.evidence[0].ref else "source"
        raw = "\x1f".join((self.rule.id, str(self.rule.version), anchor, self.discriminator))
        return "F-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]

    def to_json(self) -> dict[str, Any]:
        return {"id": self.id, "rule": self.rule.id, "rule_version": self.rule.version,
                "title": self.rule.title, "kind": self.kind, "severity": self.severity,
                "summary": self.summary, "confidence_basis": self.confidence_basis,
                "evidence": [e.to_json() for e in self.evidence], "scope": self.scope,
                "remediation": self.rule.remediation, "caveats": list(self.caveats)}
