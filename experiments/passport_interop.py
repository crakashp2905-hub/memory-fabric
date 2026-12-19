"""Two isolated MemoryGovFabric instances exchange a trust passport, through files only.

Instance A (issuer) and instance B (recipient) each have their own directory,
store and keys, and every step runs in a separate process. Nothing passes
between them but three files: A's public key (out of band), the passport, and
A's revocation list.

Steps checked:

1. A writes a memory and generates an issuer key.
2. B adds A's public key to its trust roots for tenant `tn_default`.
3. A issues a passport with content for B's store id.
4. B verifies it offline (exit 3: valid, freshness unavailable), then with A's
   current revocation list (exit 0).
5. B imports it: it arrives quarantined.
6. B imports it again: refused as a replay (exit 2).
7. A revokes it; B, given the new list, rejects it (exit 2).
8. A one-byte change to the passport is rejected (exit 2).

Both instances run this same implementation, so this shows that two
deployments interoperate, not that another implementation does. External
interoperability stays unqualified until a second implementation passes
docs/passport/test-vectors.json.

    python -m experiments.passport_interop [--workdir DIR]
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any


def _run(cwd: Path, *argv: str) -> tuple[int, Any]:
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(
        [str(Path(__file__).resolve().parents[1] / "src"), os.environ.get("PYTHONPATH", "")])}
    proc = subprocess.run([sys.executable, *argv], cwd=cwd, env=env, capture_output=True,
                          text=True, timeout=120, check=False)
    out = proc.stdout.strip()
    try:
        return proc.returncode, json.loads(out) if out else None
    except json.JSONDecodeError:
        return proc.returncode, out + proc.stderr


def _cli(cwd: Path, *argv: str) -> tuple[int, Any]:
    return _run(cwd, "-m", "memorygovfabric", "--db", "store.db", *argv)


SETUP_A = """
from memorygovfabric import MemoryFabric
f = MemoryFabric("store.db", auto_activate=True)
print(__import__("json").dumps({"memory_id": f.remember("ana",
      "Pump P-4 runs safely below 30 bar.", scope="team")}))
f.close()
"""
STORE_ID = """
from memorygovfabric import MemoryFabric
f = MemoryFabric("store.db"); print(__import__("json").dumps(f.store_id)); f.close()
"""
LIFECYCLE = """
import sys
from memorygovfabric import MemoryFabric
f = MemoryFabric("store.db"); print(__import__("json").dumps(f.lifecycle_of(sys.argv[1]).value))
f.close()
"""


def run(workdir: Path) -> dict[str, Any]:
    a, b = workdir / "instance_a", workdir / "instance_b"
    a.mkdir(parents=True)
    b.mkdir(parents=True)
    steps: dict[str, Any] = {}
    _, made = _run(a, "-c", SETUP_A)
    memory_id = made["memory_id"]
    _, key = _cli(a, "passport", "keygen", "--issuer", "plant-a", "--out", "issuer.key")
    (workdir / "a_public_key.txt").write_text(key["public_key"], encoding="utf-8")
    _, b_store = _run(b, "-c", STORE_ID)
    (workdir / "b_store_id.txt").write_text(b_store, encoding="utf-8")
    code, _ = _cli(b, "passport", "trust-add", "--trust", "trust.json", "--issuer", "plant-a",
                   "--public-key", (workdir / "a_public_key.txt").read_text(encoding="utf-8"),
                   "--tenants", "tn_default")
    steps["trust_add"] = code
    code, _ = _cli(a, "passport", "issue", memory_id, "--key", "issuer.key", "--audience",
                   (workdir / "b_store_id.txt").read_text(encoding="utf-8"),
                   "--include-content", "--permission", "interop-demo",
                   "--out", str(workdir / "passport.json"))
    steps["issue"] = code
    code, _ = _cli(a, "passport", "revoke", "--key", "issuer.key", "--sequence", "1",
                   "--out", str(workdir / "revocations-1.json"))
    passport = str(workdir / "passport.json")
    steps["verify_offline"], v = _cli(b, "passport", "verify", passport, "--trust", "trust.json")
    steps["verify_offline_status"] = v["status"]
    steps["verify_fresh"], v = _cli(b, "passport", "verify", passport, "--trust", "trust.json",
                                    "--revocations", str(workdir / "revocations-1.json"))
    steps["verify_fresh_status"] = v["status"]
    steps["import"], imported = _cli(b, "passport", "import", passport, "--trust", "trust.json",
                                     "--revocations", str(workdir / "revocations-1.json"))
    steps["import_state"] = imported["lifecycle_state"]
    _, state = _run(b, "-c", LIFECYCLE, imported["memory_id"])
    steps["state_in_b"] = state
    steps["reimport"], again = _cli(b, "passport", "import", passport, "--trust", "trust.json")
    steps["reimport_code"] = again["refused"]["code"]
    doc = json.loads((workdir / "passport.json").read_text(encoding="utf-8"))
    _, _ = _cli(a, "passport", "revoke", doc["passport_id"], "--key", "issuer.key",
                "--sequence", "2", "--out", str(workdir / "revocations-2.json"))
    steps["verify_revoked"], v = _cli(b, "passport", "verify", passport, "--trust", "trust.json",
                                      "--revocations", str(workdir / "revocations-1.json"),
                                      "--revocations", str(workdir / "revocations-2.json"))
    steps["verify_revoked_reasons"] = v["reasons"]
    doc["content"] = doc["content"].replace("30", "90")
    (workdir / "tampered.json").write_text(json.dumps(doc), encoding="utf-8")
    steps["verify_tampered"], v = _cli(b, "passport", "verify", str(workdir / "tampered.json"),
                                       "--trust", "trust.json")
    steps["verify_tampered_reasons"] = v["reasons"]
    expected = {"trust_add": 0, "issue": 0, "verify_offline": 3,
                "verify_offline_status": "valid_offline", "verify_fresh": 0,
                "verify_fresh_status": "valid", "import": 0, "import_state": "quarantined",
                "state_in_b": "quarantined", "reimport": 2, "reimport_code": "REPLAYED",
                "verify_revoked": 2, "verify_revoked_reasons": ["PASSPORT_REVOKED"],
                "verify_tampered": 2, "verify_tampered_reasons": ["BAD_SIGNATURE"]}
    failed = {k: {"expected": v, "observed": steps.get(k)} for k, v in expected.items()
              if steps.get(k) != v}
    return {"steps": steps, "failed": failed, "passed": not failed}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--workdir", help="directory for the two instances (default: temp)")
    args = parser.parse_args(argv)
    if args.workdir:
        result = run(Path(args.workdir))
    else:
        with tempfile.TemporaryDirectory() as d:
            result = run(Path(d))
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
