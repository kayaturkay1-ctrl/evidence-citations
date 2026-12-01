"""Gutter-partition column model (experimental; no decision uses it unless enabled).

Column structure is read from the whole table body instead of from the cited row alone. On the
lines of the body around the cited row, the union of the printed entries' horizontal extents
forms ink spans; the empty vertical strips between them are gutters. A column is a span.

  partition(...)   spans of the body block, the span of every entry of the cited row, the lines
                   that support each span, and the gutters' widths.
  heading_span(...) the single span a heading's ink overlaps, or None.
  radius(...)      the robustness radius rho: if every word moves horizontally by less than rho,
                   the spans that matter, the entry-to-span map and the heading-to-span map are
                   unchanged (each relevant gutter is wider than 2 rho, and the heading is more
                   than rho away from every other span).

The model reads word positions and text only, never the claimed amount, so a selection made with
it is value-independent in the sense of Eq. (1) of the article.
"""
from fractions import Fraction
from statistics import median

from ._table_hypotheses import centre

# Thresholds as exact rationals (radius iteration 2, docs/column_model/astra_round10_radius_iteration2.md):
# with Fraction coordinates (column_witness) every predicate and margin is evaluated exactly; with float
# coordinates the arithmetic stays float, as before.
LINE_SEP = Fraction(2, 5)    # two words share a baseline when their centres are closer (heights)
RUN_T = Fraction(57, 100)    # a word joins a run below this gap (heights)
ROW_LIKE = Fraction(1, 2)    # a line this close to the cited row's centre is row-like (heights)
GUTTER = Fraction(1, 2)      # the narrowest gap that separates two spans (heights)
BLOCK_GAP = Fraction(7, 2)   # the block walk crosses vertical gaps up to this (heights)
HALF = Fraction(1, 2)
BOUNDARY_WIDTH = Fraction(1, 4)  # the placements u in [0, 1/4] of the region's limits (round 12)
INF = float("inf")


def limits(row_box, tracks, height, u=0):
    """The region's left admission limit, the value-region cut and the right admission limit at
    placement u (heights): one height left of the row box, one height left of the first track and
    two heights right of the last track at u = 0, each moved outward by u heights (round 12)."""
    return (row_box[0] - (1 + u) * height, tracks[0][0] - (1 + u) * height,
            max(t[2] for t in tracks) + (2 + u) * height)


def row_line(tracks):
    """The cited row's line: the vertical centre of its cells, not of its label (a wrapped label's
    box centre falls between its lines)."""
    return (min(t[1] for t in tracks) + max(t[3] for t in tracks)) / 2


def _bounds(words, ids):
    return (min(words[i][0] for i in ids), min(words[i][1] for i in ids),
            max(words[i][2] for i in ids), max(words[i][3] for i in ids))


def _lines(words, ids, height):
    lines = []
    for i in sorted(ids, key=lambda i: centre(words[i])[1]):
        if lines and abs(centre(words[i])[1] - lines[-1][0]) < LINE_SEP * height:
            lines[-1][1].append(i)
        else:
            lines.append([centre(words[i])[1], [i]])
    return [(y, ids) for y, ids in lines]


def _fragments(words, ids, height):
    """Word runs of one line: a word joins the run when its gap to the run's covered extent (the
    largest right edge so far) is below .57 heights. The same gaps define _run_margin, so a run
    keeps its words while every word moves by less than half of that margin (round 4: comparing
    with the previous word's right edge instead could split a run inside the stated margin)."""
    cells, edge = [], None
    for i in sorted(ids, key=lambda j: words[j][0]):
        if cells and Fraction(words[i][0]) - Fraction(edge) < RUN_T * Fraction(height):
            cells[-1].append(i)
            edge = max(edge, words[i][2])
        else:
            cells.append([i])
            edge = words[i][2]
    return cells


_BAND_CACHE = {}


def _vertical_band(words, top, bottom):
    """Indices, in order, of the printed words whose centre lies in (top, bottom]: body_block's
    vertical test, which does not depend on the placement u. Remembered for that very word list
    (0.8.0.dev33): the gutter witness asks it once per placement."""
    from ._row_projection import _module_state
    key = (id(words), len(words), top, bottom, _module_state())
    cached = _BAND_CACHE.get(key)
    if cached is not None and cached[0] is words:
        return cached[1]
    if len(_BAND_CACHE) > 64:
        _BAND_CACHE.clear()
    # Served only for engine words (str text, float or Fraction coordinates); otherwise None and the
    # caller keeps the former comprehensions, with their evaluation order (0.8.0.dev35).
    def engine_word(w):
        # Record shape first; then str text and coordinates all float or all Fraction (0.8.0.dev37:
        # a mixed box can raise in arithmetic the former comprehension never performed).
        if type(w) not in (tuple, list) or len(w) < 5 or type(w[4]) is not str:
            return False
        kinds = {type(w[k]) for k in range(4)}
        return kinds == {float} or kinds == {Fraction}
    if not all(engine_word(w) for w in words):
        ids = None
    else:
        ids = tuple(i for i, w in enumerate(words) if top < centre(w)[1] <= bottom and w[4].strip())
    _BAND_CACHE[key] = (words, ids)
    return ids


def body_block(words, row_box, tracks, top, height, gap=BLOCK_GAP, below=40, is_figure=None, with_margins=False,
               u=0, trace=None, kept_ids=None):
    """Baselines of the table body around the cited row, as (y, value-region word ids).

    The block runs upward from the cited row to the claimed heading (top) and downward until a
    vertical gap of more than `gap` heights or `below` heights past the row. Stub words count for
    the gaps but not for the spans. The region admits words from one height left of the row box to
    two heights right of the last track; only words in the value region (from one height left of
    the first track) form spans; at placement u these limits move outward by u heights (limits()).
    The cited row's line is its cells' line (row_line). trace: when a list, receives the full
    admitted lines of the block other than the seed (round 12). With is_figure, the block also ends
    at a caption or prose line: a line without a figure that prints one fragment across the
    centres of two or more of the cited row's entries. The body of another table beyond it does
    not witness this table's columns.
    """
    left, x0, right = limits(row_box, tracks, height, u)
    # A word without printed text (a space PyMuPDF reports as a word) is no ink: it takes no part
    # in runs, stops or spans, as in the cited row's own cells (round 9: a blank word joined two
    # entries into one merged cell).
    vband = _vertical_band(words, top, row_box[3] + below * height) if with_margins else None
    if vband is not None:
        # The band below is taken over every word anyway, so its test is evaluated for each word
        # in either order; the region is the band's words within the placement's limits.
        region = [i for i in vband if left <= words[i][0] and words[i][2] <= right]
    else:
        region = [i for i, w in enumerate(words) if left <= w[0] and w[2] <= right
                  and top < centre(w)[1] <= row_box[3] + below * height and w[4].strip()]
    lines = _lines(words, region, height)
    row_y = row_line(tracks) if CELL_BASELINE else centre(row_box)[1]
    k = min(range(len(lines)), key=lambda n: abs(lines[n][0] - row_y)) if lines else None
    if k is None or abs(lines[k][0] - row_y) > ROW_LIKE * height:
        return ([], [], float("inf"), float("inf")) if with_margins else []
    centres = [centre(t)[0] for t in tracks]

    def boundary(ids):
        if is_figure is None:
            return False
        parts = _fragments(words, ids, height)
        if any(is_figure(" ".join(words[i][4] for i in part)) for part in parts):
            return False
        return any(sum(_bounds(words, part)[0] <= c <= _bounds(words, part)[2] for c in centres) >= 2
                   for part in parts)

    keep, stops = {k}, []
    for step in (-1, 1):
        n = k
        while 0 <= n + step < len(lines) and abs(lines[n + step][0] - lines[n][0]) <= gap * height:
            if boundary(lines[n + step][1]):
                # The same words as the boundary test, so that its margin is measured on them.
                stops.append(list(lines[n + step][1]))
                break
            n += step
            keep.add(n)
    if kept_ids is not None:  # every admitted id of the kept full lines, the seed included (round 14)
        kept_ids.extend(i for n in sorted(keep) for i in lines[n][1])
    if trace is not None:
        trace.extend(lines[n][1] for n in sorted(keep) if n != k)
    block = [(lines[n][0], [i for i in lines[n][1] if words[i][0] >= x0]) for n in sorted(keep)]
    if not with_margins:
        return block
    # Distance of every word of the block's lines to the value-region cut, which moves with the
    # cited row's first entry.
    cut = min((abs(words[i][0] - x0) for n in keep for i in lines[n][1]), default=float("inf"))
    # Distance of every word of the vertical band, admitted or not, to the region's left and right
    # admission limits, which move with the cited row (round 4: a word just outside the right limit
    # entered after a shift of 0.02 heights and changed the heading's span).
    band = ([words[i] for i in vband] if vband is not None else
            [w for w in words if top < centre(w)[1] <= row_box[3] + below * height and w[4].strip()])
    admission = min((min(abs(w[0] - left), abs(w[2] - right)) for w in band), default=float("inf"))
    return block, stops, cut, admission


def partition(words, row_box, cells, top, height, gutter=GUTTER, is_figure=None, u=0, affixes=False,
              *, kept_ids=None):
    """The span partition of the body block, or None when the cited row's entries do not map one
    to one onto spans. gutter: the narrowest gap (in heights) that separates two spans. u: the
    placement of the region's limits (limits()). affixes: fold detached currency and percent signs
    into their host spans before the entries are mapped (affix_data, round 12); the result's
    "affix" entry is (contracted, lock, shield) for the radii.

    is_figure(text): when given, only body rows (lines with at least one figure in the value
    region) form spans. Heading lines, section titles and notes are text-only lines; a wrapped
    heading of a neighbouring column is wider than its column and would close the gutters.
    """
    tracks = [_bounds(words, c) for c in cells]
    full_lines, records = [], []
    block, stops, cut, admission = body_block(words, row_box, tracks, top, height, is_figure=is_figure,
                                              with_margins=True, u=u, trace=full_lines, kept_ids=kept_ids)
    if not block:
        return None
    centres = [centre(t)[0] for t in tracks]
    row_y = row_line(tracks) if CELL_BASELINE else centre(row_box)[1]

    def filter_margin(part):
        # Second largest of min(z - l, r - z) over the entry centres z: the merged-cell test
        # (a fragment containing two or more centres) keeps its outcome while it moves by less
        # than half of its absolute value.
        b = _bounds(words, part)
        v = sorted((min(z - b[0], b[2] - z) for z in centres), reverse=True)
        return abs(v[1]) if len(v) >= 2 else float("inf")
    margins = dict(words=min((_run_margin(words, ids, height) for _, ids in block), default=float("inf")),
                   filter=float("inf"), cut=cut, admission=admission, eligible=float("inf"),
                   order=float("inf"))
    margins["row"] = min((_run_margin(words, ids, height) for y, ids in block if abs(y - row_y) < ROW_LIKE * height),
                         default=float("inf"))
    # A line that ends the block keeps doing so (a block that shrinks only removes ink) while its
    # whole admitted width (stub words included) keeps its runs and their order, so that no run
    # prints a figure, and one of its fragments keeps two entry centres (round 9: the stop test is
    # decided before the value-region cut).
    margins["stop"] = float("inf")
    for ids in stops:
        full = _run_margin(words, ids, height)
        order = _order_margin(words, ids, height)
        margins["words"] = min(margins["words"], full)
        margins["order"] = min(margins["order"], order)
        keep = 0.
        for part in _fragments(words, ids, height):
            margins["filter"] = min(margins["filter"], filter_margin(part))
            b = _bounds(words, part)
            v = sorted((min(z - b[0], b[2] - z) for z in centres), reverse=True)
            if len(v) >= 2 and v[1] >= 0:
                keep = max(keep, v[1])
        margins["stop"] = min(margins["stop"], full, order, keep)
    intervals, per_line, body_lines = [], [], []
    seed = min(range(len(block)), key=lambda n: abs(block[n][0] - row_y))
    retained_seed = []
    for n, (y, ids) in enumerate(block):
        parts = _fragments(words, ids, height)
        # The merged-cell filter runs on every line, row-like ones included (round 9).
        for part in parts:
            margins["filter"] = min(margins["filter"], filter_margin(part))
        if (is_figure is not None and abs(y - row_y) >= ROW_LIKE * height
                and not any(is_figure(" ".join(words[i][4] for i in part)) for part in parts)):
            # A line without a figure takes no part; it keeps doing so while its runs keep their
            # words (a split could isolate a figure) and their order (a reorder changes the text).
            # A line that gains no figure only removes ink.
            margins["eligible"] = min(margins["eligible"], _run_margin(words, ids, height),
                                      _order_margin(words, ids, height))
            margins["order"] = min(margins["order"], _order_margin(words, ids, height))
            continue
        frags = []
        for part in parts:
            b = _bounds(words, part)
            # A fragment printed across the centres of two entries of the cited row is a merged
            # cell (a note or a spanning label), not an entry of one column.
            if sum(b[0] <= c <= b[2] for c in centres) >= 2:
                continue
            frags.append((b[0], b[2]))
            records.append((y, part, b))
            if n == seed:
                retained_seed.append(set(part))
        per_line.append((y, frags))
        intervals.extend(frags)
        if abs(y - row_y) >= ROW_LIKE * height:
            body_lines.append(ids)
    if not intervals:
        return None
    spans = []
    for a, b in sorted(intervals):
        if spans and a - spans[-1][1] < gutter * height:
            spans[-1][1] = max(spans[-1][1], b)
        else:
            spans.append([a, b])
    spans = [tuple(s) for s in spans]
    affix = (False, INF, INF)
    if affixes:
        folded = affix_data(words, spans, records, block, full_lines, centres, height, gutter * height, is_figure,
                            row_y)
        if folded is None:
            return None
        spans, *rest = folded
        affix = tuple(rest)
    entry_span = []
    for t in tracks:
        hit = [k for k, (a, b) in enumerate(spans) if t[0] < b and t[2] > a]
        if len(hit) != 1:
            return None
        entry_span.append(hit[0])
    if len(set(entry_span)) != len(entry_span):
        return None
    # Foreign-span clearance: how far each entry is from every span other than its own (round 9:
    # an entry can come to hit a piece of another span; its own overlap is no anchor).
    margins["foreign"] = min((max(spans[k][0] - t[2], t[0] - spans[k][1])
                              for j, t in enumerate(tracks) for k in range(len(spans)) if k != entry_span[j]),
                             default=float("inf"))
    # The localised radius needs checked row anchors: every cited cell is exactly a retained run of
    # the seed line, and the seed is row-like (round 9, Sect. 3.4).
    anchored = (abs(block[seed][0] - row_y) < ROW_LIKE * height
                and all(set(c) in retained_seed for c in cells))
    support = [0] * len(spans)
    for y, frags in per_line:
        if abs(y - row_y) < ROW_LIKE * height:
            continue
        hit = {k for a, b in frags for k, (sa, sb) in enumerate(spans) if a < sb and b > sa}
        if len(hit) >= 2:  # a table line: entries in two or more columns
            for k in hit:
                support[k] += 1
    gutters = [spans[k + 1][0] - spans[k][1] for k in range(len(spans) - 1)]
    margins["gutters"] = min((G - gutter * height for G in gutters), default=float("inf"))
    return dict(spans=spans, entry_span=entry_span, support=support, gutters=gutters, lines=len(block),
                anchored=anchored, affix=affix,
                margins=margins, body_lines=body_lines, centres=centres,
                halves=[(t[2] - t[0]) / 2 for t in tracks], gutter=gutter * height)


def _split_margin(words, run, height, t=RUN_T):
    """How far (in points of relative shift) one run of words is from splitting: t*height minus the
    largest min-over-R-of-x0 minus max-over-L-of-x1 over the partitions of the run into L and R.
    Complete candidate set (round 9, Sect. 3.2): L = the words whose right edge is at most A, for
    every right edge A below the largest, and every singleton R (when L holds a largest right
    edge). Infinite for a single word."""
    if len(run) < 2:
        return float("inf")
    spans = sorted((words[i][2], words[i][0]) for i in run)  # (x1, x0), by right edge
    suffix = [float("inf")] * (len(spans) + 1)
    for k in range(len(spans) - 1, -1, -1):
        suffix[k] = min(suffix[k + 1], spans[k][1])
    widest = max(suffix[k + 1] - spans[k][0] for k in range(len(spans) - 1))
    # A split whose left side holds a largest right edge: keep one word on the right (round 9: a
    # nested word escaping to the right, [2.90, 4.65] and [4.58, 4.64], margin .64 not 2.31).
    rights = sorted((words[i][2] for i in run), reverse=True)
    for i in run:
        others = rights[1] if words[i][2] == rights[0] else rights[0]
        widest = max(widest, words[i][0] - others)
    return t * height - widest


def _order_margin(words, ids, height):
    """The smallest left-edge difference between consecutive words inside one run of the line (in
    points): while every word moves by less than half of it, each run keeps the order of its words
    and so its text ("8 $" and "$ 8" differ for is_figure, round 9). Zero on a tie; infinite when no
    run has two words."""
    margin = float("inf")
    for run in _fragments(words, ids, height):
        xs = sorted(words[i][0] for i in run)
        margin = min([margin] + [b - a for a, b in zip(xs, xs[1:])])
    return margin


def _run_margin(words, ids, height, t=RUN_T):
    """Margin of the word-run decomposition of one line at threshold t (in points).

    The runs are the components of _fragments: words whose gaps to the covered extent are below
    t*height. The decomposition keeps its word sets while every word moves by less than half of this
    margin. Two runs merge only if the gap between them (the next run's left edge minus this run's
    right edge) falls below the threshold: margin gap - t*h. A run splits only if, for some
    partition into L and R, min over R of x0 minus max over L of x1 reaches the threshold: the split
    margin of _split_margin (right-edge prefixes and singleton right sides; rounds 4 and 9)."""
    runs = _fragments(words, ids, height)
    th = t * height
    margin = min((_split_margin(words, run, height, t) for run in runs), default=float("inf"))
    ordered = sorted(runs, key=lambda run: min(words[i][0] for i in run))
    for left, right in zip(ordered, ordered[1:]):
        gap = min(words[i][0] for i in right) - max(words[i][2] for i in left)
        margin = min(margin, gap - th)
    return margin


def affix_data(words, raw, records, block, full, centres, height, g, is_figure, row_y):
    """Detached currency and percent signs (radius iteration 4, round 12; Astra's reference).

    raw: the spans as joined from the retained fragments; records: (baseline, word ids, box) of each
    retained fragment. A raw component whose retained words are all currency signs attaches to its
    immediate right neighbour, one whose words are all percent signs to its left neighbour; the
    neighbour must be a component with other ink that prints a figure fragment on a baseline where
    the sign component prints too. An orphan sign, a chain through another sign component and a
    component of currency and percent signs only abstain (None). Returns (folded spans, contracted,
    lock, shield): lock is the relative margin B of the attachment proof (T* and O of the traversed
    full lines and the second centre depth of their fragments when they print no figure, O of every
    kept cut line, the split margin of every raw component over its fragment hulls at threshold g,
    and G_raw - g of consecutive components); shield is P, the margin within which every sign word of
    a kept cut line stays in a run with other ink (no affix can appear). Infinite when no sign is
    printed. Each is the larger of this proof and the sharper one of round 13 (_affix_guards)."""
    from . import _row_projection as rp

    def tag(i):
        s = words[i][4].strip()
        if rp.CURRENCY.fullmatch(s):
            return "+"
        return "-" if s == "%" else "v"

    shield = INF
    for _, ids in block:
        hosts = [i for i in ids if tag(i) == "v"]
        for i in ids:
            if tag(i) != "v":
                best = max((RUN_T * height - max(words[i][0] - words[k][2], words[k][0] - words[i][2])
                            for k in hosts), default=0)
                shield = min(shield, max(0, best))
    if shield == INF:
        return raw, False, INF, INF
    bags = [[] for _ in raw]
    for y, part, box in records:
        k = next(k for k, (a, b) in enumerate(raw) if a <= box[0] and box[2] <= b)
        bags[k].append((y, part, box))
    figure = is_figure if is_figure is not None else rp.figure
    kinds, fig_lines = [], []
    for bag in bags:
        tags = {tag(i) for _, part, _ in bag for i in part}
        if tags == {"+", "-"}:
            return None
        kinds.append("v" if "v" in tags else next(iter(tags)))
        fig_lines.append({y for y, part, _ in bag
                          if any(tag(i) == "v" for i in part) and figure(" ".join(words[i][4] for i in part))})
    owner = list(range(len(raw)))
    for k, kind in enumerate(kinds):
        if kind == "v":
            continue
        j = k + (1 if kind == "+" else -1)
        if not (0 <= j < len(raw) and kinds[j] == "v" and any(y in fig_lines[j] for y, _, _ in bags[k])):
            return None
        owner[k] = j
    folded = []
    for j in range(len(raw)):
        if owner[j] == j:
            ix = [k for k, dest in enumerate(owner) if dest == j]
            folded.append((raw[ix[0]][0], raw[ix[-1]][1]))
    lock = INF
    for ids in full:
        lock = min(lock, _run_margin(words, ids, height), _order_margin(words, ids, height))
        parts = _fragments(words, ids, height)
        if is_figure is not None and not any(is_figure(" ".join(words[i][4] for i in p)) for p in parts):
            for p in parts:
                l, _, r, _ = _bounds(words, p)
                depths = sorted((min(z - l, r - z) for z in centres), reverse=True)
                if len(depths) >= 2:
                    lock = min(lock, abs(depths[1]))
    for _, ids in block:
        lock = min(lock, _order_margin(words, ids, height))
    for bag in bags:
        boxes = [box for _, _, box in bag]
        lock = min(lock, _split_margin(boxes, range(len(boxes)), 1, g))
    for prev, nxt in zip(raw, raw[1:]):
        lock = min(lock, nxt[0] - prev[1] - g)
    new_lock, new_shield = _affix_guards(words, raw, records, block, full, centres, height, g, is_figure,
                                         row_y, owner, bags, tag, figure)
    return folded, folded != list(raw), max(lock, new_lock), max(shield, new_shield)


def _affix_guards(w, raw, records, block, full, zs, h, g, fig, row_y,
                  owner, bags, tag, figure):
    """Sharper affix guards (radius iteration 5, round 13; GPT-6.2 Astra's reference, unchanged).

    lock: the strong (contracted) proof's B with the full-line guard localised to what lets a
    traversed line pass the content-stop test (a figure run that persists, or no run able to span
    two cited centres), cut-line eligibility by one persisting figure, one same-baseline host figure
    per attachment, the split margin of every raw bag, and between consecutive bags either the gap
    excess over g (different destinations) or r_next - l_prev + g (same destination: the sign may
    join or leave its own host). shield: on an uncontracted placement, the widest path from every
    sign word to a surviving non-sign fragment at raw threshold g, or the old same-run companion
    margin. Returns (lock, shield) in points of relative movement."""
    from functools import lru_cache
    from itertools import combinations

    t = RUN_T * h

    @lru_cache(None)
    def runs(ids):
        parts = _fragments(w, ids, h)
        boxes = [_bounds(w, p) for p in parts]
        result = []
        for n, (p, b) in enumerate(zip(parts, boxes)):
            member = _split_margin(w, p, h)
            if n:
                member = min(member, b[0] - boxes[n-1][2] - t)
            if n + 1 < len(parts):
                member = min(member, boxes[n+1][0] - b[2] - t)
            order = min((w[j][0] - w[i][0] for i, j in zip(p, p[1:])),
                        default=INF)
            yes = figure(" ".join(w[i][4] for i in p))
            result.append((tuple(p), b, member,
                           min(member, order) if yes else 0, yes))
        return result

    def pass_margin(ids):
        if fig is None:
            return INF
        rr = runs(tuple(ids))
        if any(r[4] for r in rr):
            return max(r[3] for r in rr)

        boxes = sorted((w[i][0], w[i][2]) for i in ids)
        limit = INF
        for a, b in combinations(sorted(zs), 2):
            best = boxes[0][0] - a
            edge = boxes[0][1]
            for left, right in boxes[1:]:
                best = max(best, min(b - edge, left - a, left - edge - t))
                edge = max(edge, right)
            best = max(best, b - edge)
            limit = min(limit, best)
        return max(0, limit)

    # _lines keys each line by the centre y of its first word in y order.
    # full contains every traversed full line except the seed.
    walk = {min(centre(w[i])[1] for i in ids): pass_margin(ids)
            for ids in full}
    ys = [y for y, _ in block]
    seed = next(n for n, y in enumerate(ys) if y not in walk)
    path = {ys[seed]: INF}
    for seq in (ys[:seed][::-1], ys[seed+1:]):
        reach = INF
        for y in seq:
            reach = min(reach, walk[y])
            path[y] = reach

    lock = min(walk.values(), default=INF)
    survives, fig_margin, inline = {}, {}, {}
    possible = []
    for y, ids in block:
        rr = runs(tuple(ids))
        free = fig is None or abs(y - row_y) < ROW_LIKE * h
        if not free and not any(r[4] for r in rr):
            continue
        eligible = INF if free else max(r[3] for r in rr)
        lock = min(lock, eligible)

        for p, b, member, fmargin, _ in rr:
            depths = sorted((min(z - b[0], b[2] - z) for z in zs),
                            reverse=True)
            keep = max(0, -depths[1]) if len(depths) >= 2 else INF
            survives[p] = min(path[y], eligible, member, keep)
            fig_margin[p] = fmargin

        plain = [i for i in ids if tag(i) == "v"]
        for i in ids:
            if tag(i) != "v":
                possible.append(i)
                inline[i] = max([0] + [
                    t - max(w[i][0] - w[j][2], w[j][0] - w[i][2])
                    for j in plain
                ])

    for k, j in enumerate(owner):
        if k != j:
            sign_lines = {y for y, _, _ in bags[k]}
            witness = max(fig_margin[tuple(p)] for y, p, _ in bags[j]
                          if y in sign_lines and any(tag(i) == "v" for i in p))
            lock = min(lock, witness)

    for bag in bags:
        boxes = [b for _, _, b in bag]
        lock = min(lock, _split_margin(boxes, range(len(boxes)), 1, g))

    for k, (a, b) in enumerate(zip(raw, raw[1:])):
        if owner[k] == owner[k+1]:
            sep = b[1] - a[0] + g
        else:
            sep = b[0] - a[1] - g
        lock = min(lock, sep)

    if any(k != j for k, j in enumerate(owner)):
        return lock, 0

    def edge(a, b):
        return g - max(a[0] - b[2], b[0] - a[2])

    boxes = [b for _, _, b in records]
    cap = [survives[tuple(p)] for _, p, _ in records]
    terminal = [any(tag(i) == "v" for i in p) for _, p, _ in records]
    dist = [v if ok else 0 for v, ok in zip(cap, terminal)]
    todo = {i for i, ok in enumerate(terminal) if not ok and cap[i] > 0}

    # A path can terminate at its first non-sign record.
    for i in todo:
        dist[i] = max([0] + [
            min(cap[i], v, edge(boxes[i], boxes[j]))
            for j, v in enumerate(dist) if terminal[j] and v > 0
        ])
    while todo:
        i = max(todo, key=dist.__getitem__)
        todo.remove(i)
        if dist[i] == 0:
            break
        for j in todo:
            dist[j] = max(dist[j], min(cap[j], dist[i],
                                       edge(boxes[i], boxes[j])))

    shield = INF
    for i in possible:
        best = max([inline[i]] + [
            min(v, edge(w[i], b)) for v, b in zip(dist, boxes) if v > 0
        ])
        shield = min(shield, best)
    return lock, shield


def heading_span(words, header, model):
    """The single span the heading's ink overlaps, with its clearance from every other span."""
    h = _bounds(words, header)
    spans = model["spans"]
    hit = [k for k, (a, b) in enumerate(spans) if h[0] < b and h[2] > a]
    if len(hit) != 1:
        return None
    k = hit[0]
    others = [max(a - h[2], h[0] - b) for j, (a, b) in enumerate(spans) if j != k]
    return k, (min(others) if others else float("inf"))


def _ordinary_S(model, clearance):
    """A sufficient selection-safety radius (in points; docs/column_model/NOTES.md, Prop. S).

    For every horizontal perturbation of the words by less than this radius, the gutter rule
    selects the same entry or abstains; it never selects another entry (exact arithmetic; r_S* of
    radius iteration 1). It is half the smallest of the heading's clearance from the other spans,
    the run margins T* of the block's lines and of the whole lines that end it, the ordered-text
    margins O of the figure-ineligible lines and of the stops, the merged-cell-filter margins of
    every block line, the value-region cut, admission and eligibility margins, the foreign-span
    clearance X and the gutters' excess over the joining threshold."""
    m = model["margins"]
    return HALF * min(clearance, m["words"], m["filter"], m["cut"], m["gutters"], m["admission"], m["eligible"],
                      m["order"], m["foreign"])


def _ordinary_L(words, header, model, span, height, t=RUN_T):
    """Localised selection-safety radius (in points; docs/column_model/NOTES.md, Prop. L).

    On each side of the target span that holds another entry's span, one gutter between them is
    protected: it must stay wider than the joining threshold (G - g), the heading must stay clear of
    it (D: its distance from the heading in that direction), the body fragments that cross it
    (originally discarded merged cells) must keep their words together (U), the words on either
    side of it on one line must stay in separate runs (V), and those crossing fragments, if they
    were retained, would still join two entries (W). The best gutter is taken on each side. The
    cited row keeps its runs, the value-region cut and the lines that end the block keep their
    decisions, and every entry is wider than the shift (w + g > 2 delta replaces the filter
    margin). Round 4 showed that the block's membership must be kept as well: no word of the band
    may cross the region's admission limits (admission) and no line left out for printing no
    figure may gain one by a run split (eligible). Proved with GPT-6.2 Astra via Codex (round 3),
    repaired after round 4; not a function of the claimed value."""
    spans, entry_span, g = model["spans"], model["entry_span"], model["gutter"]
    m = model["margins"]
    if not model.get("anchored"):
        # Without checked row anchors only the global theorem holds (round 9, Sect. 3.3).
        hit = heading_span(words, header, model)
        return _ordinary_S(model, hit[1]) if hit and hit[0] == span else 0
    K = _bounds(words, header)
    p, q = K[0], K[2]
    j = entry_span.index(span)
    others = [entry_span[i] for i in range(len(entry_span)) if i != j]
    centres, halves = model["centres"], model["halves"]
    inf = float("inf")

    def terms(b):
        x, y = spans[b][1], spans[b + 1][0]
        U = V = W = inf
        for ids in model["body_lines"]:
            left_end, right_start = -inf, inf
            for part in _fragments(words, ids, height):
                l, r = _bounds(words, part)[0], _bounds(words, part)[2]
                if r > x and l < y:
                    U = min(U, _split_margin(words, part, height, t))
                    d = sorted((g + w + min(z - l, r - z) for z, w in zip(centres, halves)), reverse=True)
                    if len(d) >= 2:
                        W = min(W, d[1])
                elif r <= x:
                    left_end = max(left_end, max(words[i][2] for i in part))
                else:
                    right_start = min(right_start, min(words[i][0] for i in part))
            if left_end > -inf and right_start < inf:
                V = min(V, right_start - left_end - t * height)
        return x, y, U, V, W

    sides = []
    right = [s for s in others if s > span]
    if right:
        sides.append(max(min(y - q, (y - x) - g, U, V, W) for x, y, U, V, W in map(terms, range(span, min(right)))))
    left = [s for s in others if s < span]
    if left:
        sides.append(max(min(p - x, (y - x) - g, U, V, W) for x, y, U, V, W in map(terms, range(max(left), span))))
    return HALF * min([m["cut"], m["row"], m["stop"], m["admission"], m["eligible"],
                       min((w + g for w in halves), default=inf)] + sides)


def safety_radius(model, clearance):
    """Global selection-safety radius for a fixed placement (round 12). Without a contraction of
    detached signs it is r_S* (_ordinary_S), shielded by P when signs are printed; with one, the
    attachment proof's min(S_0, B/2)."""
    ordinary = _ordinary_S(model, clearance)
    contracted, lock, shield = model.get("affix", (False, INF, INF))
    strong = min(ordinary, HALF * lock)
    return strong if contracted else max(strong, min(ordinary, HALF * shield))


def local_safety_radius(words, header, model, span, height, t=RUN_T):
    """Selection-safety radius for a fixed placement (round 12): the larger of the global radius and
    the localised r_L* (_ordinary_L, shielded by P when signs are printed); with a contraction of
    detached signs only the attachment proof's radius (the anchored local proof does not cover the
    blank between a sign and its host)."""
    hit = heading_span(words, header, model)
    if hit is None or hit[0] != span:
        return 0
    contracted, lock, shield = model.get("affix", (False, INF, INF))
    strong = min(_ordinary_S(model, hit[1]), HALF * lock)
    if contracted:
        return strong
    return max(strong, min(_ordinary_L(words, header, model, span, height, t), HALF * shield))


def family_radii(words, header, row_box, cells, j, height, is_figure=None, *, structure_only=False):
    """The gutter witness over the family of placements u in [0, BOUNDARY_WIDTH] (round 12).

    Every placement must give a partition (signs folded) in which entry j's span is the heading's
    and is supported by another table line; a wrapped heading must print one line over that span
    (a line over no span is neutral: it names no other entry). The placements are the
    finite events at which a word crosses a limit, the end points and the midpoints between
    consecutive events; on an open interval between events every admission and cut decision is
    constant. Returns (global, local) radii in points: the largest over the placements, or (0, 0)
    when one placement vetoes. is_figure defaults to the engine's figure test. Exact when the inputs
    are Fractions.

    Exact class cache (radius iteration 6, round 14): the admitted mask and the past-the-cut mask grow
    with u, and every decision is constant between their changes; only the admission and cut margins
    differ inside a class, and both radii are min(class constant, half the smaller margin). So one
    partition per class, in the original first-veto order, with the margins of the class's best
    probe (the largest smaller margin) gives the same result as enumerating every probe."""
    from bisect import bisect_left

    if is_figure is None:
        from ._row_projection import figure as is_figure

    top = _bounds(words, header)[3]
    tracks = [_bounds(words, c) for c in cells]
    left, cut, right = limits(row_box, tracks, height)
    bottom = row_box[3] + 40 * height
    band = [w for w in words if w[4].strip() and top < centre(w)[1] <= bottom]

    width = BOUNDARY_WIDTH if PLACEMENTS else Fraction(0)
    events = {Fraction(0), width}
    for w in band:
        a, b = Fraction(w[0]), Fraction(w[2])
        for e in ((left - a) / height, (cut - a) / height, (b - right) / height):
            if 0 < e < width:
                events.add(Fraction(e))
    events = sorted(events)
    original = events + [(a + b) / 2 for a, b in zip(events, events[1:])]
    probes = sorted(original)

    limits_at = [limits(row_box, tracks, height, u) for u in probes]
    neg_left = [-l for l, _, _ in limits_at]
    neg_cut = [-c for _, c, _ in limits_at]
    rights = [r for _, _, r in limits_at]

    # Probe indices at which a word first belongs to either mask.
    starts = {0, len(probes)}
    for w in band:
        admitted = max(bisect_left(neg_left, -w[0]),
                       bisect_left(rights, w[2]))
        past_cut = max(admitted, bisect_left(neg_cut, -w[0]))
        starts.update((admitted, past_cut))
    starts = sorted(starts)

    # Preserve the original first structural veto and its placement.
    rank = {u: n for n, u in enumerate(original)}
    classes = []
    for a, b in zip(starts, starts[1:]):
        representative = min(range(a, b), key=lambda n: rank[probes[n]])
        classes.append((rank[probes[representative]], representative, a, b))

    groups = {}
    for i in header:
        groups.setdefault(words[i][5:7], []).append(i)
    line_boxes = [_bounds(words, ids) for ids in groups.values()]
    band_lefts = sorted(w[0] for w in band)
    band_rights = sorted(w[2] for w in band)

    def nearest(xs, x):
        n = bisect_left(xs, x)
        low = abs(xs[n - 1] - x) if n else INF
        high = abs(xs[n] - x) if n < len(xs) else INF
        return min(low, high)

    rs = rl = 0
    for _, representative, a, b in sorted(classes):
        u = probes[representative]
        kept = []
        model = partition(words, row_box, cells, top, height, is_figure=is_figure,
                          u=u, affixes=FOLD_SIGNS, kept_ids=kept)
        if model is None:
            return False if structure_only else (0, 0)

        k = model["entry_span"][j]
        hit = heading_span(words, header, model)
        if not hit or hit[0] != k or not model["support"][k]:
            return False if structure_only else (0, 0)

        x, y = model["spans"][k]
        if WRAPPED_INK and len(line_boxes) > 1 and not any(
            p < y and q > x for p, _, q, _ in line_boxes
        ):
            return False if structure_only else (0, 0)

        if structure_only:
            continue
        kept_lefts = sorted(words[i][0] for i in kept)
        best = -1
        for n in range(a, b):
            l, c, r = limits_at[n]
            adm = min(nearest(band_lefts, l), nearest(band_rights, r))
            cut_margin = nearest(kept_lefts, c)
            score = min(adm, cut_margin)
            if score > best:
                best = score
                u = probes[n]
                model["margins"].update(admission=adm, cut=cut_margin)

        rs = max(rs, safety_radius(model, hit[1]))
        if LOCAL_MARGIN:
            rl = max(rl, local_safety_radius(words, header, model, k, height))
    return True if structure_only else (rs, rl)


def radius(model, k, clearance):
    """Robustness radius of the attribution to span k: half the narrower gutter beside k, and the
    heading's clearance from every other span."""
    g = model["gutters"]
    beside = [g[k - 1]] if k > 0 else []
    beside += [g[k]] if k < len(g) else []
    half = min(beside) / 2 if beside else float("inf")
    return min(half, clearance)


# Leave-one-out ablation switches (0.8.0.dev44). Each defaults to True; False restores the
# dev17 behaviour of that rule family or its simplest well-defined alternative.
PLACEMENTS = True
FOLD_SIGNS = True
LOCAL_MARGIN = True
REQUIRE_MARGIN = True
CELL_BASELINE = True
WRAPPED_INK = True


# The identity of every global of this module at the end of its import (0.8.0.dev40), before any
# harness or ablation can replace a function or rebind a flag: the integer kernel (_column_ticks), a
# copy of this code, is used only while the module is exactly as recorded.
def _record_pristine():
    return {name: id(value) for name, value in globals().items()}


_PRISTINE = _record_pristine()
