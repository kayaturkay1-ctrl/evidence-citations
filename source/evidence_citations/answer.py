"""End-to-end answer verification; all evidence decisions stay in the library.

Retrievers supply authorized Sources, never acceptance flags. Model metadata is
an untrusted proposal. Missing metadata can yield bounded exact/field or lexical
proposals, which follow the same physical verification and claim graph as authored
records. Lexical matches alone establish a location, never semantic support.
"""
from collections import Counter, defaultdict, deque
from dataclasses import asdict, dataclass, field, replace
import hashlib
import json
import re
import threading

from .errors import InvalidInput
from .models import CitationRecord, AuditEntry
from .claims import AtomicClaim, ClaimGroup
from .planning import _Anchors, _record_span, _build_plan, _annotations, _unit_spans
from ._markdown import visible_text
from .protocol import clean_answer, parse_records, _unique_keys, _record_text_size
from .limits import MAX_RECORDS, MAX_RECORD_TEXT_CHARS
from ._graph import verify_graph, _aggregate
from ._field_prose import field_claim, scoped_contexts
from ._candidate_filter import _parts, queries, candidate_view, may_support
from ._recovery import repair_records, repair_anchor_prefixes, lexical_proposals
from ._quoted_recovery import quoted_proposals, list_context
from ._partial_recovery import partial_records, money_clauses
from ._reuse import repeated_records
from ._multilingual import complete_quote as complete_multilingual_quote


@dataclass
class AnswerVerificationResult:
    answer: str
    mode: str
    citations: list = field(default_factory=list)
    audit: list = field(default_factory=list)
    coverage: list = field(default_factory=list)
    claims: list = field(default_factory=list)
    groups: list = field(default_factory=list)
    records: list = field(default_factory=list)
    sources: list = field(default_factory=list)
    diagnostics: dict = field(default_factory=dict)
    decision_id: str = ""

    def to_dict(self):
        result = asdict(self)
        result['coverage_counts'] = dict(Counter(unit['status'] for unit in self.coverage if unit['status'] != 'not_applicable'))
        result['non_claim_count'] = sum(unit['status'] == 'not_applicable' for unit in self.coverage)
        counts = Counter(
            'partial' if u.get('partial_location') else 'full'
            for u in self.coverage if u.get('record_ids'))
        result['location_counts'] = {key:counts[key] for key in ('full', 'partial')}
        return result

    def to_replay(self):
        """Return opt-in replay inputs; source passages may contain private data."""
        from copy import deepcopy
        if not hasattr(self, '_replay_input'):
            raise InvalidInput('Call verify_answer(capture_replay=True) to retain replay inputs')
        return deepcopy(self._replay_input)

    def to_markdown(self):
        """Export the original answer and its evaluated evidence, without paths."""
        lines = [self.answer, '', 'Kaynak değerlendirmesi', '']
        for unit in self.coverage:
            status = 'partially_located' if unit.get('partial_location') else unit['status']
            lines.append(f"- {unit['text']} — {status}" + (" · " + unit["reason"] if unit.get("reason") else ""))
            if unit.get('unmatched_parts'):
                lines.append('  Eşleşmeyen bölüm: ' + ' · '.join(unit['unmatched_parts']))
        records = {r['record_id']:r for r in self.records}
        rejected = [row for row in self.audit if not row['accepted'] and row['record_id'] in records]
        if rejected:
            lines.extend(['', 'Kabul edilmeyen kaynak kayıtları', ''])
            for audit in rejected:
                record = records[audit['record_id']]
                lines.extend([f"- Kayıt: {audit['record_id']} · Kaynak: {record['source_id']} · Sayfa: {record.get('page') or '?'}",
                    '  PDF konumu bulundu: ' + ('evet' if audit.get('location_verified') else 'hayır'),
                    '  Neden: ' + ', '.join(audit.get('reasons', [])),
                    '  İfade: ' + (record.get('supports') or record['answer']),
                    '  Önerilen alıntı: ' + json.dumps(record['quote'],ensure_ascii=False)])
        titles = {s['id']: s.get('title') or s['id'] for s in self.sources}
        for index, row in enumerate(self.citations, 1):
            lines.extend(['', f"[{index}] {titles.get(row['source_id'], row['source_id'])} · "
                f"Sayfa {row.get('page', '?')} · {row['support_verdict']}",
                f"İfade: {row.get('supports') or row['answer']}",
                '> ' + str(row['quote']).replace('\n', '\n> ')])
        lines.extend(['', 'Motor sürümü: ' + str(self.diagnostics.get('library_version', '?'))])
        lines.append('Kaynak arama özeti: ' + json.dumps(self.diagnostics.get('funnel', {}), ensure_ascii=False))
        lines.append('Kaynak kayıt durumu: ' + json.dumps(self.diagnostics.get('metadata', {}), ensure_ascii=False))
        if self.diagnostics.get('metadata_errors'):
            reasons = Counter(error['reason'] for error in self.diagnostics['metadata_errors'])
            lines.append('Kaynak kayıt sorunları: ' + json.dumps(dict(reasons), ensure_ascii=False))
        lines.extend(['', 'Karar kimliği: ' + self.decision_id])
        return '\n'.join(lines)


def _metadata(core, raw, explicit, sources):
    errors, records, provenance = [], [], {}
    if explicit is not None:
        records = parse_records(explicit)
        return records, errors, {}, {'status':'explicit' if records else 'empty', 'received':len(records), 'parsed':len(records)}
    marker = '[[PDF_CITATIONS:'
    position = core['citation_protocol_mask'](raw).find(marker)
    if position < 0:
        return [], [{'stage':'metadata', 'reason':'metadata_missing'}], {}, {'status':'missing', 'received':0, 'parsed':0}
    payload = raw[position+len(marker):].lstrip()
    try:
        if len(payload) > 250_000:
            raise InvalidInput('metadata_limit_exceeded')
        data, end = json.JSONDecoder(object_pairs_hook=_unique_keys).raw_decode(payload)
        if not payload[end:].lstrip().startswith(']]') or not isinstance(data, dict):
            raise InvalidInput('metadata_incomplete')
        rows = data.get('citations')
        if not isinstance(rows, list) or len(rows) > 256:
            raise InvalidInput('metadata_invalid_records')
    except (ValueError, RecursionError, InvalidInput):
        return [], [{'stage':'metadata', 'reason':'metadata_invalid_or_incomplete'}], {}, {'status':'invalid', 'received':0, 'parsed':0}
    parents = defaultdict(list)
    for source in sources.values():
        parents[source.parent_id].append(source)
    for index, entry in enumerate(rows):
        record_id = f'model-{index}'
        try:
            if not isinstance(entry, dict):
                raise InvalidInput('invalid_record')
            row = dict(entry)
            row.pop('record_id', None)
            parent = row.pop('parent_id', None)
            if 'source_id' not in row:
                options = parents.get(parent, []) if type(parent) is int else []
                if len(options) != 1:
                    raise InvalidInput('source_not_authorized' if not options else 'parent_ambiguous')
                row['source_id'] = options[0].id
            elif row['source_id'] not in sources:
                raise InvalidInput('source_not_authorized')
            elif parent is not None and parent != sources[row['source_id']].parent_id:
                raise InvalidInput('source_parent_mismatch')
            row['record_id'] = record_id
            # Existing model protocols sometimes omit supports for a compound
            # claim. Infer only a unique, explicit value-bearing clause.
            if not row.get('supports') and not row.get('table_row'):
                answer, quote = row.get('answer'), row.get('quote')
                if isinstance(answer, str) and isinstance(quote, str) and core['citation_value_conflict'](answer, quote):
                    part = None if money_clauses(core,answer) else core['citation_supported_part'](answer, quote)
                    if part:
                        row['supports'] = part
            record = CitationRecord(**row)
            records.append(record)
            provenance[record_id] = 'model'
        except (InvalidInput, TypeError, ValueError) as exc:
            errors.append({'record_id':record_id, 'stage':'metadata',
                           'reason':str(exc)[:200], 'accepted':False})
    status = 'empty' if not rows else 'rejected' if not records else 'partial' if errors else 'valid'
    return records, errors, provenance, {'status':status, 'received':len(rows), 'parsed':len(records)}


def _fallback(core, answer, unit_spans, sources, records, control, provenance, diagnostics, preparation=None):
    if preparation is not None:
        # A stopped warm-up may still finish a calculation. Snapshot its cache
        # and accounting together; concurrent requests never share mutable state.
        with preparation['lock']:
            prepared = dict(preparation, cache=dict(preparation['cache']),
                            lock=threading.Lock(), cancel=control)
    else:
        prepared = core['citation_prepare_context'](control)
    candidates = []
    for source in sources.values():
        control.check()
        for candidate in core['citation_candidates']([source.legacy()], prepared):
            candidates.append((source, candidate))
    # Structural labels cannot gain evidence through candidate screening.
    authored = {core['citation_gorunur_metin'](r.answer).strip() for r in records}
    unit_spans = [(text, start, end, occurrence) for text, start, end, occurrence in unit_spans
                  if start is not None and (text in authored or
                     not _structural_unit(core, text, answer[start:end]))]
    units = [row[0] for row in unit_spans]
    totals = Counter(units)
    seen = {(r.answer, r.supports, r.source_id, r.quote, r.context or r.quote, r.page,
             r.occurrence if r.occurrence is not None else 1 if totals[r.answer] == 1 else None) for r in records}
    indexed = []
    for source, candidate in candidates:
        control.check()
        indexed.append((source, candidate, *candidate_view(core, prepared, candidate)))
    checks, added, screened = 0, [], 0
    retained_chars = sum(_record_text_size(record) for record in records)
    text_budget_exhausted = False
    occupied_ids = {record.record_id for record in records}
    next_id = 0
    def proposals(unit):
        nonlocal screened
        from ._candidate_filter import statement_key
        for part, needle, fields in queries(core, unit, prepared):
            statement = statement_key(needle, prepared)
            for source, candidate, surface, source_fields in indexed:
                control.check()
                screened += 1
                if may_support(needle, fields, surface, source_fields, prepared=prepared, statement=statement):
                    yield part, needle, source, candidate, surface

    # Spend expensive checks across answer occurrences, not all on the first
    # sentence. Repeated citations remain distinct; no source is authorized here.
    pending = deque()
    for unit, start, end, occurrence in unit_spans:
        pending.append((unit, occurrence, proposals(unit)))
    while pending:
        unit, occurrence, candidates_for_unit = pending.popleft()
        try:
            part, needle, source, candidate, surface = next(candidates_for_unit)
        except StopIteration:
            continue
        pending.append((unit, occurrence, candidates_for_unit))
        could_be_exact = bool(needle and needle in surface)
        checks += 1
        if checks > 30_000 or len(records)+len(added) >= 256:
            diagnostics.update(candidate_budget_exhausted=True, candidate_checks=checks-1, screened_candidates=screened)
            return added
        if not 4 <= len(candidate['text']) <= 2400:
            continue
        # A complete short exact claim is a proposal, not accepted
        # evidence, until the same unique physical checks succeed.
        exact = core['citation_literal_span'](candidate['text'], part) if could_be_exact else None
        proof = ({'quote':exact, 'method':'exact'} if exact else
                 core['citation_cached_evidence'](prepared, part, candidate))
        if not proof:
            continue
        # Keep labels/conditions with field values. The PDF verifier
        # calculates the narrower highlight after validating the field.
        quote = proof.get('context') or (candidate['text'] if proof['method'].startswith('field') else proof['quote'])
        supports = part if part != unit else None
        context = proof.get('context') or candidate['text']
        key = (unit, supports, source.id, quote, context, candidate['page'], occurrence)
        if key in seen:
            continue
        seen.add(key)
        while f'fallback-{next_id}' in occupied_ids:
            next_id += 1
        record_id = f'fallback-{next_id}'
        next_id += 1
        try:
            record = CitationRecord(unit, source.id, quote, supports=supports,
                occurrence=occurrence, context=context,
                page=candidate['page'], record_id=record_id)
        except InvalidInput:
            continue
        size = _record_text_size(record)
        if retained_chars + size > MAX_RECORD_TEXT_CHARS:
            text_budget_exhausted = True
            continue
        retained_chars += size
        added.append(record)
        provenance[record_id] = 'fallback'
    diagnostics.update(candidate_checks=checks, screened_candidates=screened,
        candidate_budget_exhausted=text_budget_exhausted or diagnostics.get('candidate_budget_exhausted', False),
        cache_hits=prepared['hits'], cache_misses=prepared['misses'], prepare_ms=prepared['worker_ms'],
        prepare_snapshots=prepared['snapshots'])
    return added


_NEUTRAL_LIST_INTRO = re.compile(
    r'(?:according to the document|belgeye gore|selon le document|'
    r'belgedeki ["“](?:housing|accommodation|logement|hebergement|konaklama|barinma)'
    r'(?: \([a-z]\))?["”] bolumunde gorunen bilgilere gore '
    r'(?:konaklama|barinma) icin su hususlar belirtilmistir) ?:'
)
_NEXT_LIST_ITEM = re.compile(r'(?:[ \t]*\r?\n)+[ \t]*(?:[-*+•]|\d+[.)])\s+')


def _neutral_list_intro(core, text):
    # Only complete discourse markers are exempt. A date, condition, number
    # or factual assertion anywhere in the introduction prevents a match.
    normalized = ' '.join(core['citation_fold'](visible_text(text)).split())
    return bool(_NEUTRAL_LIST_INTRO.fullmatch(normalized))


def _structural_unit(core, text, raw_span=''):
    """Exempt short Markdown section labels, never value-bearing/factual titles."""
    text = text.strip()
    if len(text) <= 140 and text.endswith('?') and re.match(r'^ {0,3}#{1,6}\s+', raw_span):
        return True
    if len(text) > 140 or re.search(r'[\d.!?]', text):
        return False
    folded = core['citation_fold'](text)
    if re.search(r'(?:\bkayit bilgileri soyledir|\balanlar sunlardir|\bbelgeler arasinda sunlar bulunmaktadir):$', folded):
        return True
    assertions = (r'\b(?:is|are|was|were|must|not|never|included|refundable|'
                  r'equals?|costs?|totals?|starts?|ends?|lasts?|zero|'
                  r's\x27eleve|coute|debute|commence|termine|sifir|baslar|biter|'
                  r'est|sont|sera|pas|sans|degil|zorunlu|vardir|olur|olmaz|'
                  r'edilir|edilmez|verilir|verilmez|ucretsiz|ucretli|bedava|'
                  r'sadece|yalnizca|only|unless|except|indirimli|free|waived|required|mandatory|optional|'
                  r'gratuit|gratuite|payant|obligatoire|facultatif)\b|'
                  r'\b(?:approved|rejected|paid|unpaid|closed|open|available|unavailable|'
                  r'allowed|banned|prohibited|eligible|ineligible|yes|no|true|false|'
                  r'onaylan\w*|reddedil\w*|oden\w*|yasak|kapali|acik|evet|hayir)\b|'
                  r'(?:dir|dır|dur|dür|tir|tır|tur|tür|mistir|mustur|mektedir|maktadir)[:]?\s*$')
    if (re.search(assertions, folded) or re.search(r"\byok(?:tur)?\b", text, re.I)
            or core['citation_condition_facts'](text)):
        return False
    if text.endswith(':'):
        return True
    # Markup and a nominal section head must agree. Unknown titles remain
    # claims; formatting alone cannot hide 'Tuition waived' or a numeric fact.
    section = re.search(r'(?:\b(?:bilgiler|bilgileri|ilgi alanlari|egitimi|durumu|'
                        r'okul taninirligi|profili|profil|basvurusu|egitim kurumu|kisa ozet|degisim sureci|uzmanlik|uzmanlik alanlari|hizmeti|yasami|giderleri|faaliyetler|maliyetler)|\b(?:academic information|personal information|'
                        r'contact details|education|interests))$', folded)
    nominal = re.search(r'\b(?:gecmis(?:i)?|program(?:i|lar|lari)?|degerlendirme(?:si|leri)?|'
                        r'taninirli(?:k|gi)|ozet(?:i)?|ayrinti(?:lar|lari)?|'
                        r'background|history|overview|summary|programmes?|programs?|details)\s*$', folded)
    single_label = folded in {'ulasim', 'spor', 'yurtlar', 'konaklama', 'barinma', 'yemek',
                             'kutuphane', 'housing', 'transport', 'accommodation',
                             'catering', 'sports', 'library', 'residences',
                             'historique', 'resume', 'vue d’ensemble', "vue d'ensemble",
                             'informations academiques'}
    heading = re.match(r'^ {0,3}#{1,6}\s+', raw_span) or re.fullmatch(
        r'\s*(?:\*\*[^\n]+\*\*|__[^\n]+__)\s*', raw_span)
    return bool((section or nominal or single_label) and heading
                and ':' not in text and len(text.split()) <= 10
                and not core['citation_date_values'](text)
                and not core['citation_quantity_facts'](text))


def _scoped_records(core, records, sources, annotations, provenance, diagnostics, cancel):
    """Keep verified field spans and add bounded, unverified full-sentence links."""
    added, seen = [], set()
    retained = sum(_record_text_size(record) for record in records)
    occupied = {record.record_id for record in records}
    protected = {r.answer for r in records if r.record_id in annotations}
    for record in records:
        cancel.check()
        if not record.supports or record.answer in protected or provenance[record.record_id] != 'model':
            continue
        source = sources.get(record.source_id)
        if source is None:
            continue
        windows = scoped_contexts(core, record, source)
        if len(windows) != 1:
            continue
        page, context = windows[0]
        key = (record.answer, record.occurrence, source.id, page, context)
        if key in seen:
            continue
        number = len(added)
        while f'scoped-{number}' in occupied:
            number += 1
        record_id = f'scoped-{number}'
        child = replace(record, record_id=record_id, quote=context, context=context, page=page, supports=None)
        size = _record_text_size(child)
        if len(records)+len(added) >= MAX_RECORDS or retained+size > MAX_RECORD_TEXT_CHARS:
            diagnostics['candidate_budget_exhausted'] = True
            break
        retained += size
        seen.add(key);occupied.add(record_id)
        provenance[record_id] = 'retrieval'
        added.append(child)
    diagnostics['scoped_field_candidates'] = len(added)
    return added


def verify_answer(engine, raw_answer, *, sources, citations=None, annotations=None,
                  as_of=None, allow_model_alignment=True, fallback=True, cancel, preparation=None,
                  source_pool_complete=True, capture_replay=False):
    from . import __version__
    if not isinstance(raw_answer, str) or len(raw_answer) > 500_000:
        raise InvalidInput('Raw answer must be a string of at most 500000 characters')
    if type(source_pool_complete) is not bool:
        raise InvalidInput('source_pool_complete must be boolean')
    if type(capture_replay) is not bool:
        raise InvalidInput('capture_replay must be boolean')
    core, visible = engine._core, clean_answer(raw_answer)
    source_map = engine._sources(sources)
    records, errors, provenance, metadata = _metadata(core, raw_answer, citations, source_map)
    annotations = _annotations(annotations, records)
    replay = None
    if capture_replay:
        replay = dict(schema_version='1', library_version=__version__, raw_answer=raw_answer,
            sources=[asdict(s) for s in source_map.values()],
            citations=[asdict(r) for r in records] if citations is not None else None,
            annotations={key:asdict(value) for key,value in annotations.items()},
            options=dict(mode=engine.mode, integrity=engine.integrity, as_of=as_of,
                         allow_model_alignment=allow_model_alignment, fallback=fallback,
                         source_pool_complete=source_pool_complete))
    for index, record in enumerate(records):
        provenance.setdefault(record.record_id, 'model')
        clause = field_claim(record.answer, allow_prefix=True) if not record.supports and not record.table_row and record.record_id not in (annotations or {}) else None
        if clause and clause['start'] and core['citation_evidence'](clause['span'], {'text':record.quote}):
            records[index] = replace(record, supports=clause['span'])
    diagnostics = {'schema_version':'3', 'library_version':__version__,
        'authority':'CitationEngine', 'mode':engine.mode, 'metadata_errors':errors, 'metadata':metadata,
        'automatic_semantic_decomposition':False,
        'source_pool_budget_exhausted':not source_pool_complete}
    original_count = len(records)
    units = core['citation_units'](visible)
    anchors = _Anchors(visible)
    unit_spans = _unit_spans(anchors, units)
    if fallback:
        records = repair_anchor_prefixes(core, records, visible, unit_spans, annotations or {}, cancel, diagnostics)
        records = repair_records(core, records, source_map, annotations or {}, cancel, diagnostics)
        completed = []
        for index, record in enumerate(records):
            cancel.check()
            source = source_map.get(record.source_id)
            if source is None or record.record_id in annotations or record.table_row:
                continue
            expanded = complete_multilingual_quote(core, record, source)
            if expanded != record:
                records[index] = expanded
                completed.append(record.record_id)
        if completed:
            diagnostics['multilingual_completed_quotes'] = completed
    records += partial_records(core, records, source_map, annotations or {}, cancel, provenance, diagnostics)
    scoped = []
    if fallback:
        if allow_model_alignment:
            scoped = _scoped_records(core, records, source_map, annotations or {}, provenance, diagnostics, cancel)
            records += scoped
        records += _fallback(core, visible, unit_spans, source_map, records, cancel, provenance, diagnostics, preparation)
        if allow_model_alignment:
            records += repeated_records(core, visible, unit_spans, records, annotations, cancel, provenance, diagnostics)
    result = _evaluate(engine, visible, source_map, records, errors, provenance, annotations,
                       diagnostics, original_count, allow_model_alignment, as_of, cancel, unit_spans, anchors, fallback)
    if fallback:
        failed = {row['record_id'] for row in result.audit
                  if 'quote_location_unresolved' in row['reasons']}
        if failed:
            amended = repair_records(core, records, source_map, annotations, cancel, diagnostics, retry_ids=failed)
            if amended != records:
                records = amended
                result = _evaluate(engine, visible, source_map, records, errors, provenance, annotations,
                                   diagnostics, original_count, allow_model_alignment, as_of, cancel, unit_spans, anchors, fallback)
    if fallback and allow_model_alignment:
        unresolved = []
        scoped_ids = {r.record_id for r in scoped}
        for unit in result.coverage:
            # A fully located scoped field remains semantically partial by
            # design. Another lexical/quoted location cannot certify its scope.
            if (unit['status'] == 'partially_supported' and not unit.get('partial_location')
                    and scoped_ids.intersection(unit.get('record_ids', []))):
                continue
            if unit['status'] in ('unsupported', 'not_evaluated', 'partially_supported') or unit.get('partial_location'):
                unresolved.append(dict(unit))
        diagnostics['recovery_unresolved_units'] = len(unresolved)
        if unresolved:
            # Failed proposals are audit history, not evidence that a unit was
            # successfully checked. Retry only after the first verdict exists.
            budget_keys = ('candidate_budget_exhausted', 'recovery_budget_exhausted',
                           'lexical_budget_exhausted', 'quoted_anchor_budget_exhausted',
                           'source_pool_budget_exhausted')
            previous_budget = tuple(diagnostics.get(k) for k in budget_keys)
            additions = lexical_proposals(core, visible, source_map, records, cancel,
                                          provenance, diagnostics, unresolved=unresolved)
            additions += quoted_proposals(core, visible, source_map, records + additions,
                                          unresolved, cancel, provenance, diagnostics)
            if additions:
                records += additions
            if additions or previous_budget != tuple(diagnostics.get(k) for k in budget_keys):
                result = _evaluate(engine, visible, source_map, records, errors, provenance, annotations,
                                   diagnostics, original_count, allow_model_alignment, as_of, cancel, unit_spans, anchors, fallback)
    if replay is not None:
        replay['document_fingerprints'] = result.diagnostics.get('document_fingerprints', {})
        result._replay_input = replay
    return result


def _location_gaps(answer, start, end, citations):
    """Find visible text outside the union of accepted evidence anchor spans."""
    spans = sorted((max(start, span[0]), min(end, span[1]))
                   for row in citations
                   for span in [row.get('supports_span') or row['answer_span']]
                   if span[0] < end and start < span[1])
    gaps, cursor = [], start
    for left, right in spans + [(end, end)]:
        if left > cursor:
            gap = visible_text(answer[cursor:left]).strip()
            words = re.findall(r'[^\W_]+', gap.lower())
            if words and not all(word in {'ve', 'and', 'et', 'olup'} for word in words):
                gaps.append(gap)
        cursor = max(cursor, right)
    return gaps


def _evaluate(engine, visible, source_map, records, errors, provenance, annotations,
              diagnostics, original_count, allow_model_alignment, as_of, cancel, unit_spans, anchors, fallback):
    from . import __version__
    core = engine._core
    # An explicitly annotated claim must not acquire a conflicting unannotated
    # duplicate merely because fallback also recognizes the same text.
    annotated_spans = {(r.answer, r.supports) for r in records if r.record_id in (annotations or {})}
    records = [r for r in records if provenance[r.record_id] not in ('fallback', 'retrieval') or
               r.record_id in (annotations or {}) or (r.answer, r.supports) not in annotated_spans]
    # A bad anchor must not discard unrelated valid citation records.
    valid, invalid = [], []
    for index, record in enumerate(records):
        cancel.check()
        try:
            _record_span(anchors, record)
            valid.append(record)
        except InvalidInput as exc:
            invalid.append(AuditEntry(index, record.source_id, False, [str(exc)], record.record_id))
    annotations = annotations or {}
    plan = _build_plan(visible, valid, annotations, anchors)
    claims, groups = list(plan.claims), []
    units = []
    for index, (unit, start, end, occurrence) in enumerate(unit_spans):
        if start is None:
            units.append({'text':unit, 'start':None, 'end':None, 'occurrence':None, 'claim_ids':[]})
            continue
        members = [c.id for c in claims if start <= c.start < c.end <= end
                   or c.start <= start < end <= c.end]
        if not members and _NEXT_LIST_ITEM.match(visible, end) and _neutral_list_intro(core, unit):
            units.append({'text':unit, 'start':start, 'end':end, 'occurrence':occurrence,
                          'claim_ids':[], 'kind':'list_introduction'})
            continue
        if not members and _structural_unit(core, unit, visible[start:end]):
            units.append({'text':unit, 'start':start, 'end':end, 'occurrence':occurrence, 'claim_ids':[], 'kind':'heading'})
            continue
        if not members:
            claim = AtomicClaim(f'unchecked-{index}', visible[start:end], start, end)
            claims.append(claim);members.append(claim.id)
        if len(members) > 1:
            # A model record may cover several sentences while a recovered
            # fragment covers one. The group must contain both real spans.
            member_claims = [c for c in claims if c.id in members]
            groups.append(ClaimGroup(f'unit-{index}', tuple(members), 'all',
                min(start, *(c.start for c in member_claims)),
                max(end, *(c.end for c in member_claims))))
        context = list_context(visible, start) if len(unit) < 100 and ':' not in unit else ''
        if context and _neutral_list_intro(core, context):
            context = ''
        units.append({'text':unit, 'start':start, 'end':end, 'occurrence':occurrence, 'claim_ids':members,
                      **({'inherited_context':context} if context else {})})
    # Public claim graphs have a bounded contract; do not silently drop text.
    if len(claims) > 256:
        raise InvalidInput('claim_limit_exceeded')
    graph = verify_graph(engine, visible, sources=list(source_map.values()), citations=valid,
                         claims=claims, links=list(plan.links), groups=groups, as_of=as_of, cancel=cancel,
                         physical_alignment="deterministic", recover_boundary=fallback)
    audit_map = {a.record_id:a for a in graph.evidence.audit}
    edge_map = {edge['record_id']:edge for edge in graph.diagnostics['edges']}
    record_map = {r.record_id:r for r in valid}
    result = AnswerVerificationResult(visible, engine.mode)
    result.records = [dict(asdict(r), origin=provenance[r.record_id]) for r in records]
    result.sources = [asdict(s) for s in source_map.values()]
    physical = {}
    for row in graph.evidence.citations:
        for record_id in row.get('record_ids', []):
            physical[record_id] = row
    # Fallback cannot choose arbitrarily between distinct PDF locations. The
    # same glyphs found through overlapping parents are a single location.
    locations = defaultdict(set)
    for record_id, row in physical.items():
        record = record_map[record_id]
        if provenance[record_id] == 'fallback' and edge_map[record_id]['verdict'] == 'supports':
            key = (record.answer, record.supports, record.occurrence)
            location = (row.get('document_id'), tuple((span['page'], tuple(tuple(r) for r in span['rects']))
                                                       for span in row.get('spans', [])))
            locations[key].add(location)
    context_claims = {key for unit in units if unit.get('inherited_context') for key in unit['claim_ids']}
    emitted = {}
    partial_parents = {child:repair['original_record_id']
                       for repair in diagnostics.get('partial_record_recovery', [])
                       for child in repair['derived_record_ids']}
    for index, record in enumerate(valid):
        audit, edge = audit_map[record.record_id], edge_map[record.record_id]
        audit = replace(audit, record_index=index, reasons=list(audit.reasons),
                        support_details=edge.get('support_details', {}))
        row = physical.get(record.record_id)
        verdict = edge['verdict']
        reason = edge.get('reason')
        # Model semantics remain explicitly unverified. Value/condition/scope
        # failures are never downgraded into an accepted model paraphrase.
        origin = provenance[record.record_id]
        if verdict == 'supports' and edge['claim_id'] in context_claims:
            verdict, reason = 'unknown', 'inherited_context_unverified'
        located_only = (allow_model_alignment and origin in ('model', 'retrieval', 'partial', 'reused')
                        and reason == 'deterministic_support_missing') or (
                            allow_model_alignment and reason == 'inherited_context_unverified')
        audit.accepted = bool(audit.accepted and row and (verdict in ('supports', 'contradicts') or located_only))
        audit.support_verdict = 'unknown' if located_only else verdict
        audit.support_basis = (('retrieval_candidate' if origin == 'retrieval' else 'model_authored')
                               if located_only else graph.diagnostics['policy_version'])
        if located_only and origin == 'partial':
            audit.support_basis = 'model_authored_fragment'
        if located_only and origin == 'reused':
            audit.support_basis = 'reused_model_alignment'
        if reason == 'inherited_context_unverified':
            audit.support_basis = 'literal_fragment_only'
        if reason and reason not in audit.reasons:
            audit.reasons.append(reason)
        # Distinct independently verified sources corroborate a claim. Ambiguity
        # within a record is already rejected by the physical locator; retain
        # all accepted sources instead of arbitrarily selecting one of them.
        result.audit.append(asdict(audit))
        if not audit.accepted:
            continue
        actual_quote=(row['quote'] if edge.get('support_details',{}).get('recovered_quote')
                      else record.quote)
        converted = dict(row, answer=record.answer, supports=record.supports,
            table_row=list(record.table_row) if record.table_row else None, occurrence=record.occurrence,
            accepted=True, verified=verdict == 'supports', support_verdict=audit.support_verdict,
            support_basis=audit.support_basis, engine='citation-engine', origin=provenance[record.record_id],
            record_ids=[record.record_id], claim_id=edge['claim_id'])
        if audit.support_details:
            converted['support_details'] = {record.record_id: audit.support_details}
        converted['answer_span'] = list(_record_span(anchors, replace(record, supports=None)))
        if record.supports is not None:
            converted['supports_span'] = list(_record_span(anchors, record))
        if record.record_id in partial_parents:
            converted.update(partial_recovery=True, original_record_id=partial_parents[record.record_id])
        converted['temporal_partial'] = bool(edge.get('temporal_partial'))
        converted['quote'] = actual_quote
        converted['context'] = (row.get('context') or actual_quote
                                if edge.get('support_details',{}).get('recovered_quote')
                                else record.context or record.quote)
        location = tuple((span['page'], tuple(tuple(r) for r in span['rects'])) for span in row.get('spans', []))
        key = (edge['claim_id'], row['document_id'], location if location else
               (record.source_id, record.page, record.quote, record.context))
        if key in emitted:
            previous = emitted[key]
            previous['record_ids'].append(record.record_id)
            if converted.get('support_details'):
                previous.setdefault('support_details', {}).update(converted['support_details'])
            if converted['verified']:
                previous.update(verified=True, support_verdict='supports', support_basis=converted['support_basis'])
            previous['temporal_partial'] = previous['temporal_partial'] and converted['temporal_partial']
        else:
            emitted[key] = converted
            result.citations.append(converted)
    result.audit.extend(asdict(a) for a in invalid)
    for error in errors:
        if error.get('record_id'):
            result.audit.append(dict(record_id=error['record_id'], source_id='', accepted=False,
                reasons=[error['reason']], location_verified=False, support_verdict='unknown', support_basis='metadata'))
    accepted_ids = {rid for row in result.citations if row['verified'] for rid in row['record_ids']}
    for decision in graph.claims:
        # A later fallback ambiguity must also invalidate the displayed claim.
        decision.supporting_records = [rid for rid in decision.supporting_records if rid in accepted_ids]
        if decision.verdict == 'supports' and not decision.supporting_records:
            decision.verdict = 'insufficient'
            decision.reasons.append('inherited_context_unverified' if decision.claim_id in context_claims else 'accepted_support_missing')
        result.claims.append(asdict(decision))
    decisions = {d['claim_id']:d for d in result.claims}
    group_verdicts = {key:value['verdict'] for key,value in decisions.items()}
    for group in graph.groups:
        group.verdict = _aggregate([group_verdicts[key] for key in group.members], group.operator)
        group_verdicts[group.group_id] = group.verdict
        result.groups.append(asdict(group))
    for unit in units:
        if unit.get('kind') in ('heading', 'list_introduction'):
            reason = 'neutral_list_introduction' if unit['kind']=='list_introduction' else 'structural_heading'
            unit.update(status='not_applicable', source_ids=[], record_ids=[], reason=reason)
            result.coverage.append(unit)
            continue
        matching = [r for r in result.citations if r['claim_id'] in unit['claim_ids']]
        supported = [r for r in matching if r['verified']]
        full = any(decisions[r['claim_id']]['verdict'] == 'supports' and not r.get('supports')
                   and core['citation_normalize'](r['answer']) == core['citation_normalize'](unit['text'])
                   for r in supported)
        status = 'verified' if full else 'partially_supported' if supported else 'located' if matching else 'unsupported'
        if not unit['claim_ids'] or all(key.startswith('unchecked-') for key in unit['claim_ids']):
            status = 'not_evaluated'
        if status in ('unsupported', 'not_evaluated') and any(diagnostics.get(k) for k in
                ('candidate_budget_exhausted', 'recovery_budget_exhausted', 'lexical_budget_exhausted',
                 'quoted_anchor_budget_exhausted', 'source_pool_budget_exhausted')):
            status = 'not_evaluated'
            unit['reason'] = ('source_pool_budget_exhausted' if diagnostics.get('source_pool_budget_exhausted')
                              else 'candidate_budget_exhausted')
        verdicts = {decisions[key]['verdict'] for key in unit['claim_ids']}
        if 'conflicted' in verdicts: status = 'conflicted'
        elif 'contradicts' in verdicts: status = 'contradicted'
        if all(key.startswith('unchecked-') for key in unit['claim_ids']) and not unit.get('reason'):
            unit['reason'] = 'citation_record_missing' if source_map else 'no_authorized_sources'
        if status == 'unsupported' and not unit.get('reason'):
            reasons = list(dict.fromkeys(reason for key in unit['claim_ids']
                                        for reason in decisions[key].get('reasons', [])))
            if reasons:
                unit['reason'] = reasons[0]
                unit['reasons'] = reasons
        unit.update(status=status, source_ids=sorted({r['source_id'] for r in matching}),
                    record_ids=sorted({rid for r in matching for rid in r['record_ids']}))
        partial_ids = {r.get('original_record_id') for r in matching if r.get('partial_recovery')}
        if partial_ids and not full and all(r.get('supports') for r in matching):
            remaining = {part for repair in diagnostics.get('partial_record_recovery', [])
                         if repair['original_record_id'] in partial_ids for part in repair['remaining_parts']}
            remaining = [part for part in sorted(remaining)
                         if core['citation_literal_span'](unit['text'], part) is not None and not any(
                core['citation_surface_index'](part)[0] == core['citation_surface_index'](r['supports'])[0]
                for r in matching)]
            if remaining:
                unit.update(partial_location=True, unmatched_parts=remaining, reason='partial_record_support')
        if matching and not unit.get('partial_location'):
            gaps = _location_gaps(visible, unit['start'], unit['end'], matching)
            if gaps:
                unit.update(partial_location=True, unmatched_parts=gaps, reason='partial_record_support')
        result.coverage.append(unit)
    diagnostics.update(graph.evidence.diagnostics)
    diagnostics['missing_record_units'] = [dict(text=u['text'],start=u['start'],end=u['end'])
                                           for u in result.coverage if u.get('reason')=='citation_record_missing']
    diagnostics.update(schema_version='3', metadata_present=not any(error.get('reason')=='metadata_missing' for error in errors),
        graph_policy=graph.diagnostics, records=len(records), received=original_count,
        structural_units=sum(unit.get('kind') in ('heading','list_introduction') for unit in units),
        corroborated_fallback_claims=sum(len(value)>1 for value in locations.values()),
        linked=len(result.citations), exact=sum(r['origin']=='fallback' for r in result.citations),
        rejected=dict(Counter(reason for a in result.audit if not a['accepted'] for reason in a['reasons'])),
        funnel={'authorized_sources':len(source_map), 'model_records':original_count,
            'fallback_candidates':sum(provenance[r.record_id]=='fallback' for r in records),
            'retrieval_candidates':sum(provenance[r.record_id]=='retrieval' for r in records),
            'partial_candidates':sum(provenance[r.record_id]=='partial' for r in records),
            'reused_candidates':sum(provenance[r.record_id]=='reused' for r in records),
            'repaired_records':len(diagnostics.get('record_repairs', [])), 'valid_anchors':len(valid),
            'located_records':sum(a.get('location_verified',False) for a in result.audit),
            'accepted_records':sum(a['accepted'] for a in result.audit), 'display_citations':len(result.citations)})
    result.diagnostics = diagnostics
    identity = {'graph':graph.decision_id, 'audit':result.audit, 'model_alignment':allow_model_alignment,
                'coverage':result.coverage, 'version':__version__}
    result.decision_id = hashlib.sha256(json.dumps(identity, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    cancel.check()
    return result
