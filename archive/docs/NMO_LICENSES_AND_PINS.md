# NMO: licenses and pinned artifacts

Checklist 1 (NMO-004): "Support offline operation after model and dependency installation;
document licenses and pinned artifacts." This document is that record for the P0 reference
backend. It will need an entry added for whatever real model and tensor runtime are qualified
once a tensor runtime is available (see `archive/docs/NMO_FINAL_STATUS_2026-11-29.md`'s
`BLOCKED_RESOURCE` items) — this is not yet possible to do honestly, since no such artifact has
been chosen, downloaded or run here.

## `memory-fabric-neural` itself

Proprietary, under the repository's own `LICENSE` (same terms as `memory-fabric` and
`memory-fabric-labs`). Not a redistributed third-party artifact.

## Runtime dependencies (installed by default)

| Package | Pinned version (`archive/neural/pyproject.toml`) | License | Notes |
|---|---|---|---|
| `memory-fabric` | `==0.19.0` | Same repository, proprietary | The only required runtime dependency. Exact-pinned, not a range, so NMO's behavior cannot drift under a core upgrade without an explicit version bump here. |

No other package is installed by default. The P0 reference backend
(`runtime/reference_backend.py`) is pure standard library — no tensor runtime, no model weights,
no third-party license obligations beyond Python itself.

## Optional dependencies (`backends` extra, not installed by default)

| Package | Version constraint | License | Notes |
|---|---|---|---|
| `torch` | `>=2.5` | BSD-3-Clause | Not installed in this execution environment (no tensor runtime is available here — see `docs/adr/0005-neural-memory-observatory.md` and every `BLOCKED_RESOURCE` ledger item). A real deployment installing this extra takes on PyTorch's own license and its own transitive dependency licenses, which this document does not attempt to enumerate sight-unseen. |
| `transformers` | `>=4.40` | Apache-2.0 | Same caveat: not installed here; a real deployment's own `pip show`/`pip-licenses` run against its resolved environment is the authoritative record for that environment, not a guess made in this repository. |

## Model weights

None are bundled, downloaded, or referenced by path or URL anywhere in this package. The P0
reference backend (`ReferenceRuntime`) is a fixed-seed, from-scratch toy model with no external
weight file and therefore no model license to document. The first real model qualified against
`NeuralRuntime` (checklist 3.1, `NMO-023`, currently `BLOCKED_RESOURCE`) must have its own
weight license, source, and checksum recorded here before it is used, per this same rule — this
document is a template for that entry, not yet a completed one:

```text
### <model name and revision>
- Source: <exact URL or registry + revision/commit>
- License: <license name, link>
- SHA-256 of the downloaded artifact: <hash>
- Qualified against NeuralRuntime on: <date, commit>
```

## Test-only dependencies

| Package | Version constraint | License | Notes |
|---|---|---|---|
| `pytest` | `==9.0.3` | MIT | Not installed in, or required by, any shipped runtime path; `test` extra only. |

## Offline operation

Nothing in this package's default dependency closure (`memory-fabric==0.19.0` plus the Python
standard library) makes a network call at runtime — enforced by
`tests/test_neural_software_quality.py::NoExternalApiDependency`, which scans every module for
a network-client import and the `pyproject.toml` dependency list for one, and fails the build if
either is found. Once a `backends` extra and real model weights are installed, offline operation
also requires those weights to already be present on disk — this package does not fetch them
implicitly on first use; see the as-yet-unqualified model's eventual entry above for exactly
what must be downloaded ahead of time.
