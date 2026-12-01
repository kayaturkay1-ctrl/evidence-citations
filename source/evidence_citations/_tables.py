"""Physical checks for explicitly annotated, axis-aligned PDF tables.

A numeric cell alone is insufficient: its row label must share a baseline, its
column header must be above it, and all declared units/footnotes must be found
in the authorized region. Complex/merged/rotated tables fail conservatively.
"""
from .claims import TableEvidence
from ._table_layout import verify_layout


def table_checker(core, checks, diagnostics):
    def check(entry, spans, indexes, pdf):
        spec = checks.get(entry.get('record_id'))
        if spec is None:
            return 'supports', None, None
        spec = TableEvidence(**spec)
        record_id = entry['record_id']
        report = {'verified': False, 'page': spec.page, 'cells': {}}
        diagnostics.setdefault('table_decisions', {})[record_id] = report
        def reject(reason):
            report['reason'] = reason
            return 'insufficient', 'table-geometry-1', reason
        if spec.layout is not None:
            reason=verify_layout(core,spec,spans,indexes,pdf,report)
            return reject(reason) if reason else ('supports','table-geometry-2',None)
        if spec.relation.column_groups:
            return reject('table_column_groups_require_layout')
        if spec.page > pdf.page_count or not any(span['page'] == spec.page for span in spans):
            return reject('table_page_mismatch')
        page = pdf[spec.page - 1]
        if page.rotation:
            return reject('table_rotation_unsupported')
        if spec.page not in indexes:
            indexes[spec.page] = core['citation_pdf_index'](page)
        region = spec.region
        def locate(text):
            matches = core['citation_pdf_matches'](page, text, '', indexes[spec.page])
            found = []
            for match in matches:
                rects = match['rects']
                if rects and all(region[0] <= x0 and region[1] <= y0 and x1 <= region[2] and y1 <= region[3]
                                 for x0,y0,x1,y1 in rects):
                    found.append(rects)
            return found[0] if len(found) == 1 else None
        rel = spec.relation
        for name, text in [('row', rel.row), ('column', rel.column), ('value', rel.value)]:
            rects = locate(text)
            if rects is None or len(rects) != 1:
                return reject('table_' + name + '_ambiguous_or_missing')
            report['cells'][name] = rects
        row, header, value = (report['cells'][key][0] for key in ('row','column','value'))
        middle = lambda rect: ((rect[0]+rect[2])/2, (rect[1]+rect[3])/2)
        if abs(middle(row)[1]-middle(value)[1]) > max(row[3]-row[1], value[3]-value[1]) * .6:
            return reject('table_row_alignment_mismatch')
        if row[2] > value[0] or header[3] >= value[1]:
            return reject('table_header_or_row_order_mismatch')
        # Text widths differ; require column overlap without borrowing a neighbour.
        if min(header[2], value[2]) <= max(header[0], value[0]):
            return reject('table_column_alignment_mismatch')
        if rel.unit:
            # Units must be attached to the verified header or value text itself.
            if (core['citation_literal_span'](rel.column, rel.unit) is None and
                    core['citation_literal_span'](rel.value, rel.unit) is None):
                return reject('table_unit_not_bound_to_header_or_value')
        for i, footnote in enumerate(rel.footnotes):
            rects = locate(footnote)
            if rects is None or min(rect[1] for rect in rects) <= value[1]:
                return reject('table_footnote_missing_or_misplaced')
            report['cells'][f'footnote-{i}'] = rects
        # The quote location must actually contain this value cell.
        if not any(span['page'] == spec.page and any(
                x0 <= middle(value)[0] <= x1 and y0 <= middle(value)[1] <= y1
                for x0,y0,x1,y1 in span['rects']) for span in spans):
            return reject('table_value_outside_quote')
        report['verified'] = True
        return 'supports', 'table-geometry-1', None
    return check
