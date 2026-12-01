"""Construct physical header ancestry and locate complete row labels."""
from ._legacy import citation_literal_span
from ._row_projection import bounds, surface
from ._table_hypotheses import SCALAR, centre


def contains(parent, child, tolerance):
    return parent[0] - tolerance <= child[0] and child[2] <= parent[2] + tolerance


def header_tree(cells, words, height):
    """Use original cell spans for ancestry and ink spans for alignment."""
    unique = {tuple(sorted(cell['ids'])): cell for cell in cells if cell['ids']}
    nodes = []
    for cell in sorted(unique.values(), key=lambda item: (centre(item['box'])[1], item['box'][0])):
        nodes.append(dict(ids=cell['ids'], text=cell['text'], box=cell['box'],
                          ink_box=bounds(words, cell['ids']), parent=None))
    tolerance = height * 0.10
    for index, node in enumerate(nodes):
        eligible = []
        for previous, parent in enumerate(nodes[:index]):
            if (contains(parent['box'], node['box'], tolerance)
                    and centre(parent['ink_box'])[1] + height * .25 < centre(node['ink_box'])[1]):
                eligible.append(previous)
        if eligible:
            # Nearest enclosing predecessor defines one ancestry edge. Equal
            # predecessors would make the hierarchy ambiguous.
            highest = max(centre(nodes[p]['ink_box'])[1] for p in eligible)
            nearest = [p for p in eligible if abs(centre(nodes[p]['ink_box'])[1] - highest) < tolerance]
            if len(nearest) != 1:
                return [], 'table_header_ancestry_ambiguous'
            node['parent'] = nearest[0]
    parents = {node['parent'] for node in nodes if node['parent'] is not None}
    leaves = []
    for index, node in enumerate(nodes):
        if index in parents:
            continue
        ancestry = []
        current = index
        while current is not None:
            ancestry.append(nodes[current])
            current = nodes[current]['parent']
        leaves.append(dict(**node, path=list(reversed(ancestry))))
    leaves.sort(key=lambda node: centre(node['ink_box'])[0])
    for left, right in zip(leaves, leaves[1:]):
        if left['box'][2] > right['box'][0] + tolerance:
            return [], 'table_leaf_headers_overlap'
    return leaves, None


def query_headers(query, leaves):
    """Match an entire suffix down to a leaf, preserving printed units."""
    found = []
    requested = surface(query['column'])
    for index, leaf in enumerate(leaves):
        texts = [node['text'] for node in leaf['path']]
        names = set()
        for start in range(len(texts)):
            suffix = texts[start:]
            names.add(surface(' '.join(suffix)))
            names.add(surface(' / '.join(suffix)))
        if requested not in names:
            continue
        inherited = ' '.join(texts)
        required = (query.get('scope'), query.get('year'))
        if any(item and citation_literal_span(inherited, str(item)) is None for item in required):
            continue
        found.append(index)
    return found


def row_labels(query, row):
    """Yield exact compound stub paths before the scalar columns."""
    parts, ids = [], []
    for offset, cell in enumerate(row):
        if not cell['ids']:
            continue
        if SCALAR.fullmatch(cell['text']):
            break
        parts.append(cell['text'])
        ids.extend(cell['ids'])
        names = {surface(' '.join(parts)), surface(' / '.join(parts))}
        if surface(query['row']) in names:
            yield tuple(dict.fromkeys(ids)), offset + 1


def sample_rows(table, target, start, height):
    """Use immediate geometrically compatible rows to estimate track spread."""
    row = table['rows'][target]
    selected = [row[start:]]
    for offset in (1, -1):
        index = target + offset
        previous_y = centre(row[0]['box'])[1]
        while 0 <= index < len(table['rows']) and len(selected) < 9:
            peer = table['rows'][index]
            if len(peer) != len(row) or not peer:
                break
            y = centre(peer[0]['box'])[1]
            if abs(y - previous_y) > 5 * height:
                break
            if not any(SCALAR.fullmatch(cell['text']) for cell in peer[start:] if cell['ids']):
                break
            if any(set(a['ids']) & set(b['ids']) for a, b in zip(row[start:], peer[start:])):
                break
            selected.append(peer[start:])
            previous_y = y
            index += offset
    return selected
