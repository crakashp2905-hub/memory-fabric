"""Memory Security Gateway: governed access to third-party memory providers.

See docs/GATEWAY.md. The ledger stays authoritative; providers hold copies.
"""

from __future__ import annotations

__stability__ = "experimental"

from .contract import (CONTRACT_VERSION, ENFORCE_REQUIRES, Capability, GatewayRefused,
                       MemoryRef, OperationReceipt, ProviderError, ProviderInfo,
                       ProviderRecord, Refusal)
from .gateway import MemoryGateway, Mode, ReconcileReport, SearchResult
from .providers import FaultInjectingProvider, LocalSQLiteProvider, Provider
from .qdrant import QdrantProvider
from .tenants import TenantProviders, qdrant_scoped_token

__all__ = [
    "CONTRACT_VERSION", "ENFORCE_REQUIRES", "Capability", "FaultInjectingProvider",
    "GatewayRefused", "LocalSQLiteProvider", "MemoryGateway", "MemoryRef", "Mode",
    "OperationReceipt", "Provider", "ProviderError", "ProviderInfo", "ProviderRecord",
    "QdrantProvider", "ReconcileReport", "Refusal", "SearchResult", "TenantProviders",
    "qdrant_scoped_token",
]
