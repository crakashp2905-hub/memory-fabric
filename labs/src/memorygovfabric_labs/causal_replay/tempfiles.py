"""Private temporary workspaces confined to the checkout's CDM result area."""

from __future__ import annotations

__stability__ = "experimental"

from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Iterator

from memorygovfabric_labs.causal_replay.types import CDMError


def allowed_root() -> Path:
    """The only parent allowed for ephemeral CDM artifacts in this checkout.

    This file lives at ``labs/src/memorygovfabric_labs/causal_replay/`` inside the checkout
    (``parents[4]`` is the checkout root), not inside an installed site-packages tree; a labs
    wheel installed elsewhere has no ``research/`` directory and CDM artifacts are not written
    outside a checkout."""
    return Path(__file__).resolve().parents[4] / "research" / "results" / "cdm"


def validate_parent(parent: str | Path | None = None) -> Path:
    root = allowed_root().resolve()
    candidate = root if parent is None else Path(parent).resolve()
    if candidate != root and root not in candidate.parents:
        raise CDMError("temporary workspace parent is outside the approved CDM result root")
    candidate.mkdir(parents=True, exist_ok=True)
    if not candidate.is_dir():
        raise CDMError("temporary workspace parent must be a directory")
    return candidate


@contextmanager
def temporary_workspace(parent: str | Path | None = None) -> Iterator[Path]:
    """Create and always remove an isolated directory under the approved root."""
    approved_parent = validate_parent(parent)
    root = allowed_root().resolve()
    with TemporaryDirectory(prefix="cdm-work-", dir=approved_parent) as raw_path:
        workspace = Path(raw_path).resolve()
        if workspace == root or root not in workspace.parents:
            raise CDMError("resolved temporary workspace escaped the approved root")
        yield workspace
