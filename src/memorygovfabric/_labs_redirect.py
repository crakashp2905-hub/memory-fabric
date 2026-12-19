"""Old import paths of the research packages, which moved to ``memorygovfabric_labs`` (0.19.0).

``memorygovfabric.causal_replay``, ``memorygovfabric.outcome_typed``, ``memorygovfabric.outcome_protocol``,
``memorygovfabric.agent_outcomes``, ``memorygovfabric.adapters.vega_u`` and
``memorygovfabric.adapters.systemone`` now live in the separate ``memorygovfabric-labs`` distribution.
The core never imports them. An old import still works when labs is installed, with a
DeprecationWarning, until 2027-03-31; without labs it fails with an ImportError that says what to
install. Nothing here runs unless such an import is attempted.
"""

from __future__ import annotations

import importlib
import importlib.abc
import importlib.machinery
import importlib.util
import sys
import types
import warnings
from typing import Sequence

__stability__ = "stable"

MOVED = ("causal_replay", "outcome_typed", "outcome_protocol", "agent_outcomes",
         "adapters.vega_u", "adapters.systemone")
ALIASES = {"causal_replayeplay": "causal_replay.replay"}
SUNSET = "2027-03-31"


def target(fullname: str) -> str | None:
    """The labs module an old ``memorygovfabric.*`` name now refers to, or None."""
    if not fullname.startswith("memorygovfabric."):
        return None
    rest = fullname[len("memorygovfabric."):]
    for old, new in ALIASES.items():
        if rest == old:
            return f"memorygovfabric_labs.{new}"
    for moved in MOVED:
        if rest == moved or rest.startswith(moved + "."):
            return f"memorygovfabric_labs.{rest}"
    return None


class _Alias(importlib.abc.Loader):
    def __init__(self, new: str) -> None:
        self.new = new
        self.real_spec: importlib.machinery.ModuleSpec | None = None

    def create_module(self, spec: importlib.machinery.ModuleSpec) -> types.ModuleType:
        try:
            module = importlib.import_module(self.new)
        except ModuleNotFoundError as exc:
            if exc.name and (exc.name == "memorygovfabric_labs" or self.new.startswith(exc.name + ".")
                             or exc.name.startswith("memorygovfabric_labs")):
                raise ImportError(f"{spec.name} moved to {self.new} in the separate memorygovfabric-labs "
                                  "distribution: pip install memorygovfabric-labs") from exc
            raise
        warnings.warn(f"{spec.name} moved to {self.new}; the old name stops working on {SUNSET}",
                      DeprecationWarning, stacklevel=2)
        self.real_spec = module.__spec__
        return module

    def exec_module(self, module: types.ModuleType) -> None:
        # The import system has just set __spec__ to the alias's spec; the module object is the
        # real labs module, so put its own spec back (reload, pickling and pkgutil rely on it).
        module.__spec__ = self.real_spec


class _Finder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname: str, path: Sequence[str] | None,
                  target_module: types.ModuleType | None = None) -> importlib.machinery.ModuleSpec | None:
        new = target(fullname)
        if new is None:
            return None
        return importlib.util.spec_from_loader(fullname, _Alias(new))


def install() -> None:
    if not any(isinstance(f, _Finder) for f in sys.meta_path):
        sys.meta_path.insert(0, _Finder())
