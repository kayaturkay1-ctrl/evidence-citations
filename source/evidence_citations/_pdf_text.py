"""Physical text views with shared glyph coordinates, without fuzzy matching.

PDF content order and position order may differ. Both complete streams are
indexed once; matches are deduplicated by physical rectangles, not by text.
No stream is made by discarding inconvenient words or changing column values.
"""


class PageTextIndex(tuple):
    """Tuple-compatible primary index with additional complete reading orders."""
    def __new__(cls, views):
        value = super().__new__(cls, views[0][1])
        value.views = tuple(views)
        value.line_bounds = tuple(_line_bounds(views[0][1][1]).items())
        return value


def page_views(index):
    return getattr(index, 'views', (('position', index),))


def select_view(index, order=None):
    order = order or 'position'
    return next((view for name, view in page_views(index) if name == order), None)


def closed_paragraph(view, start, end):
    """Recognize a few closed full-block forms using original glyph geometry.

    A newline alone is not evidence of a boundary. Every word-bearing glyph in
    the block must be quoted, and the next overlapping-column block must have
    a physical paragraph gap. Conditions/refutations are checked separately.
    """
    import re
    surface,glyphs=view
    quote=surface[start:end].strip()
    kind=None
    if re.search(r'\betc\.$',quote,re.I):
        kind='terminal-abbreviation'
    elif (re.match(r'^[-•\x07*+]\s',quote) and quote.endswith(')')
          and quote.count('(')==quote.count(')')):
        kind='complete-bullet'
    elif re.match(r'^\+\d{1,3}\s',quote) and re.search(r'\b\d{5}\b',quote):
        kind='contact-block'
    if kind is None:
        return None
    selected=[g for i,g in enumerate(glyphs[start:end],start)
              if g is not None and not surface[i].isspace()]
    blocks={g[0] for g in selected}
    if len(blocks)!=1:
        return None
    block=next(iter(blocks))
    if any(g and g[0]==block and not surface[i].isspace() and not start<=i<end
           for i,g in enumerate(glyphs)):
        return None
    left=min(g[2][0] for g in selected);right=max(g[2][2] for g in selected)
    bottom=max(g[2][3] for g in selected)
    height=sorted(g[2][3]-g[2][1] for g in selected)[len(selected)//2]
    following=[g[2][1] for g in glyphs if g and g[0]!=block
               and min(right,g[2][2])>max(left,g[2][0]) and g[2][1]>=bottom]
    if not following or min(following)-bottom<max(2,height*.25):
        return None
    lines={g[:2] for g in selected}
    return kind if kind!='contact-block' or len(lines)>=3 else None


def _line_bounds(glyphs):
    bounds = {}
    for glyph in glyphs:
        if glyph is None:
            continue
        block_id, line_id, box = glyph
        key = (block_id, line_id)
        if key not in bounds:
            bounds[key] = list(box)
        else:
            b = bounds[key]
            b[:] = [min(b[0], box[0]), min(b[1], box[1]),
                    max(b[2], box[2]), max(b[3], box[3])]
    return bounds


def column_context(view, start, end, line_bounds=None):
    """Exclude adjacent columns from context only when a physical gutter exists.

    Matching still uses the complete page. A gutter needs horizontally disjoint
    lines with overlapping vertical extents; mere indentation is insufficient.
    Spanning headings and same-column qualifiers remain in the context. Quotes
    spanning columns fall back to the complete stream without any filtering.
    """
    surface, glyphs = view
    bounds = _line_bounds(glyphs) if line_bounds is None else dict(line_bounds)
    target = {g[:2] for g in glyphs[start:end] if g is not None}
    if not target:
        return surface, start, end
    boxes = [bounds[b] for b in target]
    left = min(b[0] for b in boxes)
    right = max(b[2] for b in boxes)
    gutters_left, gutters_right = [], []
    for block, b in bounds.items():
        if block in target or not any(min(b[3], t[3]) > max(b[1], t[1]) for t in boxes):
            continue
        if b[2] + 2 < left:
            gutters_left.append((b[2] + left) / 2)
        elif b[0] - 2 > right:
            gutters_right.append((right + b[0]) / 2)
    lo = max(gutters_left, default=float('-inf'))
    hi = min(gutters_right, default=float('inf'))
    excluded = {block for block, b in bounds.items() if b[2] < lo or b[0] > hi}
    if not excluded:
        return surface, start, end
    chars, begin, finish = [], 0, 0
    for i, (char, glyph) in enumerate(zip(surface, glyphs)):
        if i == start:
            begin = len(chars)
        if i == end:
            finish = len(chars)
        if glyph is None or glyph[:2] not in excluded:
            chars.append(char)
    if end == len(surface):
        finish = len(chars)
    return ''.join(chars), begin, finish


def build_index(page, normalize, backend):
    flags = backend.TEXTFLAGS_RAWDICT & ~backend.TEXT_PRESERVE_IMAGES
    blocks = page.get_text('rawdict', sort=False, flags=flags).get('blocks', [])
    content = []
    for block_id, block in enumerate(blocks):
        chars, glyphs = [], []
        for line_id, line in enumerate(block.get('lines', [])):
            for span in line.get('spans', []):
                for char in span.get('chars', []):
                    for value in char.get('c', ''):
                        chars.append(value)
                        glyphs.append((block_id, line_id, char['bbox']))
            chars.append('\n');glyphs.append(None)
        if chars:
            content.append((block['bbox'], ''.join(chars), glyphs))
    def prepare(rows):
        raw = ''.join(row[1] for row in rows)
        glyphs = [glyph for row in rows for glyph in row[2]]
        surface, positions = normalize(raw)
        return surface, [glyphs[i] for i in positions]
    positioned = sorted(content, key=lambda row:(row[0][3], row[0][0]))
    primary = prepare(positioned)
    views = [('position', primary)]
    if [row[0] for row in content] != [row[0] for row in positioned]:
        views.append(('content', prepare(content)))
    return PageTextIndex(views)


def find_matches(page, quote, context, index, occurrences, backend):
    located = {}
    for order, (surface, glyphs) in page_views(index):
        scopes = occurrences(surface, context) if context else [(0, len(surface))]
        for start, end in occurrences(surface, quote):
            if not any(left <= start and end <= right for left, right in scopes):
                continue
            lines = {}
            for glyph in glyphs[start:end]:
                if glyph is None:
                    continue
                block, line, bbox = glyph
                key = (block, line)
                if key in lines:
                    lines[key].include_rect(bbox)
                else:
                    lines[key] = backend.Rect(bbox)
            rects = []
            for rect in lines.values():
                rect = rect * page.rotation_matrix & page.rect
                if rect.is_empty:
                    continue
                rects.append([max(0, rect.x0/page.rect.width), max(0, rect.y0/page.rect.height),
                              min(1, rect.x1/page.rect.width), min(1, rect.y1/page.rect.height)])
            if rects:
                key = tuple(sorted(tuple(rect) for rect in rects))
                located.setdefault(key, {'rects':rects, 'text_order':order})
    return list(located.values())
