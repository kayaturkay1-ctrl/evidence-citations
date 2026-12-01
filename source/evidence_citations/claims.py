"""Explicit, application-owned claim annotations; no automatic semantic parsing.

Scope, fact and table annotations belong to the trusted application boundary.
Model output may reference their IDs; it cannot authorize or redefine them.
Spans use Python character offsets into clean_answer(answer), not UTF-8 bytes.
"""
from dataclasses import asdict, dataclass, field
from datetime import date
import re
from typing import Optional
from .errors import InvalidInput


def _text(value, name, limit=512, *, empty=False):
    if not isinstance(value, str) or len(value) > limit or (not empty and not value.strip()):
        raise InvalidInput(f"Invalid {name}")


def iso_date(value):
    if not isinstance(value, str) or len(value) != 10:
        raise InvalidInput("Dates must use YYYY-MM-DD")
    try:
        if date.fromisoformat(value).isoformat() != value:
            raise ValueError()
    except ValueError as exc:
        raise InvalidInput("Invalid calendar date") from exc
    return value


def _strings(values, name, limit=16):
    if not isinstance(values, (list, tuple)) or len(values) > limit:
        raise InvalidInput(f"Invalid {name}")
    for value in values:
        _text(value, name, 512)
    if len(set(values)) != len(values):
        raise InvalidInput(f"Duplicate {name}")
    return tuple(values)


def _coerce(value, cls):
    if isinstance(value, cls):
        return value
    if not isinstance(value, dict):
        raise InvalidInput(f"Expected {cls.__name__} or dictionary")
    try:
        return cls(**value)
    except TypeError as exc:
        raise InvalidInput(f"Invalid {cls.__name__} fields") from exc


@dataclass(frozen=True)
class EvidenceScope:
    entity: Optional[str] = None
    qualifiers: tuple[str, ...] = ()
    valid_from: Optional[str] = None
    valid_to: Optional[str] = None
    timeless: bool = False
    entity_label: Optional[str] = None

    def __post_init__(self):
        if self.entity is not None:
            _text(self.entity, "scope.entity")
        if self.entity_label is not None:
            _text(self.entity_label, "scope.entity_label")
            if self.entity is None:
                raise InvalidInput("entity_label requires an entity identity")
        object.__setattr__(self, "qualifiers", _strings(self.qualifiers, "scope.qualifiers"))
        for value in (self.valid_from, self.valid_to):
            if value is not None: iso_date(value)
        if self.valid_from and self.valid_to and self.valid_from > self.valid_to:
            raise InvalidInput("Validity interval is reversed")
        if type(self.timeless) is not bool or (self.timeless and (self.valid_from or self.valid_to)):
            raise InvalidInput("timeless cannot be combined with dated validity")


@dataclass(frozen=True)
class FactValue:
    attribute: str
    value: str
    unit: str = ""
    value_type: str = "text"

    def __post_init__(self):
        for name in ("attribute", "value", "unit"):
            _text(getattr(self, name), "fact." + name, empty=name == "unit")
        if self.value_type not in ("text", "number"):
            raise InvalidInput("Fact value_type must be text or number")
        if self.value_type == "number" and not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", self.value):
            raise InvalidInput("Number facts require an ungrouped decimal string")


@dataclass(frozen=True)
class TableRelation:
    row: str
    column: str
    value: str
    unit: str = ""
    footnotes: tuple[str, ...] = ()
    column_groups: tuple[str, ...] = ()

    def __post_init__(self):
        for name in ("row", "column", "value", "unit"):
            _text(getattr(self, name), "table." + name, empty=name == "unit")
        object.__setattr__(self, "footnotes", _strings(self.footnotes, "table.footnotes"))
        object.__setattr__(self, "column_groups", _strings(self.column_groups, "table.column_groups"))


@dataclass(frozen=True)
class SourceFact:
    id: str
    quote: str
    fact: FactValue
    scope: EvidenceScope = field(default_factory=EvidenceScope)

    def __post_init__(self):
        _text(self.id, "fact.id", 128)
        _text(self.quote, "fact.quote", 2400)
        object.__setattr__(self, "fact", _coerce(self.fact, FactValue))
        object.__setattr__(self, "scope", _coerce(self.scope, EvidenceScope))


def _region(region):
    if not isinstance(region,(tuple,list)) or len(region)!=4 or not all(type(v) in (int,float) for v in region):
        raise InvalidInput("Region must be four normalized coordinates")
    x0,y0,x1,y1=region
    if not (0<=x0<x1<=1 and 0<=y0<y1<=1):
        raise InvalidInput("Region must be inside the page")
    return tuple(region)


@dataclass(frozen=True)
class TableCell:
    """An application-authorized cell box and optional ordered text fragments."""
    page: int
    region: tuple[float, float, float, float]
    parts: tuple[str, ...] = ()

    def __post_init__(self):
        if type(self.page) is not int or self.page<1:
            raise InvalidInput("TableCell.page must be positive")
        object.__setattr__(self,'region',_region(self.region))
        object.__setattr__(self,'parts',_strings(self.parts,'cell.parts'))


@dataclass(frozen=True)
class TableLayout:
    row: TableCell
    column: TableCell
    value: TableCell
    column_groups: tuple[TableCell, ...] = ()
    footnotes: tuple[TableCell, ...] = ()
    continuations: tuple[TableCell, ...] = ()
    continuation_label: str = ""

    def __post_init__(self):
        for name in ('row','column','value'):
            object.__setattr__(self,name,_coerce(getattr(self,name),TableCell))
        for name in ('column_groups','footnotes','continuations'):
            values=getattr(self,name)
            if not isinstance(values,(tuple,list)) or len(values)>16:
                raise InvalidInput("Layout cell lists allow at most 16 entries")
            object.__setattr__(self,name,tuple(_coerce(value,TableCell) for value in values))
        _text(self.continuation_label,'continuation_label',empty=not self.continuations)
        pages=[c.page for c in self.continuations]
        if len(set(pages))!=len(pages):
            raise InvalidInput("Only one continuation region per page")

    def cells(self):
        return (self.row,self.column,self.value)+self.column_groups+self.footnotes+self.continuations


@dataclass(frozen=True)
class TableEvidence:
    id: str
    relation: TableRelation
    page: int
    region: tuple[float, float, float, float]
    scope: EvidenceScope = field(default_factory=EvidenceScope)
    layout: Optional[TableLayout] = None

    def __post_init__(self):
        _text(self.id, "table.id", 128)
        if type(self.page) is not int or self.page < 1:
            raise InvalidInput("Table page must be a positive integer")
        if not isinstance(self.region, (list, tuple)) or len(self.region) != 4 or not all(
                type(v) in (int, float) for v in self.region):
            raise InvalidInput("Table region must be four normalized coordinates")
        x0,y0,x1,y1 = self.region
        if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
            raise InvalidInput("Table region must be inside the page")
        object.__setattr__(self, "region", tuple(self.region))
        object.__setattr__(self, "relation", _coerce(self.relation, TableRelation))
        object.__setattr__(self, "scope", _coerce(self.scope, EvidenceScope))
        if self.layout is not None:
            layout=_coerce(self.layout,TableLayout)
            object.__setattr__(self,'layout',layout)
            if layout.row.page!=self.page or layout.value.page!=self.page:
                raise InvalidInput("Row and value must be on the evidence page")
            if len(layout.column_groups)!=len(self.relation.column_groups) or len(layout.footnotes)!=len(self.relation.footnotes):
                raise InvalidInput("Layout group/footnote counts must match the relation")


@dataclass(frozen=True)
class AtomicClaim:
    id: str
    text: str
    start: int
    end: int
    scope: EvidenceScope = field(default_factory=EvidenceScope)
    fact: Optional[FactValue] = None
    table: Optional[TableRelation] = None

    def __post_init__(self):
        _text(self.id, "claim.id", 128)
        _text(self.text, "claim.text", 6000)
        if type(self.start) is not int or type(self.end) is not int or not 0 <= self.start < self.end:
            raise InvalidInput("Claim span must be a non-empty character interval")
        object.__setattr__(self, "scope", _coerce(self.scope, EvidenceScope))
        if self.fact is not None: object.__setattr__(self, "fact", _coerce(self.fact, FactValue))
        if self.table is not None: object.__setattr__(self, "table", _coerce(self.table, TableRelation))
        if self.fact is not None and self.table is not None:
            raise InvalidInput("Use fact or table on one atomic claim")


@dataclass(frozen=True)
class EvidenceLink:
    claim_id: str
    record_id: str
    fact_id: Optional[str] = None
    table_id: Optional[str] = None

    def __post_init__(self):
        for name in ("claim_id", "record_id", "fact_id", "table_id"):
            value = getattr(self, name)
            if value is not None: _text(value, "link." + name, 128)
        if self.claim_id is None or self.record_id is None or (self.fact_id and self.table_id):
            raise InvalidInput("Invalid evidence link")


@dataclass(frozen=True)
class ClaimGroup:
    id: str
    members: tuple[str, ...]
    operator: str = "all"
    start: Optional[int] = None
    end: Optional[int] = None

    def __post_init__(self):
        _text(self.id, "group.id", 128)
        object.__setattr__(self, "members", _strings(self.members, "group.members", 256))
        if not self.members or self.operator not in ("all", "any"):
            raise InvalidInput("Group requires members and all/any operator")
        if (self.start is None) != (self.end is None):
            raise InvalidInput("Group spans require both start and end")
        if self.start is not None and (type(self.start) is not int or type(self.end) is not int or not 0 <= self.start < self.end):
            raise InvalidInput("Invalid group span")


@dataclass
class ClaimDecision:
    claim_id: str
    verdict: str
    supporting_records: list[str] = field(default_factory=list)
    contradicting_records: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)


@dataclass
class GroupDecision:
    group_id: str
    verdict: str
    members: list[str]
    operator: str


@dataclass
class ClaimVerificationResult:
    answer: str
    mode: str
    claims: list[ClaimDecision]
    groups: list[GroupDecision]
    evidence: object
    citations: list[dict] = field(default_factory=list)
    coverage: list[dict] = field(default_factory=list)
    decision_id: str = ""
    diagnostics: dict = field(default_factory=dict)

    def to_dict(self):
        return asdict(self)
