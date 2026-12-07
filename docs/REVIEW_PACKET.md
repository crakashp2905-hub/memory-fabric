# Review packet: scope and starting points for an independent reviewer

The release checklist's **external qualification** gate and open item O7 in
[SECURITY_REVIEW.md](SECURITY_REVIEW.md) both need a review by someone outside
the project. This page is the brief for that reviewer: what to look at, in what
order, how to run it, and what to hand back. Everything it points to is in this
repository.

## 1. What the system promises

Read these first; they are the claims under review.

| document | what it holds |
|---|---|
| [ARCHITECTURE.md](../ARCHITECTURE.md) | components and how a memory moves through them |
| [SPEC.md](../SPEC.md) | the event schema; every projection is rebuilt from the log |
| [SECURITY.md](../SECURITY.md) | threats T1–T12, the guarantees and the known gaps |
| [SAFETY_AND_SECURITY.md](SAFETY_AND_SECURITY.md) | the single threat register |
| [CRYPTOGRAPHY.md](CRYPTOGRAPHY.md) | every cryptographic decision, written for a reviewer |
| [PROTOCOL.md](PROTOCOL.md) | the federation wire protocol |
| [LIMITATIONS.md](LIMITATIONS.md) | what the product does not do |

## 2. Where to look, by priority

1. **Surfaces reachable without a credential.** The dashboard server
   (`src/memory_fabric/observability/server.py`, `auth.py`), the agent HTTP API
   (`agent_api.py`) and the federation server (`transport.py`). Request
   parsing, body limits, Host/Origin handling and the order of authentication
   against parsing.
2. **Authorisation after authentication.** Scope (private / team / federated)
   on every read path, tenancy, grants (`authority.py`), and the action-time
   re-check (`enforcement.py`, `ActionGate.execute`).
3. **Federation.** Signature verification before anything is applied,
   forwarded retractions, replay and reordering (`federation.py`,
   `transport.py`, `outbox.py`).
4. **Cryptography and erasure.** Per-memory content keys, key custody, the
   tamper-evident chain and checkpoints (`governance/cipher.py`,
   `governance/erasure.py`, `integrity.py`).
5. **The ingest screen.** Pattern-based secret detection and injection screens
   (`governance/sensitive.py`, `injection.py`, `directive.py`). Known to be
   bypassable by paraphrase (O1); the question is whether the action gate holds
   regardless.

## 3. What has already been done internally

- Two internal security passes with every finding, fix and regression test:
  [SECURITY_REVIEW.md](SECURITY_REVIEW.md) (F1–F22). [AUDIT.md](AUDIT.md) is
  an earlier implementation-against-specification audit.
- On every pull request, CI runs the full suite on Python 3.11–3.13 across
  Linux, macOS and Windows, plus `pip-audit`, `bandit`, CodeQL, a secret scan
  of the repository, mutation tests, fault injection, a Postgres backend run,
  a container smoke test and a Helm render.
- Open items accepted with a stated reason are listed in SECURITY_REVIEW.md §3.
  A reviewer is asked to challenge those reasons, not take them as settled.

## 4. How to run it

```bash
pip install -e ".[test,crypto]"
python tools/check.py --full                 # what CI runs, locally
memory-fabric sandbox                        # seeded store and dashboard
python -m build && python tools/fresh_machine.py dist/memory_fabric-*-py3-none-any.whl
```

`DEPLOYMENT.md` and `deploy/` cover the container and Helm chart. Test any
attack against a store you created; nothing in the repository connects to a
shared service.

## 5. What to hand back

For each finding: the surface, the steps to reproduce, the impact, and a
severity on the scale in SECURITY_REVIEW.md §2 (critical / high / medium /
low). Send findings privately, as SECURITY.md describes, not as public issues.
A summary stating what was in scope and what was not is as useful as the
findings: it is what lets O7 be closed honestly.
