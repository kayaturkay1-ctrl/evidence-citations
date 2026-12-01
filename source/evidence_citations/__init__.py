"""Reusable citation verification. Importing the package performs no I/O."""
from .claims import (AtomicClaim, ClaimGroup, EvidenceLink, EvidenceScope, FactValue,
    SourceFact, TableRelation, TableEvidence, TableCell, TableLayout, ClaimDecision, GroupDecision, ClaimVerificationResult)
from .planning import ClaimPlan, ClaimAnnotation, prepare_claims
from .executor import SharedPDFExecutor
from .engine import CitationEngine
from .errors import CitationError, InvalidInput, MissingPDFDependency, VerificationCancelled, VerificationTimeout, CapacityExceeded
from .models import AuditEntry, CitationRecord, CoverageUnit, Document, DocumentFingerprint, Segment, Source, VerificationResult
from .answer import AnswerVerificationResult
from ._streaming import IncrementalStreamCleaner, TextPatch
from .protocol import StreamCleaner, clean_answer, generation_instructions, parse_records

__version__ = "0.9.0"
__all__ = [
    "AnswerVerificationResult",
    "IncrementalStreamCleaner", "TextPatch",
    "SharedPDFExecutor",
    "ClaimPlan", "ClaimAnnotation", "prepare_claims",
    "AtomicClaim", "ClaimGroup", "EvidenceLink", "EvidenceScope", "FactValue",
    "TableCell", "TableLayout",
    "SourceFact", "TableRelation", "TableEvidence", "ClaimDecision", "GroupDecision", "ClaimVerificationResult",
    "CitationEngine", "CitationRecord", "Source", "Segment", "Document", "DocumentFingerprint",
    "VerificationResult", "CoverageUnit", "AuditEntry", "StreamCleaner",
    "clean_answer", "generation_instructions", "parse_records", "CitationError",
    "VerificationTimeout", "CapacityExceeded",
    "InvalidInput", "MissingPDFDependency", "VerificationCancelled",
]
