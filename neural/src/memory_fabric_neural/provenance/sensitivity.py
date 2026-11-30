"""Sensitivity classification (checklist 8.2): 'classify traces, features, labels, fingerprints,
metadata and derived artifacts by sensitivity.' A fixed vocabulary and a classifier function, so
every artifact type this package produces has a stated sensitivity level rather than an
assumption left to whoever writes the storage code later."""

from __future__ import annotations

import enum
from types import MappingProxyType


class SensitivityLevel(enum.Enum):
    """Ordered low to high; comparisons use this order (RESTRICTED is the most sensitive)."""

    PUBLIC = "public"
    INTERNAL = "internal"
    SENSITIVE = "sensitive"
    RESTRICTED = "restricted"


#: checklist 8.4: 'no ... implicit global model state.' A read-only lookup table, not mutable
#: shared state -- MappingProxyType makes that a type guarantee, not just a convention.
_ORDER = MappingProxyType({level: i for i, level in enumerate(SensitivityLevel)})


def at_least(level: SensitivityLevel, floor: SensitivityLevel) -> bool:
    return _ORDER[level] >= _ORDER[floor]


#: checklist 8.2: raw activation tensors can leak the exact tokens/content a model processed
#: (membership and content-recovery attacks against activations are a known risk), so they are
#: the most sensitive artifact type this package produces.
ARTIFACT_SENSITIVITY = MappingProxyType({
    "raw_activation": SensitivityLevel.RESTRICTED,
    "execution_trace": SensitivityLevel.RESTRICTED,
    "token_provenance": SensitivityLevel.SENSITIVE,
    "neuron_stats": SensitivityLevel.SENSITIVE,  # aggregated, but can still fingerprint content
    "semantic_role_label": SensitivityLevel.INTERNAL,  # a human-readable claim, not raw content
    "fingerprint": SensitivityLevel.SENSITIVE,  # checklist 5.3: can enable re-identification
    "mechanistic_receipt": SensitivityLevel.INTERNAL,  # a claim + score, not raw content
    "model_identity": SensitivityLevel.PUBLIC,  # hashes of public model weights, not secret
})


def classify(artifact_kind: str) -> SensitivityLevel:
    if artifact_kind not in ARTIFACT_SENSITIVITY:
        raise ValueError(f"unknown artifact kind {artifact_kind!r}; known: "
                          f"{sorted(ARTIFACT_SENSITIVITY)}")
    return ARTIFACT_SENSITIVITY[artifact_kind]
