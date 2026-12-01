"""Prepare explicit claim spans and links from existing citation records.

This module handles text positions and identifiers. It never infers an entity,
validity interval, factual truth or logical conjunction from natural language.
"""
from dataclasses import asdict, dataclass, field, replace
import re
from typing import Optional
from . import _legacy
from .claims import (AtomicClaim, ClaimGroup, EvidenceLink, EvidenceScope, FactValue,
                     TableRelation, _coerce)
from .errors import InvalidInput
from .protocol import clean_answer, parse_records


@dataclass(frozen=True)
class ClaimAnnotation:
    scope: EvidenceScope = field(default_factory=EvidenceScope)
    fact: Optional[FactValue] = None
    table: Optional[TableRelation] = None
    fact_id: Optional[str] = None
    table_id: Optional[str] = None

    def __post_init__(self):
        object.__setattr__(self, 'scope', _coerce(self.scope, EvidenceScope))
        if self.fact is not None: object.__setattr__(self, 'fact', _coerce(self.fact, FactValue))
        if self.table is not None: object.__setattr__(self, 'table', _coerce(self.table, TableRelation))
        EvidenceLink('validation', 'validation', self.fact_id, self.table_id)
        if (self.fact is None) != (self.fact_id is None) or (self.table is None) != (self.table_id is None):
            raise InvalidInput('Annotations pair fact/fact_id or table/table_id')
        if self.fact is not None and self.table is not None:
            raise InvalidInput('Use a fact or a table annotation, not both')


@dataclass(frozen=True)
class ClaimPlan:
    answer: str
    citations: tuple
    claims: tuple[AtomicClaim, ...]
    links: tuple[EvidenceLink, ...]
    groups: tuple[ClaimGroup, ...] = ()

    def with_group(self, group_id, members=None, *, operator='all', span=None):
        if span is not None and (not isinstance(span, (tuple,list)) or len(span) != 2):
            raise InvalidInput('span must be a start/end pair')
        group = ClaimGroup(group_id, tuple(c.id for c in self.claims) if members is None else members,
                           operator, *(span or (None,None)))
        if group.id in {c.id for c in self.claims} | {g.id for g in self.groups}:
            raise InvalidInput('Duplicate claim/group ID')
        return replace(self, groups=self.groups+(group,))

    def kwargs(self):
        return dict(answer=self.answer, citations=list(self.citations), claims=list(self.claims),
                    links=list(self.links), groups=list(self.groups))

    def verify(self, engine, *, sources, **options):
        return engine.verify_claims(**self.kwargs(), sources=sources, **options)

    async def averify(self, engine, *, sources, **options):
        return await engine.averify_claims(**self.kwargs(), sources=sources, **options)

    def to_dict(self):
        return asdict(self)


def _projection(text):
    from ._markdown import projection
    return projection(text)


class _Anchors:
    def __init__(self, answer):
        self.answer = answer
        self.projection = _projection(answer)
        self.surface, self.positions = _legacy.citation_surface_index(self.projection)
        self.cache = {}
        self.links = list(re.finditer(r"\[([^\]\n]+)\]\([^\)\n]+\)",answer))

    def matches(self, text):
        needle = _legacy.citation_gorunur_metin(text).strip()
        if needle not in self.cache:
            occurrences = _legacy.citation_surface_occurrences(self.surface, needle)
            spans=[]
            for a,b in occurrences:
                start,end=self.positions[a],self.positions[b-1]+1
                # Include adjacent zero-width delimiters so claim slices retain
                # balanced emphasis/link markup and original answer offsets.
                while start and self.projection[start-1] == '\u200b':
                    start -= 1
                while end < len(self.projection) and self.projection[end] == '\u200b':
                    end += 1
                for link in self.links:
                    if start==link.start(1) and end>=link.end(1):
                        start=link.start()
                        if end==link.end(1): end=link.end()
                spans.append((start,end))
            self.cache[needle]=spans
        return self.cache[needle]

    def locate(self, text, occurrence=None):
        matches = self.matches(text)
        if not matches: raise InvalidInput('claim_text_not_found')
        if occurrence is None:
            if len(matches) != 1: raise InvalidInput('claim_text_ambiguous: provide occurrence')
            return matches[0]
        if occurrence > len(matches): raise InvalidInput('claim_occurrence_missing')
        return matches[occurrence-1]


def _unit_spans(anchors, texts):
    """Locate ordered answer units, including normalized spelling variants.

    Occurrence numbers refer to the complete answer, not to a counter of raw
    strings. Earlier substring matches and case variants must not move a later
    unit back to the first occurrence.
    """
    cursor, rows = 0, []
    for text in texts:
        found = next(((a, b, i) for i, (a, b) in enumerate(anchors.matches(text), 1)
                      if a >= cursor), None)
        if found is None:
            rows.append((text, None, None, None))
        else:
            start, end, occurrence = found
            rows.append((text, start, end, occurrence))
            cursor = end
    return rows


def prepare_claims(answer, citations, *, annotations=None):
    """Build a reviewable plan without hand-written offsets or link identifiers.

    Repeated answer text still requires record.occurrence. Only identical spans
    and identical application annotations merge into one atomic claim. A compound
    answer is not automatically split into semantic atoms; use supports records.
    """
    if not isinstance(answer,str) or len(answer)>500_000:
        raise InvalidInput('Answer must be a string of at most 500000 characters')
    visible = clean_answer(answer)
    records = parse_records(citations)
    annotations = _annotations(annotations, records)
    return _build_plan(visible, records, annotations, _Anchors(visible))


def _annotations(annotations, records):
    if annotations is None: annotations = {}
    if not isinstance(annotations,dict) or set(annotations)-{r.record_id for r in records}:
        raise InvalidInput('annotations must map known record IDs to ClaimAnnotation')
    return {key:_coerce(value,ClaimAnnotation) for key,value in annotations.items()}


def _record_span(anchors, record):
    visible = anchors.answer
    if record.table_row is not None:
        offset, rows = 0, []
        expected = [_legacy.citation_surface_index(cell)[0] for cell in record.table_row]
        for line in visible.splitlines(keepends=True):
            cells = _legacy.citation_table_cells(line)
            if cells and [_legacy.citation_surface_index(cell)[0] for cell in cells] == expected:
                separators = [m.start() for m in re.finditer(r'(?<!\\)\|',line)]
                if not line.lstrip().startswith('|') or len(separators)<len(cells)+1:
                    raise InvalidInput('Explicit table plans require outer Markdown pipes')
                left,right = offset+separators[-2]+1,offset+separators[-1]
                rows += [(a,b) for a,b in anchors.matches(record.answer) if left<=a<b<=right]
            offset+=len(line)
        if len(rows)!=1: raise InvalidInput('claim_table_row_not_unique')
        start,end = rows[0]
    else:
        start,end = anchors.locate(record.answer,record.occurrence)
    if record.supports is not None:
        parts = [(a,b) for a,b in anchors.matches(record.supports) if start<=a<b<=end]
        if len(parts)!=1: raise InvalidInput('supported_span_ambiguous_or_missing')
        start,end = parts[0]
    return start,end


def _build_plan(visible, records, annotations, anchors):
    claims, links, seen = [], [], {}
    for record in records:
        start,end = _record_span(anchors, record)
        annotation = annotations.get(record.record_id,ClaimAnnotation())
        key = (start,end)
        if key in seen:
            claim = seen[key]
            if (claim.scope,claim.fact,claim.table)!=(annotation.scope,annotation.fact,annotation.table):
                raise InvalidInput('Conflicting annotations for the same answer span')
        else:
            claim = AtomicClaim(f'claim-{start}-{end}', visible[start:end],start,end,
                                annotation.scope,annotation.fact,annotation.table)
            claims.append(claim);seen[key]=claim
        links.append(EvidenceLink(claim.id,record.record_id,annotation.fact_id,annotation.table_id))
    return ClaimPlan(visible,tuple(records),tuple(claims),tuple(links))
