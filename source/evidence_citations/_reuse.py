"""Reuse authored evidence for identical, unqualified answer occurrences only.

This performs no translation or similarity search. The original source/quote
remain proposals and pass the complete verifier again at the new occurrence.
"""
from bisect import bisect_right
from collections import defaultdict
from dataclasses import replace
import re

from ._context import context_guard
from ._quoted_recovery import list_context
from .limits import MAX_RECORDS, MAX_RECORD_TEXT_CHARS
from .errors import InvalidInput
from .planning import _Anchors, _record_span
from .protocol import _record_text_size


def _context_boundaries(answer):
    """Treat Markdown headings and isolated emphasis labels as scope barriers."""
    lines = answer.splitlines(keepends=True)
    boundaries, offset = [], 0
    for index, raw in enumerate(lines):
        text = raw.strip()
        underlined = (index + 1 < len(lines) and text and
                      re.fullmatch(r' {0,3}(?:=+|-+)\s*', lines[index + 1]))
        emphasized = re.fullmatch(r'(?:\*\*[^\n]+\*\*|__[^\n]+__)', text)
        if emphasized:
            label = text[2:-2].strip()
            emphasized = len(label.split()) <= 10 and not re.search(r'[.!?]["”’\')\]]*$', label)
        if re.match(r'^ {0,3}#{1,6}\s+', raw) or underlined or emphasized:
            boundaries.append(offset)
        offset += len(raw)
    return boundaries


def repeated_records(core, answer, unit_spans, records, annotations, control, provenance, diagnostics):
    # Propose before verification: originals and repeats pass one graph together.
    # Most answers have no repeated whole units and stop before anchor indexing.
    keys = defaultdict(list)
    for text, start, end, occurrence in unit_spans:
        control.check()
        if start is not None and len(text.split()) >= 4:
            keys[core['citation_surface_index'](text)[0]].append((text, start, end, occurrence))
    keys = {key:texts for key,texts in keys.items() if len(texts) > 1}
    if not keys:
        return []
    anchors, spans = _Anchors(answer), {}
    for record in records:
        control.check()
        try:
            spans[record.record_id] = _record_span(anchors, record)
        except InvalidInput:
            continue
    units = defaultdict(list)
    for key, rows in keys.items():
        for text, start, end, occurrence in rows:
            if not any(start <= a < b <= end or a <= start < end <= b for a,b in spans.values()):
                units[key].append((text, start, end, occurrence))
    if not units:
        return []
    heading_starts = _context_boundaries(answer)
    def context(start, end):
        left = answer.rfind('\n', 0, start) + 1
        right = answer.find('\n', end)
        line = answer[left:right if right >= 0 else len(answer)]
        if '|' in line or re.match(r'^\s*>', line):
            return None
        index = bisect_right(heading_starts, start) - 1
        return (index, list_context(answer, start),
                context_guard(answer, start, end)[0])
    added, reused, seen = [], [], set()
    occupied = {r.record_id for r in records}
    retained = sum(_record_text_size(r) for r in records)
    next_id = 0
    for record in records:
        control.check()
        if (provenance.get(record.record_id) not in ('model', 'partial') or
                record.record_id not in spans or record.record_id in annotations or record.table_row):
            continue
        text = core['citation_gorunur_metin'](record.supports or record.answer).strip()
        # Pronouns must not acquire a new antecedent when evidence is reused.
        if re.search(r'\b(?:he|she|it|they|him|his|her|their|them|this|that|these|those|'
                     r'o|onun|ona|onu|onlar\w*|bu|bunun|buna|bunu|şu|şunun|şuna|şunu|'
                     r'il|elle|ils|elles|lui|leur|ce|cela)\b', text, re.I):
            continue
        missing = units.get(core['citation_surface_index'](text)[0], ())
        if not missing:
            continue
        start, end = spans[record.record_id]
        source_context = context(start, end)
        if source_context is None or source_context[-1] != 'supports':
            continue
        for text, start, end, occurrence in missing:
            control.check()
            if context(start, end) != source_context:
                continue
            key = (record.source_id, record.quote, record.context, record.page, start, end)
            if key in seen:
                continue
            while f'reused-{next_id}' in occupied:
                next_id += 1
            child = replace(record, answer=text, supports=None, occurrence=occurrence,
                            record_id=f'reused-{next_id}')
            size = _record_text_size(child)
            if len(records) + len(added) >= MAX_RECORDS or retained + size > MAX_RECORD_TEXT_CHARS:
                diagnostics['reuse_budget_exhausted'] = True
                diagnostics['candidate_budget_exhausted'] = True
                diagnostics['reused_records'] = reused
                return added
            retained += size
            occupied.add(child.record_id);seen.add(key)
            provenance[child.record_id] = 'reused'
            added.append(child)
            reused.append({'record_id':child.record_id, 'original_record_id':record.record_id,
                           'answer_span':[start, end]})
    diagnostics['reused_records'] = reused
    return added
