"""Worker-owned table proofs combining hierarchy and robust global assignment.

The claim's amount is passed only to the final cell comparator. Competing
row/header/value identities are retained across layout hypotheses. A structural
ambiguity yields an explicit abstention within this recovery route.
"""
from statistics import median
import re

from ._row_projection import bounds, surface
from ._table_assignment import POLICY, cost_intervals, possible_columns, robust_tracks
from ._table_headers import header_tree, query_headers, row_labels, sample_rows
from ._table_hypotheses import QUALIFIER, SCALAR, centre


METHOD = 'hierarchical-selective-pixel-assignment-3'
MAX_WORDS = 18000
MAX_MATCHING_ROWS = 32
MAX_HEADER_NODES = 64
MAX_CANDIDATES = 256
MARKER = re.compile(r'[*†‡]|(?<=\d)[a-z]$', re.I)


def abstention(query, reason, diagnostics):
    # A physical proposal with an empty anchor cannot create a PDF highlight.
    # The graph retains this reason when the source/claim eligibility holds.
    return dict(kind='table_inference', statement=query['statement'], verdict='insufficient',
                observed='', reason=reason, anchor_boxes=[], boxes=[], region=[],
                certificate=dict(method=METHOD, status='abstained', alternatives=diagnostics,
                                 asserted_value_used_for_selection=False))


def condition_guard(words, table, row, header, height):
    region = table['box']
    nearby = [(index, word) for index, word in enumerate(words)
              if region[0] - height <= centre(word)[0] <= region[2] + height
              and region[1] - height <= centre(word)[1] <= region[3] + 3 * height]
    condition_words = [index for index, word in nearby if MARKER.search(word[4])]
    inherited_ids = set(row)
    for node in header['path']:
        inherited_ids.update(node['ids'])
    inherited = ' '.join(words[index][4] for index in sorted(inherited_ids))
    printed = ' '.join(word[4] for _, word in nearby)
    if condition_words or QUALIFIER.search(inherited) or QUALIFIER.search(printed):
        return dict(reason='table_condition_requires_resolution', marker_words=condition_words)
    return None


def applicable_headers(table, label, first_cell, words, height):
    # Stub labels are excluded by the span boundary, while parent headers
    # spanning multiple data columns remain available for inheritance.
    label_box = bounds(words, label)
    headers = [cell for cell in table['headers']
               if cell['ids'] and cell['box'][2] > first_cell['box'][0] + height * .10
               and centre(bounds(words, cell['ids']))[1] < centre(label_box)[1]]
    return header_tree(headers, words, height)


def interpret_row(query, table, row_index, label, start, words, height, cancel, pixels):
    row = table['rows'][row_index]
    values = row[start:]
    if not 2 <= len(values) <= POLICY.maximum_columns:
        return [], 'table_column_count_unsupported'
    if len(table['headers']) > MAX_HEADER_NODES:
        return [], 'table_header_budget_exceeded'
    leaves, error = applicable_headers(table, label, values[0], words, height)
    if error:
        return [], error
    targets = query_headers(query, leaves)
    if not targets:
        return [], 'table_complete_heading_missing'
    if not 1 <= len(leaves) <= min(len(values), POLICY.maximum_headers):
        return [], 'table_header_assignment_infeasible'
    peers = sample_rows(table, row_index, start, height)
    tracks = robust_tracks(peers, height)
    lower, upper = cost_intervals(leaves, tracks, height)
    assignments = [possible_columns(lower, upper, target) for target in targets]
    pixel = dict(status='not_required', certificate=dict(active_boundaries=0))
    # Invoke the visual measurement only for feasible competing assignments.
    # Infinite geometry costs cannot be repaired by adding a pixel cost.
    if any(len(columns) > 1 for columns, _ in assignments):
        from ._table_pixels import fuse_costs
        pixel = pixels.measure(table, leaves, values, tracks, height,
                               POLICY.coordinate_radius_heights * height)
        if pixel['status'] == 'unavailable':
            return [], 'table_pixel_evidence_unavailable'
        if pixel['status'] == 'measured':
            lower, upper = fuse_costs(lower, upper, pixel)
            assignments = [possible_columns(lower, upper, target) for target in targets]
    candidates = []
    for target, (columns, assignment) in zip(targets, assignments):
        cancel.check()
        if not columns:
            return [], 'table_header_assignment_infeasible'
        header = leaves[target]
        condition = condition_guard(words, table, label, header, height)
        header_ids = tuple(sorted({index for node in header['path'] for index in node['ids']}))
        for column in columns:
            value = values[column]
            # Blank cells retain a physical slot. An empty slot cannot supply
            # a number, even when the proposed number happens to be zero.
            identity = (label, header_ids, value['ids'], tuple(value['box']) if not value['ids'] else ())
            candidates.append(dict(
                identity=identity, label=label, header=header, value=value, row=row,
                table_box=table['box'], assignment=assignment, condition=condition,
                peer_rows=len(peers), row_index=row_index, pixel=pixel,
            ))
    return candidates, None


def resolve(query, quote, extracted, cancel, pixels):
    words, views = extracted
    if not words:
        return None
    if len(words) > MAX_WORDS:
        return abstention(query, 'table_word_budget_exceeded', [])
    heights = [word[3] - word[1] for word in words if word[3] > word[1]]
    if not heights:
        return abstention(query, 'table_invalid_geometry', [])
    height = median(heights)
    # The binding query deliberately has no proposed numeric value.
    binding = {key: query.get(key) for key in ('row', 'column', 'year', 'scope')}
    candidates, diagnostics, failures = [], [], []
    matched_rows = 0
    for view in views:
        cancel.check()
        for table in view['tables']:
            for row_index, row in enumerate(table['rows']):
                for label, start in row_labels(binding, row):
                    cancel.check()
                    matched_rows += 1
                    if matched_rows > MAX_MATCHING_ROWS:
                        return abstention(query, 'table_row_budget_exceeded', diagnostics)
                    proposals, error = interpret_row(binding, table, row_index, label, start, words, height, cancel, pixels)
                    diagnostics.append(dict(view=view['name'], row_words=list(label),
                                            candidates=len(proposals), reason=error))
                    if error == 'table_pixel_evidence_unavailable':
                        diagnostics[-1]['pixel_error'] = pixels.last_error
                    if error:
                        failures.append(error)
                    for proposal in proposals:
                        proposal['view'] = view['name']
                        candidates.append(proposal)
                    if len(candidates) > MAX_CANDIDATES:
                        return abstention(query, 'table_candidate_budget_exceeded', diagnostics)
    if not matched_rows:
        return None
    if any(view.get('incomplete') for view in views):
        return abstention(query, 'table_hypothesis_budget_exceeded', diagnostics)
    if not candidates:
        return abstention(query, failures[0] if failures else 'table_binding_missing', diagnostics)
    identities = {proposal['identity'] for proposal in candidates}
    if len(identities) != 1:
        return abstention(query, 'table_competing_bindings', diagnostics)
    if failures:
        return abstention(query, 'table_incomplete_structural_hypotheses', diagnostics)
    # A repeated method name carries no statistical weight. Agreement concerns
    # the original word identities, not the number of matching parsers.
    if any(proposal['condition'] for proposal in candidates):
        guards = [proposal['condition'] for proposal in candidates if proposal['condition']]
        return abstention(query, guards[0]['reason'], diagnostics + guards)
    selected = candidates[0]
    row_ids = tuple(dict.fromkeys(index for cell in selected['row'] for index in cell['ids']))
    row_text = ' '.join(cell['text'] for cell in selected['row'] if cell['ids'])
    if surface(quote) != surface(row_text):
        return abstention(query, 'table_complete_row_quote_mismatch', diagnostics)
    value = selected['value']
    if not value['ids']:
        return abstention(query, 'table_blank_cell_has_no_numeric_value', diagnostics)
    if not SCALAR.fullmatch(value['text']):
        return abstention(query, 'table_scalar_interpretation_required', diagnostics)
    from ._physical_relations import cell_value_verdict
    verdict, reason = cell_value_verdict(query['value'], value['text'])
    header_ids = selected['identity'][1]
    certificate = dict(
        method=METHOD, status='bound', row_words=list(selected['label']),
        heading_words=list(header_ids), value_words=list(value['ids']),
        heading_path=[node['text'] for node in selected['header']['path']],
        declared_scope={key: binding[key] for key in ('year','scope') if binding[key]},
        asserted_value_used_for_selection=False, alternatives=diagnostics,
        assignments=[dict(view=proposal['view'], peer_rows=proposal['peer_rows'],
                          **proposal['assignment']) for proposal in candidates],
        pixels=[dict(view=proposal['view'], status=proposal['pixel']['status'],
                     **proposal['pixel']['certificate']) for proposal in candidates],
        robustness_scope=('fixed words, grouping, header topology and track scale; '
                          'finite raster path family and bounded pixel weight'),
    )
    return dict(
        kind='table_projection', statement=query['statement'], observed=value['text'],
        verdict=verdict, reason=reason, row_text=row_text,
        anchor_boxes=[bounds(words, row_ids)], region=list(selected['table_box']),
        boxes=[bounds(words, group) for group in (selected['label'], header_ids, value['ids'])],
        quote_boxes=[list(words[index][:4]) for index in row_ids], certificate=certificate,
    )
