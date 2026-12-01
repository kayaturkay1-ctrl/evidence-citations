"""Bounded literal quoted-text recovery inside caller-authorized sources.

No embeddings, vector index, similarity scores or external provider callbacks.
A quoted phrase only proposes a source window; normal PDF/claim checks still run.
"""
from dataclasses import dataclass
import re

from .errors import InvalidInput
from .models import CitationRecord
from ._candidate_filter import _parts
from .protocol import _record_text_size
from .limits import MAX_RECORD_TEXT_CHARS


@dataclass(frozen=True)
class _Query:
    text: str
    answer: str
    occurrence: int
    supports: str | None = None


@dataclass(frozen=True)
class _Candidate:
    query_index: int
    source_id: str
    quote: str
    page: int | None = None


def _window(raw, start, end, limit=1800):
    """A contiguous paragraph/line window, with surrounding conditions intact."""
    left = raw.rfind('\n\n', 0, start) + 2
    if left == 1:
        left = 0
    right = raw.find('\n\n', end)
    if right < 0:
        right = len(raw)
    if right-left > limit:
        left = max(left, raw.rfind('\n', max(left, start-240), start)+1)
        stop = min(right, left+limit)
        boundary = raw.rfind('\n', end, stop)
        right = boundary if boundary >= end else stop
    return raw[left:right].strip() if left <= start < end <= right else ''


def list_context(answer, start):
    """Retain an introduction within its Markdown list scope only.

    A bulleted parent must be less indented than its children. A plain
    introduction may introduce a same-indent list. Unrelated prose and
    sibling parent items cannot inherit a previous nested list's predicate.
    """
    line_start = answer.rfind('\n', 0, start)+1
    if not line_start:
        return ''
    line_end = answer.find('\n', line_start)
    current = answer[line_start:line_end if line_end >= 0 else len(answer)]
    marker = re.match(r'^([ \t]*)(?:[-*+•]|\d+[.)])\s+', current)
    if marker is None:
        return ''
    indent = len(marker[1].expandtabs(4))
    for raw in reversed(answer[:line_start].splitlines()[-16:]):
        text = raw.strip()
        if not text:
            continue
        parent = re.match(r'^([ \t]*)(?:[-*+•]|\d+[.)])\s+', raw)
        parent_indent = len((parent[1] if parent else raw[:len(raw)-len(raw.lstrip())]).expandtabs(4))
        if parent:
            if parent_indent < indent:
                return text if text.endswith(':') and len(text) <= 300 else ''
            continue
        if parent_indent > indent:
            continue
        if text.endswith(':') and len(text) <= 300:
            return text
        if text.startswith('#') or re.search(r'[.!?]$', text):
            break
    return ''


def quoted_proposals(core, answer, sources, records, unresolved, control, provenance, diagnostics):
    """Only unique literal quoted phrases can propose authorized source windows."""
    queries = []
    for unit in unresolved:
        control.check()
        if unit.get('start') is None:
            continue
        text = unit['text']
        occurrence = unit['occurrence']
        for part in dict.fromkeys([text, *_parts(core, text)]):
            if part != text and len(part) < 12:
                continue
            queries.append(_Query(part, text, max(1, occurrence), part if part != text else None))
    if len(queries) > 64:
        diagnostics['quoted_anchor_budget_exhausted'] = True
        queries = queries[:64]
    candidates, checks, indexed = [], 0, {}
    for i, query in enumerate(queries):
        for match in re.finditer(r'[“"]([^“”"\n]{8,120})[”"]', query.text):
            anchor = match.group(1)
            if len(anchor.split()) < 2:
                continue
            anchor_candidates = []
            for source in sources.values():
                for number, (page, raw) in enumerate([(s.page,s.text) for s in source.segments] or [(None,source.passage)]):
                    control.check()
                    checks += 1
                    if checks > 4096:
                        diagnostics['quoted_anchor_budget_exhausted'] = True
                        break
                    key = source.id, number
                    if key not in indexed:
                        indexed[key] = core['citation_surface_index'](raw)
                    surface, offsets = indexed[key]
                    hits = core['citation_surface_occurrences'](surface, anchor)
                    if len(hits) == 1:
                        a,b = hits[0]
                        quote = _window(raw, offsets[a], offsets[b-1]+1)
                        if quote:
                            anchor_candidates.append(_Candidate(i, source.id, quote, page))
                if checks > 4096:
                    break
            locations = {(sources[c.source_id].document_id, c.page if c.page is not None else c.source_id)
                         for c in anchor_candidates}
            if len(locations) == 1 and anchor_candidates:
                candidates.append(max(anchor_candidates, key=lambda c: len(c.quote)))
            if checks > 4096:
                break
        if checks > 4096:
            break
    added, dropped = [], 0
    retained_chars = sum(_record_text_size(row) for row in records)
    seen = {(r.answer,r.supports,r.occurrence or 1,r.source_id,r.page,r.quote) for r in records}
    occupied = {r.record_id for r in records}
    for row in candidates:
        control.check()
        source = sources[row.source_id]
        query = queries[row.query_index]
        segments = [(s.page,s.text) for s in source.segments] or [(None,source.passage)]
        if not any((row.page is None or page == row.page) and core['citation_literal_span'](raw,row.quote)
                   for page,raw in segments):
            dropped += 1
            continue
        key = (query.answer,query.supports,query.occurrence,source.id,row.page,row.quote)
        if key in seen:
            continue
        seen.add(key)
        if len(records)+len(added) >= 256:
            diagnostics['quoted_anchor_budget_exhausted'] = True
            break
        number = len(added)
        while f'quoted-{number}' in occupied:
            number += 1
        record_id = f'quoted-{number}'
        occupied.add(record_id)
        try:
            record = CitationRecord(query.answer, source.id, row.quote, supports=query.supports,
                page=row.page, context=row.quote, occurrence=query.occurrence, record_id=record_id)
        except InvalidInput:
            dropped += 1
            continue
        size = _record_text_size(record)
        if retained_chars + size > MAX_RECORD_TEXT_CHARS:
            diagnostics['quoted_anchor_budget_exhausted'] = True
            continue
        retained_chars += size
        added.append(record)
        provenance[record_id] = 'retrieval'
    diagnostics.update(quoted_anchor_candidates=len(added), invalid_quoted_anchor_candidates=dropped,
                       quoted_anchor_checks=checks)
    return added
