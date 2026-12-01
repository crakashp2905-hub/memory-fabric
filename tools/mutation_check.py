"""Mutation testing for the security-critical checks: every guard must have a test that notices it gone.

    python tools/mutation_check.py           # all mutants
    python tools/mutation_check.py --list    # what they are

Each mutant deletes or inverts one guard: a tenant check, a visibility
check, a signature check, a grant's expiry. The tool applies it, runs the
tests named for it, and restores the file. A mutant **survives** when those
tests still pass: that guard is untested, and the run fails. Each mutant's
original text must occur exactly once in its file, so a refactor that moves
the guard fails loudly here instead of turning the mutant into a no-op.

Dependency-free, curated rather than generated: a generated mutant of a log
message or a comment teaches nothing, and every mutant here is a check whose
removal is a security bug.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Mutant:
    name: str
    path: str
    original: str
    mutated: str
    tests: tuple[str, ...]


MUTANTS = [
    # Guards added by the feature-freeze plan; each must be noticed by its regression test.
    Mutant("an expired approval is accepted (F02-05)", "src/memory_fabric/actions_typed.py",
           "                    or (approval.expires_ms is not None and self.fabric.now() >= approval.expires_ms)):",
           "                    or False):",
           ("tests.test_action_fence_typed",)),
    Mutant("an unbound approval covers any request (F02-05)", "src/memory_fabric/actions_typed.py",
           "                    or (request is not None and approval.binding is None)\n",
           "                    or False\n",
           ("tests.test_action_fence_typed",)),
    Mutant("a first call without a request leaves its key unbound (F02-03)", "src/memory_fabric/actions_typed.py",
           "    # instead of being reported as already executed (freeze plan F02-03).\n    body =",
           "    # instead of being reported as already executed (freeze plan F02-03).\n"
           "    if request is None and receipt_context is None:\n        return None  # type: ignore[return-value]\n"
           "    body =",
           ("tests.test_action_fence_typed",)),
    Mutant("a model answer may settle contested readings without cooling (W05)",
           "labs/src/memory_fabric_labs/outcome_typed/omission.py",
           '        if assessment.status == "CONTESTED" and settled_by_model and policy.response \\\n',
           '        if False and settled_by_model and policy.response \\\n',
           ("tests.test_omission_safety",)),
    Mutant("a statement negated as a whole is read as asserted (F03-03)",
           "labs/src/memory_fabric_labs/causal_replay/semantic/observations.py",
           "        if meta_negated:\n", "        if False:\n", ("tests.test_semantic_quantities",)),
    Mutant("punctuated sensor designators collapse into one identity (F03-01)", "src/memory_fabric/conflicts.py",
           "        text = _QUALIFIER_PUNCT.sub(_designator, text)\n", "        pass\n",
           ("tests.test_sensor_entity_claims",)),
    Mutant("action-time check ignores visibility (F15)", "src/memory_fabric/enforcement.py",
           "        decision = self.check(token.memory_id, risk=risk, tenant_id=token.tenant_id,\n"
           "                              agent_id=agent_id)",
           "        decision = self.check(token.memory_id, risk=risk, tenant_id=token.tenant_id)",
           ("tests.test_visibility_at_action", "tests.test_access_matrix")),
    Mutant("a token works for any agent", "src/memory_fabric/enforcement.py",
           "        if token.agent_id != agent_id:", "        if False:",
           ("tests.test_enforcement",)),
    Mutant("an expired token is accepted", "src/memory_fabric/enforcement.py",
           "        if token.expired(self.fabric.now()):", "        if False:",
           ("tests.test_enforcement",)),
    Mutant("the enforced read ignores the tenant", "src/memory_fabric/enforcement.py",
           "        if tenant_id is not None and memory.tenant_id != tenant_id:\n",
           "        if False:\n",
           ("tests.test_enforcement_tenant",)),
    Mutant("private memories visible to everyone", "src/memory_fabric/model.py",
           "    if memory.provenance.created_by == agent_id:", "    if True:",
           ("tests.test_scope_visibility", "tests.test_access_matrix")),
    Mutant("an ungranted agent may call a protected tool", "src/memory_fabric/actions.py",
           "        if tool not in self.policy.grants.get(agent_id, frozenset()):\n"
           "            # Before any memory is consulted.",
           "        if False:\n            # Before any memory is consulted.",
           ("tests.test_action_fence", "tests.test_authority")),
    Mutant("an expired grant is accepted", "src/memory_fabric/actions.py",
           '        if self.fabric.now() >= int(issued["expires_ms"]):',
           "        if False:", ("tests.test_authority",)),
    Mutant("a used grant can be replayed", "src/memory_fabric/actions.py",
           "                return GRANT_REPLAYED", "                pass", ("tests.test_authority",)),
    Mutant("a grant covers a different action", "src/memory_fabric/actions.py",
           "            return GRANT_MISMATCH", "            pass", ("tests.test_authority",)),
    Mutant("a crash mid-action is treated as never attempted", "src/memory_fabric/actions.py",
           '                last = {"outcome": UNCERTAIN, "binding": event.payload.get("binding")}',
           "                last = None",
           ("tests.test_action_crash",)),
    Mutant("a forwarded retraction is verified with the origin's key (F16)",
           "src/memory_fabric/transport.py",
           "    return retraction.forwarded_by or retraction.origin_store_id",
           "    return retraction.origin_store_id", ("tests.test_transport_auth",)),
    Mutant("a retraction's signature is not checked", "src/memory_fabric/transport.py",
           "    return key is not None and retraction.verify(signature, key)",
           "    return key is not None", ("tests.test_transport_auth",)),
    Mutant("copies may outrun their retraction (no hop limit)", "src/memory_fabric/federation.py",
           "    if len(chain) >= MAX_HOPS:", "    if False:", ("tests.test_federation_reach",)),
    Mutant("a corrected value restated is not flagged", "src/memory_fabric/validation.py",
           '            signals.setdefault("reasserts_corrected", oid)', "            pass",
           ("tests.test_validation",)),
    Mutant("authority is not inherited from sources", "src/memory_fabric/authority.py",
           "        stack.extend(parents)", "        pass", ("tests.test_authority",)),
    Mutant("an author may elevate its own memory", "src/memory_fabric/_fabric/lifecycle.py",
           "            if approver == memory.provenance.created_by or approver in current.origins:",
           "            if False:", ("tests.test_authority",)),
    Mutant("no payload limit", "src/memory_fabric/limits.py",
           "        if size > self.limits.max_content_bytes:", "        if False:",
           ("tests.test_limits",)),
    Mutant("permissions are not enforced", "src/memory_fabric/identity.py",
           "    def require_permission(self, permission: str) -> None:\n"
           "        if not self.can(permission):",
           "    def require_permission(self, permission: str) -> None:\n        if False:",
           ("tests.test_permissions",)),
    Mutant("erasure leaves the content key usable", "src/memory_fabric/governance/erasure.py",
           "        destroyed = self.keys.destroy(memory_id)",
           "        destroyed = False",
           ("tests.test_erasure_key_destroy",)),
    Mutant("a summary may drop recorded values", "src/memory_fabric/compaction.py",
           "    if missing:\n        raise CompactionRefused", "    if False:\n        raise CompactionRefused",
           ("tests.test_compaction",)),
    Mutant("a hostile source is not withheld", "src/memory_fabric/_fabric/retrieval.py",
           "        if not self.withhold_hostile_sources:\n            return eligible",
           "        return eligible", ("tests.test_source_notice.InProcess",)),
    # checklist 8.2's own "security regression tests" (NMO-182), extended to memory_fabric_neural.
    Mutant("a mechanistic receipt may carry authority other than 'none' (NMO ADR 0005)",
           "neural/src/memory_fabric_neural/provenance/receipts.py",
           "        if self.authority != \"none\":",
           "        if False:", ("tests.test_neural_receipts",)),
    Mutant("a neural graph edge may cross a tenant boundary (NMO-100)",
           "neural/src/memory_fabric_neural/provenance/graph.py",
           "        if self._nodes[edge.source].tenant != self._nodes[edge.target].tenant:",
           "        if False:", ("tests.test_neural_graph",)),
    Mutant("a pickle-format checkpoint is accepted under a renamed safe extension (NMO-025)",
           "neural/src/memory_fabric_neural/runtime/checkpoint_security.py",
           "    if _looks_like_pickle(header):",
           "    if False:", ("tests.test_neural_checkpoint_security",)),
    Mutant("a claim asserting weight unlearning is not rejected (NMO-142)",
           "neural/src/memory_fabric_neural/provenance/retraction.py",
           "    for term in FORBIDDEN_CLAIM_TERMS:\n        if term in lowered:\n"
           "            raise WeightUnlearningClaimError(",
           "    for term in FORBIDDEN_CLAIM_TERMS:\n        if False:\n"
           "            raise WeightUnlearningClaimError(", ("tests.test_neural_retraction",)),
    Mutant("raw content can be written into the append-only access audit log (NMO-176)",
           "neural/src/memory_fabric_neural/runtime/audit.py",
           "    if len(resource) > MAX_RESOURCE_IDENTIFIER_LENGTH:",
           "    if False:", ("tests.test_neural_permissions",)),
]


def tests_pass(modules: tuple[str, ...]) -> bool:
    done = subprocess.run([sys.executable, "-m", "unittest", *modules], cwd=ROOT,
                          capture_output=True, text=True, timeout=900)
    return done.returncode == 0


def run(mutant: Mutant) -> tuple[bool, float]:
    path = ROOT / mutant.path
    raw = path.read_bytes()  # restored byte for byte, line endings included
    # Match on LF text; the file is written back with its own line endings.
    crlf = b"\r\n" in raw
    original = raw.decode("utf-8").replace("\r\n", "\n")
    count = original.count(mutant.original)
    mutated_text = original.replace(mutant.original, mutant.mutated, 1)
    if crlf:
        mutated_text = mutated_text.replace("\n", "\r\n")
    if count != 1:
        raise SystemExit(f"mutant {mutant.name!r}: its original text occurs {count} times in "
                         f"{mutant.path}; update the mutant to match the code")
    path.write_bytes(mutated_text.encode("utf-8"))
    started = time.perf_counter()
    try:
        killed = not tests_pass(mutant.tests)
    finally:
        path.write_bytes(raw)
    return killed, time.perf_counter() - started


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--json-output", type=Path,
                        help="write per-mutant results and the prioritized survivor backlog")
    args = parser.parse_args(argv)
    if args.list:
        for m in MUTANTS:
            print(f"- {m.name}  ({m.path}; killed by {', '.join(m.tests)})")
        return 0
    # A mutant only counts as killed by tests that pass without it: a missing
    # or already-failing test module would otherwise "kill" every mutant.
    for modules in sorted({m.tests for m in MUTANTS}):
        if not tests_pass(modules):
            raise SystemExit(f"baseline failed: {' '.join(modules)} does not pass unmutated")
    survivors: list[str] = []
    results: list[dict[str, object]] = []
    for m in MUTANTS:
        killed, seconds = run(m)
        print(f"{'killed  ' if killed else 'SURVIVED'} {m.name}  ({seconds:.1f}s)", flush=True)
        results.append({"name": m.name, "path": m.path, "tests": list(m.tests),
                        "status": "KILLED" if killed else "SURVIVED",
                        "severity": "CRITICAL", "elapsed_seconds": round(seconds, 3)})
        if not killed:
            survivors.append(m.name)
    print(f"\n{len(MUTANTS) - len(survivors)}/{len(MUTANTS)} mutants killed")
    if survivors:
        print("untested guards: " + "; ".join(survivors))
    if args.json_output:
        source_paths = sorted({m.path for m in MUTANTS})
        source_hashes = {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
                         for name in source_paths}
        source_commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT,
                                       capture_output=True, text=True, check=True).stdout.strip()
        source_dirty = bool(subprocess.run(["git", "status", "--porcelain"], cwd=ROOT,
                                           capture_output=True, text=True, check=True).stdout.strip())
        report = {"schema": "memory-fabric-mutation-qualification/1",
                  "source_commit": source_commit, "source_worktree_dirty": source_dirty,
                  "source_files_sha256": source_hashes,
                  "mutants_total": len(results), "mutants_killed": len(results) - len(survivors),
                  "survivors": len(survivors), "results": results,
                  "prioritized_backlog": [
                      {"priority": "P0", "severity": "CRITICAL", "mutation": item["name"],
                       "path": item["path"], "tests": item["tests"]}
                      for item in results if item["status"] == "SURVIVED"]}
        args.json_output.parent.mkdir(parents=True, exist_ok=True)
        args.json_output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 1 if survivors else 0


if __name__ == "__main__":
    raise SystemExit(main())
