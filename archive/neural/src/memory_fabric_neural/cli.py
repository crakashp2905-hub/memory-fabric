"""Standalone CLI for memory-fabric-neural (checklist 9.2, 11.3's 'extend doctor'). A separate
console script (`memory-fabric-neural`), not a subcommand wired into memory_fabric's own CLI:
the core's command dispatch always opens a store before running a command, which is the wrong
shape for a health check about an *optional* package that may not even be installed -- a
store-less, package-level doctor needs its own entry point, consistent with ADR 0005's
'nothing imports this package by default.' Mirrors memory_fabric's own `_labs_redirect.py`
install-hint convention for the one case this package IS expected to be probed for: a caller
checking whether it is installed at all before relying on it.
"""

from __future__ import annotations

import argparse
import sys

from . import __stability__, __version__
from .runtime.reference_backend import ReferenceRuntime


def cmd_doctor(_args: argparse.Namespace) -> int:
    rt = ReferenceRuntime()
    caps = rt.capabilities()
    print(f"memory-fabric-neural {__version__} (stability: {__stability__})")
    print("  tensor runtime (torch/transformers): NOT installed; reference backend only")
    print(f"  reference backend: {rt.identity.name}, dim={rt.dim}, layers={rt.layers}")
    print("  supported hook points: " + ", ".join(caps.supported_hook_points()))
    unsupported = [name for name in caps.capabilities if not caps.supports(name)]
    if unsupported:
        print("  unsupported hook points: " + ", ".join(unsupported))
    print("  authority: none (mechanistic evidence never satisfies ActionGate by itself)")
    return 0


def cmd_models(_args: argparse.Namespace) -> int:
    print("No model registry is populated yet: this release ships only the pure-stdlib "
          "reference backend (checklist NMO-023: no tensor runtime is installed). A real "
          "model, once qualified, registers its ModelIdentity here.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="memory-fabric-neural",
        description="Neural Memory Observatory: diagnostics for the optional memory-fabric-"
        "neural package. authority=none always; this never grants or checks governance "
        "authority.",
    )
    parser.add_argument("--version", action="version", version=f"memory-fabric-neural {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("doctor", help="Report install status, stability tier and backend "
                    "capabilities").set_defaults(func=cmd_doctor)
    sub.add_parser("models", help="List registered model identities (none until a real "
                    "backend is qualified)").set_defaults(func=cmd_models)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
