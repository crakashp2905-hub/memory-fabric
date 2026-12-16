"""Resolve a commit id cited before the history rewrite to the commit that replaced it.

The rewrite changed authors and message trailers only, so every old commit has a
new one with an identical tree. Recorded evidence still cites the old ids; the map
in `docs/product/completion/COMMIT_MAP.json` is how those citations stay checkable.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

MAP = Path(__file__).resolve().parents[1] / "docs" / "product" / "completion" / "COMMIT_MAP.json"


@lru_cache(maxsize=1)
def _commits() -> dict[str, str]:
    try:
        return dict(json.loads(MAP.read_text(encoding="utf-8")).get("commits", {}))
    except (OSError, ValueError):
        return {}


def resolve(sha: str) -> str:
    """The commit that replaced `sha`, or `sha` itself when it was never rewritten."""
    return _commits().get(sha, sha)
