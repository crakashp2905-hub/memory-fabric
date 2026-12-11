"""Cache a run's LongMemEval sample so the run never parses the whole file.

`longmemeval_s` is ~2 GB once parsed, and CPython keeps most of that heap after
the data is dropped. Beside an ~11 GB local model server that overruns a 14 GB
container. `python -m experiments.lme_sample_cache` builds the caches in a
process of its own; a run then loads only its sample. A cache is keyed by the
module, the pilot flag and the dataset's size and mtime, so a changed dataset
is never served from a stale cache.
"""

from __future__ import annotations

import importlib
import json
import os
import pathlib
import sys
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from . import lme_live as L

CACHE = pathlib.Path(os.environ.get("LME_SAMPLE_CACHE", "/root/models/lme-samples"))
MODULES = {"lv3_undated_governance": "plan", "q2_lme_aggregation": "plan",
           "x8_lme_claim_notes": "sample"}

Folds = list[list[Mapping[str, Any]]]


def _key(name: str, pilot: bool) -> pathlib.Path:
    st = L.DATA.stat()
    tag = f"{st.st_size}-{int(st.st_mtime)}"
    return CACHE / f"{name}-{'pilot' if pilot else 'run'}-{tag}.json"


def folds(name: str, pilot: bool, build: Callable[[Sequence[Mapping[str, Any]], bool], Folds]) -> Folds:
    path = _key(name, pilot)
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    result = build(L.load_s(), pilot)
    CACHE.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result), encoding="utf-8")
    return result


def main() -> int:
    data = L.load_s()
    for mod, fn in MODULES.items():
        build = getattr(importlib.import_module(f"experiments.{mod}"), fn)
        for pilot in (False, True):
            path = _key(mod, pilot)
            if not path.exists():
                CACHE.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(build(data, pilot)), encoding="utf-8")
            print(path, path.stat().st_size)
    return 0


if __name__ == "__main__":
    sys.exit(main())
