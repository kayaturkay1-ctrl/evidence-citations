"""Deterministic aggregation of explicitly annotated atomic claims and evidence."""
from collections import Counter
from dataclasses import asdict, replace
from decimal import Decimal
import hashlib
import json
import re
import unicodedata

from .claims import (AtomicClaim, ClaimGroup, EvidenceLink, ClaimDecision, GroupDecision,
    ClaimVerificationResult, EvidenceScope, iso_date, _coerce)
from .errors import InvalidInput
from .protocol import clean_answer, parse_records
from ._context import context_guard, POLICY_VERSION as CONTEXT_POLICY
from ._temporal import evidence_window, overlaps, covers

from ._controlled import POLICY as CONTROLLED_POLICY, annual_streak_evidence
from ._multilingual import multilingual_evidence, page_boundary_quote, POLICY as MULTILINGUAL_POLICY
from ._physical_relations import parse_statement, recover_legend_quote, POLICY as PHYSICAL_POLICY

POLICY_VERSION = CONTROLLED_POLICY + '+claim-graph-2+' + CONTEXT_POLICY + '+table-geometry-2+pdf-order-2+column-context-1+field-prose-2+unicode-negation-1+date-field-shape-1+markdown-anchors-2+academic-labels-3+authorized-recovery-5+literal-pdf-proof-1+partial-money-records-3+unicode-sentences-4+reused-records-2+quantity-absence-1+ordered-anchors-1+location-coverage-2+sentence-values-2+soft-hyphen-2+scoped-fields-1+nominal-headings-2+list-scope-2+short-list-units-1+typed-quantity-absence-1'
POLICY_VERSION += '+' + PHYSICAL_POLICY + '+' + MULTILINGUAL_POLICY + '+annual-streak-1'


def _items(values, cls, maximum=256):
    if not isinstance(values, (tuple, list)) or len(values) > maximum:
        raise InvalidInput(f'Expected at most {maximum} {cls.__name__} entries')
    return [_coerce(value, cls) for value in values]


def _merge_scope(parent, child):
    if parent.entity and child.entity and parent.entity != child.entity:
        raise InvalidInput('Source annotation entity conflicts with source scope')
    starts = [s.valid_from for s in (parent, child) if s.valid_from]
    ends = [s.valid_to for s in (parent, child) if s.valid_to]
    start, end = max(starts, default=None), min(ends, default=None)
    return EvidenceScope(parent.entity or child.entity,
        tuple(sorted(set(parent.qualifiers) | set(child.qualifiers))), start, end,
        (parent.timeless or child.timeless) and not (start or end),
        child.entity_label or parent.entity_label)


def _scope_reason(claim, evidence, as_of):
    if claim.entity != evidence.entity:
        return 'scope_entity_missing' if not claim.entity or not evidence.entity else 'scope_entity_mismatch'
    if set(claim.qualifiers) != set(evidence.qualifiers):
        return 'scope_qualifier_mismatch'
    if claim.timeless and not evidence.timeless and not as_of:
        return 'evidence_time_unknown'
    if as_of:
        if ((claim.valid_from and as_of < claim.valid_from) or
                (claim.valid_to and as_of > claim.valid_to)):
            return 'as_of_outside_claim_interval'
        if not evidence.timeless and not (evidence.valid_from or evidence.valid_to):
            return 'evidence_time_unknown'
        if ((evidence.valid_from and as_of < evidence.valid_from) or
                (evidence.valid_to and as_of > evidence.valid_to)):
            return 'evidence_outside_validity'
    elif claim.valid_from or claim.valid_to:
        if not evidence.timeless and not (evidence.valid_from or evidence.valid_to):
            return 'evidence_time_unknown'
        if not evidence.timeless and ((evidence.valid_from and
                (not claim.valid_from or evidence.valid_from > claim.valid_from)) or
                (evidence.valid_to and (not claim.valid_to or evidence.valid_to < claim.valid_to))):
            return 'evidence_interval_does_not_cover_claim'
    elif evidence.valid_from or evidence.valid_to:
        return 'claim_time_scope_missing'
    return None


def _value(core, value):
    folded = core['citation_surface_index'](value)[0]
    if re.fullmatch(r'[+-]?\d+(?:\.\d+)?', folded):
        return ('decimal', Decimal(folded))
    return ('literal', folded)


def _fact_guard(core, claim, record, fact, source_scope):
    # Scalar equality annotations cannot convert a negation, bound, range or
    # possibility into an unconditional equality. Ambiguity fails closed.
    non_equality = (r"\b(?:not|never|no|cannot|without|may|might|could|perhaps|approximately|about|"
                    r"at least|at most|up to|minimum|maximum|between|or|"
                    r"degil|degildir|yok|olabilir|yaklasik|en az|en fazla|veya|"
                    r"pas|sans|peut|environ|au moins|au plus|ou)\b")
    for text, value, scope in ((claim.text, claim.fact.value, claim.scope), (record.quote, fact.value, source_scope)):
        cleaned = text
        for label in (scope.entity_label or scope.entity, fact.attribute):
            span = core['citation_literal_span'](cleaned, label or '')
            if span:
                cleaned = cleaned.replace(span, ' ', 1)
        # A declared negative literal state is distinct from an omitted negation.
        if fact.value_type == 'text' and re.match(r'^(?:not|no|never|without|pas|sans)\b', core['citation_fold'](value)):
            span = core['citation_literal_span'](cleaned, value)
            if span: cleaned = cleaned.replace(span, ' ', 1)
        if re.search(non_equality, core['citation_fold'](cleaned)):
            return 'fact_is_not_unqualified_equality'
    if re.fullmatch(r'[+-]?\d+(?:\.\d+)?', fact.value):
        quantities = core['citation_quantity_facts'](record.context or record.quote)
        target = core['citation_number'](fact.value)
        if target.startswith(('invalid:', 'ambiguous:')) or len(quantities) != 1 or quantities[0]['value'] != target or quantities[0]['qualifier'] != 'exact':
            return 'fact_numeric_binding_ambiguous'
        if fact.unit in ('EUR','USD','GBP','TRY','%','kg','g','km','m','day','month','year') and quantities[0]['unit'] != fact.unit:
            return 'fact_unit_binding_mismatch'
    return None


def _literal_value_matches(core, text, value):
    span = core['citation_literal_span'](text,value)
    normalize = lambda s: re.sub(r'\s+', ' ', unicodedata.normalize('NFC', s)).strip()
    return span is not None and normalize(span) == normalize(value)


def _validate_claim(core, answer, claim):
    if claim.end > len(answer) or answer[claim.start:claim.end] != claim.text:
        raise InvalidInput('claim_span_mismatch: ' + claim.id)
    context = claim.text + (' ' + ' '.join(claim.table.footnotes) if claim.table else '')
    if any(core['citation_literal_span'](context,q) is None for q in claim.scope.qualifiers):
        raise InvalidInput('claim_qualifier_not_anchored: ' + claim.id)
    if claim.fact:
        if not claim.scope.entity:
            raise InvalidInput('Structured facts require a claim entity')
        for value in (claim.scope.entity_label or claim.scope.entity, claim.fact.attribute, claim.fact.value, claim.fact.unit):
            if value and core['citation_literal_span'](claim.text, value) is None:
                raise InvalidInput('claim_fact_not_anchored: ' + claim.id)
        if claim.fact.value_type == 'text' and not _literal_value_matches(core, claim.text, claim.fact.value):
            raise InvalidInput('claim_literal_value_mismatch: ' + claim.id)
    if claim.table:
        rel = claim.table
        if core['citation_literal_span'](claim.text, rel.value) is None:
            raise InvalidInput('claim_table_value_not_anchored: ' + claim.id)
        # Relate the answer cell to its actual Markdown row and preceding header.
        offset, header, matches = 0, None, []
        for line in answer.splitlines(keepends=True):
            cells = core['citation_table_cells'](line)
            if cells:
                if header is None:
                    header = cells
                elif offset <= claim.start < claim.end <= offset + len(line):
                    matches.append((header, cells, line, offset))
            elif line.strip() and not re.fullmatch(r"[|\s:\-]+", line):
                header = None
            offset += len(line)
        if len(matches) != 1:
            raise InvalidInput('claim_table_row_missing: ' + claim.id)
        header, cells, line, offset = matches[0]
        norm = lambda text: core['citation_surface_index'](text)[0]
        heading = ' / '.join(rel.column_groups+(rel.column,))
        columns = [i for i, cell in enumerate(header) if norm(cell) == norm(heading)]
        if len(columns) != 1 or not cells or norm(cells[0]) != norm(rel.row):
            raise InvalidInput('claim_table_header_or_row_mismatch: ' + claim.id)
        column = columns[0]
        if column >= len(cells) or core['citation_literal_span'](cells[column], rel.value) is None:
            raise InvalidInput('claim_table_column_value_mismatch: ' + claim.id)
        # Check the physical answer character span is in the selected column.
        separators = [m.start() for m in re.finditer(r'(?<!\\)\|', line)]
        if not line.lstrip().startswith('|') or len(separators) <= column + 1:
            raise InvalidInput('Explicit table claims require outer Markdown pipes')
        if not offset+separators[column] < claim.start < claim.end <= offset+separators[column+1]:
            raise InvalidInput('claim_table_span_in_wrong_column: ' + claim.id)
        if rel.unit and not any(core['citation_literal_span'](text, rel.unit) for text in (header[column], cells[column])):
            raise InvalidInput('claim_table_unit_missing: ' + claim.id)
        for note in rel.footnotes:
            if core['citation_literal_span'](answer, note) is None:
                raise InvalidInput('claim_table_footnote_missing: ' + claim.id)


def _group_order(claims, groups, answer):
    nodes = {c.id: c for c in claims}
    if len(nodes) != len(claims):
        raise InvalidInput('Duplicate claim ID')
    group_map = {g.id: g for g in groups}
    if len(group_map) != len(groups) or set(nodes) & set(group_map):
        raise InvalidInput('Claim and group IDs must be unique')
    visiting, visited, ordered = set(), set(nodes), []
    spans = {c.id: (c.start, c.end) for c in claims}
    def visit(key):
        if key in visited: return
        if key in visiting: raise InvalidInput('claim_graph_cycle')
        if key not in group_map: raise InvalidInput('Unknown claim/group member: ' + key)
        visiting.add(key)
        group = group_map[key]
        for member in group.members: visit(member)
        left = min(spans[m][0] for m in group.members)
        right = max(spans[m][1] for m in group.members)
        if group.start is not None:
            if not 0 <= group.start <= left < right <= group.end <= len(answer):
                raise InvalidInput('Group span does not contain its members')
            left, right = group.start, group.end
        spans[key] = (left, right)
        visiting.remove(key);visited.add(key);ordered.append(group)
    for key in group_map: visit(key)
    return ordered


def _aggregate(verdicts, operator):
    if 'conflicted' in verdicts: return 'conflicted'
    if operator == 'all':
        if 'contradicts' in verdicts: return 'contradicts'
        if all(v == 'supports' for v in verdicts): return 'supports'
    else:
        if 'supports' in verdicts: return 'supports'
        if all(v == 'contradicts' for v in verdicts): return 'contradicts'
    return 'insufficient' if any(v != 'unknown' for v in verdicts) else 'unknown'


def verify_graph(engine, answer, *, sources, citations, claims, links, groups=(), as_of=None, cancel,
                 physical_alignment=None, recover_boundary=False):
    if not isinstance(answer, str) or len(answer) > 500_000:
        raise InvalidInput('Answer must be a string of at most 500000 characters')
    cancel.check()
    visible = clean_answer(answer)
    core = engine._core
    source_map = engine._sources(sources)
    records = parse_records(citations)
    record_map = {record.record_id: record for record in records}
    claims = _items(claims, AtomicClaim)
    groups = _items(groups, ClaimGroup)
    links = _items(links, EvidenceLink, 1024)
    if as_of is not None: iso_date(as_of)
    if sum(len(json.dumps(asdict(item), ensure_ascii=False)) for item in claims + groups + links) > 1_000_000:
        raise InvalidInput('payload_limit_exceeded: claim annotations exceed 1000000 characters')
    for claim in claims: _validate_claim(core, visible, claim)
    ordered = _group_order(claims, groups, visible)
    claim_map = {claim.id: claim for claim in claims}
    by_claim = {claim.id: [] for claim in claims}
    linked_records, pairs, table_checks, annotated = set(), set(), {}, {}
    for link in links:
        if link.claim_id not in claim_map or link.record_id not in record_map:
            raise InvalidInput('Evidence link references an unknown claim or record')
        pair = (link.claim_id, link.record_id)
        if pair in pairs: raise InvalidInput('Duplicate claim-record link')
        pairs.add(pair);linked_records.add(link.record_id)
        by_claim[link.claim_id].append(link)
        record, claim = record_map[link.record_id], claim_map[link.claim_id]
        norm = lambda value: core['citation_surface_index'](core['citation_gorunur_metin'](value))[0]
        if norm(record.supports or record.answer) != norm(claim.text):
            raise InvalidInput('Record answer/supports does not match linked claim')
        source = source_map.get(record.source_id)
        annotation = None
        if source and link.fact_id:
            annotation = next((f for f in source.facts if f.id == link.fact_id), None)
            if annotation is None: raise InvalidInput('Fact ID is not authorized by source')
        if source and link.table_id:
            annotation = next((t for t in source.tables if t.id == link.table_id), None)
            if annotation is None: raise InvalidInput('Table ID is not authorized by source')
            if annotation.layout and {cell.page for cell in annotation.layout.cells()} - {segment.page for segment in source.segments}:
                raise InvalidInput('table_layout_page_not_authorized_by_source')
            data = asdict(annotation)
            if link.record_id in table_checks and table_checks[link.record_id] != data:
                raise InvalidInput('One record cannot reference different table geometries')
            table_checks[link.record_id] = data
        annotated[pair] = annotation
    if linked_records != set(record_map):
        raise InvalidInput('Every citation record must be linked to a claim')
    # Locate evidence independently of whether it agrees with the claim. This
    # permits a real contradictory quote to be audited with physical coordinates.
    physical_queries={}
    recovered={}
    if engine.mode=='strict':
        for link in links:
            claim,record=claim_map[link.claim_id],record_map[link.record_id]
            if claim.fact or claim.table or link.fact_id or link.table_id:
                continue
            query=parse_statement(claim.text)
            if query:
                physical_queries[record.record_id]=claim.text
                source=source_map.get(record.source_id)
                if source and core['citation_literal_span'](source.passage,record.quote) is None:
                    replacement=recover_legend_quote(query,record,source)
                    if replacement:
                        recovered[record.record_id]=replacement
    # A recovered record receives a private proof parent. Other records never
    # inherit the wider page, and public citations retain their original parent.
    proof_sources = dict(source_map)
    proof_parents, boundary, pages = {}, {}, {}
    next_parent = max((source.parent_id for source in source_map.values()),default=0)+1

    def read_page(document_id,page):
        key = (document_id,page)
        if key not in pages:
            pages[key] = engine._read_registered_page(document_id,page,cancel)
        return pages[key]

    proof_records, counts, proof_text = [], Counter(), []
    for original in records:
        record = original
        source = source_map.get(record.source_id)
        if (recover_boundary and engine.mode=='strict' and source and len(proof_parents)<32
                and len(proof_sources)<4096 and record.record_id not in table_checks):
            candidate = page_boundary_quote(core,record,source,read_page)
            if candidate:
                record, full = candidate
                while f'page-boundary:{next_parent}' in proof_sources:
                    next_parent += 1
                private = replace(full,id=f'page-boundary:{next_parent}',parent_id=next_parent)
                next_parent += 1
                proof_sources[private.id] = private
                proof_parents[private.id] = source
                boundary[record.record_id] = record.quote
                record = replace(record,source_id=private.id)
        anchor = recovered.get(record.record_id,record.quote).strip()
        normalized = core['citation_surface_index'](anchor)[0]
        counts[normalized] += 1
        proof_text.append(anchor)
        proof_records.append(replace(record, answer=anchor, quote=anchor,
                                     context=anchor if record.record_id in recovered else record.context,
                                     supports=None,
                                     table_row=None, occurrence=counts[normalized]))
    proof_answer = '\n'.join(proof_text)
    # Quotes can be substrings of other quotes; resolve occurrence in the whole
    # synthetic answer instead of relying on equal-quote counts.
    surface, positions = core['citation_surface_index'](proof_answer)
    offset, anchor_cache = 0, {}
    for i, record in enumerate(proof_records):
        anchor=record.quote.strip()
        if anchor not in anchor_cache:
            anchor_cache[anchor]=core['citation_surface_occurrences'](surface,anchor)
        candidates=anchor_cache[anchor]
        hits = [j + 1 for j,(start,end) in enumerate(candidates) if offset <= positions[start] < offset+len(proof_text[i])]
        if len(hits) != 1:
            raise InvalidInput('Quote cannot be used as an unambiguous evidence anchor')
        proof_records[i] = replace(record, occurrence=hits[0])
        offset += len(proof_text[i])+1
    evidence = engine._verify(proof_answer, sources=list(proof_sources.values()), citations=proof_records,
                              cancel=cancel, table_checks=table_checks, alignment=physical_alignment,
                              _literal_quotes=True, _physical_queries=physical_queries)
    for audit in evidence.audit:
        if source := proof_parents.get(audit.source_id):
            audit.source_id = source.id
    for row in evidence.citations:
        if source := proof_parents.get(row['source_id']):
            row.update(source_id=source.id,parent_id=source.parent_id)
    physical={rid:proof for doc in evidence.diagnostics.get('documents',{}).values()
              for rid,proof in doc.get('physical_relations',{}).items()}
    audits = {audit.record_id: audit for audit in evidence.audit}
    decisions, edge_decisions = [], []
    for claim in claims:
        supporting, contradicting, reasons = [], [], []
        support_windows, contra_windows = [], []
        partial_records = []
        for link in by_claim[claim.id]:
            cancel.check()
            record, audit = record_map[link.record_id], audits[link.record_id]
            source = source_map.get(record.source_id)
            annotation = annotated[(claim.id, link.record_id)]
            verdict, reason = 'unknown', None
            support_details = {}
            window, temporal_partial = None, False
            if source is None or not audit.accepted or audit.support_verdict != 'supports':
                reason = audit.reasons[0] if audit.reasons else 'evidence_not_deterministically_verified'
                proposal = physical.get(link.record_id)
                if (proposal and proposal['kind']=='table_inference'
                        and proposal['statement']==claim.text.strip()
                        and reason=='quote_location_unresolved'):
                    reason = proposal['reason']
                    support_details = dict(kind=proposal['kind'], certificate=proposal['certificate'])
            else:
                scope = _merge_scope(source.scope, annotation.scope) if annotation else source.scope
                reason = _scope_reason(claim.scope, scope, as_of)
                window = evidence_window(claim.scope,scope,as_of)
                if reason == 'evidence_interval_does_not_cover_claim' and window:
                    reason, temporal_partial = None, True
                if reason is None and claim.table:
                    if not link.table_id or annotation is None:
                        reason = 'table_annotation_missing'
                    elif engine.mode != 'strict':
                        reason = 'table_physical_verification_required'
                    elif asdict(claim.table) != asdict(annotation.relation):
                        reason = 'table_relation_mismatch'
                    else:
                        verdict = 'supports'
                elif reason is None and claim.fact:
                    if not link.fact_id or annotation is None:
                        reason = 'fact_annotation_missing'
                    elif core['citation_surface_index'](annotation.quote)[0] != core['citation_surface_index'](record.quote)[0]:
                        reason = 'fact_quote_mismatch'
                    else:
                        fact = annotation.fact
                        context = record.context or record.quote
                        values = (scope.entity_label or scope.entity, fact.attribute, fact.value, fact.unit)
                        if any(value and core['citation_literal_span'](context, value) is None for value in values):
                            reason = 'fact_annotation_not_anchored'
                        elif fact.value_type == 'text' and not _literal_value_matches(core,context,fact.value):
                            reason = 'fact_literal_value_mismatch'
                        elif any(core['citation_literal_span'](context,q) is None for q in scope.qualifiers):
                            reason = 'fact_qualifier_not_anchored'
                        elif _value(core, claim.fact.attribute) != _value(core, fact.attribute):
                            reason = 'fact_attribute_mismatch'
                        elif claim.fact.unit != fact.unit:
                            reason = 'fact_unit_mismatch'
                        elif claim.fact.value_type != fact.value_type:
                            reason = 'fact_value_type_mismatch'
                        else:
                            reason = _fact_guard(core, claim, record, fact, scope)
                            if reason is None:
                                left = Decimal(claim.fact.value) if fact.value_type == 'number' else claim.fact.value
                                right = Decimal(fact.value) if fact.value_type == 'number' else fact.value
                                verdict = 'supports' if left == right else 'contradicts'
                elif reason is None and link.record_id in physical:
                    proof=physical[link.record_id]
                    if proof['statement']!=physical_queries.get(link.record_id) or proof['statement']!=claim.text.strip():
                        reason='physical_statement_mismatch'
                    else:
                        verdict=proof['verdict']
                        reason=proof.get('reason')
                        support_details={key:proof[key] for key in ('kind','observed','page','policy')}
                        support_details['regions']=proof.get('boxes',[proof.get('region')])
                        if 'certificate' in proof:
                            support_details['certificate'] = proof['certificate']
                        if proof['kind']=='annual_financial_cell':
                            support_details.update({k:proof[k] for k in ('cells','row','column','unit') if k in proof})
                        if link.record_id in recovered:
                            support_details['recovered_quote']=recovered[link.record_id]
                elif reason is None:
                    if link.fact_id or link.table_id:
                        reason = 'claim_annotation_missing'
                    else:
                        target = core['citation_gorunur_metin'](claim.text).strip()
                        quote = boundary.get(record.record_id,record.quote)
                        # A sentence terminator is not an extra factual claim;
                        # short explicit supports spans may omit it.
                        same = core['citation_surface_index'](target)[0].rstrip('.!?') == core['citation_surface_index'](quote)[0].rstrip('.!?')
                        equivalence = None if same else (annual_streak_evidence(target, quote)
                                                         or multilingual_evidence(target, quote))
                        issue = None if equivalence else core['citation_value_issue'](target, quote)
                        match = None if issue or same or equivalence else core['citation_evidence'](target, {'text': quote})
                        if issue:
                            reason = issue
                        elif not same and not equivalence and match is None:
                            reason = 'deterministic_support_missing'
                        else:
                            if equivalence:
                                support_details = equivalence
                                if record.record_id in boundary:
                                    support_details.update(recovered_quote=quote,authorized_page_boundary=True)
                            elif match is not None:
                                support_details = match.get('support_details', {})
                            surface = core['citation_surface_index'](quote)[0]
                            matches = core['citation_surface_occurrences'](surface, target)
                            verdict = 'supports'
                            if len(matches) == 1:
                                verdict, reason = context_guard(surface, *matches[0])
            if reason:
                verdict = 'unknown' if reason in ('evidence_time_unknown','scope_entity_missing',
                    'evidence_not_deterministically_verified') else 'insufficient'
                reasons.append(reason)
            if verdict == 'supports':
                supporting.append(link.record_id);support_windows.append(window)
                if temporal_partial: partial_records.append(link.record_id)
            if verdict == 'contradicts':
                contradicting.append(link.record_id);contra_windows.append(window)
            edge_decisions.append({'claim_id': claim.id, 'record_id': link.record_id,
                                   'verdict': verdict, 'reason': reason,
                                   'validity_window': window, 'temporal_partial': temporal_partial,
                                   'support_details': support_details})
        if supporting and contradicting and any(overlaps(a,b) for a in support_windows for b in contra_windows): verdict = 'conflicted'
        elif contradicting: verdict = 'contradicts'
        elif supporting and covers(claim.scope,support_windows,as_of): verdict = 'supports'
        elif partial_records:
            verdict = 'insufficient'
            reasons.extend(('evidence_interval_does_not_cover_claim','temporal_coverage_incomplete'))
        elif reasons: verdict = 'insufficient' if any(edge['verdict'] == 'insufficient'
                for edge in edge_decisions if edge['claim_id'] == claim.id) else 'unknown'
        else: verdict = 'unknown';reasons.append('evidence_missing')
        if verdict == 'conflicted': reasons.append('conflicting_authorized_evidence')
        decisions.append(ClaimDecision(claim.id, verdict, sorted(supporting), sorted(contradicting), sorted(set(reasons))))
    verdicts = {decision.claim_id: decision.verdict for decision in decisions}
    group_decisions = []
    for group in ordered:
        verdict = _aggregate([verdicts[member] for member in group.members], group.operator)
        verdicts[group.id] = verdict
        group_decisions.append(GroupDecision(group.id, verdict, list(group.members), group.operator))
    result = ClaimVerificationResult(visible, engine.mode, decisions, group_decisions, evidence)
    rule_details = {(edge['claim_id'], edge['record_id']): edge['support_details']
                    for edge in edge_decisions if edge['support_details']}
    for decision in decisions:
        if decision.verdict != 'supports': continue
        claim = claim_map[decision.claim_id]
        for row in evidence.citations:
            record_ids = sorted(set(row['record_ids']) & set(decision.supporting_records))
            if record_ids:
                details = {rid: rule_details[(claim.id, rid)] for rid in record_ids
                           if (claim.id, rid) in rule_details}
                converted = dict(row, answer=claim.text, claim_id=claim.id,
                    answer_span=[claim.start,claim.end], record_ids=record_ids, occurrence=None)
                if details:
                    converted.update(support_details=details, support_basis=POLICY_VERSION)
                result.citations.append(converted)
    spans = [(claim.start,claim.end,claim.id) for claim in claims]
    spans += [(group.start,group.end,group.id) for group in groups if group.start is not None]
    points = sorted({0,len(visible)} | {p for start,end,_ in spans for p in (start,end)})
    for start,end in zip(points,points[1:]):
        if not visible[start:end].strip(): continue
        ids = sorted(key for left,right,key in spans if left <= start < end <= right)
        states = [verdicts[key] for key in ids]
        status = ('conflicted' if 'conflicted' in states else 'contradicted' if 'contradicts' in states
                  else 'verified' if 'supports' in states else 'unsupported')
        result.coverage.append({'start':start,'end':end,'text':visible[start:end], 'status':status,'claim_ids':ids})
    result.diagnostics = {'schema_version':'2', 'policy_version':POLICY_VERSION,
        'located_tables':{},
        'annotation_authority':'application', 'as_of':as_of, 'edges':edge_decisions,
        'coverage_basis':'explicit_claim_spans', 'automatic_semantic_decomposition':False}
    identity = {'answer':visible,'mode':engine.mode,'alignment':evidence.diagnostics['alignment'],
        'policy':POLICY_VERSION,'as_of':as_of,
        'documents':evidence.diagnostics.get('document_fingerprints', {}),
        'claims':sorted([asdict(c) for c in claims],key=lambda c:c['id']),
        'groups':sorted([asdict(g) for g in groups],key=lambda g:g['id']),
        'links':sorted([asdict(link) for link in links],key=lambda l:(l['claim_id'],l['record_id'])),
        'sources':sorted([asdict(source) for source in source_map.values()],key=lambda s:s['id']),
        'records':sorted([asdict(record) for record in records],key=lambda r:r['record_id']),
        'decisions':sorted([asdict(d) for d in decisions],key=lambda d:d['claim_id']),
        'evidence':sorted(evidence.citations,key=lambda r:tuple(r['record_ids'])),
        'audit':sorted([{key:value for key,value in asdict(a).items() if key != 'record_index'}
                       for a in evidence.audit],key=lambda a:a['record_id'])}
    result.decision_id = hashlib.sha256(json.dumps(identity,sort_keys=True,ensure_ascii=False,
                                                 separators=(',',':')).encode()).hexdigest()
    cancel.check()
    return result
