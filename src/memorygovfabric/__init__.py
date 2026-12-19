"""MemoryGovFabric — governed agent memory with provenance and value estimation.

Product-first P1 (see docs/ROADMAP.md). The governance path is complete; causal
credit ships two estimators, with the doubly-robust, paired-replay and amortized
ones due at P4.

    from memorygovfabric import MemoryFabric

    fabric = MemoryFabric("memory.db")
    ep  = fabric.start_episode("agent-a", task_id="onboard-42", context={"team": "sales"})
    mid = fabric.remember("agent-a", "Email follow-up beats calling after a failed onboarding.")
    fabric.validate(mid, actor="reviewer")
    hits = fabric.retrieve("agent-a", "how to follow up?", episode_id=ep.id)
    fabric.record_outcome(ep.id, outcome=1.0, verifier_id="env")
    print(fabric.explain(mid).narrative())
"""

__stability__ = "stable"

from .estimators import IPSEstimator, NaiveUsageEstimator, ValueEstimator
from .answerability import ParameterEquivalences
from .advisory import (
    ReadOnlyAdvisoryDecision,
    ReadOnlyAdvisoryPolicy,
    assess_read_only_advisory,
)
from .authorization_receipt import (
    AuthorizationProofReceipt,
    AuthorizationReceiptVerification,
    issue_authorization_receipt,
    verify_authorization_receipt,
)
from .eventlog import EventLog
from .events import Event, EventType
from .decision_records import (
    DecisionEdge,
    DecisionEdgeError,
    DecisionGraph,
    DecisionImpact,
    DecisionReevaluationReceipt,
    DecisionAlternativeAssessment,
    DecisionAlternativeView,
    DecisionLedger,
    DecisionOption,
    DecisionRecord,
    DecisionStatusTransition,
    DecisionTransitionError,
    EvidenceVersion,
    SeenExposure,
)
from .evidence_status import (
    DecisionReadiness,
    EvidenceValidity,
    RetrievalAssessment,
    RetrievalRanking,
)
from .explain import Explanation
from .exposure import (
    AlwaysExposePolicy,
    Candidate,
    EpsilonGreedyPolicy,
    ExposureDecision,
    ExposurePolicy,
    TopKPolicy,
)
from .fabric import (
    FabricError,
    HealthReport,
    MemoryFabric,
    NotFound,
    PolicyViolation,
    RevisionConflictError,
    RetrievalResult,
    TenantView,
)
from .federation import (
    FederationSummary,
    OfferResult,
    PropagationResult,
    describe,
    offer,
    offer_many,
    propagate_retraction,
)
from .identity import (
    DEFAULT_TENANT,
    InMemoryRevocations,
    RevocationStore,
    SqliteRevocations,
    ROLE_AGENT,
    ROLE_AUDITOR,
    ROLE_OPERATOR,
    Credential,
    IdentityError,
    Principal,
    PrincipalRegistry,
    new_tenant_id,
)
from .governance import Firewall, FirewallRuling, RetentionPolicy, SensitiveDataDetector
from .lineage import LineageGraph, LineageView
from .model import (
    SCHEMA_VERSION,
    WEAK_BASES,
    FirewallDecision,
    LifecycleState,
    Memory,
    MemoryStats,
    MemoryType,
    Provenance,
    ProvenanceMethod,
    Scope,
    SecurityClass,
    ValueEstimate,
    WithdrawalBasis,
)
from .projections import Episode, Projection
from .relevance import (
    CONTRACT_VERSION,
    MISSING,
    ContextPackage,
    ContextSnapshot,
    ReasonCode,
    RelevanceAssessment,
    RelevanceEvidence,
    RelevanceLabel,
    SelectionDecision,
)
from .requirement_graph import (
    AllOfRequirement,
    AnyOfRequirement,
    ClaimRequirement,
    IndependentSourcesRequirement,
    RequirementGraph,
    RequirementGraphError,
    RuleReference,
    TemporalRequirement,
    minimal_missing_evidence_sets,
    parse_requirement_graph,
    requirement_atom_keys,
)
from .service import MemoryService, Session
from .session import AgentSession, SessionClosed
from .vectors import Embedder, HashingEmbedder, VectorIndex

__version__ = "0.21.0"

__all__ = [
    "AuthorizationProofReceipt",
    "AuthorizationReceiptVerification",
    "issue_authorization_receipt",
    "verify_authorization_receipt",
    "ReadOnlyAdvisoryPolicy",
    "ReadOnlyAdvisoryDecision",
    "assess_read_only_advisory",
    "ParameterEquivalences",
    "DecisionRecord",
    "DecisionOption",
    "DecisionEdge",
    "DecisionEdgeError",
    "DecisionGraph",
    "DecisionImpact",
    "DecisionReevaluationReceipt",
    "DecisionAlternativeAssessment",
    "DecisionAlternativeView",
    "DecisionLedger",
    "EvidenceVersion",
    "SeenExposure",
    "DecisionStatusTransition",
    "DecisionTransitionError",
    "RetrievalRanking",
    "RetrievalAssessment",
    "EvidenceValidity",
    "DecisionReadiness",
    "RevocationStore",
    "InMemoryRevocations",
    "SqliteRevocations",
    "CONTRACT_VERSION",
    "MISSING",
    "SelectionDecision",
    "ReasonCode",
    "RelevanceLabel",
    "RelevanceEvidence",
    "RelevanceAssessment",
    "ContextPackage",
    "ContextSnapshot",
    "Session",
    "MemoryService",
    "new_tenant_id",
    "ROLE_AUDITOR",
    "ROLE_OPERATOR",
    "ROLE_AGENT",
    "DEFAULT_TENANT",
    "PrincipalRegistry",
    "Principal",
    "IdentityError",
    "Credential",
    "TenantView",
    "SCHEMA_VERSION",
    "WithdrawalBasis",
    "WEAK_BASES",
    "__version__",
    # facade
    "MemoryFabric",
    "RetrievalResult",
    "HealthReport",
    "FabricError",
    "NotFound",
    "PolicyViolation",
    "RevisionConflictError",
    "RequirementGraph",
    "RequirementGraphError",
    "minimal_missing_evidence_sets",
    "ClaimRequirement",
    "AllOfRequirement",
    "AnyOfRequirement",
    "IndependentSourcesRequirement",
    "TemporalRequirement",
    "RuleReference",
    "parse_requirement_graph",
    "requirement_atom_keys",
    # model
    "Memory",
    "MemoryStats",
    "MemoryType",
    "Provenance",
    "ProvenanceMethod",
    "Scope",
    "LifecycleState",
    "SecurityClass",
    "FirewallDecision",
    "ValueEstimate",
    # log and projections
    "EventLog",
    "Event",
    "EventType",
    "Projection",
    "Episode",
    # agent integration
    "AgentSession",
    "SessionClosed",
    # retrieval and exposure
    "Embedder",
    "HashingEmbedder",
    "VectorIndex",
    "Candidate",
    "ExposureDecision",
    "ExposurePolicy",
    "TopKPolicy",
    "EpsilonGreedyPolicy",
    "AlwaysExposePolicy",
    # value
    "ValueEstimator",
    "NaiveUsageEstimator",
    "IPSEstimator",
    # governance
    "Firewall",
    "FirewallRuling",
    "SensitiveDataDetector",
    "RetentionPolicy",
    # federation
    "offer",
    "offer_many",
    "describe",
    "OfferResult",
    "FederationSummary",
    "PropagationResult",
    "propagate_retraction",
    # provenance
    "LineageGraph",
    "LineageView",
    "Explanation",
]

# Lets the old research-package import paths keep working (with a DeprecationWarning, until
# 2027-03-31) when memorygovfabric-labs is installed, and fail with an install hint when it is
# not. Placed last so it never shadows a name this module legitimately defines.
from ._labs_redirect import install as _install_labs_redirect  # noqa: E402

_install_labs_redirect()
