"""Stable input/output data; dictionaries are accepted at the public boundary."""
from dataclasses import asdict, dataclass, field
from typing import Any, Optional

from .errors import InvalidInput
from .claims import EvidenceScope, SourceFact, TableEvidence, _coerce
from .limits import MAX_PASSAGE_CHARS, MAX_SEGMENT_CHARS, MAX_SEGMENTS, MAX_TABLE_CELL_CHARS


@dataclass(frozen=True)
class Segment:
    text: str
    page: Optional[int] = None

    def __post_init__(self):
        if not isinstance(self.text, str) or len(self.text) > MAX_SEGMENT_CHARS:
            raise InvalidInput("Segment.text must be a string of at most 250000 characters")
        if self.page is not None and (type(self.page) is not int or self.page < 1):
            raise InvalidInput("Page numbers are positive, one-based integers")


@dataclass(frozen=True)
class Source:
    id: str
    parent_id: int
    passage: str
    document_id: Optional[str] = None
    segments: tuple[Segment, ...] = ()
    title: str = ""
    scope: EvidenceScope = field(default_factory=EvidenceScope)
    facts: tuple[SourceFact, ...] = ()
    tables: tuple[TableEvidence, ...] = ()

    def __post_init__(self):
        if not isinstance(self.id, str) or not self.id.strip() or len(self.id) > 512:
            raise InvalidInput("Source.id must contain 1–512 characters")
        if type(self.parent_id) is not int or self.parent_id < 0:
            raise InvalidInput("Source.parent_id must be a non-negative integer")
        if not isinstance(self.passage, str) or len(self.passage) > MAX_PASSAGE_CHARS:
            raise InvalidInput("Source.passage must be a string of at most 1000000 characters")
        if self.document_id is not None and (not isinstance(self.document_id, str) or not self.document_id or len(self.document_id) > 512):
            raise InvalidInput("Source.document_id must contain 1–512 characters or be None")
        if not isinstance(self.title, str) or len(self.title) > 6000:
            raise InvalidInput("Source.title must be a string of at most 6000 characters")
        if not isinstance(self.segments, (list, tuple)) or len(self.segments) > MAX_SEGMENTS:
            raise InvalidInput("Source.segments must be a list/tuple of at most 4096 segments")
        try:
            segments = tuple(s if isinstance(s, Segment) else Segment(**s) for s in self.segments)
        except TypeError as exc:
            raise InvalidInput("Invalid Source.segments fields") from exc
        object.__setattr__(self, "segments", segments)
        object.__setattr__(self, "scope", _coerce(self.scope, EvidenceScope))
        for name, cls in (("facts", SourceFact), ("tables", TableEvidence)):
            items = getattr(self, name)
            if not isinstance(items, (tuple, list)) or len(items) > 256:
                raise InvalidInput(f"Source.{name} must contain at most 256 entries")
            items = tuple(_coerce(item, cls) for item in items)
            if len({item.id for item in items}) != len(items):
                raise InvalidInput(f"Duplicate Source.{name} ID")
            object.__setattr__(self, name, items)

    def legacy(self):
        return {"kind": "pdf", "role": "cited", "parent_id": self.parent_id,
                "passage": self.passage, "title": self.title,
                "pages": sorted({s.page for s in self.segments if s.page is not None}),
                "segments": [asdict(s) for s in self.segments]}


@dataclass(frozen=True)
class CitationRecord:
    answer: str
    source_id: str
    quote: str
    supports: Optional[str] = None
    occurrence: Optional[int] = None
    context: Optional[str] = None
    table_row: Optional[tuple[str, ...]] = None
    page: Optional[int] = None
    record_id: Optional[str] = None

    def __post_init__(self):
        for name, low, high in (("answer", 2, 6000), ("quote", 4, 2400), ("source_id", 1, 512)):
            value = getattr(self, name)
            if not isinstance(value, str) or len(value.strip()) < low or len(value) > high:
                raise InvalidInput(f"CitationRecord.{name} must contain {low}–{high} characters")
        for name in ("occurrence", "page"):
            value = getattr(self, name)
            if value is not None and (type(value) is not int or value < 1):
                raise InvalidInput(f"CitationRecord.{name} must be a positive integer")
        for name, limit in (("supports", 6000), ("context", 12000)):
            value = getattr(self, name)
            if value is not None and (not isinstance(value, str) or not value.strip() or len(value) > limit):
                raise InvalidInput(f"Invalid CitationRecord.{name}")
        if self.table_row is not None:
            if not isinstance(self.table_row, (tuple, list)) or not 2 <= len(self.table_row) <= 30 or not all(isinstance(s, str) for s in self.table_row):
                raise InvalidInput("table_row must contain 2–30 string cells")
            if any(len(cell) > MAX_TABLE_CELL_CHARS for cell in self.table_row):
                raise InvalidInput("table_row cells must not exceed 6000 characters")
            object.__setattr__(self, "table_row", tuple(self.table_row))
        if self.record_id is not None and (not isinstance(self.record_id, str) or
                not self.record_id.strip() or len(self.record_id) > 128):
            raise InvalidInput("CitationRecord.record_id must contain 1–128 characters or be None")

    def legacy(self, parent_id):
        row = asdict(self)
        row.pop("source_id")
        row["parent_id"] = parent_id
        if row["table_row"] is not None:
            row["table_row"] = list(row["table_row"])
        return {key: value for key, value in row.items() if value is not None}


@dataclass(frozen=True)
class DocumentFingerprint:
    """Filesystem identity/change metadata; not a replacement for a content hash."""
    device: int
    inode: int
    size: int
    mtime_ns: int
    ctime_ns: int


@dataclass(frozen=True)
class Document:
    id: str
    path: str
    sha256: str
    version: Optional[str]
    pages: int
    signature: tuple[str, int, int]
    fingerprint: Optional[DocumentFingerprint] = None


@dataclass
class AuditEntry:
    record_index: int
    source_id: str
    accepted: bool
    reasons: list[str] = field(default_factory=list)
    record_id: Optional[str] = None
    location_verified: bool = False
    support_verdict: str = "unknown"
    support_basis: str = "not_evaluated"
    support_details: dict[str, Any] = field(default_factory=dict)


@dataclass
class CoverageUnit:
    text: str
    status: str
    source_ids: list[str] = field(default_factory=list)


@dataclass
class VerificationResult:
    answer: str
    mode: str
    citations: list[dict[str, Any]] = field(default_factory=list)
    audit: list[AuditEntry] = field(default_factory=list)
    coverage: list[CoverageUnit] = field(default_factory=list)
    diagnostics: dict[str, Any] = field(default_factory=dict)

    @property
    def coverage_counts(self):
        return {name: sum(unit.status == name for unit in self.coverage)
                for name in ("verified", "partially_supported", "unsupported")}

    def to_dict(self):
        result = asdict(self)
        result["coverage_counts"] = self.coverage_counts
        return result
