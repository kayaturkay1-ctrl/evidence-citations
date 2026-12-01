"""Bounded proposal recovery within caller-authorized source text.

A repaired quote is an actual contiguous source slice. Lexical recovery proposes
locations only; it is not entailment and never creates a verified claim by itself.
All proposals still go through the existing PDF, value, context and graph checks.
"""
from dataclasses import asdict, replace
from itertools import product
import re
import unicodedata

from .models import CitationRecord
from .errors import InvalidInput
from .protocol import _record_text_size
from .limits import MAX_RECORD_TEXT_CHARS
from ._linguistics import is_sentence_boundary
from ._context import context_guard

_MAX_CHECKS = 30_000
_MAX_WINDOW = 2400
_YEAR_RANGE = re.compile(r'(?:19|20|21)\d{2}\s*[-–—/]\s*(?:19|20|21)\d{2}')


def repair_anchor_prefixes(core, records, visible, unit_spans, annotations, control, diagnostics):
    """Repair only Turkish document-framing number, never claim content.

    The suffix must be identical, unique, and a complete visible unit. Explicit
    occurrence/support/annotation constraints are never rewritten. Both records
    are retained in diagnostics; the visible answer and source are untouched.
    """
    prefix = re.compile(r'^(?:belgede|belgelerde)\s+', re.I)
    def tail(text):
        match = prefix.match(text)
        return core['citation_surface_index'](text[match.end():])[0] if match else None
    candidates = {}
    for text, start, end, occurrence in unit_spans:
        key = tail(text)
        if key is not None and start is not None:
            candidates.setdefault(key, []).append(visible[start:end])
    amended = []
    repairs = diagnostics.setdefault('record_repairs', [])
    retained_chars = sum(_record_text_size(record) for record in records)
    for record in records:
        control.check()
        matches = candidates.get(tail(record.answer), [])
        if (not record.supports and not record.table_row and record.occurrence is None
                and record.record_id not in annotations and len(matches) == 1
                and not core['citation_literal_span'](visible, record.answer)
                and matches[0] != record.answer):
            replacement = replace(record, answer=matches[0])
            growth = _record_text_size(replacement) - _record_text_size(record)
            if retained_chars + growth > MAX_RECORD_TEXT_CHARS:
                diagnostics['recovery_budget_exhausted'] = True
                amended.append(record)
                continue
            retained_chars += growth
            repairs.append(dict(record_id=record.record_id, reason='document_prefix_anchor_recovered',
                                original=asdict(record), replacement=asdict(replacement)))
            record = replacement
        amended.append(record)
    return amended


def _segments(source):
    if source.segments:
        return [(segment.page, segment.text) for segment in source.segments]
    return [(None, source.passage)]


def _index(core, text):
    return core['citation_surface_index'](text)


def _ranges(core, indexed, text):
    surface, offsets = indexed
    return [(offsets[a], offsets[b-1]+1)
            for a,b in core['citation_surface_occurrences'](surface, text)]


def _line_bounds(raw, start, end):
    left = raw.rfind('\n', 0, start)+1
    right = raw.find('\n', end)
    return left, len(raw) if right < 0 else right


def _boundary_windows(core, raw, indexed, quote):
    """Recover clipped alphabetic edge tokens from the authorized source only.

    Never repair numbers/IDs, delete a token, or fetch text outside this source.
    The replacement is an actual source slice, retained alongside the original
    in record_repairs; ordinary PDF, value and context checks still apply.
    """
    surface, offsets = indexed
    needle = _index(core, quote)[0]
    if len(needle) < 40 or len(needle.split()) < 6:
        return []
    def letter(char):
        return char.isalpha() or unicodedata.category(char).startswith('M')
    def word(token):
        return bool(token) and all(letter(char) for char in token)
    windows, cursor, hits = set(), 0, 0
    while (start := surface.find(needle, cursor)) >= 0:
        cursor, hits = start + 1, hits + 1
        if hits > 8:
            return []
        end = start + len(needle)
        left, right = start, end
        if left and letter(surface[left]) and letter(surface[left-1]):
            while left and letter(surface[left-1]):
                left -= 1
        if right < len(surface) and letter(surface[right-1]) and letter(surface[right]):
            while right < len(surface) and letter(surface[right]):
                right += 1
        if (left, right) == (start, end) or start-left > 4 or right-end > 4:
            continue
        # Short fragments and negative prefixes are not spelling repair.
        if left != start and (len(needle.split()[0]) < 6 or
                not word(needle.split()[0]) or
                quote.split()[0].isupper() or
                surface[left:start] in {'un','non','in','im','ir','il','dis','anti','no','not'}):
            continue
        if right != end and (len(needle.split()[-1].rstrip('.!?')) < 6 or
                             not word(needle.split()[-1].rstrip('.!?')) or
                             quote.split()[-1].rstrip('.!?').isupper()):
            continue
        expanded = raw[offsets[left]:offsets[right-1]+1]
        if (len(expanded) <= _MAX_WINDOW and core['citation_literal_span'](raw, expanded) is not None
                and core['citation_value_issue'](quote, expanded) is None):
            windows.add(expanded)
    return sorted(windows)


def _fragment_windows(core, raw, indexed, quote):
    fragments = [s.strip() for s in quote.splitlines() if s.strip()]
    # Only explicit line boundaries qualify. Never permute arbitrary words.
    if not 2 <= len(fragments) <= 8 or len(set(fragments)) != len(fragments):
        return []
    if any(len(s) < 12 or len(s.split()) < 3 for s in fragments):
        return []
    choices, size = [], 1
    for fragment in fragments:
        hits = _ranges(core, indexed, fragment)
        size *= len(hits)
        if not hits or len(hits) > 8 or size > 64:
            return []
        choices.append(hits)
    windows = set()
    for matches in product(*choices):
        ordered = sorted(matches)
        if any(b > c for (_,b),(c,_) in zip(ordered, ordered[1:])):
            continue
        left, right = _line_bounds(raw, ordered[0][0], ordered[-1][1])
        if right-left <= _MAX_WINDOW:
            windows.add(raw[left:right].strip())
    return sorted(windows)


def _sentence_extension(core, record, matches, control):
    """Fill a missing academic-year prefix from the containing sentence.

    Explicit contexts/supports and conflicting values are never widened. This
    is a source-slice proposal; PDF/context and semantic checks still apply.
    """
    if len(matches) != 1:
        return None
    target = core['citation_gorunur_metin'](record.answer)
    if core['citation_value_issue'](target, record.quote) != 'quantity_support_missing':
        return None
    facts = core['citation_quantity_facts'](target)
    if len(facts) != 1 or facts[0]['unit'] != 'academic_year':
        return None
    page, raw, start, end = matches[0]
    if context_guard(raw, start, end)[0] != 'supports':
        return None
    left, right = 0, len(raw)
    for boundary in re.finditer(r'[.!?;][\"\'’”)]*\s+|\n[ \t]*\n|\n(?=[ \t]*(?:[•*#>]|-\s|\d+[.)]\s))', raw):
        control.check()
        if boundary.group()[0] in '.!?' and not is_sentence_boundary(raw, boundary.start()):
            continue
        if boundary.end() <= start:
            left = boundary.end()
        elif boundary.start() >= end or (boundary.start() == end-1 and boundary.group()[0] in '.!?;'):
            right = boundary.start() + (boundary.group()[0] in '.!?;')
            break
        elif start < boundary.start() < end:
            return None  # The original quote already crosses a sentence/block.
    quote = raw[left:right].strip()
    years = [fact for fact in core['citation_quantity_facts'](raw[left:start])
             if fact['unit'] == 'academic_year']
    if len(years) != 1:
        return None
    # The year must immediately qualify this clause, not another person's
    # admission elsewhere in a compound sentence.
    bridge = core['citation_fold'](raw[left+years[0]['end']:start])
    if re.fullmatch(r'\s*(?:(?:akademik|egitim(?:[\s\-–—‐‑]+ogretim)?)\s+yili|academic\s+year)?'
                    r'(?:\s+(?:guz|bahar)\s+(?:donemi|yariyili))?'
                    r'(?:\s+(?:kapsaminda|icin))?\s*,?\s*', bridge) is None:
        return None
    if (quote == record.quote or len(quote) > _MAX_WINDOW or start-left > 400
            or right-end > 400 or core['citation_value_issue'](target, quote)):
        return None
    return replace(record, quote=quote, page=page)


def repair_records(core, records, sources, annotations, control, diagnostics, *, retry_ids=None):
    """Correct source IDs and reordered multi-line quotes, retaining originals."""
    indexed = {}
    checks = diagnostics.get('recovery_checks', 0)
    repairs = list(diagnostics.get('record_repairs', []))
    result = []
    retained_chars = sum(_record_text_size(record) for record in records)
    def source_index(source, number, raw):
        key = source.id, number
        if key not in indexed:
            control.check()
            indexed[key] = _index(core, raw)
            control.check()
        return indexed[key]
    for record in records:
        control.check()
        if retry_ids is not None and record.record_id not in retry_ids:
            result.append(record)
            continue
        source = sources.get(record.source_id)
        if source is None or record.table_row or record.record_id in annotations:
            result.append(record)
            continue
        context = record.context or record.quote
        if retry_ids is None:
            extend = record.context is None and record.supports is None and _YEAR_RANGE.search(record.answer)
            matches = []
            for n, (page, raw) in enumerate(_segments(source)):
                if record.page is not None and page != record.page:
                    continue
                matches.extend((page, raw, start, end) for start, end in
                               _ranges(core, source_index(source, n, raw), context)[:2])
                if matches and (not extend or len(matches) > 1):
                    break
            if matches:
                amended = _sentence_extension(core, record, matches, control) if extend else None
                if amended is not None:
                    growth = _record_text_size(amended) - _record_text_size(record)
                    if retained_chars + growth <= MAX_RECORD_TEXT_CHARS:
                        retained_chars += growth
                        repairs.append({'record_id':record.record_id, 'reason':'same_sentence_value_recovered',
                                        'original':asdict(record), 'replacement':asdict(amended)})
                        record = amended
                    else:
                        diagnostics['recovery_budget_exhausted'] = True
                result.append(record)
                continue
        options = {}
        # Prefer recovery inside the declared parent before considering other parents.
        groups = [[source]]
        if source.document_id is not None:
            groups.append([other for other in sources.values()
                           if other.id != source.id and other.document_id == source.document_id
                           and other.scope == source.scope])
        for group in groups:
            for candidate in group:
                for segment_no, (page, raw) in enumerate(_segments(candidate)):
                    control.check()
                    if record.page is not None and page != record.page:
                        continue
                    checks += 1
                    if checks > _MAX_CHECKS:
                        diagnostics['recovery_budget_exhausted'] = True
                        break
                    index = source_index(candidate, segment_no, raw)
                    contexts = _ranges(core, index, context)
                    if contexts:
                        # A literal chunk match already failed physical proof.
                        # Rebinding that same clipped token cannot repair it.
                        if len(contexts) != 1 or retry_ids is not None:
                            continue
                        # Preserve the model's exact quote and explicit context.
                        windows = [(record.quote, record.context, 'authorized_parent_rebound')]
                    elif record.context is None:
                        windows = [(window, window, 'quote_boundary_recovered')
                                   for window in _boundary_windows(core, raw, index, record.quote)]
                        if not windows:
                            windows = [(window, window, 'contiguous_quote_recovered')
                                       for window in _fragment_windows(core, raw, index, record.quote)]
                    else:
                        windows = []
                    for quote, new_context, reason in windows:
                        key = candidate.document_id, page, quote, new_context
                        options.setdefault(key, (candidate, page, quote, new_context, reason))
                if checks > _MAX_CHECKS:
                    break
            if options or checks > _MAX_CHECKS:
                break
        if len(options) == 1 and checks <= _MAX_CHECKS:
            target, page, quote, new_context, reason = next(iter(options.values()))
            amended = replace(record, source_id=target.id, quote=quote,
                              context=new_context, page=page)
            growth = _record_text_size(amended) - _record_text_size(record)
            if retained_chars + growth > MAX_RECORD_TEXT_CHARS:
                diagnostics['recovery_budget_exhausted'] = True
                result.append(record)
                continue
            retained_chars += growth
            repairs.append({'record_id':record.record_id, 'reason':reason,
                            'original':asdict(record), 'replacement':asdict(amended)})
            result.append(amended)
        else:
            result.append(record)
    diagnostics.update(record_repairs=repairs, recovery_checks=checks)
    return result


_STOP = {'ve','ile','bir','bu','su','the','a','an','and','of','in','at','to','for',
         'is','are','as','le','la','les','de','des','du','et'}


def _token_spans(core, text):
    tokens = []
    for match in re.finditer(r'[^\W_]+', text):
        word = core['citation_fold'](match.group())
        # Strip only the affirmative Turkish copula, not negation, case or names.
        if len(word) > 8 and word.endswith(('dir','dur','tir','tur')):
            word = word[:-3]
        if word not in _STOP:
            tokens.append((word, match.start(), match.end()))
    return tokens


def _tokens(core, text):
    return [word for word, _, _ in _token_spans(core, text)]


def _ordered_match(query, words):
    """Every content token, in order, plus a contiguous three-token phrase."""
    if len(set(query)) < 6:
        return False
    if not (set(tuple(query[i:i+3]) for i in range(len(query)-2)) &
            set(tuple(words[i:i+3]) for i in range(len(words)-2))):
        return False
    cursor, matched = 0, []
    for token in query:
        try:
            cursor = words.index(token, cursor)+1
            matched.append(cursor-1)
        except ValueError:
            return False
    return matched


def lexical_proposals(core, answer, sources, records, control, provenance, diagnostics, unresolved=None):
    """Find omitted citations without treating lexical similarity as support."""
    if unresolved is None:
        from .planning import _Anchors, _unit_spans
        units = [(text, occurrence) for text, start, end, occurrence in
                 _unit_spans(_Anchors(answer), core['citation_units'](answer)) if start is not None]
    else:
        units = [(u['text'], u['occurrence']) for u in unresolved if u.get('end') is not None]
    candidates = []
    for source in sources.values():
        for page, text in _segments(source):
            control.check()
            blocks = [text] if len(text) <= _MAX_WINDOW else re.split(r'\n\s*\n', text)
            for block in blocks:
                if 40 <= len(block.strip()) <= _MAX_WINDOW:
                    raw = block.strip()
                    tokens = _token_spans(core, raw)
                    candidates.append((source, page, raw, tokens, [word for word, _, _ in tokens]))
    added, checks, seen = [], 0, set()
    retained_chars = sum(_record_text_size(row) for row in records)
    occupied = {r.record_id for r in records}
    for unit, occurrence in units:
        control.check()
        # A colon may introduce ordinary prose. Keep every label/context token
        # in the query instead of skipping the whole unit or dropping its label.
        if len(unit) < 40:
            continue
        query = _tokens(core, unit)
        if len(set(query)) < 6:
            continue
        for source, page, raw, tokens, words in candidates:
            control.check()
            checks += 1
            if checks > _MAX_CHECKS or len(records)+len(added) >= 256:
                diagnostics['lexical_budget_exhausted'] = True
                break
            match = _ordered_match(query, words)
            if not match:
                continue
            # Skipped words may qualify/refute the matched phrase. Expanding
            # the quote must not move an omitted condition inside its boundary.
            starts = [match[0]] + [b for a, b in zip(match, match[1:]) if b > a+1]
            if any(context_guard(raw, tokens[start][1], tokens[match[-1]][2])[0] != 'supports'
                   for start in starts):
                continue
            left, right = _line_bounds(raw, tokens[match[0]][1], tokens[match[-1]][2])
            # End at a sentence boundary when present; avoid a parent chunk's
            # trailing half-word and retain context around the matched relation.
            terminator = re.search(r'[.!?](?=\s|$)', raw[tokens[match[-1]][2]:])
            if terminator:
                right = tokens[match[-1]][2] + terminator.end()
            quote = raw[left:right].strip()
            if not 4 <= len(quote) <= _MAX_WINDOW or core['citation_value_conflict'](unit, quote):
                continue
            identity = (unit, occurrence, source.id, page, quote)
            if identity in seen:
                continue
            seen.add(identity)
            number = len(added)
            while f'retrieval-{number}' in occupied:
                number += 1
            record_id = f'retrieval-{number}'
            occupied.add(record_id)
            try:
                row = CitationRecord(unit, source.id, quote, context=quote, page=page,
                                     occurrence=occurrence, record_id=record_id)
            except InvalidInput:
                continue
            size = _record_text_size(row)
            if retained_chars + size > MAX_RECORD_TEXT_CHARS:
                diagnostics['lexical_budget_exhausted'] = True
                continue
            retained_chars += size
            added.append(row)
            provenance[record_id] = 'retrieval'
        if checks > _MAX_CHECKS or len(records)+len(added) >= 256:
            break
    diagnostics.update(lexical_candidates=len(added), lexical_checks=checks)
    return added
