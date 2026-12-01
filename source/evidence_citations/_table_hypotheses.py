"""Resolve literal cell claims across alternative physical table structures.

The asserted value is withheld during structure selection. Cell identity uses
the PDF word indices, so equal numbers in different cells remain distinct.
All hypotheses are bounded, worker-owned and derived from the source page.
"""
from collections import OrderedDict, defaultdict
from bisect import bisect_left
from inspect import signature
import re

from . import _legacy
from ._runtime import fitz

MODE = "stable"
POLICY = "table-structure-alternatives-2-empty-slots"
SETTINGS = (
    ("lines", {"strategy": "lines"}),
    ("strict", {"strategy": "lines_strict"}),
    ("text", {"strategy": "text", "min_words_vertical": 3}),
    ("text_tight", {"strategy": "text", "min_words_vertical": 3,
                    "text_x_tolerance": 2, "text_y_tolerance": 2}),
)
SCALAR = re.compile(r"[+−-]?[€$£]?(?:\d[\d,. ]*|\(\d[\d,. ]*\))(?:%| million| billion| thousand)?", re.I)
QUALIFIER = re.compile(r"\b(?:unless|except|only|excluding|subject to|provided that|if|sauf|haric)\b|[*†‡]", re.I)
_cache = OrderedDict()


def normalized(text):
    return ' '.join(re.findall(r'\w+', _legacy.citation_fold(text)))


def centre(box):
    return ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)


def word_cell(box, words, positions=None):
    if positions is None:
        candidates = range(len(words))
    else:
        # Narrow by vertical centre, retaining the PDF's original word order.
        start = bisect_left(positions, (box[1], -1))
        end = bisect_left(positions, (box[3], -1))
        candidates = sorted(index for _, index in positions[start:end])
    indices = tuple(i for i in candidates
                    if box[0] <= centre(words[i])[0] < box[2]
                    and box[1] <= centre(words[i])[1] < box[3])
    if not indices:
        return dict(box=tuple(box), ids=(), parts=[], text='')
    lines = defaultdict(list)
    for i in indices:
        lines[words[i][5:7]].append(i)
    ordered = sorted(lines.values(), key=lambda row: (min(words[i][1] for i in row), min(words[i][0] for i in row)))
    parts = [' '.join(words[i][4] for i in sorted(row, key=lambda i: words[i][0])) for row in ordered]
    return dict(box=tuple(box), ids=indices, parts=parts, text=' '.join(parts))


def extract(page, cancel, digest=None):
    # The caller holds PDF_LOCK. Cached objects contain plain words and boxes,
    # and are read-only throughout candidate selection.
    key = (digest, fitz.VersionBind, page.number, tuple(page.rect), page.rotation,
           bool(fitz.TOOLS.set_small_glyph_heights()), POLICY)
    if digest and key in _cache:
        cancel.check()
        _cache.move_to_end(key)
        return _cache[key]
    words = page.get_text('words')
    positions = sorted((centre(word)[1], i) for i, word in enumerate(words))
    supports_paths = 'paths' in signature(page.find_tables).parameters
    views = []
    for name, settings in SETTINGS:
        cancel.check()
        tables = []
        incomplete = False
        # Both axes of the text strategies derive edges from words. Graphics
        # are unused for those edges and can be omitted from that call.
        paths = {'paths': []} if supports_paths and settings['strategy'] == 'text' else {}
        for table in page.find_tables(**settings, **paths).tables:
            cancel.check()
            if table.row_count > 256 or table.col_count > 32 or len(table.cells) > 4096:
                incomplete = True
                continue
            # Text grids end at the last numeric column's ink. A wider header
            # on that same printed line still belongs to the outermost cell.
            # Complete only physical lines already intersecting the region.
            boundary = list(table.bbox)
            if name.startswith('text'):
                intersecting_lines = {w[5:7] for w in words
                                      if w[0] < boundary[2] and w[2] > boundary[0]
                                      and boundary[1] <= centre(w)[1] <= boundary[3]}
                members = [w for w in words if w[5:7] in intersecting_lines]
                if members:
                    boundary[0] = min(boundary[0], min(w[0] for w in members))
                    boundary[2] = max(boundary[2], max(w[2] for w in members))
            cache = {}
            rows = []
            for native_row in table.rows:
                cancel.check()
                row = []
                for box in native_row.cells:
                    if box is None:
                        continue
                    expanded = list(box)
                    if abs(box[0]-table.bbox[0]) < .01:
                        expanded[0] = boundary[0]
                    if abs(box[2]-table.bbox[2]) < .01:
                        expanded[2] = boundary[2] + .01
                    cell_key = tuple(expanded)
                    if cell_key not in cache:
                        cache[cell_key] = word_cell(expanded, words, positions)
                    cell = cache[cell_key]
                    if cell and not any(c['box'] == cell['box'] for c in row):
                        row.append(cell)
                rows.append(sorted(row, key=lambda c: c['box'][0]))
            data_rows = []
            for index, row in enumerate(rows):
                if (len(row) >= 3 and re.search(r'[^\W\d_]', row[0]['text'])
                        and sum(bool(SCALAR.fullmatch(c['text'])) for c in row[1:]) >= 2):
                    data_rows.append(index)
            if len(data_rows) < 2:
                continue
            first = data_rows[0]
            headers = [cell for row in rows[:first] for cell in row]
            if table.header.external:
                headers += [word_cell(box, words, positions) for box in table.header.cells if box]
            headers = list({c['ids']: c for c in headers if c and c['ids']}.values())
            tables.append(dict(box=tuple(boundary), rows=rows[first:], headers=headers))
        views.append(dict(name=name, tables=tables, incomplete=incomplete))
    result = (words, views)
    if digest and len(words) <= 20000:
        _cache[key] = result
        while len(_cache) > 8:
            _cache.popitem(last=False)
    return result


def heading_paths(headers, value, heading):
    x = centre(value['box'])[0]
    eligible = sorted((h for h in headers if h['box'][0] <= x <= h['box'][2]
                       and centre(h['box'])[1] < centre(value['box'])[1]),
                      key=lambda h: (centre(h['box'])[1], h['box'][0]))
    for start in range(len(eligible)):
        for end in range(start + 1, min(len(eligible), start + 5) + 1):
            path = eligible[start:end]
            if normalized(' '.join(c['text'] for c in path)) == heading:
                yield path, eligible


def candidates(query, table, words):
    found = []
    row_name, column_name = normalized(query['row']), normalized(query['column'])
    for row in table['rows']:
        if not row or normalized(row[0]['text']) != row_name:
            continue
        label = row[0]
        for value in row[1:]:
            if not SCALAR.fullmatch(value['text']):
                continue
            for heading, parents in heading_paths(table['headers'], value, column_name):
                if label['box'][2] > value['box'][0] + .2:
                    continue
                anchors = [label] + parents
                context = ' '.join(c['text'] for c in anchors)
                required = [query.get('year'), query.get('scope')]
                if any(item and normalized(item) not in normalized(context) for item in required):
                    continue
                # An unparsed exception anywhere in this local table context
                # blocks this new path. The ordinary verifier still handles
                # supported conditional forms through its existing rules.
                box = table['box']
                nearby = ' '.join(w[4] for w in words
                                  if box[0] <= centre(w)[0] <= box[2]
                                  and box[1]-20 <= centre(w)[1] <= box[3]+20)
                if QUALIFIER.search(nearby):
                    continue
                identity = (label['ids'], tuple(sorted({i for h in heading for i in h['ids']})), value['ids'])
                found.append(dict(identity=identity, row=label, heading=heading, parents=parents,
                                  value=value, row_cells=row, region=box))
    return list({c['identity']: c for c in found}.values())


def resolve(query, page, extracted):
    if MODE == 'repair':
        return None
    words, views = extracted
    outcomes = []
    for view in views:
        relevant = []
        for table in view['tables']:
            has_row = any(row and normalized(row[0]['text']) == normalized(query['row']) for row in table['rows'])
            if not has_row:
                continue
            relevant.append(table)
        if not relevant:
            continue
        selected = [c for table in relevant for c in candidates(query, table, words)]
        selected = list({c['identity']: c for c in selected}.values())
        outcomes.append((view['name'], selected))
        if MODE == 'single' and selected:
            break
    nonempty = [(name, cells) for name, cells in outcomes if cells]
    if not nonempty:
        return None
    identities = {c['identity'] for _, cells in nonempty for c in cells}
    agreed = len(identities) == 1 and all(len(cells) == 1 for _, cells in outcomes)
    if MODE == 'stable' and len(outcomes) < 2:
        return None
    selected = nonempty[0][1][0]
    from ._physical_relations import cell_value_verdict
    verdict, reason = cell_value_verdict(query['value'], selected['value']['text'])
    if not agreed:
        verdict, reason = 'insufficient', 'table_structure_disagreement'
    row_boxes = [c['box'] for c in selected['row_cells']]
    row_region = [min(b[0] for b in row_boxes), min(b[1] for b in row_boxes),
                  max(b[2] for b in row_boxes), max(b[3] for b in row_boxes)]
    certificate = dict(
        method=POLICY, mode=MODE, consistent=agreed,
        alternatives=[dict(method=name, matches=len(cells),
                           cells=[list(c['value']['ids']) for c in cells]) for name, cells in outcomes],
        row_words=list(selected['row']['ids']),
        heading_words=list(selected['identity'][1]),
        value_words=list(selected['value']['ids']),
        value_box=list(selected['value']['box']),
        asserted_value_used_for_selection=False,
    )
    return dict(kind='table_structure', statement=query['statement'], observed=selected['value']['text'],
                verdict=verdict, reason=reason, anchor_boxes=[row_region],
                row_text=' '.join(cell['text'] for cell in selected['row_cells'] if cell['ids']),
                quote_word_ids=[index for cell in selected['row_cells'] for index in cell['ids']],
                quote_boxes=[list(words[index][:4]) for cell in selected['row_cells'] for index in cell['ids']],
                region=list(selected['region']), boxes=[list(c['box']) for c in [selected['row'], *selected['heading'], selected['value']]],
                value_word_boxes=[list(words[i][:4]) for i in selected['value']['ids']],
                certificate=certificate)
