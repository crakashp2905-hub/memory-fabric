"""Generate docs/NMO_API_INVENTORY.json (checklist 11.3, NMO-253: 'formal API-contract tests --
a frozen public-surface snapshot'), mirroring this repository's own tools/gen_reference.py
pattern for the core package. Since generated, a signature change to a public symbol without
regenerating this file fails CI -- exactly the contract check this package's own structural
tests (NoCircularImports, DependencyClosure) already apply to other properties.

    python archive/neural/tools/gen_api_inventory.py           # write
    python archive/neural/tools/gen_api_inventory.py --check   # exit 1 if out of date

"Public" here means: every module under memory_fabric_neural whose own `__stability__` is not
private, every top-level class and function defined IN that module (not merely imported into
it) whose name does not start with `_`, and every such class's own public methods.
"""

from __future__ import annotations

import argparse
import enum
import importlib
import inspect
import json
import pkgutil
import re
import sys
from pathlib import Path
from typing import Any

#: A lambda (or other function) used as a default parameter value renders with its live memory
#: address (`<function <lambda> at 0x...>`), which is different on every process -- strip it so
#: the snapshot is deterministic across runs, not just within one.
_FUNC_REPR_ADDRESS = re.compile(r"(<function [\w.<>]+) at 0x[0-9a-fA-F]+>")

ROOT = Path(__file__).resolve().parents[2]
NEURAL_SRC = ROOT / "neural" / "src"
sys.path.insert(0, str(NEURAL_SRC))

OUTPUT = ROOT / "docs" / "NMO_API_INVENTORY.json"
SCHEMA = "memory-fabric-neural-public-api/1"


def _signature_str(obj: Any) -> str:
    if isinstance(obj, type) and issubclass(obj, enum.Enum):
        # inspect.signature() on an Enum class resolves to EnumMeta.__call__/__new__, whose own
        # signature changed between Python 3.11 and 3.12 (unrelated to anything in this
        # package's own code) -- an Enum's public surface is its member names, not a
        # constructor, so report those instead: version-independent and more meaningful.
        return f"Enum members: {sorted(m.name for m in obj)}"
    try:
        return _FUNC_REPR_ADDRESS.sub(r"\1>", str(inspect.signature(obj)))
    except (ValueError, TypeError):
        return "(...)"


def _public_symbols() -> list[dict[str, str]]:
    import memory_fabric_neural

    symbols: list[dict[str, str]] = []
    # pkgutil.walk_packages does not guarantee a stable order -- it follows whatever order the
    # filesystem (or zip index, or finder) happens to hand back, which can differ between
    # machines, OSes and Python versions even for an identical source tree. Sort explicitly so
    # the snapshot is deterministic across environments, not just across repeated runs on one.
    module_infos = sorted(pkgutil.walk_packages(memory_fabric_neural.__path__,
                                                 prefix="memory_fabric_neural."),
                          key=lambda m: m.name)
    for module_info in module_infos:
        if any(part.startswith("_") for part in module_info.name.split(".")):
            continue
        module = importlib.import_module(module_info.name)
        for name, obj in sorted(vars(module).items()):
            if name.startswith("_") or getattr(obj, "__module__", None) != module_info.name:
                continue
            if inspect.isfunction(obj):
                symbols.append({"module": module_info.name, "symbol": f"{module_info.name}.{name}",
                                 "kind": "function", "signature": _signature_str(obj)})
            elif inspect.isclass(obj):
                symbols.append({"module": module_info.name, "symbol": f"{module_info.name}.{name}",
                                 "kind": "class", "signature": _signature_str(obj)})
                for method_name, method in sorted(vars(obj).items()):
                    if method_name.startswith("_") or not inspect.isfunction(method):
                        continue
                    symbols.append({
                        "module": module_info.name,
                        "symbol": f"{module_info.name}.{name}.{method_name}",
                        "kind": "method", "signature": _signature_str(method),
                    })
    return symbols


def build_inventory() -> dict[str, object]:
    return {
        "schema": SCHEMA,
        "generated_by": "archive/neural/tools/gen_api_inventory.py",
        "compatibility_policy": "Every module here is __stability__ = 'experimental' (ADR 0005); "
                                 "a signature change needs a regeneration of this file, not a "
                                 "stability or deprecation guarantee -- experimental modules make none.",
        "symbols": _public_symbols(),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()

    inventory = build_inventory()
    rendered = json.dumps(inventory, indent=2) + "\n"

    if args.check:
        current = OUTPUT.read_text(encoding="utf-8") if OUTPUT.exists() else ""
        if current != rendered:
            print("docs/NMO_API_INVENTORY.json is out of date; run "
                  "`python archive/neural/tools/gen_api_inventory.py`")
            return 1
        return 0

    OUTPUT.write_text(rendered, encoding="utf-8")
    print(f"wrote {OUTPUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
