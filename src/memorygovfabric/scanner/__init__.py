"""Memory Health Scanner: a read-only audit of an existing memory system.

    memorygovfabric scan --provider jsonl --source memories.jsonl --report scan.html

It reads a memory store without writing to it and without migrating anything,
and reports what is wrong with it: missing provenance, expired records still
served, derived records whose source was withdrawn, dangling and cross-tenant
references, identity collisions, secrets in content. It also reports what it
could not check, and why. See docs/SCANNER.md.
"""

from __future__ import annotations

__stability__ = "beta"

from .adapters import JsonlAdapter, NativeAdapter, PostgresAdapter, SqliteAdapter, open_adapter
from .contract import FIELDS, Mapping_, RecordRef, ScanRecord, SourceError, SourceInfo
from .findings import KINDS, NOT_APPLICABLE, SUSPECTED, UNKNOWN, VERIFIED, Finding
from .run import ScanReport, scan

__all__ = ["FIELDS", "KINDS", "NOT_APPLICABLE", "SUSPECTED", "UNKNOWN", "VERIFIED", "Finding",
           "JsonlAdapter", "Mapping_", "NativeAdapter", "PostgresAdapter", "RecordRef",
           "ScanRecord", "ScanReport", "SourceError", "SourceInfo", "SqliteAdapter",
           "open_adapter", "scan"]
