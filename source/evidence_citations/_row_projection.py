"""Certify literal table lookups from printed row and header words.

The proposed amount and the quoted row never select a column. A second
printed row or a native grid must witness the column tracks. When the same
row label is printed on several rows, the quotation may choose the cited row;
it is compared with the assigned row again before support is decided.
"""
from bisect import bisect_left, bisect_right, insort
import math
from statistics import median
import re
from fractions import Fraction

from ._legacy import citation_surface_index
from . import _dot_leaders
from ._table_hypotheses import SCALAR, centre


MISSING = re.compile(r'(?:n\.?a\.?|n/a|[-–—])', re.I)
INTERVAL = re.compile(r'(\()?[+−-]?\d+(?:[.,]\d+)?\s*[–—-]\s*[+−-]?\d+(?:[.,]\d+)?(?(1)\))')
# Numbers printed in witness rows may carry a footnote marker, a leading
# decimal point or a magnitude suffix. They only witness column tracks; the
# selected value itself must still be a plain SCALAR.
WITNESS_NUMBER = re.compile(r'[+−-]?[€$£]?(?:\d[\d,.]*|\.\d+)(?:%|[kKmMbB]n?)?[*†‡]*')
MARKER = re.compile(r'[*†‡]')
PERIOD = re.compile(r'(?:19|20)\d\d(?:/\d{1,4})?')
SCALE = re.compile(r'\(?\s*(?:(?:dollars|amounts|figures|us\$|\$|€|£)\s+)?(?:in\s+(?:[a-z$€£]+\s+)?(?:thousands|millions|billions)\b[^()]*|(?:thousands|millions|billions)\s+of\s+(?:u\.?s\.?\s+)?(?:dollars|euros|pounds|yen|francs|\$|€|£)|(?:us\$|[$€£])?\s*(?:thousands|millions|billions|000s?|\x27?000s?|mn|bn|m)|[$€£]\s*(?:in\s+)?(?:thousands|millions|billions|000s?|mn|bn|m))\s*\)?', re.I)
# A parenthesised audit status qualifies a whole table or period.
STATUS = re.compile(r'\(\s*(?:un)?audited\b[^()]*\)', re.I)
# A parenthesised unit statement ("(in days)", "(in percent)", "(in %)") qualifies
# the values under it and, like a scale caption, names no column.
UNIT = re.compile(r'\(\s*(?:expressed\s+)?in\s+[a-z%$€£][\w%$€£.\-]*(?:\s+[\w%$€£.\-]+){0,3}\s*\)', re.I)
CURRENCY = re.compile(r'[€$£]')
# A unit symbol printed as a column heading of its own ("$" and "%" under "Change").
UNIT_SYMBOL = re.compile(r'[€$£%]')
# Version of the shared full-row quotation rule this wheel expects. From version 4
# the evaluation harness binds a quotation to the row band given by row_band(), and
# from version 5 compares it with the printed row by same_text().
SHARED_RULE_VERSION = 5
CURRENCY_GAP = re.compile(r'([€$£])\s+(?=[\d(.])')


def tight(text):
    """Remove typographic spaces: after a currency symbol or an opening
    parenthesis, and before a closing parenthesis or a percent sign."""
    text = CURRENCY_GAP.sub(r'\1', text)
    return re.sub(r'(?<=\()\s+|\s+(?=[)%])', '', text)


def number(text):
    return SCALAR.fullmatch(tight(text))
# A bound printed as a figure ("<0.001", "≥ 5").
INEQUALITY = re.compile(r'[<>≤≥]\s*[+−-]?(?:\d[\d,.]*|\.\d+)%?')


# A statistical entry: an estimate with its spread, share or interval ("1.0 ± 0.2",
# "308.9± 173.6", "16 (10)", "12 (4.1%)", "0.82 (0.61–1.10)", "2.3 [1.1, 4.0]",
# "1.00 (ref)") or a ratio ("30:23", "(1:29:19:4)"). It is an entry of its column,
# never a heading; a selected value must still be a plain number.
_NUM = r'[+−-]?(?:\d[\d,.]*|\.\d+)%?'
STATISTIC = re.compile(rf'{_NUM}\s*(?:±\s*{_NUM}|[(\[]\s*(?:{_NUM}(?:\s*(?:[–—-]|to|,|;)\s*{_NUM})?|ref\.?|reference)\s*[)\]])'
                       r'|\(?\d+(?:\s*:\s*\d+)+\)?', re.I)
# Printed marks that stand for a value: not significant, not done, not reported, reference.
VALUE_MARK = re.compile(r'n\.?\s?s\.?|n\.?\s?d\.?|n\.?\s?r\.?|ref\.?|reference', re.I)


def figure(text):
    """A printed figure: a number (also with a leading decimal point), a bound
    such as "<0.001", a range, a statistical entry or a mark standing for a value."""
    if not STAT_FIGURES:
        t = tight(text)
        return bool(number(t) or WITNESS_NUMBER.fullmatch(t) or INEQUALITY.fullmatch(t) or INTERVAL.fullmatch(t) or MISSING.fullmatch(t))
    t = tight(text)
    return bool(number(t) or WITNESS_NUMBER.fullmatch(t) or INEQUALITY.fullmatch(t)
                or INTERVAL.fullmatch(t) or MISSING.fullmatch(t) or STATISTIC.fullmatch(t)
                or VALUE_MARK.fullmatch(t.strip()))
# The first word of a note line: a symbol, number, letter or dash marker ("*", "2", "a",
# "(b)", "–"), or a number or symbol marker printed against the note's first word ("4From").
NOTE_MARK = re.compile(r'[*†‡§¶#]+|\d{1,2}|[a-z]|\([a-z0-9]{1,2}\)|[–—-]')
GLUED_NOTE = re.compile(r'(?:\d{1,2}|[*†‡§¶#]+)(?=[A-Z][a-z])')
# A number or letter marker printed against a word of the evidence: digits after lower-case
# letters ("offenses2") or a letter after punctuation ("Medicaid,a", "rate)b").
TARGET_MARK = re.compile(r'(?<=[a-z])\d{1,2}$|(?<=[,)\]])[a-z]$')
QUALIFIER_WORDS = re.compile(r'\b(?:unless|except|only|excluding|subject to|provided that|if|sauf|haric)\b', re.I)


# The surface form of a text depends on the string alone (citation_surface_index is pure), so each
# form is computed once per process (0.8.0.dev31). Only str keys: 1 and 1.0 hash alike but differ.
_SURFACE = {}


def surface(text):
    if type(text) is not str:
        return citation_surface_index(text)[0]
    value = _SURFACE.get(text)
    if value is None:
        if len(_SURFACE) > 500000:
            _SURFACE.clear()
        value = _SURFACE[text] = citation_surface_index(text)[0]
    return value


def bounds(words, ids):
    return (min(words[i][0] for i in ids), min(words[i][1] for i in ids),
            max(words[i][2] for i in ids), max(words[i][3] for i in ids))


def occurrences(words, target):
    tokens = surface(target).split()
    if not tokens:
        return []
    hits = []
    for i, word in enumerate(words):
        if surface(word[4]) != tokens[0] or i + len(tokens) > len(words):
            continue
        ids = tuple(range(i, i + len(tokens)))
        if all(surface(words[j][4]) == token for j, token in zip(ids, tokens)):
            hits.append(ids)
    return hits


def coherent(words, ids):
    """Whether a phrase found in PDF word order is printed as one cell.

    Word order can run from the top line of one heading into the next line of
    a neighbouring heading. A phrase spread over several lines must be
    stacked: each line overlaps the previous one horizontally and follows it
    within three line heights (a cell may leave a blank line between parts).
    """
    lines = []
    for i in sorted(ids, key=lambda i: centre(words[i])[1]):
        h = words[i][3]-words[i][1]
        if lines and abs(centre(words[i])[1]-centre(words[lines[-1][-1]])[1]) < .4*h:
            lines[-1].append(i)
        else:
            lines.append([i])
    for upper, lower in zip(lines, lines[1:]):
        a, b = bounds(words, upper), bounds(words, lower)
        h = median(words[i][3]-words[i][1] for i in upper)
        if not (b[0] < a[2] and b[2] > a[0]) or centre(b)[1]-centre(a)[1] > 3*h:
            return False
    return True


def line_pieces(words, cuts=()):
    """The fragments of the page's baselines, in order of x: a word continues the earliest piece whose
    last word ends at most .57 h before it on its baseline (no cut between them), or starts a piece.

    Since 0.8.0.dev31 the candidate pieces are found through an index of their right edges: the
    predicate needs 0 <= x0(i) - x1(j), i.e. x1(j) <= x0(i), and pieces ending before
    x0(i) - 2h - 1 cannot satisfy x0(i) - x1(j) < .57 h, so only the pieces between are tested, with
    the unchanged predicate, and the earliest one that passes is chosen, as by the former scan."""
    order = sorted(range(len(words)), key=lambda i: words[i][0])
    pieces = []
    # The index is proved for built-in finite binary64 coordinates and a repeatable collection of
    # cuts (Astra round 18); any other input takes the former scan (0.8.0.dev35).
    if (not isinstance(cuts, (tuple, list, set, frozenset))
            or not all(type(w[k]) is float and math.isfinite(w[k]) for w in words for k in range(4))):
        for i in order:
            h = words[i][3]-words[i][1]
            for piece in pieces:
                j = piece[-1]
                if (abs(centre(words[j])[1]-centre(words[i])[1]) < .40*h
                        and 0 <= words[i][0]-words[j][2] < .57*h
                        and not across(cuts, words[j], words[i])):
                    piece.append(i)
                    break
            else:
                pieces.append([i])
        return pieces
    mid = [centre(w)[1] for w in words]
    ends = []  # (right edge of the piece's last word, piece index), sorted
    for i in order:
        w = words[i]
        h = w[3]-w[1]
        lo = bisect_left(ends, (w[0]-2*abs(h)-1, -1))
        hi = bisect_right(ends, (w[0], math.inf))
        best = None
        for _, k in ends[lo:hi]:
            if best is not None and k > best:
                continue
            j = pieces[k][-1]
            if (abs(mid[j]-mid[i]) < .40*h
                    and 0 <= w[0]-words[j][2] < .57*h
                    and not across(cuts, words[j], w)):
                best = k
        if best is None:
            pieces.append([i])
            insort(ends, (w[2], len(pieces)-1))
        else:
            j = pieces[best][-1]
            del ends[bisect_left(ends, (words[j][2], best))]
            pieces[best].append(i)
            insort(ends, (w[2], best))
    return pieces


def stacked(words, target, cuts=()):
    """Find a phrase printed over consecutive lines of one column.

    Headings and row labels are often wrapped: "Weighted- / Average / Grant
    Date / Fair Value". In PDF word order the lines of one cell are then
    interleaved with the words of neighbouring cells. Each line of the cell
    is a complete fragment of its baseline (no other word within the
    fragment gap). Successive fragments lie on successive baselines and
    overlap horizontally. The fragments together spell exactly the phrase.
    Column boundaries (cuts) known from a row's value tracks also separate
    fragments, since heading cells can be printed closer than a word gap.
    """
    if not NAME_MATCHING:
        return _stacked17(words,target,cuts)
    tokens = surface(target).split()
    if not tokens:
        return []
    starts = {i for i, w in enumerate(words) if surface(w[4]) == tokens[0]}
    goal = surface(target)
    if not starts and not any(goal.startswith(surface(w[4])) for w in words if surface(w[4])):
        return []
    pieces = line_pieces(words, cuts)
    spelled = [[surface(words[i][4]) for i in piece] for piece in pieces]

    def extend(path, used):
        if used == len(tokens):
            return [path] if len(path) > 1 else []
        last = pieces[path[-1]]
        lb = bounds(words, last)
        h = median(words[i][3]-words[i][1] for i in last)
        found = []
        for k, piece in enumerate(pieces):
            n = len(spelled[k])
            if k in path or spelled[k] != tokens[used:used+n]:
                continue
            b = bounds(words, piece)
            if not (.6*h <= centre(b)[1]-centre(lb)[1] <= 1.8*h and b[0] < lb[2] and b[2] > lb[0]):
                continue
            found.extend(extend(path + [k], used + n))
        return found

    hits = []
    if len(tokens) >= 2:
        for k, piece in enumerate(pieces):
            n = len(spelled[k])
            if piece[0] in starts and spelled[k] == tokens[:n]:
                for path in extend([k], n):
                    hits.append(tuple(i for p in path for i in pieces[p]))
    if hits:
        return hits
    # A line break may have lost its space ("Number of / Shares" given as "Number ofShares", a
    # hyphenated "Weighted- / Average" as "Weighted-Average"). The pieces are then matched
    # character by character, with the space at each line break optional; within a line every
    # character, spaces included, must agree, and the lines must be stacked as above.
    texts = [' '.join(sp) for sp in spelled]

    def extend_chars(path, pos):
        if pos == len(goal):
            return [path] if len(path) > 1 else []
        last = pieces[path[-1]]
        lb = bounds(words, last)
        h = median(words[i][3]-words[i][1] for i in last)
        found = []
        for k, piece in enumerate(pieces):
            if k in path or not texts[k]:
                continue
            b = bounds(words, piece)
            if not (.6*h <= centre(b)[1]-centre(lb)[1] <= 1.8*h and b[0] < lb[2] and b[2] > lb[0]):
                continue
            for start in ((pos + 1,) if goal[pos] == ' ' else ()) + (pos,):
                if goal.startswith(texts[k], start):
                    found.extend(extend_chars(path + [k], start + len(texts[k])))
        return found

    for k, piece in enumerate(pieces):
        if texts[k] and len(texts[k]) < len(goal) and goal.startswith(texts[k]):
            for path in extend_chars([k], len(texts[k])):
                hits.append(tuple(i for p in path for i in pieces[p]))
    return hits


LOOSE = re.compile(r"\s*([^\w\s])\s*")


def loose_occurrences(words, target):
    """Find a phrase whose words are printed with or without spaces around symbols.

    "Stravinsky → Stockhausen" may be printed "Stravinsky →Stockhausen", and
    "share (b)" as "share(b)". Spaces next to a symbol carry no content, so
    both sides are compared with those spaces removed. Used only when the
    word-by-word match finds nothing.
    """
    norm = lambda text: LOOSE.sub(r"\1", surface(text))
    goal = norm(target)
    if not goal:
        return []
    hits = []
    for i in range(len(words)):
        text = ""
        for j in range(i, min(i+40, len(words))):
            text = norm((text + " " + words[j][4]) if text else words[j][4])
            if not goal.startswith(text):
                break
            if text == goal:
                hits.append(tuple(range(i, j+1)))
                break
    return hits


RUN_GAP = Fraction(57, 100)   # the run axiom: a horizontal gap below .57 h joins two words
BASELINE = Fraction(2, 5)     # ... when their vertical centres differ by less than .4 h


def same_run_gap(left, right, height):
    """The run axiom's horizontal test, exact in the rationals of the stored coordinates: the gap from
    the left word's right edge to the right word's left edge is below 57/100 of the height."""
    if not EXACT_LEAF_GAPS:
        return right[0]-left[2] < .57*height
    return Fraction(right[0]) - Fraction(left[2]) < RUN_GAP * Fraction(height)


def same_baseline(a, b, height):
    """The run axiom's vertical test, exact: the word centres differ by less than 2/5 of the height."""
    if not EXACT_LEAF_GAPS:
        return abs(centre(a)[1]-centre(b)[1]) < .4*height
    return abs((Fraction(a[1]) + Fraction(a[3])) - (Fraction(b[1]) + Fraction(b[3]))) < 2 * BASELINE * Fraction(height)


def fragments(words, ids, height):
    """Word runs of one line under the run axiom (same_run_gap and same_baseline, exact), with a
    detached currency sign merged into the amount on its right."""
    cells = []
    for i in sorted(ids, key=lambda j: words[j][0]):
        if (cells and same_run_gap(words[cells[-1][-1]], words[i], height)
                and same_baseline(words[i], words[cells[-1][-1]], height)):
            cells[-1].append(i)
        else:
            cells.append([i])
    # Financial statements often print the currency symbol as a separate word
    # at the left of the column. It belongs to the amount on its right.
    merged = []
    for cell in cells:
        if (merged and len(merged[-1]) == 1 and CURRENCY.fullmatch(words[merged[-1][0]][4])
                and same_baseline(words[cell[0]], words[merged[-1][0]], height)
                and re.match(r'[\d(.]', words[cell[0]][4])):
            merged[-1] = merged[-1] + cell
        else:
            merged.append(cell)
    return merged


# A page gutter separating layout columns is at least this many label heights wide.
GUTTER = 1.0


def gutter_between(words, x0, x1, top, bottom, height):
    """Whether an empty vertical strip at least GUTTER heights wide lies between x0 and x1
    on every printed line from ten heights above to ten heights below the band."""
    if not PAGE_GUTTER:
        return False
    if x1 - x0 < GUTTER*height:
        return False
    # A word without printed text (a space PyMuPDF reports as a word) is no ink.
    spans = sorted((max(w[0], x0), min(w[2], x1)) for w in words
                   if top-10*height <= centre(w)[1] <= bottom+10*height and w[2] > x0 and w[0] < x1 and (not IGNORE_EMPTY_BAND or w[4].strip()))
    edge = x0
    for a, b in spans:
        if a - edge >= GUTTER*height:
            return True
        edge = max(edge, b)
    return x1 - edge >= GUTTER*height


def row_band(words, label, height):
    """The words printed on the label's baseline band, excluding the label, or None.

    The label must be the first entry of its row: a word printed left of its
    right edge on the band means the label is not the stub of this row. Words
    of another layout column do not count, when a page gutter that no nearby
    line crosses separates them from the label (a two-column page that prints
    prose beside the table).
    """
    box = bounds(words, label)
    top, bottom = min(centre(words[i])[1] for i in label), max(centre(words[i])[1] for i in label)
    band = [i for i, w in enumerate(words) if i not in label and top-.48*height <= centre(w)[1] <= bottom+.48*height
            and (not IGNORE_EMPTY_BAND or w[4].strip())]
    before = [i for i in band if words[i][0] < box[2]-.02*height]
    if before:
        edge = max(words[i][2] for i in before)
        if edge >= box[0] or not gutter_between(words, edge, box[0], top, bottom, height):
            return None
        band = [i for i in band if i not in before]
    return band


def row_tracks(words, label):
    box = bounds(words, label)
    height = median(words[i][3]-words[i][1] for i in label)
    top, bottom = min(centre(words[i])[1] for i in label), max(centre(words[i])[1] for i in label)
    if bottom-top > 4*height:
        return None
    band = row_band(words, label, height)
    if band is None:
        return None
    cells = row_cells(words, band, height)
    if sum(bool(number(' '.join(words[i][4] for i in cell))) for cell in cells) < 2:
        return None
    return box, height, cells


def row_cells(words, ids, height):
    """Group the words printed to the right of a row label into the row's entries.

    Leader runs fill space and are not entries of any column. The row ends
    where another layout column begins: a fragment of three or more words of
    text after the entries (prose, or the stub of a table printed alongside)
    is not part of this row, nor is anything to its right.
    """
    cells = [cell for cell in fragments(words, ids, height)
             if not all(_dot_leaders.leader(words[i][4]) for i in cell)]
    seen = False
    for k, cell in enumerate(cells):
        if number(' '.join(words[i][4] for i in cell)):
            seen = True
        elif seen and sum(any(ch.isalpha() for ch in words[i][4]) for i in cell) >= 3:
            return cells[:k]
    return cells


def peer_rows(words, height, label_box, tracks):
    # Assign each peer number to at most one track. Group by baseline using
    # geometric distance so the result is independent of the page origin.
    votes = []
    for w in words:
        x,y = centre(w)
        if y <= label_box[3] or not SCALAR.fullmatch(w[4]):
            continue
        distances = sorted((min(abs(x-centre(b)[0]), abs(w[0]-b[0]), abs(w[2]-b[2])), j)
                           for j,b in enumerate(tracks))
        if distances[0][0] < .55*height and distances[1][0]-distances[0][0] > .25*height:
            votes.append((y,distances[0][1]))
    rows = []
    for y,track in sorted(votes):
        if not rows or y-rows[-1][0] > .45*height:
            rows.append((y,set()))
        rows[-1][1].add(track)
    last = label_box[3]
    witnesses = []
    for y, ids in rows:
        if y-last > 4*height:
            break
        if len(ids)>=2:
            witnesses.append(y)
            last = y
    return witnesses


def across(cuts, a, b):
    """Whether a column boundary falls in the white space between two word boxes.

    A boundary that passes through a word does not separate it from its
    neighbour: a heading wider than its column still belongs together.
    """
    left, right = (a, b) if a[0] <= b[0] else (b, a)
    return any(left[2] <= x <= right[0] for x in cuts)


def column_cuts(row_box, tracks):
    """Boundaries between the stub and the value columns, and between value columns."""
    centres = [centre(t)[0] for t in tracks]
    return [(row_box[2]+tracks[0][0])/2] + [(a+b)/2 for a, b in zip(centres, centres[1:])]


def complete_line(words, ids, height, cuts=()):
    """No other word continues the heading on its line. A neighbour beyond a
    column boundary belongs to another cell, however closely it is printed."""
    selected = set(ids)
    lines = {words[i][5:7] for i in ids}
    for j, w in enumerate(words):
        if j in selected or w[5:7] not in lines:
            continue
        near = [i for i in ids if words[i][5:7] == w[5:7] and
                max(w[0]-words[i][2], words[i][0]-w[2]) < .58*height]
        if near and not all(across(cuts, w, words[i]) for i in near):
            return False
    return True


def assign(words, header, tracks, height):
    # Test left, centre and right text alignments; take the best common
    # alignment for the physical heading and each observed data cell.
    h = bounds(words, header)
    hx = centre(h)[0]
    scores = sorted((min(abs(hx-centre(b)[0]), abs(h[0]-b[0]), abs(h[2]-b[2])), j)
                    for j,b in enumerate(tracks))
    d,j = scores[0]
    if scores[1][0]-d < .55*height:
        return None
    adjacent = [abs(centre(b)[0]-centre(tracks[j])[0]) for k,b in enumerate(tracks) if k!=j]
    if d > .40*min(adjacent):
        return None
    return j, d/height, (scores[1][0]-d)/height


def body_chain(words, header, row, tracks, selected, height):
    """Trace an uninterrupted sequence of labelled numeric rows from the header."""
    return chain_trace(words, header, row, tracks, selected, height)[0]


def chain_trace(words, header, row, tracks, selected, height):
    """Return (number of bands, reason the trace stopped or '')."""
    # Only a connected stack of heading lines may move the start of the
    # trace. Every line must independently align to the same column.
    if not STAT_FIGURES:
        return _chain_before_stats(words,header,row,tracks,selected,height)
    lines = {}
    for i in header:
        lines.setdefault(words[i][5:7], []).append(i)
    baselines = sorted(centre(bounds(words, ids))[1] for ids in lines.values())
    if len(baselines) > 1:
        for ids in lines.values():
            alignment = assign(words, ids, tracks, height)
            if alignment is None or alignment[0] != selected:
                return 0, 'heading line not aligned with the column'
        if any(b-a > 1.9*height for a,b in zip(baselines, baselines[1:])):
            return 0, 'gap between heading lines'
    start = baselines[-1]
    stop = centre(row)[1]
    bands = []
    left = row[0] - height
    right = max(b[2] for b in tracks) + height
    items = sorted((centre(w)[1], i) for i, w in enumerate(words)
                   if left <= centre(w)[0] <= right and start + .5*height < centre(w)[1] <= stop + .4*height)
    for y, i in items:
        if not bands or y - bands[-1][0] > .40*height:
            bands.append((y, []))
        bands[-1][1].append(i)
    # One printed row above the target suffices when it witnesses the column
    # (checked below); the target row itself is the last band.
    if not 2 <= len(bands) <= 160:
        return 0, 'fewer than 2 or more than 160 bands'
    last = start
    numeric_peer = False
    witnessed = False
    for y, ids in bands:
        if y - last > 3.5*height:
            return 0, 'vertical gap over 3.5 heights'
        last = y
        stub = [i for i in ids if words[i][2] < tracks[0][0] - .1*height]
        cells = fragments(words, set(ids).difference(stub), height)
        # A row label may be a number, a year or a range ("25,000–49,999").
        labelled = bool(stub) and any(ch.isalnum() for i in stub for ch in words[i][4])
        if not labelled:
            # An unlabelled line (a subtotal, or units printed beneath other
            # headings) continues the body unless it prints over the selected
            # column; that is checked cell by cell below. A line of periods
            # (years) is a sub-heading and ends the trace.
            texts = [' '.join(words[i][4] for i in cell) for cell in cells]
            if stub or not texts:
                return 0, 'unlabelled band with text in the stub'
            if all(PERIOD.fullmatch(t.strip('(),.*')) for t in texts):
                return 0, 'band of periods (sub-heading)'
        if not cells:
            # A stub-only line (a section title or the wrapped part of a row
            # label) prints nothing over the column tracks, so it cannot
            # restate or replace the heading of the selected column.
            continue
        aligned = set()
        numeric = set()
        for cell in cells:
            text = ' '.join(words[i][4] for i in cell)
            # Statistical entries and bounds are figures of their column, too.
            scalar = (number(text) or WITNESS_NUMBER.fullmatch(tight(text)) or STATISTIC.fullmatch(tight(text))
                      or INEQUALITY.fullmatch(tight(text)))
            location = assign(words, cell, tracks, height)
            if location is None or location[0] in aligned or location[1] > .65:
                return 0, ('cell not assignable' if location is None else 'two cells in one column' if location[0] in aligned else 'cell off its column')
            if not (scalar or MISSING.fullmatch(text) or INTERVAL.fullmatch(text) or VALUE_MARK.fullmatch(text.strip())):
                # Text over another column (for example a descriptive column)
                # does not govern the selected column. Text over the selected
                # column could be a new heading, so it ends the trace.
                if location[0] == selected:
                    return 0, 'text over the selected column'
            aligned.add(location[0])
            if scalar:
                numeric.add(location[0])
        if labelled and not numeric:
            return 0, 'labelled band without a figure'
        if not labelled and selected in aligned and selected not in numeric:
            return 0, 'unlabelled text over the selected column'
        # A blank entry in the selected column does not interrupt it, provided
        # a figure above the row witnesses the column.
        if y < stop - .4*height and len(numeric) >= 2:
            numeric_peer = True
            witnessed = witnessed or selected in numeric
    if not (numeric_peer and witnessed):
        return 0, 'no figure above the row in the selected column'
    return len(bands), ''


def heading_row_witness(words, header, row, tracks, height):
    """Whether the heading line witnesses the column tracks of the first body row.

    When the cited row is the first row printed beneath the headings, no row
    above it can witness the tracks. The line carrying the heading does when
    every track has exactly one heading fragment on it that aligns with that
    track and with no other, so that the headings and the entries agree in
    number and position. Any other line printed over the tracks between that
    line and the row (a sub-heading, a unit line) withholds this witness.
    """
    if not FIRST_ROW:
        return False
    baseline = max(centre(words[i])[1] for i in header)
    first = tracks[0][0] - height
    on_line = [i for i, w in enumerate(words) if abs(centre(w)[1]-baseline) < .4*height and w[0] >= first]
    between = [w for w in words if baseline+.4*height < centre(w)[1] < row[1]-.1*height
               and w[2] > first and w[0] < max(t[2] for t in tracks)+height]
    if between:
        return False
    owners = []
    for part in fragments(words, on_line, height):
        located = assign(words, part, tracks, height)
        if located is None:
            return False
        owners.append(located[0])
    return len(owners) == len(tracks) == len(set(owners))


# Smallest selection-safety radius, in label heights, of a column-model witness. Below
# it a decision would hinge on sub-point coincidences of the printed positions, finer than
# PDF text extraction resolves (0.02h is about 0.2 pt at 8 pt type).
SAFETY_MIN = .02


_WITNESS_CACHE = {}


def column_witness(words, header, row_box, cells, selected, height):
    """column_witness_uncached, remembered per page word list (that very object) and arguments
    (0.8.0.dev32): a claim and its same-row substitution ask the same question."""
    if not GUTTER_WITNESS:
        return 0
    try:
        key = (id(words), len(words), tuple(header), tuple(row_box), tuple(tuple(c) for c in cells),
               selected, height, _module_state())
        hash(key)
    except TypeError:
        return column_witness_uncached(words, header, row_box, cells, selected, height)
    cached = _WITNESS_CACHE.get(key)
    if cached is not None and cached[0] is words:
        return cached[1]
    if len(_WITNESS_CACHE) > 256:
        _WITNESS_CACHE.clear()
    value = column_witness_uncached(words, header, row_box, cells, selected, height)
    _WITNESS_CACHE[key] = (words, value)
    return value


def column_witness_uncached(words, header, row_box, cells, selected, height):
    """Whether the body's column structure witnesses the selected column (gutter-partition model).

    The spans of the body rows around the cited row (_column_model.partition, detached currency
    and percent signs folded into their hosts) must map the row's entries one to one, the heading's
    ink must overlap exactly the span of the selected entry, which the alignment rule chose
    independently (so every line of a wrapped heading overlaps that span or none, and at least one
    must overlap it); that span must be supported by another table line. All of this must hold for every placement of the
    region's limits in the family of radius iteration 4 (_column_model.family_radii), and the
    selection-safety radius, the best over the placements, must be at least SAFETY_MIN heights: no
    horizontal shift of the words below it can make the rule select another entry
    (docs/column_model/NOTES.md). The geometry is evaluated in exact rationals of the input floats,
    and the radius returned (in heights) is rounded toward zero.
    """
    from fractions import Fraction
    import math
    from . import _column_model, _column_ticks
    # The same witness in integer ticks (0.8.0.dev38, Astra round 19): exact, and None outside its
    # input contract, in which case the Fraction path below decides.
    if _column_ticks.TICK_KERNEL:
        result = _column_ticks.tick_witness(words, header, row_box, cells, selected, height, figure)
        if result is not None:
            return result
    # Exact arithmetic for the deciding geometry (radius iterations 2 and 3): the heading, the cited
    # cells, the row box, h and every word whose box meets the model's vertical band become exact
    # rationals of their float values. The band test compares the stored floats with rational limits
    # (box-level, no float midpoint: a midpoint sum near the float range overflowed in iteration 3).
    exact = lambda w: (Fraction(w[0]), Fraction(w[1]), Fraction(w[2]), Fraction(w[3])) + tuple(w[4:])
    top_x, bottom_x, height = Fraction(bounds(words, header)[3]), Fraction(row_box[3]), Fraction(height)
    limit = bottom_x + 40*height
    need = set(header) | {i for c in cells for i in c}
    words = [exact(w) if i in need or (top_x < w[3] and w[1] <= limit) else w for i, w in enumerate(words)]
    row_box = tuple(Fraction(v) for v in row_box)
    # The witness over the family of boundary placements, signs folded (radius iteration 4, round
    # 12): every placement must name the selected entry; the best-protected one gives the radius.
    # Both radii are proved; the better one is published (round 13).
    if not _column_model.REQUIRE_MARGIN:
        return _column_model.family_radii(words, header, row_box, cells, selected, height, is_figure=figure, structure_only=True)
    points = max(_column_model.family_radii(words, header, row_box, cells, selected, height, is_figure=figure))
    safe = Fraction(points) / height
    if safe < Fraction(1, 50):  # SAFETY_MIN, compared exactly
        return 0
    import sys
    if safe > Fraction(sys.float_info.max):
        return sys.float_info.max
    reported = float(safe)
    return reported if Fraction(reported) <= safe else math.nextafter(reported, 0)


def isolate(words, header, row, cells, grid, height):
    h = bounds(words, header)
    if h[3] > row[1]+.35*height:
        return False
    if grid and not (grid[0]-height <= h[0] and h[2] <= grid[2]+height
                     and h[1] >= grid[1]-height):
        return False
    # A numeric label inside a preceding data row cannot serve as a year header.
    if all(SCALAR.fullmatch(words[i][4]) for i in header):
        left = [w for w in words if abs(centre(w)[1]-centre(h)[1]) < .40*height
                and w[0] < cells[0][0]-height]
        if left and any(any(ch.isalpha() for ch in w[4]) for w in left):
            # A genuine year header can have a stub title; aligned data rows with
            # a numeric non-year entry are different.
            line = [w[4] for w in words if abs(centre(w)[1]-centre(h)[1]) < .4*height]
            if any(SCALAR.fullmatch(t) and not (t.isdigit() and len(t)==4 and 1800<=int(t)<=2200) for t in line):
                return False
    return complete_line(words, header, height, column_cuts(row, cells))


def unfinished_heading(words, header, tracks, selected, row_box, height):
    # A wrapped unit/date below a matched prefix belongs to the same heading.
    # Stop at the first data baseline; a number in an intermediate data row
    # does not extend the header. Test the horizontal span of a whole PDF line.
    if not BODY_LINES:
        return _unfinished17(words,header,tracks,selected,row_box,height)
    h = bounds(words, header)
    right = max(t[2] for t in tracks) + height
    lines = {}
    keys = {words[i][5:7] for i in header}
    for i,w in enumerate(words):
        # Words beyond the table's right edge belong to another layout column.
        if (w[5:7] not in keys and .35*height < centre(w)[1]-h[3] < 1.5*height
                and centre(w)[1] < row_box[1] and w[0] >= row_box[0] and w[2] <= right):
            lines.setdefault(w[5:7], []).append(i)
    for line in lines.values():
        b = bounds(words,line)
        if not (b[0] < h[2]+height*.4 and b[2] > h[0]-height*.4):
            continue
        y = centre(b)[1]
        is_body = any(abs(centre(w)[1]-y)<.4*height and w[0] < tracks[0][0]-height
                      and any(ch.isalpha() for ch in w[4]) for w in words)
        text = ' '.join(words[i][4] for i in line)
        if is_body and number(text):
            continue
        # A body row: its stub carries a label (a word or a number, such as a
        # compound number) and every entry over the tracks is a figure. A PDF
        # line can hold a whole printed row, so the entries are taken apart.
        stub = [i for i, w in enumerate(words) if abs(centre(w)[1]-y) < .4*height
                and row_box[0]-height <= w[0] and w[2] < tracks[0][0]-.1*height
                and any(ch.isalnum() for ch in w[4])]
        entries = fragments(words, [i for i in line if words[i][0] >= tracks[0][0]-height], height)
        if stub and entries and all(figure(' '.join(words[i][4] for i in cell)) for cell in entries):
            continue
        j = assign(words,line,tracks,height)
        if is_body and j and MISSING.fullmatch(text):
            # A printed missing observation needs an independent numerical
            # entry on this baseline before it can delimit the header.
            others = [i for i,w in enumerate(words) if abs(centre(w)[1]-y)<.4*height
                      and w[0] >= tracks[0][0]-height and i not in line]
            witnesses = (assign(words, cell, tracks, height)
                         for cell in fragments(words, others, height)
                         if number(' '.join(words[i][4] for i in cell)))
            if any(witness and witness[0] != j[0] for witness in witnesses):
                continue
        if j and j[0]==selected:
            return True
    return False


def preceding_heading(words, header, tracks, selected, height):
    """Reject a suffix standing alone beneath another line of the same heading."""
    top = min(centre(words[i])[1] for i in header)
    first = [i for i in header if centre(words[i])[1] - top < .4*height]
    box = bounds(words, first)
    centres = [centre(track)[0] for track in tracks]
    x = centres[selected]
    before = centres[selected-1] if selected else 2*x-centres[1]
    after = centres[selected+1] if selected+1 < len(centres) else 2*x-centres[-2]
    nearby = [i for i,w in enumerate(words) if .55*height < top-centre(w)[1] <= 1.4*height]
    bands = {}
    for i in nearby:
        bands.setdefault(words[i][5:7], []).append(i)
    for line in bands.values():
        for part in fragments(words, line, height):
            b = bounds(words, part)
            # A caption or a spanning group title cannot be assigned to one
            # leaf solely because its midpoint falls above that leaf.
            if b[0] < (before+x)/2 or b[2] > (after+x)/2:
                continue
            if b[2] < box[0]-.15*height or b[0] > box[2]+.15*height:
                continue
            if not any(ch.isalnum() for i in part for ch in words[i][4]):
                continue
            alignment = assign(words, part, tracks, height)
            if alignment and alignment[0] == selected and alignment[1] < .9:
                return True
    return False


def spanning(words, header, tracks, height):
    """Whether a heading governs several value columns rather than one.

    Two printed cues are used. The heading line is printed across the centres
    of two or more value tracks. Or, directly beneath the heading, sub-headings
    align with two or more different tracks, so the heading is the title of that
    group: periods (years) beneath a heading that names no period itself, or unit
    symbols printed as headings of their own ("$" and "%" beneath "2010 vs. 2009",
    each alone on its line, not the currency sign of an amount).
    """
    lines = {}
    for i in header:
        lines.setdefault(words[i][5:7], []).append(i)
    for ids in lines.values():
        b = bounds(words, ids)
        if sum(b[0]-.1*height <= centre(t)[0] <= b[2]+.1*height for t in tracks) >= 2:
            return True
    # Column ownership: a value column without a heading of its own belongs
    # to the nearest heading printed on the heading's lines. A heading that
    # owns two or more columns (an amount and its unlabelled percentage, say)
    # is the title of that group. A column whose own heading is printed on
    # another line of the heading block takes no part in this.
    hb_all = bounds(words, header)
    in_level = lambda w: hb_all[1]-.4*height <= centre(w)[1] <= hb_all[3]+.4*height
    left_edge = tracks[0][0]-height
    level = [i for i, w in enumerate(words) if in_level(w) and centre(w)[0] > left_edge]
    pieces = fragments(words, level, height)
    own = set(header)
    if pieces and any(own.intersection(p) for p in pieces):
        row_top = min(t[1] for t in tracks)
        block = [i for i, w in enumerate(words) if hb_all[1]-3*height <= centre(w)[1] < row_top-.3*height
                 and not in_level(w) and centre(w)[0] > left_edge]
        headed = set()
        for part in fragments(words, block, height):
            text = ' '.join(words[i][4] for i in part)
            if number(text) or MISSING.fullmatch(text) or not any(ch.isalpha() for ch in text):
                continue
            located = assign(words, part, tracks, height)
            if located:
                headed.add(located[0])
        owned = 0
        for k, t in enumerate(tracks):
            if k in headed:
                continue
            nearest = min(pieces, key=lambda p: abs(centre(bounds(words, p))[0]-centre(t)[0]))
            owned += bool(own.intersection(nearest))
        if owned >= 2:
            return True
    names_period = any(PERIOD.fullmatch(words[i][4].strip('(),.*')) for i in header)
    hb = bounds(words, header)
    # A sub-heading belongs to the nearest heading printed on the line above
    # it, so periods printed beneath neighbouring headings are not counted.
    bottom = max(centre(words[i])[1] for i in header)
    line = [i for i, w in enumerate(words) if abs(centre(w)[1]-bottom) < .4*height]
    groups = fragments(words, line, height)
    own = set(header)

    def gap(x, group):
        b = bounds(words, group)
        return 0 if b[0] <= x <= b[2] else min(abs(x-b[0]), abs(x-b[2]))

    def beneath(i):
        x = centre(words[i])[0]
        return bool(own.intersection(min(groups, key=lambda g: gap(x, g))))
    def unit_heading(i):
        if not UNIT_SYMBOL.fullmatch(words[i][4].strip()):
            return False
        y = centre(words[i])[1]
        on_line = [j for j, w in enumerate(words) if abs(centre(w)[1]-y) < .4*height and w[4].strip()]
        return [i] in fragments(words, on_line, height)
    below = [i for i, w in enumerate(words)
             if hb[3] < centre(w)[1] <= hb[3] + 2.5*height and beneath(i)
             and ((not names_period and PERIOD.fullmatch(w[4].strip('(),.*'))) or (UNIT_SUBHEADS and unit_heading(i)))]
    columns = set()
    for i in below:
        located = assign(words, [i], tracks, height)
        if located:
            columns.add(located[0])
    return len(columns) >= 2


def caption_text(text):
    return caption_kind(text) is not None


def caption_kind(text):
    """The attribute a caption states: 'scale' ("(In thousands)"), 'status' ("(Unaudited)"),
    'unit' ("(in days)"), or None."""
    text = text.strip()
    return 'scale' if SCALE.fullmatch(text) else 'status' if STATUS.fullmatch(text) else 'unit' if UNIT_CAPTIONS and UNIT.fullmatch(text) else None


def scale_caption(words, header):
    """A statement of units or scale ("(In thousands)", "(Millions)", "(in days)") or
    of audit status ("(Unaudited)") qualifies values but names no column."""
    return caption_text(' '.join(words[i][4] for i in header))


def body_entries(words, entries):
    """Whether the entries of a labelled line make it a body row rather than a heading line.

    A body row prints data: at least one entry that is wholly a figure (years included:
    "Year ultimate trend rate is reached 2024 2021"), or digits in at least half of its
    entries ("N = 27,391", "51,580 contigs"). A heading line is mostly text even when
    one heading holds a number ("Hazard ratio | 95% CI | p value"). Only labelled lines
    are judged here; an unlabelled line of periods remains a sub-heading (chain_trace).
    """
    texts = [' '.join(words[i][4] for i in part) for part in entries]
    if not texts:
        return False
    if any(figure(t) for t in texts):
        return True
    return 2*sum(any(ch.isdigit() for ch in t) for t in texts) >= len(texts)


def overshadowed(words, header, row_box, tracks, selected, height):
    """Whether another heading is printed over the selected column below the claimed one.

    The heading of a column is the lowest heading text printed over it. Text
    printed over the selected column between the claimed heading and the
    target row, on a line that is not a body row, is a more specific heading
    (or a continuation of it), so the claimed heading does not name the
    column by itself. A body row is a line whose stub carries a label and
    whose tracks carry at least one figure; its entries are values, not
    headings. Missing-value marks are not headings.
    """
    if not BODY_LINES:
        return _overshadowed17(words,header,row_box,tracks,selected,height)
    cuts = column_cuts(row_box, tracks)
    left = cuts[selected]
    right = cuts[selected+1] if selected+1 < len(cuts) else float('inf')
    top = bounds(words, header)[3] + .3*height
    bottom = row_box[1] - .3*height
    if bottom <= top:
        return False
    band_words = sorted((i for i, w in enumerate(words) if top < centre(w)[1] < bottom
                         and row_box[0]-height <= centre(w)[0]), key=lambda i: centre(words[i])[1])
    bands = []
    for i in band_words:
        if bands and abs(centre(words[i])[1]-centre(words[bands[-1][-1]])[1]) < .4*height:
            bands[-1].append(i)
        else:
            bands.append([i])
    first = tracks[0][0]
    for ids in bands:
        stub = [i for i in ids if words[i][2] < first - .1*height]
        entries = fragments(words, [i for i in ids if i not in stub], height)
        if stub and any(ch.isalnum() for i in stub for ch in words[i][4]) and body_entries(words, entries):
            continue
        for part in fragments(words, [i for i in ids if i not in stub], height):
            text = ' '.join(words[i][4] for i in part)
            if not left < centre(bounds(words, part))[0] < right:
                continue
            if MISSING.fullmatch(text) or all(_dot_leaders.leader(words[i][4]) or MARKER.fullmatch(words[i][4])
                                              for i in part):
                continue
            # The end of a parenthesis opened on the line above continues a
            # wrapped body entry ("200 (as" / "BTEX)"); it is not a heading.
            if text.count(')') > text.count('('):
                continue
            if not (any(ch.isalpha() for ch in text) or PERIOD.fullmatch(text.strip('(),.*'))):
                continue
            # Only text that the alignment rule itself places in the selected
            # column names it; a word spilling from a neighbouring wide heading
            # does not.
            located = assign(words, part, tracks, height)
            if located and located[0] == selected:
                return True
    return False


def same_text(printed, quote):
    """Whether a quotation reproduces printed text. Spaces next to a symbol carry
    no content ("Brent (1)" and "Brent(1)", "$ 93.37" and "$93.37"), as in
    loose_occurrences; every word, digit and symbol must still agree."""
    if not QUOTE_SYMBOLS:
        return surface(tight(printed)) == surface(tight(quote))
    a, b = surface(tight(printed)), surface(tight(quote))
    return a == b or LOOSE.sub(r"\1", a) == LOOSE.sub(r"\1", b)


def quoted_row(words, label, row_words, quote):
    """Whether the submitted quotation reproduces this physical row."""
    if same_text(' '.join(words[i][4] for i in row_words), quote):
        return True
    return _dot_leaders.row_pattern(words, label, row_words, quote) is not None


def cited_row(words, label, row_words, height, quote):
    """Return the row words reproduced by the quotation, or None.

    The entries used for column tracks end where another layout column may
    begin (row_cells). A quotation may still include trailing text printed
    on the row, such as a final text column, so the whole printed line to
    the right of the label is tried as well. Leader runs are never required.
    """
    if quoted_row(words, label, row_words, quote):
        return row_words
    top = min(centre(words[i])[1] for i in label)
    bottom = max(centre(words[i])[1] for i in label)
    right = bounds(words, label)[2]
    taken = set(row_words)
    extra = [i for i, w in enumerate(words) if i not in taken and w[0] >= right - .02*height
             and top-.48*height <= centre(w)[1] <= bottom+.48*height and not _dot_leaders.leader(w[4])]
    if not extra:
        return None
    full = list(label) + sorted([i for i in row_words if i not in label] + extra, key=lambda i: words[i][0])
    return full if quoted_row(words, label, full, quote) else None


def qualified(words, near, label, header, value, row_box, height, tracks=()):
    """Decide whether a qualification printed near the evidence can govern the cell.

    A footnote marker governs the word that carries it. It blocks the claim
    when it is attached to the row label, the heading or the value, or to
    heading text printed over the selected column. A note line that begins
    with a marker explains only that marker, so its words are not read as
    conditions on the cell. A qualifier word in the label of another body
    row (a line whose stub is followed by figures in the column tracks)
    qualifies that row only, and one in the heading of another column
    ("Pell only" beside "Neither") qualifies that column only. Qualifier
    words anywhere else in the region block, as before; a heading printed
    over the selected column or over several columns still governs it.
    """
    target = label | header | value
    lines = {}
    for i in near:
        lines.setdefault(words[i][5:7], []).append(i)
    notes = set()
    # The evidence itself may carry a number or letter marker ("offenses2", "Medicaid,a").
    # Numbered notes are not bound to their markers, so such evidence stays governed by every note.
    marked = any(TARGET_MARK.search(words[i][4]) for i in target)
    # ... or as a separate small word printed directly after the label or the heading ("vice 2").
    for group in (label, header):
        if not group:
            continue
        b = bounds(words, list(group))
        marked = marked or any(
            i not in target and NOTE_MARK.fullmatch(w[4]) and not MISSING.fullmatch(w[4])
            and abs(centre(w)[1] - centre(b)[1]) < .6*height and 0 <= w[0] - b[2] < .8*height
            for i, w in enumerate(words))
    for ids in lines.values():
        first = min(ids, key=lambda i: words[i][0])
        if target.intersection(ids):
            continue
        if MARKER.match(words[first][4]):
            notes.update(ids)
        elif (NUMBERED_NOTES and not marked and min(centre(words[i])[1] for i in ids) > row_box[3] + .3*height
              and (NOTE_MARK.fullmatch(words[first][4]) or GLUED_NOTE.match(words[first][4]))):
            # A note line below the cited row that begins with its own number, letter or
            # dash marker ("2 Except for ...", "a Data from ...", "4From ...") explains only
            # those markers, which the evidence does not carry.
            notes.update(ids)
    span = bounds(words, list(header | value))
    heading_bottom = bounds(words, list(header))[3] + .4*height
    for i in near:
        if i in notes or not MARKER.search(words[i][4]) or _dot_leaders.leader(words[i][4]):
            continue
        w = words[i]
        over_column = w[0] < span[2] and w[2] > span[0] and centre(w)[1] <= heading_bottom
        if i in target or over_column:
            return True
    others = set()
    if tracks:
        first = tracks[0][0]
        baselines = []
        for i in sorted(near, key=lambda i: centre(words[i])[1]):
            if baselines and abs(centre(words[i])[1]-centre(words[baselines[-1][0]])[1]) < .4*height:
                baselines[-1].append(i)
            else:
                baselines.append([i])
        vb = bounds(words, list(value))
        selected = min(range(len(tracks)), key=lambda k: abs(centre(tracks[k])[0]-centre(vb)[0]))
        column = tracks[selected]
        for ids in baselines:
            if not target.intersection(ids):
                stub = [i for i in ids if words[i][2] < first - .1*height]
                figures = [i for i in ids if i not in stub and number(words[i][4])]
                if stub and figures:
                    others.update(stub)
                    continue
            if not OTHER_HEADING_SCOPE or centre(words[ids[0]])[1] >= row_box[1] - .3*height:
                continue
            # Heading text above the cited row that the alignment rule places in
            # another column, and that is not printed over the selected column,
            # names that column only.
            for part in fragments(words, [i for i in ids if i not in target and words[i][0] >= first - height], height):
                b = bounds(words, part)
                if b[0] < column[2] and b[2] > column[0]:
                    continue
                located = assign(words, part, tracks, height)
                if located is not None and located[0] != selected:
                    others.update(part)
    return bool(QUALIFIER_WORDS.search(' '.join(words[i][4] for i in near if i not in notes and i not in others)))


def word_frame(words, matrix):
    from ._runtime import fitz
    return [(*tuple(fitz.Rect(w[:4]) * matrix), *w[4:]) for w in words]


def locate_rotated(page, query, quote, state):
    """Use the printed row's baseline for selection and display space for highlights."""
    from ._runtime import fitz
    if 'original_words' not in state:
        state['original_words'] = page.get_text('words')
        state['directions'] = {
            (block['number'], i): line['dir']
            for block in page.get_text('dict', flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES)['blocks']
            for i, line in enumerate(block.get('lines', ()))
        }
    raw = state['original_words']
    directions = state['directions']
    def angle(i):
        dx, dy = directions.get(raw[i][5:7], (0, 0))
        for x, y, degrees in ((1, 0, 0), (0, -1, 90), (-1, 0, 180), (0, 1, 270)):
            if abs(dx-x) < .001 and abs(dy-y) < .001:
                return degrees
    angles = {angle(i) for hit in _dot_leaders.label_hits(raw,query['row'],occurrences,surface) for i in hit}
    if len(angles) != 1 or None in angles:
        return None
    degrees = angles.pop()
    rotation = fitz.Matrix(degrees)
    if degrees not in state:
        state[degrees] = word_frame(raw, rotation)
    proof = locate(query, quote, state[degrees], [])
    if proof is None:
        return None
    cert = proof['certificate']
    if any(angle(i) != degrees for i in proof['quote_word_ids'] + list(cert['heading_words'])):
        return None
    to_display = ~rotation * page.rotation_matrix
    def display(box):
        return list(fitz.Rect(box) * to_display)
    for key in ('anchor_boxes', 'boxes', 'quote_boxes'):
        proof[key] = [display(box) for box in proof[key]]
    proof['region'] = display(proof['region'])
    cert['reading_rotation'] = degrees
    return proof


# When true, a cell proposed by a detected grid is accepted only if local
# geometry confirms it (see confirms). Pure grid baselines switch it off.
GRID_CONFIRMATION = True

# Development aid. When TRACE is a list, locate() appends why it rejected each
# row label and heading and why it made no proposal. No decision reads it.
TRACE = None


def _why(reason):
    if TRACE is not None:
        TRACE.append(reason)


def _row_failure(words, label):
    """Why row_tracks() rejects a label (tracing only)."""
    height = median(words[i][3]-words[i][1] for i in label)
    top, bottom = min(centre(words[i])[1] for i in label), max(centre(words[i])[1] for i in label)
    if bottom-top > 4*height:
        return 'row: label spans more than four heights'
    if row_band(words, label, height) is None:
        return 'row: a word left of the label on its baseline'
    return 'row: fewer than two figures'


def _isolate_failure(words, header, row, cells, height):
    """Why isolate() rejects a heading without a grid (tracing only)."""
    if bounds(words, header)[3] > row[1]+.35*height:
        return 'heading: printed below the row'
    if not complete_line(words, header, height, column_cuts(row, cells)):
        return 'heading: another word continues its line'
    return 'heading: a number inside a data row'


def ambiguous_between_columns(words, header, tracks, height):
    """Whether assign() fails for this heading because a runner-up column is within the margin: the
    heading may name either column. Such an occurrence is a possible denotation of the claim and must
    not be discarded in favour of another occurrence (round 17, two genuine "Rate" leaves)."""
    h = bounds(words, header)
    hx = centre(h)[0]
    scores = sorted((min(abs(hx-centre(b)[0]), abs(h[0]-b[0]), abs(h[2]-b[2])), j) for j, b in enumerate(tracks))
    return len(scores) >= 2 and scores[1][0]-scores[0][0] < .55*height


def over_blank_column(words, header, row_box, cells, height):
    """Whether a heading that assign() cannot attach to any of the cited row's entries lies over a
    column of the table that the cited row leaves blank: on some table line between the heading and
    ten heights below the row (a line printing a figure over one of the row's entries), a figure is
    printed under the heading and over none of the row's entries. It may name that blank column: a
    possible denotation, not to be discarded in favour of another occurrence. No claimed value is
    read."""
    h = bounds(words, header)
    tracks = [bounds(words, c) for c in cells]
    band = [i for i, w in enumerate(words) if h[3] < centre(w)[1] <= row_box[3] + 10*height and w[4].strip()]
    lines = {}
    for i in band:
        key = next((y for y in lines if abs(y - centre(words[i])[1]) < .4*height), centre(words[i])[1])
        lines.setdefault(key, []).append(i)
    over = lambda w, b: w[0] < b[2] and w[2] > b[0]
    for ids in lines.values():
        figs = [words[i] for i in ids if figure(words[i][4])]
        if not any(over(w, t) for w in figs for t in tracks):
            continue  # not a line of this table
        if any(w[0] < h[2] and w[2] > h[0] and not any(over(w, t) for t in tracks) for w in figs):
            return True
    return False


def _assign_failure(words, header, tracks, height):
    """Why assign() finds no single column (tracing only)."""
    h = bounds(words, header)
    hx = centre(h)[0]
    scores = sorted((min(abs(hx-centre(b)[0]), abs(h[0]-b[0]), abs(h[2]-b[2])), j) for j, b in enumerate(tracks))
    if scores[1][0]-scores[0][0] < .55*height:
        return 'heading: runner-up column within the margin'
    return 'heading: too far from the nearest column'


# A heading path names the column through its group headings: "column no., in 1996" or
# "column 1996 > no.", outermost group first.
PATH_SEPARATOR = re.compile(r'\s+>\s+')


def glued_occurrences(words, target):
    """Find a heading whose words the claim glues or spaces differently.

    Text extraction often drops the space between printed words ("1st Quarter" given
    as "1stQuarter", "Years / Ended" as "YearsEnded"). Spaces then carry no content:
    both sides are compared with all spaces removed, over consecutive words in PDF
    word order. Used only when no other match is found; the words must still be
    printed as one cell (coherent)."""
    goal = re.sub(r"\s+", "", surface(target))
    if not goal:
        return []
    hits = []
    for i in range(len(words)):
        text = ""
        for j in range(i, min(i+40, len(words))):
            text += re.sub(r"\s+", "", surface(words[j][4]))
            if not goal.startswith(text):
                break
            if text == goal:
                hits.append(tuple(range(i, j+1)))
                break
    return [h for h in hits if coherent(words, h)]


def cohesive(words, ids):
    """Whether the words of a heading occurrence printed on one line form one fragment:
    consecutive words closer than the fragment gap (.57 heights). Leader dots take no part.
    A selected heading must be such a single-cell witness; an occurrence that is not stays a
    rival (it may be one justified cell or two cells)."""
    if not NAME_MATCHING:
        return True
    lines = {}
    for i in ids:
        if _dot_leaders.leader(words[i][4]):
            continue
        y = centre(words[i])[1]
        key = next((k for k in lines if abs(k - y) < .4*(words[i][3]-words[i][1])), y)
        lines.setdefault(key, []).append(i)
    for line in lines.values():
        xs = sorted(line, key=lambda i: words[i][0])
        h = median(words[i][3]-words[i][1] for i in line)
        if any(words[b][0] - words[a][2] >= .57*h for a, b in zip(xs, xs[1:])):
            return False
    return True


_PHRASE_CACHE = {}


def phrase_hits(words, text):
    """Every printed occurrence of a heading under the claim's text policy: word by word,
    stacked over lines, with symbol spacing ignored, or with all spaces ignored. The union,
    not the first kind found: an exact match does not hide a rival printed with other
    spacing ("AB" and "A B" both name a column). Cached per page word list and text."""
    key = (id(words), len(words), text, _module_state())
    cached = _PHRASE_CACHE.get(key)
    if cached is not None and cached[0] is words:
        return list(cached[1])
    if len(_PHRASE_CACHE) > 256:
        _PHRASE_CACHE.clear()
    hits = _phrase_hits(words, text)
    _PHRASE_CACHE[key] = (words, tuple(hits))
    return hits


def _phrase_hits(words, text):
    if not NAME_MATCHING:
        return ([h for h in occurrences(words,text) if coherent(words,h)] or stacked(words,text) or [h for h in loose_occurrences(words,text) if coherent(words,h)])
    hits = []
    for hit in ([h for h in occurrences(words, text) if coherent(words, h)] + stacked(words, text)
                + [h for h in loose_occurrences(words, text) if coherent(words, h)] + glued_occurrences(words, text)):
        if set(hit) not in [set(h) for h in hits]:
            hits.append(hit)
    return hits


def heading_path(query, words):
    """The claimed leaf heading, its group headings (outermost first) and its captions.

    The scope of "column L, in G" and the leading parts of "column G > L" are group
    headings. A column text printed on the page as it stands is taken literally.
    A part of the path that states units, scale or audit status ("(In thousands)")
    names no column (as for scale_caption): it is set aside as a caption, and the
    innermost remaining part is the leaf. A path of captions alone keeps its leaf."""
    if not PATHS:
        return query['column'], [], []
    column = query['column']
    ancestors = PATH_SEPARATOR.split(query['scope']) if query.get('scope') else []
    parts = PATH_SEPARATOR.split(column)
    if len(parts) > 1 and not phrase_hits(words, column):
        ancestors, column = ancestors + parts[:-1], parts[-1]
    path = [a for a in ancestors if a.strip()] + [column]
    if not PATH_CAPTIONS:
        return column, path[:-1], []
    named = [a for a in path if not caption_text(a)]
    if not named or len(named) == len(path):
        return column, path[:-1], []
    return named[-1], named[:-1], [a for a in path if caption_text(a)]


def captions_printed(words, captions, row_box, tracks, height, path_top, inv=None):
    """Whether every caption of the path applies to the cited row and column.

    A caption occurrence must be printed above the row, within the table's width (from the
    row label to its last entry), in the table's heading block (at most six heights above the
    top of the path's outermost heading, path_top), and apply to the selected column: printed
    in the stub area, across every column, or alone on its line and centred (within one
    height) over the ink of all columns (declared conventions of a table-wide caption in
    financial statements), or necessarily owning the column on its tier as a group heading
    would. Geometry cannot bind a caption to its table: a wide caption of a preceding table
    printed in the window passes (a documented limitation). The nearest such statement counts: no other caption of the same
    attribute (scale, unit or status, caption_kind) with another text is printed between it
    and the row within the table's width. The caption qualifies the values; it does not select the column, but the claim may
    not state one that does not apply."""
    if not CAPTION_SCOPE:
        return _presence_caption(words,captions,row_box,tracks,height)
    within = lambda b: b[2] >= row_box[0] - height and b[0] <= tracks[-1][2] + height
    above = [i for i, w in enumerate(words) if centre(w)[1] < row_box[1] - .3*height and w[4].strip()]
    lines = {}
    for i in sorted(above, key=lambda i: centre(words[i])[1]):
        y = centre(words[i])[1]
        key = next((k for k in lines if abs(k - y) < .4*height), y)
        lines.setdefault(key, []).append(i)
    stated = [(max(centre(words[i])[1] for i in part), ' '.join(words[i][4] for i in part))
              for ids in lines.values() for part in fragments(words, ids, height)
              if within(bounds(words, part)) and caption_text(' '.join(words[i][4] for i in part))]
    kind = lambda t: caption_kind(t)
    for text in captions:
        ys = []
        for hit in phrase_hits(words, text):
            b = bounds(words, hit)
            y = max(centre(words[i])[1] for i in hit)
            if not within(b) or not path_top - 6*height <= y < row_box[1] - .3*height:
                continue
            if inv is not None and not caption_applies(words, hit, inv, height):
                continue
            ys.append(y)
        if not ys:
            return False
        y = max(ys)
        if any(y + .4*height < z and surface(t) != surface(text) and kind(t) == kind(text) for z, t in stated):
            return False
    return True


def caption_applies(words, hit, inv, height):
    """Whether a caption occurrence printed above the table qualifies the selected column."""
    cols = inv['columns']
    b = bounds(words, hit)
    if b[2] < cols[0][0] - GROUP_OVERLAP*height or (b[0] <= cols[0][1] and b[2] >= cols[-1][0]):
        return True
    tier, k = tier_of(words, hit, inv, height)
    if len(tier) == 1 and len(cols) >= 2 and abs((b[0] + b[2])/2 - (cols[0][0] + cols[-1][1])/2) <= 2*GROUP_ALIGN*height:
        return True
    return owns(tier, k, inv, height)


# Group headings over blocks of columns. A heading is printed centred, left- or right-aligned
# over its block (GROUP_ALIGNMENTS), within GROUP_ALIGN heights for some placement of the
# block's boundaries in the gutters around it, and overlaps the ink of no column outside its
# block by more than GROUP_OVERLAP heights.
GROUP_ALIGN, GROUP_OVERLAP = .5, .25
GROUP_ALIGNMENTS = ('centre', 'left', 'right')
# Whether a tier may leave a column unowned between two of its headings (see tier_blocks).
GROUP_INTERIOR_GAPS = True


def column_inventory(words, header, row_box, cells, selected, height):
    """The table's value columns, or None when they cannot be resolved.

    Returns dict(columns=[(lo, hi), ...] ink intervals left to right, j=the selected entry's
    column, left=the stub label's right edge, gutter=the median gutter). The columns are the
    spans of the body's gutter partition (a column the cited row leaves blank is one when
    other body rows print it); without a partition, the cited row's entries. A span whose ink
    is only currency signs or percent signs is no column of its own, as for fragments(): a
    currency span joins the span on its right, a percent span the span on its left. The
    columns are reconciled with the leaf tier (the fragments on the selected heading's line,
    up to a fragment of three or more words of text, as in row_cells): a column under two
    leaf headings merges two physical columns (unresolved). A leaf heading over a gutter is the
    offset heading of an adjacent column, not a column of its own: by the declared convention that
    no column is blank in every body row, no slot is invented (round 7: inventing one changed the
    entry), and tier_blocks places the leaf through the gutter-valued boundaries. A column whose
    body ink leaves an uncovered gap inside it may be two columns joined across a gap narrower than
    the joining threshold: unresolved."""
    from . import _column_model
    model = _column_model.partition(words, row_box, cells, bounds(words, header)[3], height, is_figure=figure)
    # The body's vertical extent: its lines and the cited row (the row alone without a partition).
    body_y = [centre(words[i])[1] for c in cells for i in c]
    if model:
        body_y += [centre(words[i])[1] for ids in model['body_lines'] for i in ids]
        spans = [list(s) for s in model['spans']]
        owner = list(range(len(spans)))
        ink = [i for ids in model['body_lines'] for i in ids] + [i for c in cells for i in c]

        def symbols(k):
            texts = [words[i][4].strip() for i in ink if words[i][4].strip() and words[i][0] < spans[k][1]
                     and words[i][2] > spans[k][0] and not _dot_leaders.leader(words[i][4])]
            return texts and all(UNIT_SYMBOL.fullmatch(t) for t in texts) and texts
        merged = []
        for k in range(len(spans)):
            kind = symbols(k)
            if kind and all(CURRENCY.fullmatch(t) for t in kind) and k + 1 < len(spans):
                spans[k + 1][0] = min(spans[k + 1][0], spans[k][0])
                owner[k] = None
            elif kind and all(t == '%' for t in kind) and merged:
                merged[-1][1] = max(merged[-1][1], spans[k][1])
                owner[k] = len(merged) - 1
                continue
            if owner[k] is not None:
                owner[k] = len(merged)
                merged.append(spans[k])
        for k in range(len(spans) - 1, -1, -1):
            if owner[k] is None:
                owner[k] = owner[k + 1]
        cols, j = [tuple(s) for s in merged], owner[model['entry_span'][selected]]
        pieces = []
        for ids in list(model['body_lines']) + [[i for c in cells for i in c]]:
            for part in fragments(words, ids, height):
                text = ' '.join(words[i][4] for i in part).strip()
                if text and not UNIT_SYMBOL.fullmatch(text) and not all(_dot_leaders.leader(words[i][4]) for i in part):
                    pieces.append(bounds(words, part))
        for lo, hi in cols:
            inside = sorted((b[0], b[2]) for b in pieces if b[0] < hi and b[2] > lo)
            covered = None
            for a, b in inside:
                if covered is not None and a - covered > .1*height:
                    return None
                covered = b if covered is None else max(covered, b)
    else:
        cols, j = [(bounds(words, c)[0], bounds(words, c)[2]) for c in cells], selected
    y = max(centre(words[i])[1] for i in header)
    line = [i for i, w in enumerate(words) if abs(centre(w)[1] - y) < .4*height and w[4].strip() and w[0] > row_box[2]]
    leaves = []
    for part in sorted(fragments(words, line, height), key=lambda p: bounds(words, p)[0]):
        text = ' '.join(words[i][4] for i in part)
        if len(part) >= 3 and not any(figure(words[i][4]) for i in part):
            break
        if not caption_text(text) and not all(_dot_leaders.leader(words[i][4]) for i in part):
            leaves.append(bounds(words, part))
    if any(sum(b[0] < hi and b[2] > lo for b in leaves) >= 2 for lo, hi in cols):
        return None
    # Header evidence below the leaf's line, down to the row: two headings over one column
    # whose x-intervals are apart by more than the fragment gap head two physical columns.
    top_y = min(centre(words[i])[1] for i in header)
    below = [i for i, w in enumerate(words) if top_y - .4*height < centre(w)[1] < row_box[1] - .3*height
             and w[4].strip() and w[0] > row_box[2] and not _dot_leaders.leader(w[4])]
    by_line = {}
    for i in below:
        key = next((k for k in by_line if abs(k - centre(words[i])[1]) < .4*height), centre(words[i])[1])
        by_line.setdefault(key, []).append(i)
    evidence = [bounds(words, part) for ids in by_line.values() for part in fragments(words, ids, height)
                if not figure(' '.join(words[i][4] for i in part)) and not caption_text(' '.join(words[i][4] for i in part))
                and not UNIT_SYMBOL.fullmatch(' '.join(words[i][4] for i in part).strip())]
    # Fragments of one wrapped heading overlap line by line: join overlapping fragments into
    # cells first (round 7: three lines of one heading drift by more than a gap end to end).
    cells_x = []
    for b in sorted(evidence, key=lambda b: b[0]):
        for cell in cells_x:
            if b[0] < cell[1] and b[2] > cell[0]:
                cell[0], cell[1] = min(cell[0], b[0]), max(cell[1], b[2])
                break
        else:
            cells_x.append([b[0], b[2]])
    for lo, hi in cols:
        over = sorted((a, b) for a, b in cells_x if a < hi and b > lo)
        if any((Fraction(later[0]) - Fraction(earlier[1]) > RUN_GAP * Fraction(height) if EXACT_LEAF_GAPS else later[0]-earlier[1] > .57*height)
               for n, earlier in enumerate(over) for later in over[n + 1:]):
            return None
    gutters = [cols[k + 1][0] - cols[k][1] for k in range(len(cols) - 1)]
    # The table's right edge is unknown: the last column's boundary lies before the next ink
    # to its right on the body's lines (another layout column), or the page's last ink. The
    # header's own words, a caption above the table and prose below it are not such ink: a
    # heading wider than its column, or a line of prose below the table, put the edge inside
    # the last heading and left no reading of the leaf tier (0.8.0.dev24).
    y0, y1 = min(body_y) - .5*height, max(body_y) + .5*height
    if not BODY_EDGE:
        y0, y1 = top_y - 12*height, row_box[3] + 10*height
    right = min((w[0] for w in words if w[0] > cols[-1][1] + .25*height and y0 <= centre(w)[1] <= y1 and w[4].strip()),
                default=max(w[2] for w in words))
    return dict(columns=cols, j=j, left=row_box[2], right=max(right, cols[-1][1]),
                gutter=median(gutters) if gutters else 2*height)


def block_bounds(inv, a, b):
    """The intervals in which the left and right boundaries of the block of columns a..b lie:
    in the gutters around it (outside: from the stub label's edge, and up to the next ink on
    the right of the table, column_inventory)."""
    cols = inv['columns']
    left = (inv['left'] if a == 0 else cols[a - 1][1], cols[a][0])
    right = (cols[b][1], inv['right'] if b == len(cols) - 1 else cols[b + 1][0])
    return left, right


def tier_blocks(tier, k, inv, height):
    """The blocks of consecutive columns that heading k of a tier owns in some complete
    assignment of the tier.

    The headings of a tier ([l, r] intervals in order) own blocks of consecutive columns in
    the same order, one nonempty block each and disjoint; columns before and after the
    blocks may be unowned, and between them when GROUP_INTERIOR_GAPS (an ungrouped column
    between two groups). A heading fits a block when it overlaps no ink of a column
    outside the block and is aligned with it for some placement of the block's boundaries
    (block_bounds). A block is in a complete assignment when the headings before it fit
    blocks ending before it and the headings after it fit blocks starting after it (forward
    and backward reachability). An empty set: the tier is unexplained."""
    cols = inv['columns']
    n, m = len(cols), len(tier)
    eta, ov = GROUP_ALIGN*height, GROUP_OVERLAP*height

    def fits(l, r, a, b):
        if (a > 0 and l < cols[a - 1][1] - ov) or (b < n - 1 and r > cols[b + 1][0] + ov):
            return False
        (L0, L1), (R0, R1) = block_bounds(inv, a, b)
        return (('centre' in GROUP_ALIGNMENTS and (L0 + R0)/2 - eta <= (l + r)/2 <= (L1 + R1)/2 + eta)
                or ('left' in GROUP_ALIGNMENTS and L0 - eta <= l <= L1 + eta)
                or ('right' in GROUP_ALIGNMENTS and R0 - eta <= r <= R1 + eta))
    ok = [{(a, b) for a in range(n) for b in range(a, n) if fits(l, r, a, b)} for l, r in tier]
    forward = [set() for _ in range(m)]
    for i in range(m):
        ends = None if i == 0 else [e for _, e in forward[i - 1]]
        forward[i] = {(a, b) for a, b in ok[i] if ends is None or any(e < a if GROUP_INTERIOR_GAPS else e == a - 1 for e in ends)}
    backward = [set() for _ in range(m)]
    for i in range(m - 1, -1, -1):
        starts = None if i == m - 1 else [s for s, _ in backward[i + 1]]
        backward[i] = {(a, b) for a, b in ok[i] if starts is None or any(s > b if GROUP_INTERIOR_GAPS else s == b + 1 for s in starts)}
    return forward[k] & backward[k]


def utvpi_feasible(n, constraints):
    """Real feasibility of unit two-variable inequalities over x_0..x_{n-1}: each constraint
    (a, i, b, j, w) states a*x_i + b*x_j <= w with a, b in {-1, 1} (b = 0, j = None: one
    variable). Decided exactly by the doubled-graph test: literal +x_i is node 2i, -x_i node
    2i+1; u - v <= w is an edge v -> u of weight w, and so is (-v) - (-u) <= w; a single
    a*x_i <= w is (a x_i) - (-a x_i) <= 2w. Feasible iff no negative cycle (Bellman-Ford), in
    exact rationals of the weights (round 15: float potentials with a 1e-9 slack accepted
    x <= 0 and x >= 2^-40)."""
    from fractions import Fraction
    lit = lambda a, i: 2*i if a > 0 else 2*i + 1
    neg = lambda node: node ^ 1
    edges = []
    for a, i, b, j, w in constraints:
        w = Fraction(w)
        if j is None:
            u = lit(a, i)
            edges.append((neg(u), u, 2*w))
        else:
            u, v = lit(a, i), lit(-b, j)
            edges.append((v, u, w))
            edges.append((neg(u), neg(v), w))
    dist = [Fraction(0)] * (2*n)
    for _ in range(2*n):
        changed = False
        for v, u, w in edges:
            if dist[v] + w < dist[u]:
                dist[u] = dist[v] + w
                changed = True
        if not changed:
            return True
    return False


WITNESS_CAP = 4000


def joint_witness(chain, inv, height):
    """Whether the tiers of a path have one common physical reading: an assignment of every
    tier's headings to blocks (each block feasible on its own tier, tier_blocks), with the
    path's occurrences owning the selected column, blocks of a lower tier inside any upper
    block they overlap (one laminar heading tree), and one vector of column boundaries
    c_0..c_n satisfying every block's boundary intervals, containment within its boundaries
    (GROUP_OVERLAP) and one admitted alignment (GROUP_ALIGN), decided exactly
    (utvpi_feasible). chain: [(tier, k)], innermost tier first. More than WITNESS_CAP
    combinations: no witness (abstain)."""
    cols, j, n = inv['columns'], inv['j'], len(inv['columns'])
    eta, ov = GROUP_ALIGN*height, GROUP_OVERLAP*height
    base = []
    for c in range(n + 1):
        lo = inv['left'] if c == 0 else cols[c - 1][1]
        hi = inv['right'] if c == n else cols[c][0]
        base += [(1, c, 0, None, hi), (-1, c, 0, None, -lo)]
    per_tier = []
    for tier, k in chain:
        options = []
        for i in range(len(tier)):
            blocks = sorted(tier_blocks(tier, i, inv, height))
            if i == k:
                blocks = [blk for blk in blocks if blk[0] <= j <= blk[1]]
            options.append(blocks)
        per_tier.append((tier, options))
    budget = [WITNESS_CAP]

    def assignments(options, i, prev_end, chosen):
        if i == len(options):
            yield list(chosen)
            return
        for a, b in options[i]:
            if a > prev_end and (GROUP_INTERIOR_GAPS or prev_end < 0 or a == prev_end + 1 or i == 0):
                chosen.append((a, b))
                yield from assignments(options, i + 1, b, chosen)
                chosen.pop()

    def modes(l, r, a, b):
        out = []
        if 'centre' in GROUP_ALIGNMENTS:
            out.append([(1, a, 1, b + 1, l + r + 2*eta), (-1, a, -1, b + 1, -(l + r - 2*eta))])
        if 'left' in GROUP_ALIGNMENTS:
            out.append([(1, a, 0, None, l + eta), (-1, a, 0, None, -(l - eta))])
        if 'right' in GROUP_ALIGNMENTS:
            out.append([(1, b + 1, 0, None, r + eta), (-1, b + 1, 0, None, -(r - eta))])
        return out

    def laminar(lower, upper):
        return all(not (a <= d and c <= b) or (c <= a and b <= d) for a, b in lower for c, d in upper)

    def search(t, placed, constraints):
        if budget[0] <= 0:
            return False
        if t == len(per_tier):
            budget[0] -= 1
            return utvpi_feasible(n + 1, constraints)
        tier, options = per_tier[t]
        for blocks in assignments(options, 0, -1, []):
            if any(not laminar(below, blocks) for below in placed):
                continue
            fixed = []
            for (l, r), (a, b) in zip(tier, blocks):
                fixed += [(1, a, 0, None, l + ov), (-1, b + 1, 0, None, -(r - ov))]
            def with_modes(m, acc):
                if budget[0] <= 0:
                    return False
                if m == len(blocks):
                    return search(t + 1, placed + [blocks], acc)
                (l, r), (a, b) = tier[m], blocks[m]
                return any(with_modes(m + 1, acc + mode) for mode in modes(l, r, a, b)
                           if utvpi_feasible(n + 1, acc + mode))
            if utvpi_feasible(n + 1, constraints + fixed) and with_modes(0, constraints + fixed):
                return True
        return False
    return search(0, [], base)


# Whether a plain claim's leaf heading must own the cited entry's column on its own tier, as a
# group heading must (round 8): the nearest-entry rule alone can name a neighbouring entry when
# the cited slot is blank or the leaves are offset. Off: in this form it withdrew 199 of 350
# ICDAR/Camelot, 61 of 217 SciTSR and 99 of 178 PubTables approvals (engine_regress/0.8.0.dev18-leaf),
# so the leaf tier needs the joint slot model of round 8 before it can be required.
LEAF_OWNERSHIP = False


def leaf_owns(words, header, inv, height):
    """The leaf heading's tier and index, when the leaf necessarily owns exactly the selected
    entry's column: every complete assignment of its tier (tier_blocks) gives it that single
    column, and the tier has a joint physical reading (joint_witness). None otherwise (also when
    the column inventory is unresolved). A leaf over a column the cited row leaves blank owns
    that blank column, not the neighbouring printed entry."""
    if inv is None:
        return None
    tier, k = tier_of(words, header, inv, height)
    if tier_blocks(tier, k, inv, height) != {(inv['j'], inv['j'])}:
        return None
    if not joint_witness([(tier, k)], inv, height):
        return None
    return tier, k


def owns(tier, k, inv, height):
    """Whether heading k of a tier necessarily owns the selected column: some complete
    assignment exists, and every one puts the column in its block."""
    blocks = tier_blocks(tier, k, inv, height)
    return bool(blocks) and all(a <= inv['j'] <= b for a, b in blocks)


def tier_of(words, hit, inv, height):
    """The tier of a heading occurrence: the fragments of its lowest line over the table (within
    two heights of its columns), with the occurrence's own fragments replaced by its hull, in x
    order; and the occurrence's index among them."""
    cols = inv['columns']
    zone = (cols[0][0] - 2*height, cols[-1][1] + 2*height)
    b = bounds(words, hit)
    y = max(centre(words[i])[1] for i in hit)
    line = [i for i, w in enumerate(words) if abs(centre(w)[1] - y) < .4*height and w[4].strip()]
    tier = [(b[0], b[2], True)]
    for part in fragments(words, line, height):
        pb = bounds(words, part)
        if not set(part) & set(hit) and pb[2] >= zone[0] and pb[0] <= zone[1]:
            tier.append((pb[0], pb[2], False))
    tier.sort()
    return [(l, r) for l, r, _ in tier], next(n for n, t in enumerate(tier) if t[2])


def section_clear(words, upper, lower, inv, skip, height):
    """Whether the lines strictly between the baselines upper and lower belong to one heading
    block of the table: no data line (a figure printed over the columns), no stub-only line
    other than a caption (a section title), and no tier on which a heading other than a
    caption possibly owns the selected column (in some assignment of its tier), and no tier
    that has no complete assignment at all (unexplained, round 7): a path names
    every heading tier above its leaf (the exact-path reading of "in G1 > G2"), and a
    restarted section or a previous table's entry over the column is not skipped. Words in
    skip (the path's own occurrences) take no part."""
    cols = inv['columns']
    x0, x1 = cols[0][0] - height, cols[-1][1] + height
    band = sorted((i for i, w in enumerate(words) if upper + .4*height < centre(w)[1] < lower - .4*height
                   and w[4].strip() and i not in skip and not _dot_leaders.leader(w[4])),
                  key=lambda i: centre(words[i])[1])
    lines = []
    for i in band:
        if lines and abs(centre(words[i])[1] - centre(words[lines[-1][-1]])[1]) < .4*height:
            lines[-1].append(i)
        else:
            lines.append([i])
    text = lambda part: ' '.join(words[i][4] for i in part)
    for ids in lines:
        parts = fragments(words, ids, height)
        over = [p for p in parts if bounds(words, p)[2] >= x0 and bounds(words, p)[0] <= x1]
        if any(figure(text(p)) for p in over):
            return False
        named = [p for p in over if not caption_text(text(p))]
        if not over:
            if any(not caption_text(text(p)) and any(ch.isalnum() for ch in text(p)) for p in parts):
                return False
            continue
        tier = sorted((bounds(words, p)[0], bounds(words, p)[2]) for p in named)
        blocks = [tier_blocks(tier, k, inv, height) for k in range(len(tier))]
        if tier and not all(blocks):
            return False  # an unexplained tier (no complete assignment) is no evidence of continuity
        if any(any(a <= inv['j'] <= b for a, b in bl) for bl in blocks):
            return False
    return True


def governs_with_ids(words, ancestors, header, row_box, cells, selected, height, inv=None):
    """(governs(...), the word ids of the governing group occurrences outermost first, or None).
    0.8.0.dev46: logging for the scoped audit; the first element is exactly governs(...)."""
    if not GROUP_BLOCKS:
        return governs(words, ancestors, header, row_box, cells, selected, height, inv), None
    found = governing_chain(words, ancestors, header, row_box, cells, selected, height, inv)
    return (found and found[0]), (found[2] if found else None)


def governs(words, ancestors, header, row_box, cells, selected, height, inv=None):
    """The top baseline of the outermost owning group occurrence, or None (governing_chain)."""
    if not GROUP_BLOCKS:
        tracks = [bounds(words,c) for c in cells]
        return _nearest_group(words, ancestors, header, centre(tracks[selected])[0], tracks, height)
    found = governing_chain(words, ancestors, header, row_box, cells, selected, height, inv)
    return found and found[0]


def governing_chain(words, ancestors, header, row_box, cells, selected, height, inv=None):
    """Whether every group heading of the path necessarily owns the selected column, as one
    chain of nested blocks.

    The columns are the table's column inventory (column_inventory). From the innermost
    group outward, an occurrence of the group heading must be printed on a line above the
    heading beneath it (baselines more than .4 heights apart), over the table (within two
    heights of its columns), as a complete cell (no other word in its fragments), in the same
    heading block (section_clear), and own the column necessarily on its tier (owns). Each
    group's possible blocks must contain every possible block of the group beneath it, and
    the tiers must have one common physical reading (joint_witness): unanimity over the
    tiers solved separately is conservative only when such a reading exists. The leaf's tier is
    part of that reading (round 15: a leaf and a group feasible apart but not together were
    accepted). Returns (top baseline of the outermost owning occurrence, [leaf tier, group tiers
    inner to outer]), or None. No claimed value is read."""
    if inv is None:
        inv = column_inventory(words, header, row_box, cells, selected, height)
    if inv is None:
        return None
    cols, j = inv['columns'], inv['j']
    zone = (cols[0][0] - 2*height, cols[-1][1] + 2*height)
    top = min(centre(words[i])[1] for i in header)
    beneath, inner, chain = set(header), None, [tier_of(words, header, inv, height)]
    occurrences = []
    for text in reversed(ancestors):
        owners = []
        for hit in phrase_hits(words, text):
            b = bounds(words, hit)
            y = max(centre(words[i])[1] for i in hit)
            if y > top - .4*height or b[2] < zone[0] or b[0] > zone[1]:
                continue
            complete = True
            for line_y in {round(centre(words[i])[1], 1) for i in hit}:
                line = [i for i, w in enumerate(words) if abs(centre(w)[1] - line_y) < .4*height and w[4].strip()]
                if any(set(part) & set(hit) and not set(part) <= set(hit) for part in fragments(words, line, height)):
                    complete = False
            if not complete or not section_clear(words, y, top, inv, set(hit) | beneath, height):
                continue
            tier, k = tier_of(words, hit, inv, height)
            blocks = tier_blocks(tier, k, inv, height)
            if blocks and all(a <= j <= b for a, b in blocks):
                owners.append((hit, blocks, (tier, k)))
        if not owners:
            return None
        outer = set().union(*(blocks for _, blocks, _ in owners))
        if inner is not None and not (max(a for a, _ in outer) <= min(a for a, _ in inner)
                                      and max(b for _, b in inner) <= min(b for _, b in outer)):
            return None
        inner = outer
        lowest, _, tier = max(owners, key=lambda o: max(centre(words[i])[1] for i in o[0]))
        chain.append(tier)
        occurrences.insert(0, sorted(lowest))
        top, beneath = min(centre(words[i])[1] for i in lowest), set(lowest)
    if JOINT_PATH and not joint_witness(chain, inv, height):
        return None
    return top, chain, occurrences


def forced_chain(chain, inv, height, cap=40000):
    """Exact ownership by unanimity (GPT-6.2 Astra, round 15). chain: complete tiers, leaf first,
    each (intervals, marked index). True when a complete common reading exists (one boundary
    vector for every tier: gutter intervals, containment within h/4, one admitted alignment,
    laminar blocks) and no complete reading gives the leaf a block other than exactly the
    selected column or a group a block without it. A rival that survives only the independent-
    tier relaxation (tier_blocks) is no rival here. More than `cap` steps: False (withhold)."""
    from fractions import Fraction
    if not chain or inv is None:
        return False
    cols = [(Fraction(x), Fraction(y)) for x, y in inv["columns"]]
    n, j = len(cols), inv["j"]
    D = list(zip([Fraction(inv["left"])] + [r for _, r in cols],
                 [l for l, _ in cols] + [Fraction(inv["right"])]))
    if "cuts" in inv:
        if len(inv["cuts"]) != len(D):
            return False
        D = [(max(x,Fraction(u)), min(y,Fraction(v)))
             for (x,y),(u,v) in zip(D,inv["cuts"])]
    if any(x > y for x, y in D):
        return False
    eta, o = Fraction(height)/2, Fraction(height)/4

    def interval(i, lo, hi):
        return [(1,i,0,None,hi), (-1,i,0,None,-lo)]

    base = [v for i,(lo,hi) in enumerate(D) for v in interval(i,lo,hi)]
    tiers = []
    for tier, k in chain:
        m = len(tier)
        if not 0 <= k < m <= n:
            return False
        opts = []
        for i,(l,r) in enumerate(tier):
            l, r = Fraction(l), Fraction(r)
            item = []
            # Leave at least one slot for each earlier and later cell.
            for a in range(i, n-m+i+1):
                for b in range(a, n-m+i+1):
                    x, X = D[a]
                    y, Y = D[b+1]
                    X, y = min(X,l+o), max(y,r-o)
                    if x > X or y > Y:
                        continue
                    fix = [(1,a,0,None,l+o), (-1,b+1,0,None,o-r)]
                    modes = []
                    if "left" in GROUP_ALIGNMENTS and x-eta <= l <= X+eta:
                        modes.append(interval(a,l-eta,l+eta))
                    if "right" in GROUP_ALIGNMENTS and y-eta <= r <= Y+eta:
                        modes.append(interval(b+1,r-eta,r+eta))
                    if ("centre" in GROUP_ALIGNMENTS
                            and x+y-2*eta <= l+r <= X+Y+2*eta):
                        modes.append([(1,a,1,b+1,l+r+2*eta),
                                      (-1,a,-1,b+1,2*eta-l-r)])
                    if modes:
                        item.append((a,b,[fix+mode for mode in modes]))
            if not item:
                return False
            opts.append(item)
        tiers.append((opts,k))

    def right_owner(t,a,b):
        return (a == j == b) if t == 0 else (a <= j <= b)

    class Limit(Exception):
        pass

    remaining = cap

    def exists(bad):
        # None asks for any reading. An integer demands a rival on that tier.
        def visit(t,i,prev,below,here,cs):
            nonlocal remaining
            if t == len(tiers):
                return True
            opts,k = tiers[t]
            if i == len(opts):
                return visit(t+1,0,-1,below+here,[],cs)
            for a,b,modes in opts[i]:
                if a <= prev or (i and not GROUP_INTERIOR_GAPS and a != prev+1):
                    continue
                if t == bad and i == k and right_owner(t,a,b):
                    continue
                if any(u <= b and a <= v and not (a <= u and v <= b)
                       for u,v in below):
                    continue
                for mode in modes:
                    remaining -= 1
                    if remaining < 0:
                        raise Limit
                    new = cs + mode
                    if (utvpi_feasible(n+1,new)
                            and visit(t,i+1,b,below,here+[(a,b)],new)):
                        return True
            return False
        return visit(0,0,-1,[],[],base)

    try:
        if not exists(None):
            return False
        for t,(opts,k) in enumerate(tiers):
            if any(not right_owner(t,a,b) for a,b,_ in opts[k]) and exists(t):
                return False
        return True
    except (Limit, RecursionError):
        return False


def exterior_ok(tier, inv, independently_attached=False):
    """A named occurrence must overlap the body's ink range (round 15): one wholly outside it is
    attached only through the unknown outer margin (a neighbouring layout column printing at
    heading height can supply it). Without independent attachment, withhold ownership."""
    if independently_attached:
        return True
    l,r = tier[0][tier[1]]
    return l < inv["columns"][-1][1] and r > inv["columns"][0][0]


def split_possible(words, same_line_hit, inv, height=None):
    """Whether a column cut can pass between two words of one line of a hit (round 15, the
    round-6 "two cells AB"): a 2-point gap passes the word-joining test, so the leaf may be two
    cells. Without independent cell evidence, withhold leaf ownership.

    height: only words in different runs of the line (a gap of at least .57 heights, as in
    fragments()) are tested. Words of one run are one heading cell by the declared segmentation
    convention, the one every selection step uses; the round-6 "two cells AB" is its documented
    exception. Testing every gap withheld ownership from ordinary wide headings, "Up (genes)"
    over a narrow column, on 53 of 185 PubTables approvals (0.8.0.dev26)."""
    ids = sorted(same_line_hit,key=lambda i:words[i][0])
    cols = inv["columns"]
    for i,k in zip(ids,ids[1:]):
        if height is not None and same_run_gap(words[i], words[k], height):
            continue
        for u,v in zip(cols,cols[1:]):
            if max(words[i][2],u[1]) <= min(words[k][0],v[0]):
                return True
    return False


def complete_cell(words, hit, height):
    """Whether an occurrence is a complete cell under the run axiom: on every baseline it occupies,
    each run (fragments(): gaps below .57 h, centres within .4 h) that meets it lies inside it. A
    suffix of a longer run ("Rate" of "Other Rate") is not a cell (Astra, round 16)."""
    for line_y in {round(centre(words[i])[1], 1) for i in hit}:
        line = [i for i, w in enumerate(words) if abs(centre(w)[1] - line_y) < .4*height and w[4].strip()]
        if any(set(part) & set(hit) and not set(part) <= set(hit) for part in fragments(words, line, height)):
            return False
    return True


# Whether approvals carry the graded certificate below (0.8.0.dev30). It changes no decision: off, the
# certificate fields are left out and their cost is not paid, which runs the multi-route verifier alone.
FORMAL_CERTIFICATES = True


def formal_certificate(words, header, row_box, cells, selected, height, ancestors=None, radius=None):
    """The two formal layers on a selection, as a graded certificate (0.8.0.dev24). No decision
    depends on it; it is computed for every approval, whichever route proposed the cell.

    ownership (round 15): on the column inventory, the leaf tier and the path's group tiers
    (governing_chain) have a complete common physical reading, and in every such reading the leaf
    owns exactly the selected column and every group a block containing it (forced_chain, exact);
    the leaf is a complete cell (complete_cell: no longer run contains it, round 16);
    no named occurrence lies wholly outside the body's ink range (exterior_ok) and no column cut
    can pass between two runs of one line of the leaf (split_possible; words of one run are one
    cell by the declared segmentation convention). radius: the gutter witness's
    fixed-witness selection-safety radius in heights (column_witness; 0 below SAFETY_MIN), or the
    value already computed by the deciding route. level: 2 when both layers certify, 1 when one
    does, 0 when neither (the multi-route verifier alone)."""
    if not FORMAL_CERTIFICATES:
        return {}
    inv = column_inventory(words, header, row_box, cells, selected, height)
    owned = False
    if inv is not None:
        chain = [tier_of(words, header, inv, height)]
        if ancestors:
            found = governing_chain(words, ancestors, header, row_box, cells, selected, height, inv)
            chain = found[1] if found else None
        lines = []
        for i in sorted(header, key=lambda i: centre(words[i])[1]):
            if lines and same_baseline(words[lines[-1][-1]], words[i], height):
                lines[-1].append(i)
            else:
                lines.append([i])
        lines = {n: ids for n, ids in enumerate(lines)}
        owned = (chain is not None and complete_cell(words, header, height) and all(exterior_ok(t, inv) for t in chain)
                 and not any(split_possible(words, ids, inv, height) for ids in lines.values())
                 and forced_chain(chain, inv, height))
    if not radius:
        radius = column_witness(words, header, row_box, cells, selected, height)
    return dict(ownership_certified=bool(owned), gutter_radius_heights=radius,
                formal_level=int(bool(owned)) + int(radius > 0))


def confirms(query, quote, words, proof, page):
    """Whether local geometry confirms the cell a detected grid proposes.

    A grid may assign a heading to the wrong one of several aligned columns
    or read a neighbouring sub-row. The grid's value must lie in one entry of
    the physical row reproduced by the quotation, and the claimed heading
    (when it names a column at all) must align with that entry's column and
    with no other column. Otherwise the grid's proposal is not used.
    """
    if not PATHS and query.get('scope'):
        return True
    if not GRID_CONFIRMATION or query.get('year'):
        return True
    layout = proof.get('spec', {}).get('layout')
    if not layout or 'value' not in layout:
        return False
    width, height_page = page.rect.width, page.rect.height
    x0, y0, x1, y1 = layout['value']['region']
    value = {i for i, w in enumerate(words) if x0 <= centre(w)[0]/width <= x1 and y0 <= centre(w)[1]/height_page <= y1
             and not _dot_leaders.leader(w[4])}
    if not value:
        return False
    column, ancestors, captions = heading_path(query, words)
    headers = phrase_hits(words, column)
    labels = ([l for l in _dot_leaders.label_hits(words, query['row'], occurrences, surface) if coherent(words, l)]
              or stacked(words, query['row'])
              or [l for l in loose_occurrences(words, query['row']) if coherent(words, l)])
    for label in labels:
        row = row_tracks(words, label)
        if not row:
            continue
        rb, height, cells = row
        entry = next((k for k, cell in enumerate(cells) if value <= set(cell)), None)
        if entry is None:
            continue
        row_words = list(label) + [i for cell in cells for i in cell]
        if cited_row(words, label, row_words, height, quote) is None:
            continue
        tracks = [bounds(words, cell) for cell in cells]
        heads = headers or stacked(words, column, column_cuts(rb, tracks))
        columns, named = set(), []
        ambiguous_occurrence = False
        isolated_heads = []
        for header in heads:
            if scale_caption(words, header) or not isolate(words, header, rb, tracks, None, height):
                continue
            isolated_heads.append(header)
            if spanning(words, header, tracks, height):
                continue
            located = assign(words, header, tracks, height)
            if located is None or overshadowed(words, header, rb, tracks, located[0], height):
                continue
            path_top = min(centre(words[i])[1] for i in header)
            inv = (column_inventory(words, header, rb, cells, located[0], height)
                   if ancestors or captions or LEAF_OWNERSHIP else None)
            if (LEAF_OWNERSHIP or (PATH_LEAF and (ancestors or captions))) and leaf_owns(words, header, inv, height) is None:
                continue
            if ancestors:
                path_top, path_ids = governs_with_ids(words, ancestors, header, rb, cells, located[0], height, inv)
                if path_top is None:
                    continue
                proof['ancestor_word_ids'] = path_ids
            if captions and not captions_printed(words, captions, rb, tracks, height, path_top, inv):
                continue
            columns.add(located[0])
            named.append(header)
        if BAND_RIVALS and named and not ancestors and not captions:
            used = {i for hd in named for i in hd}
            tops = [min(centre(words[i])[1] for i in hd) for hd in named]
            for occ in isolated_heads:
                y = min(centre(words[i])[1] for i in occ)
                if not set(occ) & used and any(abs(y - t) <= 3*height for t in tops):
                    ambiguous_occurrence = True
        if ambiguous_occurrence:
            _why('grid: another occurrence of the heading in its band')
            return False
        if columns == {entry}:
            if not GRID_SCOPE:
                return True
            # The grid route applies the selector's checks of completeness and scope
            # too: a heading that does not name the column by itself, or a qualifier or
            # marker that governs the cell, withholds the claim on every route.
            for header in named:
                if (unfinished_heading(words, header, tracks, entry, rb, height)
                        or preceding_heading(words, header, tracks, entry, height)):
                    _why('grid: heading incomplete')
                    return False
            header = named[0]
            peers = peer_rows(words, height, rb, tracks)
            bottom = peers[-1]+height*.5 if peers else rb[3]
            printed = (rb[0], bounds(words, header)[1], max(b[2] for b in tracks), bottom)
            near_ids = [i for i, w in enumerate(words) if printed[0]-2 <= centre(w)[0] <= printed[2]+2
                        and printed[1]-4 <= centre(w)[1] <= printed[3]+2*height]
            if qualified(words, near_ids, set(label), set(header), set(cells[entry]), rb, height, tracks):
                _why('grid: qualifier or marker in scope')
                return False
            _why('grid: proposal confirmed')
            # Docling (or another grid) proposes the cell; local geometry certifies it (0.8.0.dev24).
            proof['formal'] = formal_certificate(words, header, rb, cells, entry, height, ancestors)
            return True
    _why('grid: proposal not confirmed')
    return False


# Memo of the value-free selection (0.8.0.dev34). Off: every claim is selected afresh.
SELECTION_MEMO = True
_SELECTION = {}


def _module_state():
    """The identity of every global of the selector's modules (switches, rules a harness replaced)."""
    import sys
    from . import _column_model, _table_hypotheses, _column_ticks, _physical_relations
    return tuple((m.__name__, n, id(v)) for m in (sys.modules[__name__], _column_model, _dot_leaders, _table_hypotheses, _physical_relations, _column_ticks)
                 for n, v in vars(m).items())


def locate_memo(query, quote, words, native, page_key):
    """locate(), with its selection remembered on a key that leaves out the claimed value.

    The selection never reads the value (selection is value-independent; only cell_value_verdict
    compares it with the selected cell's text), so every claim about the same row, heading path and
    quotation on the same page receives the same selection; only verdict, reason and statement are
    the claim's own. page_key: the page's identity (None: no memo)."""
    if not SELECTION_MEMO or page_key is None or TRACE is not None:
        return locate(query, quote, words, native)
    import hashlib
    from copy import deepcopy
    try:
        fields = tuple(sorted((k, repr(v)) for k, v in query.items() if k not in ('value', 'statement')))
        tables = repr(native)
    except Exception:
        return locate(query, quote, words, native)
    if ' at 0x' in tables:  # an object identity in the tables' text: no content key
        return locate(query, quote, words, native)
    # The ordered page words themselves are part of the key (0.8.0.dev37): a page key alone could stand
    # for a different extraction of the same page (Astra round 18).
    evidence = hashlib.sha256(repr(words).encode('utf-8', 'surrogatepass')).hexdigest()
    key = (page_key, evidence, fields, quote, hashlib.sha256(tables.encode('utf-8', 'surrogatepass')).hexdigest(),
           _module_state())
    hit = _SELECTION.get(key)
    if hit is None:
        proof = locate(query, quote, words, native)
        if len(_SELECTION) > 4096:
            _SELECTION.clear()
        _SELECTION[key] = (deepcopy(proof),)  # a 1-tuple, so that a remembered None is a hit
        return proof
    if hit[0] is None:
        return None
    from ._physical_relations import cell_value_verdict
    proof = deepcopy(hit[0])
    proof['statement'] = query['statement']
    if proof['reason'] != 'table_heading_incomplete':
        proof['verdict'], proof['reason'] = cell_value_verdict(query['value'], proof['observed'])
    return proof


def locate(query, quote, words, native):
    if not PATHS and query.get('scope'):
        return None
    if query.get('year') or not words or len(words)>18000:
        _why('query: year or page size')
        return None
    column, ancestors, captions = heading_path(query, words)
    ancestor_ids = {}  # (leaf ids, value ids) -> governing group occurrences (0.8.0.dev46, logging)
    headers = phrase_hits(words, column)
    doubtful = [h for h in headers if not cohesive(words, h)]
    headers = [h for h in headers if cohesive(words, h)]
    if headers and all(scale_caption(words, h) for h in headers):
        _why('heading: scale, status or unit caption')
        return None
    candidates = []
    labels = ([l for l in _dot_leaders.label_hits(words,query['row'],occurrences,surface) if coherent(words, l)]
              or stacked(words, query['row'])
              or [l for l in loose_occurrences(words, query['row']) if coherent(words, l)])
    if not labels:
        _why('label: not found on the page')
    for label in labels:
        row = row_tracks(words, label)
        if not row:
            if TRACE is not None:
                _why(_row_failure(words, label))
            continue
        rb, height, cells = row
        tracks = [bounds(words,c) for c in cells]
        left, right = rb[0], max(b[2] for b in tracks)
        grids = [t['box'] for t in native if t['box'][0]-height <= left and right <= t['box'][2]+height
                 and t['box'][1]-height*.5 <= centre(rb)[1] <= t['box'][3]+height*.5]
        grid = min(grids, key=lambda b:(b[2]-b[0])*(b[3]-b[1])) if grids else None
        printed_peers = None
        viable = []
        ambiguous_occurrence = False
        isolated = []  # occurrences over this row's table (isolate passed)
        # A wrapped heading printed closer to its neighbours than a word gap
        # is separated from them by this row's column boundaries.
        row_headers = headers or [h for h in stacked(words, column, column_cuts(rb, tracks))
                                  if not scale_caption(words, h)]
        if not row_headers:
            _why('heading: not found on the page')
        for header in row_headers:
            witness = grid
            if not isolate(words, header, rb, tracks, witness, height):
                # A native region that stops below this heading cannot witness
                # it. It is an additional witness, not a veto: the printed rows
                # can still witness the column, exactly as without a grid.
                if witness is None or not isolate(words, header, rb, tracks, None, height):
                    if TRACE is not None:
                        _why(_isolate_failure(words, header, rb, tracks, height))
                    continue
                witness = None
            isolated.append(header)
            if spanning(words, header, tracks, height):
                # A group heading printed across several value columns cannot
                # name one of them, however its centre happens to align.
                _why('heading: governs several columns')
                continue
            assignment = assign(words, header, tracks, height)
            if assignment is None:
                if TRACE is not None:
                    _why(_assign_failure(words, header, tracks, height))
                continue
            if overshadowed(words, header, rb, tracks, assignment[0], height):
                _why('heading: a lower heading is printed over the column')
                continue
            path_top = min(centre(words[i])[1] for i in header)
            inv = (column_inventory(words, header, rb, cells, assignment[0], height)
                   if ancestors or captions or LEAF_OWNERSHIP else None)
            if (LEAF_OWNERSHIP or (PATH_LEAF and (ancestors or captions))) and leaf_owns(words, header, inv, height) is None:
                _why("heading: the leaf does not necessarily own the entry's column")
                continue
            if ancestors:
                path_top, path_ids = governs_with_ids(words, ancestors, header, rb, cells, assignment[0], height, inv)
                if path_top is None:
                    _why('heading path: a group heading does not govern the column')
                    continue
                ancestor_ids[(tuple(header), tuple(cells[assignment[0]]))] = path_ids
            if captions and not captions_printed(words, captions, rb, tracks, height, path_top, inv):
                _why('heading path: a caption of the path does not apply to the row')
                continue
            peers = []
            if witness is None:
                if printed_peers is None:
                    printed_peers = peer_rows(words, height, rb, tracks)
                peers = printed_peers
            chain = 0
            heading_row = False
            gutters = 0
            if rb[1]-bounds(words, header)[3] > 12*height or not (witness or peers):
                chain = body_chain(words, header, rb, tracks, assignment[0], height)
                if not chain:
                    heading_row = (rb[1]-bounds(words, header)[3] <= 12*height
                                   and heading_row_witness(words, header, rb, tracks, height))
                    # The body's column structure (gutter partition) witnesses the column when
                    # it agrees with the alignment rule.
                    gutters = 0 if heading_row else column_witness(words, header, rb, cells, assignment[0], height)
                    if not (heading_row or gutters):
                        if TRACE is not None:
                            far = 'far heading, ' if rb[1]-bounds(words, header)[3] > 12*height else ''
                            _why(f"witness: {far}{chain_trace(words, header, rb, tracks, assignment[0], height)[1]}")
                        continue
            viable.append((header, assignment, chain, witness, peers, heading_row, gutters))
        if BAND_RIVALS and viable and not ancestors and not captions:
            # A plain claim names its column by the heading text alone: another printed occurrence over
            # the table in the same header band (within 3 h) that was dropped may name another column.
            used = {i for v in viable for i in v[0]}
            band = [min(centre(words[i])[1] for i in v[0]) for v in viable]
            for occ in isolated:
                y = min(centre(words[i])[1] for i in occ)
                if not set(occ) & used and any(abs(y - b) <= 3*height for b in band):
                    ambiguous_occurrence = True
        if viable and ambiguous_occurrence:
            # Another occurrence of the heading in the same header band, dropped for any reason
            # (ambiguous between two entries, over a column this row leaves blank, without a
            # witness, spanning), may name a different column (round 17, fuzz).
            _why('heading: another occurrence of the heading in its band')
            viable = []
        if not viable:
            continue
        row_words = list(label) + [i for cell in cells for i in cell]
        for header, (j, distance, margin), chain, witness, peers, heading_row, gutters in viable:
            # Keep all alternatives, even those whose numbers or quotations
            # differ from the proposed ones.
            partial = (unfinished_heading(words,header,tracks,j,rb,height)
                       or preceding_heading(words,header,tracks,j,height))
            candidates.append((label,header,tuple(cells[j]),row_words,witness,height,rb,tracks,
                               peers,distance,margin,partial,chain,heading_row,gutters))
    if len(candidates) > 1:
        # The submitted quotation names one printed row. It is the same for a
        # claim and for its substituted amount, so it may choose between rows
        # with the same label but never between columns of one row.
        cited = [c for c in candidates if cited_row(words, c[0], c[3], c[5], quote)]
        if len({c[0] for c in cited}) == 1:
            candidates = cited
    if len(candidates)!=1:
        if candidates:
            _why('candidates: several row/heading pairs remain')
        return None
    label, header, value, row_words, grid, height, rb, tracks, peers, distance, margin, partial, chain, heading_row, gutters = candidates[0]
    # An occurrence of the heading that is not one printed cell (a justified heading, or
    # words of two cells) stays a rival: when it aligns with another entry of the row, the
    # heading may name that column (round 6).
    chosen = next((k for k, t in enumerate(tracks) if t == bounds(words, value)), None)
    for hit in doubtful:
        located = assign(words, hit, tracks, height)
        if located is not None and located[0] != chosen:
            _why('heading: an occurrence that is not one cell names another column')
            return None
    row_text = ' '.join(words[i][4] for i in row_words)
    observed = tight(" ".join(words[i][4] for i in value))
    if not SCALAR.fullmatch(observed):
        _why('value: the selected entry is not a plain number')
        return None
    quoted = cited_row(words, label, row_words, height, quote)
    if quoted is None:
        _why('quotation: does not reproduce the printed row')
        return None
    row_words = quoted
    row_text = ' '.join(words[i][4] for i in row_words)
    # Qualifiers and notes are sought in the printed region in every arm. A
    # detected grid may witness the column, but its region (which can enclose
    # explanatory text below the body) neither widens nor narrows that scope.
    scope_peers = peers if peers or not grid else peer_rows(words, height, rb, tracks)
    bottom = scope_peers[-1]+height*.5 if scope_peers else rb[3]
    printed = (rb[0], bounds(words,header)[1], max(b[2] for b in tracks), bottom)
    region = grid if grid else printed
    if not PRINTED_SCOPE:
        printed = region
    near_ids = [i for i, w in enumerate(words) if printed[0]-2 <= centre(w)[0] <= printed[2]+2
                and printed[1]-4 <= centre(w)[1] <= printed[3]+2*height]
    near = ' '.join(words[i][4] for i in near_ids)
    if qualified(words, near_ids, set(label), set(header), set(value), rb, height, tracks):
        _why('qualifier: a marker or qualifier word is in scope')
        return None
    from ._physical_relations import cell_value_verdict
    verdict, reason = cell_value_verdict(query['value'], observed)
    if partial:
        verdict, reason = 'insufficient', 'table_heading_incomplete'
    _why('proposal' + (': heading incomplete' if partial else ''))
    # The graded certificate (0.8.0.dev24) as a postcondition for every approval, whatever witness
    # route selected it: the two formal layers on the same label, heading and cells (the gutter
    # model must name the same entry; 0 otherwise). It changes no decision.
    formal = {}
    if FORMAL_CERTIFICATES:
        formal = dict(ownership_certified=False, gutter_radius_heights=gutters or 0., formal_level=int(bool(gutters)))
        row_again = row_tracks(words, label)
        if row_again:
            cells_again = row_again[2]
            k = next((n for n, cell in enumerate(cells_again) if tuple(cell) == tuple(value)), None)
            if k is not None:
                formal = formal_certificate(words, header, rb, cells_again, k, height, ancestors, radius=gutters)
    return dict(kind='table_projection', statement=query['statement'], verdict=verdict, reason=reason,
                observed=observed, anchor_boxes=[bounds(words,row_words)], region=list(region),
                boxes=[bounds(words,group) for group in (label,header,value)],
                row_text=row_text, quote_word_ids=list(row_words),
                quote_boxes=[list(words[i][:4]) for i in row_words],
                certificate=dict(method='projected-word-tracks-3', row_words=list(label), heading_words=list(header),
                                 value_words=list(value), grid_witness=bool(grid), peer_rows=len(peers),
                                 contiguous_body_rows=chain, heading_row_witness=heading_row,
                                 column_model_safety_radius_heights=(0 if type(gutters) is bool else gutters),
                                 **({'gutter_structure_only': gutters} if type(gutters) is bool else {}), heading_path=ancestors,
                                 **formal,
                                 alignment_distance_heights=distance, runner_up_margin_heights=margin,
                                 ancestor_word_ids=ancestor_ids.get((tuple(header), tuple(value))),
                                 asserted_value_used_for_selection=False))

# Leave-one-out ablation switches (0.8.0.dev44). Each defaults to True; False restores the
# dev17 behaviour of that rule family or its simplest well-defined alternative.
PATHS = True
PATH_CAPTIONS = True
GROUP_BLOCKS = True
JOINT_PATH = True
PATH_LEAF = True
CAPTION_SCOPE = True
BODY_EDGE = True
BAND_RIVALS = True
GUTTER_WITNESS = True
FIRST_ROW = True
BODY_LINES = True
STAT_FIGURES = True
UNIT_CAPTIONS = True
UNIT_SUBHEADS = True
PAGE_GUTTER = True
IGNORE_EMPTY_BAND = True
QUOTE_SYMBOLS = True
NAME_MATCHING = True
PRINTED_SCOPE = True
OTHER_HEADING_SCOPE = True
NUMBERED_NOTES = True
GRID_SCOPE = True
EXACT_LEAF_GAPS = True


def _presence_caption(words, captions, row_box, tracks, height):
    """Whether every caption of the path is printed above the cited row, within the
    table's width (from the row label to its last entry). The caption qualifies the
    values; it is not used to select the column, but the claim may not state one the
    page does not print."""
    for text in captions:
        if not any(max(centre(words[i])[1] for i in hit) < row_box[1]
                   and bounds(words, hit)[2] >= row_box[0] - height and bounds(words, hit)[0] <= tracks[-1][2] + height
                   for hit in phrase_hits(words, text)):
            return False
    return True


def _stacked17(words, target, cuts=()):
    """Find a phrase printed over consecutive lines of one column.

    Headings and row labels are often wrapped: "Weighted- / Average / Grant
    Date / Fair Value". In PDF word order the lines of one cell are then
    interleaved with the words of neighbouring cells. Each line of the cell
    is a complete fragment of its baseline (no other word within the
    fragment gap). Successive fragments lie on successive baselines and
    overlap horizontally. The fragments together spell exactly the phrase.
    Column boundaries (cuts) known from a row's value tracks also separate
    fragments, since heading cells can be printed closer than a word gap.
    """
    tokens = surface(target).split()
    if len(tokens) < 2:
        return []
    starts = {i for i, w in enumerate(words) if surface(w[4]) == tokens[0]}
    if not starts:
        return []
    order = sorted(range(len(words)), key=lambda i: words[i][0])
    pieces = []
    for i in order:
        h = words[i][3]-words[i][1]
        for piece in pieces:
            j = piece[-1]
            if (abs(centre(words[j])[1]-centre(words[i])[1]) < .40*h
                    and 0 <= words[i][0]-words[j][2] < .57*h
                    and not across(cuts, words[j], words[i])):
                piece.append(i)
                break
        else:
            pieces.append([i])
    spelled = [[surface(words[i][4]) for i in piece] for piece in pieces]

    def extend(path, used):
        if used == len(tokens):
            return [path] if len(path) > 1 else []
        last = pieces[path[-1]]
        lb = bounds(words, last)
        h = median(words[i][3]-words[i][1] for i in last)
        found = []
        for k, piece in enumerate(pieces):
            n = len(spelled[k])
            if k in path or spelled[k] != tokens[used:used+n]:
                continue
            b = bounds(words, piece)
            if not (.6*h <= centre(b)[1]-centre(lb)[1] <= 1.8*h and b[0] < lb[2] and b[2] > lb[0]):
                continue
            found.extend(extend(path + [k], used + n))
        return found

    hits = []
    for k, piece in enumerate(pieces):
        n = len(spelled[k])
        if piece[0] in starts and spelled[k] == tokens[:n]:
            for path in extend([k], n):
                hits.append(tuple(i for p in path for i in pieces[p]))
    return hits


def _unfinished17(words, header, tracks, selected, row_box, height):
    # A wrapped unit/date below a matched prefix belongs to the same heading.
    # Stop at the first data baseline; a number in an intermediate data row
    # does not extend the header. Test the horizontal span of a whole PDF line.
    h = bounds(words, header)
    lines = {}
    keys = {words[i][5:7] for i in header}
    for i,w in enumerate(words):
        if (w[5:7] not in keys and .35*height < centre(w)[1]-h[3] < 1.5*height
                and centre(w)[1] < row_box[1] and w[0] >= row_box[0]):
            lines.setdefault(w[5:7], []).append(i)
    for line in lines.values():
        b = bounds(words,line)
        if not (b[0] < h[2]+height*.4 and b[2] > h[0]-height*.4):
            continue
        y = centre(b)[1]
        is_body = any(abs(centre(w)[1]-y)<.4*height and w[0] < tracks[0][0]-height
                      and any(ch.isalpha() for ch in w[4]) for w in words)
        text = ' '.join(words[i][4] for i in line)
        if is_body and number(text):
            continue
        j = assign(words,line,tracks,height)
        if is_body and j and MISSING.fullmatch(text):
            # A printed missing observation needs an independent numerical
            # entry on this baseline before it can delimit the header.
            others = [i for i,w in enumerate(words) if abs(centre(w)[1]-y)<.4*height
                      and w[0] >= tracks[0][0]-height and i not in line]
            witnesses = (assign(words, cell, tracks, height)
                         for cell in fragments(words, others, height)
                         if number(' '.join(words[i][4] for i in cell)))
            if any(witness and witness[0] != j[0] for witness in witnesses):
                continue
        if j and j[0]==selected:
            return True
    return False


def _overshadowed17(words, header, row_box, tracks, selected, height):
    """Whether another heading is printed over the selected column below the claimed one.

    The heading of a column is the lowest heading text printed over it. Text
    printed over the selected column between the claimed heading and the
    target row, on a line that is not a body row, is a more specific heading
    (or a continuation of it), so the claimed heading does not name the
    column by itself. A body row is a line whose stub carries a label and
    whose tracks carry at least one figure; its entries are values, not
    headings. Missing-value marks are not headings.
    """
    cuts = column_cuts(row_box, tracks)
    left = cuts[selected]
    right = cuts[selected+1] if selected+1 < len(cuts) else float('inf')
    top = bounds(words, header)[3] + .3*height
    bottom = row_box[1] - .3*height
    if bottom <= top:
        return False
    band_words = sorted((i for i, w in enumerate(words) if top < centre(w)[1] < bottom
                         and row_box[0]-height <= centre(w)[0]), key=lambda i: centre(words[i])[1])
    bands = []
    for i in band_words:
        if bands and abs(centre(words[i])[1]-centre(words[bands[-1][-1]])[1]) < .4*height:
            bands[-1].append(i)
        else:
            bands.append([i])
    first = tracks[0][0]
    for ids in bands:
        stub = [i for i in ids if words[i][2] < first - .1*height]
        figures = [i for i in ids if i not in stub and number(words[i][4])]
        if stub and any(ch.isalnum() for i in stub for ch in words[i][4]) and figures:
            continue
        for part in fragments(words, [i for i in ids if i not in stub], height):
            text = ' '.join(words[i][4] for i in part)
            if not left < centre(bounds(words, part))[0] < right:
                continue
            if MISSING.fullmatch(text) or all(_dot_leaders.leader(words[i][4]) or MARKER.fullmatch(words[i][4])
                                              for i in part):
                continue
            # The end of a parenthesis opened on the line above continues a
            # wrapped body entry ("200 (as" / "BTEX)"); it is not a heading.
            if text.count(')') > text.count('('):
                continue
            if not (any(ch.isalpha() for ch in text) or PERIOD.fullmatch(text.strip('(),.*'))):
                continue
            # Only text that the alignment rule itself places in the selected
            # column names it; a word spilling from a neighbouring wide heading
            # does not.
            located = assign(words, part, tracks, height)
            if located and located[0] == selected:
                return True
    return False


def _chain_before_stats(words, header, row, tracks, selected, height):
    """Return (number of bands, reason the trace stopped or '')."""
    # Only a connected stack of heading lines may move the start of the
    # trace. Every line must independently align to the same column.
    lines = {}
    for i in header:
        lines.setdefault(words[i][5:7], []).append(i)
    baselines = sorted(centre(bounds(words, ids))[1] for ids in lines.values())
    if len(baselines) > 1:
        for ids in lines.values():
            alignment = assign(words, ids, tracks, height)
            if alignment is None or alignment[0] != selected:
                return 0, 'heading line not aligned with the column'
        if any(b-a > 1.9*height for a,b in zip(baselines, baselines[1:])):
            return 0, 'gap between heading lines'
    start = baselines[-1]
    stop = centre(row)[1]
    bands = []
    left = row[0] - height
    right = max(b[2] for b in tracks) + height
    items = sorted((centre(w)[1], i) for i, w in enumerate(words)
                   if left <= centre(w)[0] <= right and start + .5*height < centre(w)[1] <= stop + .4*height)
    for y, i in items:
        if not bands or y - bands[-1][0] > .40*height:
            bands.append((y, []))
        bands[-1][1].append(i)
    # One printed row above the target suffices when it witnesses the column
    # (checked below); the target row itself is the last band.
    if not 2 <= len(bands) <= 160:
        return 0, 'fewer than 2 or more than 160 bands'
    last = start
    numeric_peer = False
    witnessed = False
    for y, ids in bands:
        if y - last > 3.5*height:
            return 0, 'vertical gap over 3.5 heights'
        last = y
        stub = [i for i in ids if words[i][2] < tracks[0][0] - .1*height]
        cells = fragments(words, set(ids).difference(stub), height)
        # A row label may be a number, a year or a range ("25,000–49,999").
        labelled = bool(stub) and any(ch.isalnum() for i in stub for ch in words[i][4])
        if not labelled:
            # An unlabelled line (a subtotal, or units printed beneath other
            # headings) continues the body unless it prints over the selected
            # column; that is checked cell by cell below. A line of periods
            # (years) is a sub-heading and ends the trace.
            texts = [' '.join(words[i][4] for i in cell) for cell in cells]
            if stub or not texts:
                return 0, 'unlabelled band with text in the stub'
            if all(PERIOD.fullmatch(t.strip('(),.*')) for t in texts):
                return 0, 'band of periods (sub-heading)'
        if not cells:
            # A stub-only line (a section title or the wrapped part of a row
            # label) prints nothing over the column tracks, so it cannot
            # restate or replace the heading of the selected column.
            continue
        aligned = set()
        numeric = set()
        for cell in cells:
            text = ' '.join(words[i][4] for i in cell)
            scalar = number(text) or WITNESS_NUMBER.fullmatch(tight(text))
            location = assign(words, cell, tracks, height)
            if location is None or location[0] in aligned or location[1] > .65:
                return 0, ('cell not assignable' if location is None else 'two cells in one column' if location[0] in aligned else 'cell off its column')
            if not (scalar or MISSING.fullmatch(text) or INTERVAL.fullmatch(text)):
                # Text over another column (for example a descriptive column)
                # does not govern the selected column. Text over the selected
                # column could be a new heading, so it ends the trace.
                if location[0] == selected:
                    return 0, 'text over the selected column'
            aligned.add(location[0])
            if scalar:
                numeric.add(location[0])
        if labelled and not numeric:
            return 0, 'labelled band without a figure'
        if not labelled and selected in aligned and selected not in numeric:
            return 0, 'unlabelled text over the selected column'
        # A blank entry in the selected column does not interrupt it, provided
        # a figure above the row witnesses the column.
        if y < stop - .4*height and len(numeric) >= 2:
            numeric_peer = True
            witnessed = witnessed or selected in numeric
    if not (numeric_peer and witnessed):
        return 0, 'no figure above the row in the selected column'
    return len(bands), ''


def _nearest_group(words, ancestors, header, column_x, tracks, height):
    """Whether every group heading of the path governs the selected column.

    From the innermost group outward, an occurrence of the group heading must be printed
    on a line above the heading beneath it (baselines more than .4 heights apart, as for
    lines everywhere), over the value columns, and own the column: of the heading
    fragments printed on its line, it is the one nearest the column, with no tie (the
    line-level form of column ownership). Words of another layout column do not
    compete: a fragment beyond the row's last entry that a page gutter separates from
    it (as in row_band), when no figure is printed beyond the row's last entry on the
    lines within ten heights below (so no value column the cited row leaves blank lies
    there). The lowest such occurrence is taken. No claimed value is read."""
    top = min(centre(words[i])[1] for i in header)
    first, last = tracks[0][0] - height, tracks[-1][2]

    def other_layout_column(part, y):
        b = bounds(words, part)
        return (b[0] > last and gutter_between(words, last, b[0], y, y, height)
                and not any(y < centre(w)[1] <= y + 10*height and w[0] > last and figure(w[4]) for w in words))
    for text in reversed(ancestors):
        best = None
        for hit in phrase_hits(words, text):
            b = bounds(words, hit)
            y = max(centre(words[i])[1] for i in hit)
            if y > top - .4*height or b[2] < first:
                continue
            line = [i for i, w in enumerate(words) if abs(centre(w)[1]-y) < .4*height and w[2] > first and w[4].strip()]
            parts = [part for part in fragments(words, line, height)
                     if set(hit) & set(part) or not other_layout_column(part, y)]
            gap = lambda part: max(0., bounds(words, part)[0]-column_x, column_x-bounds(words, part)[2])
            parts.sort(key=gap)
            if not parts or not set(hit) & set(parts[0]) or (len(parts) > 1 and gap(parts[1]) <= gap(parts[0])):
                continue
            if best is None or b[3] > bounds(words, best)[3]:
                best = hit
        if best is None:
            return None
        top = min(centre(words[i])[1] for i in best)
    return top
