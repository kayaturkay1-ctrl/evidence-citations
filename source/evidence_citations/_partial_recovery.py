"""Retain compatible money clauses from an authored compound citation.

These are location proposals, not inferred entailment. The original rejected
record remains in the audit. Quotes, parents, pages and qualifiers are unchanged;
each proposal still passes the ordinary authorization, PDF and semantic checks.
"""
from dataclasses import replace
import re

from ._context import context_guard
from .limits import MAX_RECORDS, MAX_RECORD_TEXT_CHARS
from .protocol import _record_text_size
from ._linguistics import sentences
from ._physical_relations import parse_statement

_CURRENCY = {'EUR', 'USD', 'TRY', 'GBP'}
_SPLIT = re.compile(r';|(?<!\d),(?!\d)|\b(?:ve|and|et)\b', re.I)
_MONEY = re.compile(r'[€$₺£]|\b(?:eur|euros?|avro|usd|dollars?|dolar|try|tl|lira|gbp|pounds?|sterlin)\b',re.I)
# Do not sever a shared condition, negation, comparison or alternative. A caller
# can supply explicit supports for such statements instead of relying on repair.
_DEPENDENT = re.compile(
    r'\b(?:if|unless|except|only|not|never|no|without|or|before|after|'
    r'provided|subject to|at least|at most|up to|minimum|maximum|false|incorrect|hypothetical|'
    r'eger|sadece|yalnizca|degil(?:dir)?|yok(?:tur)?|haric|veya|yahut|'
    r'kosuluyla|sartiyla|once|sonra|en az|en fazla|yanlis|varsayim|'
    r'si|sauf|uniquement|seulement|pas|sans|ou|avant|apres|faux)\b')


def money_clauses(core, answer):
    """Cheap shape check shared with inline metadata normalization."""
    if not _MONEY.search(answer) or not _SPLIT.search(answer):
        return []
    text = core['citation_gorunur_metin'](answer)
    parts = []
    for sentence in sentences(text):
        # A prose list in the next sentence is not a continuation of a price.
        if _MONEY.search(sentence):
            parts.extend(part.strip() for part in _SPLIT.split(sentence) if part.strip())
        else:
            parts.append(sentence)
    return parts if 2 <= len(parts) <= 12 and len(set(parts)) == len(parts) else []


def partial_records(core, records, sources, annotations, control, provenance, diagnostics):
    """Split only value-conflicting, unannotated authored money enumerations."""
    added, repairs = [], []
    occupied = {r.record_id for r in records}
    annotated_answers = {r.answer for r in records if r.record_id in annotations}
    seen = {(r.answer,r.supports,r.source_id,r.quote,r.context,r.page,r.occurrence) for r in records}
    retained = sum(_record_text_size(r) for r in records)
    next_id = 0
    for record in records:
        control.check()
        if (record.supports or record.table_row or record.answer in annotated_answers
                or record.source_id not in sources or provenance[record.record_id] != 'model'):
            continue
        # Row, column and value belong to one bounded relation. Commas in its
        # labels are not independent monetary assertions to salvage separately.
        if parse_statement(record.answer) is not None:
            continue
        parts = money_clauses(core,record.answer)
        if not parts:
            continue
        answer = core['citation_gorunur_metin'](record.answer)
        if (core['citation_value_issue'](answer,record.quote) not in
                ('value_or_condition_conflict', 'period_support_missing', 'quantity_support_missing')
                or _DEPENDENT.search(core['citation_fold'](answer))):
            continue
        candidates, remaining = [], []
        full_sentences = set(sentences(answer))
        for part in parts:
            control.check()
            facts = core['citation_quantity_facts'](part)
            # Every fragment must carry its own typed amount and label; bare
            # numbers/units and fragments of a parenthesized list are not claims.
            complete = (len(part) >= 10 and facts and all(f['unit'] in _CURRENCY for f in facts)
                        and re.search(r'[^\W\d_]{3,}',part)
                        and all(part.count(a)==part.count(b) for a,b in [('(',')'),('[',']')]))
            # An intact sentence already belongs to the authored multi-sentence
            # record. Retain that proposal, never fragments of its noun list.
            if not facts and part in full_sentences and len(part.split()) >= 4:
                complete = True
            start = answer.find(part)
            context_ok = context_guard(answer,start,start+len(part))[0] == 'supports'
            if complete and context_ok and core['citation_value_issue'](part,record.quote) is None:
                candidates.append(part)
            else:
                remaining.append(part)
        # A mixed enumeration is the only repair target. Never discard all its
        # subjects/conditions and reinterpret an entire rejected record as valid.
        if not candidates or not remaining:
            continue
        children = []
        for index,part in enumerate(candidates):
            key = (record.answer,part,record.source_id,record.quote,record.context,record.page,record.occurrence)
            if key in seen:
                continue
            while f'partial-{next_id}' in occupied:
                next_id += 1
            record_id = f'partial-{next_id}'
            next_id += 1
            child = replace(record,supports=part,record_id=record_id)
            size = _record_text_size(child)
            if len(records)+len(added) >= MAX_RECORDS or retained+size > MAX_RECORD_TEXT_CHARS:
                diagnostics['candidate_budget_exhausted'] = True
                diagnostics['partial_recovery_budget_exhausted'] = True
                remaining.extend(candidates[index:])
                break
            retained += size
            occupied.add(record_id);seen.add(key)
            provenance[record_id] = 'partial'
            added.append(child);children.append(record_id)
        if children:
            repairs.append(dict(original_record_id=record.record_id,derived_record_ids=children,
                                remaining_parts=remaining))
    diagnostics['partial_record_recovery'] = repairs
    return added
