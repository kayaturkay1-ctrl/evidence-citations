"""Bounded, literal-label queries answered from PDF geometry, never test labels.

Only the complete controlled sentence forms below are interpreted. Arbitrary
prose is left to the existing verifier. Layout, values and marker identities
are obtained from the registered PDF on an authorized source page.
"""
from collections import defaultdict, OrderedDict
from copy import deepcopy
from datetime import datetime
import re

from . import _legacy
from ._runtime import fitz
from .claims import TableEvidence

from . import _year_table

POLICY = 'physical-relations-11-source-word-span'
_native_tables = OrderedDict()


_COMPAT_DIGIT_TAGS = ('<super>', '<sub>', '<circle>', '<compat>', '<fraction>')


def _compat_digit(c):
    """A character that NFKD folds to a digit but prints as a superscript, subscript, circled,
    parenthesized or fraction form (not a full-width digit, which names the same number)."""
    import unicodedata
    if c.isascii():
        return False
    tag = unicodedata.decomposition(c).split(' ')[0]
    return tag in _COMPAT_DIGIT_TAGS and any(ch.isdigit() for ch in unicodedata.normalize('NFKD', c))


# ----------------------------------------------------------------------------------------------------
# 0.8.0.dev42 (Astra round 21): a support or a contradiction must be borne out by a positional reading of
# one amount in each text. dev37-dev41 compared the texts with numbers and currency names deleted, which
# lost positions: a leading decimal point detached by extraction ('. 5 USD') became an edge period, and a
# word such as 'try' or 'pounds' was deleted as a currency. Now each text is read as
#     prefix  [ '(' ]  [ '-' ]  [ designator ]  [ '-' ]  coefficient  [ scale ]  [ designator ]  [ ')' ]  suffix
# with the numeric grammar accounting for every digit and point, the designator bound to the amount
# (symbols, upper-case ISO codes, 'dollars', 'euros', 'pounds sterling'; never a lower-case word with
# an ordinary meaning, never 'pounds' alone), a scale abbreviation (m, mn, bn, k) only beside a
# designator, and prefix and suffix compared on their own sides, case kept. Layout is licensed only by
# position: a run of two or more periods at an edge (a dot leader), and one period at the right edge
# (a full stop). A support stands when the texts are equal as read (_quantity_text) or both readings
# agree on prefix, suffix, sign, exact value and currency; a contradiction only when both readings are
# complete, agree on prefix, suffix and currency, and differ in amount.
# ----------------------------------------------------------------------------------------------------
_HS = '[ \\t\\u00a0\\u202f]'
_DESIGNATOR = (r'(?:US\$|C\$|A\$|(?<![A-Za-z])\$|€|£|₺'
               r'|(?<![A-Za-z])(?:USD|EUR|GBP|TRY|TL|CAD|AUD)(?![A-Za-z])'
               r'|(?<![A-Za-z])(?:[Dd]ollars?|[Ee]uros?|[Pp]ounds sterling|[Ss]terling)(?![A-Za-z]))')
_DESIGNATED = {'US$': 'USD', 'C$': 'CAD', 'A$': 'AUD', '$': 'USD', '€': 'EUR', '£': 'GBP', '₺': 'TRY',
               'USD': 'USD', 'EUR': 'EUR', 'GBP': 'GBP', 'TRY': 'TRY', 'TL': 'TRY', 'CAD': 'CAD', 'AUD': 'AUD',
               'dollar': 'USD', 'dollars': 'USD', 'euro': 'EUR', 'euros': 'EUR', 'pounds sterling': 'GBP',
               'sterling': 'GBP'}
_SCALE_WORDS = {'thousand': 10**3, 'million': 10**6, 'billion': 10**9, 'trillion': 10**12}
_SCALE_ABBREVIATIONS = {'k': 10**3, 'm': 10**6, 'mn': 10**6, 'bn': 10**9}
_AMOUNT_NUMBER = re.compile(r'(?<![\d.,])(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d{1,3}(?:\.\d{3})+(?:,\d+)?'
                            r'|\d{1,3}(?:[   ]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?|[.,]\d+)(?!\d)')
_LEFT = re.compile(r'^(?P<pre>.*?)(?P<open>\()?(?P<m1>-)?(?:(?P<cur>' + _DESIGNATOR + r')' + _HS + r'*)?(?P<m2>-)?'
                   + _HS + r'*$', re.S)
_RIGHT = re.compile(r'^' + _HS + r'*(?:(?P<scale>(?i:thousand|million|billion|trillion)|mn|bn|m|k)(?![A-Za-z]))?'
                    r'(?:' + _HS + r'*(?P<cur>' + _DESIGNATOR + r'))?(?P<close>\))?(?P<post>.*)$', re.S)
_RIGHT_PLAIN = re.compile(r'^' + _HS + r'*(?:(?P<scale>(?i:thousand|million|billion|trillion))(?![A-Za-z]))?'
                          r'(?:' + _HS + r'*(?P<cur>' + _DESIGNATOR + r'))?(?P<close>\))?(?P<post>.*)$', re.S)


def _quantity_text(text):
    """The text as a quantity is read: NFC, decimal digits of any script as ASCII digits, the
    Unicode minus and dashes as '-', curly quotes as ASCII, whitespace runs as one space. Case,
    combining marks, operators, compatibility digits and invisible characters are kept."""
    return re.sub(r'\s+', ' ', _reading_text(text)).strip()


def _reading_text(text):
    import unicodedata
    out = []
    for c in unicodedata.normalize('NFC', str(text or '')):
        if not c.isascii() and unicodedata.category(c) == 'Nd':
            c = str(unicodedata.decimal(c))
        out.append({'−': '-', '‐': '-', '‑': '-', '‘': "'", '’': "'",
                    '“': '"', '”': '"'}.get(c, c))
    return ''.join(out)


def _amount_reading(text):
    """(prefix, suffix, negative, value, currency) of the one amount in the text, or None."""
    from decimal import Decimal, InvalidOperation
    from fractions import Fraction
    t = _reading_text(text).strip()
    # A dot leader: two or more periods at an edge, separated from the rest by whitespace (a period
    # that touches a digit is the numeric grammar's to account for).
    t = re.sub(r'^\.(?:\s*\.)+(?=\s)', '', t).strip()
    t = re.sub(r'(?<=\s)\.(?:\s*\.)+$', '', t).strip()
    if len(t) > 1 and t.endswith('.') and not t[-2].isspace():
        t = t[:-1]                                         # one full stop at the right edge
    numbers = list(_AMOUNT_NUMBER.finditer(t))
    if len(numbers) != 1:
        return None
    n = numbers[0]
    left = _LEFT.match(t[:n.start()])
    right = _RIGHT.match(t[n.end():])
    if right and right.group('scale') in _SCALE_ABBREVIATIONS and not (left.group('cur') or right.group('cur')):
        right = _RIGHT_PLAIN.match(t[n.end():])            # 'm' without a currency may be a unit
    if not left or not right:
        return None
    currencies = {_DESIGNATED.get(c, _DESIGNATED.get(c.lower())) for c in (left.group('cur'), right.group('cur')) if c}
    if len(currencies) > 1 or None in currencies:
        return None
    pre, post = left.group('pre'), right.group('post')
    if bool(left.group('open')) != bool(right.group('close')):
        pre += left.group('open') or ''
        post = (right.group('close') or '') + post
        accounting = False
    else:
        accounting = bool(left.group('open'))
    minus = bool(left.group('m1')) + bool(left.group('m2'))
    if minus > 1 or (minus and accounting):
        return None
    canonical = _legacy.citation_number(n.group())
    if canonical.startswith(('invalid:', 'ambiguous:')):
        return None
    try:
        value = Fraction(Decimal(canonical))
    except (InvalidOperation, ValueError):
        return None
    scale = (right.group('scale') or '').lower()
    value *= _SCALE_WORDS.get(scale) or _SCALE_ABBREVIATIONS.get(scale) or 1
    norm = lambda s: re.sub(r'\s+', ' ', s).strip()
    return norm(pre), norm(post), bool(minus or accounting), value, next(iter(currencies), None)


def _support_consistent(proposed, observed):
    """Whether a support is borne out by the texts: equal as read, or both read as one amount with the
    same prefix, suffix, sign, exact value and currency (0.8.0.dev42)."""
    if _quantity_text(proposed) == _quantity_text(observed):
        return True
    a, b = _amount_reading(proposed), _amount_reading(observed)
    return a is not None and a == b


def _contradiction_licensed(proposed, observed):
    """Whether a contradiction is borne out: both texts read completely as one amount in the same
    currency with the same prefix and suffix, and the amounts differ (0.8.0.dev42)."""
    a, b = _amount_reading(proposed), _amount_reading(observed)
    return (a is not None and b is not None and a[0] == b[0] and a[1] == b[1] and a[4] is not None
            and a[4] == b[4] and a[2:4] != b[2:4])


_LITERAL_PERCENT = re.compile(r'(?P<number>[+\-\u2212]?[0-9]+(?:\.[0-9]+)?)[ \u00a0\u202f]*%')


def same_printed_percent(proposed, observed):
    """The same signed numeral before a terminal '%', apart from a horizontal space before the sign
    (0.8.0.dev43, Astra round 22): '92 %' and '92%'."""
    if not isinstance(proposed, str) or not isinstance(observed, str):
        return False
    x, y = _LITERAL_PERCENT.fullmatch(proposed), _LITERAL_PERCENT.fullmatch(observed)
    return bool(x and y and x['number'] == y['number'])


def cell_value_verdict(proposed, observed):
    """cell_value_verdict_core, whose support and contradiction must be borne out by the texts
    themselves (_support_consistent and _contradiction_licensed, 0.8.0.dev42)."""
    if not BOUND_COMPARISON:
        return cell_value_verdict_core(proposed, observed)
    if PERCENT_SPACE and same_printed_percent(proposed, observed):
        return 'supports', None
    verdict, reason = cell_value_verdict_core(proposed, observed)
    if verdict == 'supports' and not _support_consistent(proposed, observed):
        return 'insufficient', 'table_value_unverified'
    if verdict == 'contradicts' and not _contradiction_licensed(proposed, observed):
        return 'insufficient', 'table_value_unverified'
    return verdict, reason


def cell_value_verdict_core(proposed, observed):
    """Compare full literal cells or unambiguous scalar currency expressions.

    A spelling difference is not automatically a contradiction. Currency
    placement may vary, but every remaining word, condition and punctuation
    mark is retained. Ranges and other unparsed paraphrases fail conservatively.
    """
    surface=lambda s:_legacy.citation_surface_index(s)[0]
    # Compatibility digits are kept distinct from digits (0.8.0.dev36): '1²' (1, footnote 2) is not 12.
    p_text, o_text = str(proposed or ''), str(observed or '')
    if COMPAT_DIGITS and any(_compat_digit(c) for c in p_text + o_text):
        strict = lambda s: ''.join(f' <u{ord(c):x}> ' if _compat_digit(c) else c for c in s)
        if surface(strict(p_text)) != surface(strict(o_text)):
            return 'insufficient','table_value_unverified'
    if surface(proposed)==surface(observed):
        return 'supports',None
    a,b=_comparison_facts(proposed),_comparison_facts(observed)
    currencies={'EUR','USD','GBP','TRY'}
    if not (len(a)==len(b)==1 and a[0]['unit']==b[0]['unit'] in currencies
            and a[0]['qualifier']==b[0]['qualifier']=='exact'
            and a[0]['period']==b[0]['period']):
        return 'insufficient','table_value_unverified'
    if any(str(f['value']).startswith(('invalid:','ambiguous:')) for f in [a[0],b[0]]):
        return 'insufficient','table_value_unverified'
    def canonical_body(text,fact):
        text=_legacy.citation_fold(text)
        currency=r'(?:[€$£₺]|\b(?:eur|euros?|usd|dollars?|gbp|pounds?|try|tl|lira)\b)'
        before=re.search(currency+r'\s*$',text[:fact['start']])
        after=re.match(r'\s*'+currency,text[fact['end']:])
        if bool(before)==bool(after):
            return None
        lo=before.start() if before else fact['start']
        hi=fact['end']+after.end() if after else fact['end']
        return surface(text[:lo]+' <amount> '+text[hi:]).strip(' .')
    left,right=canonical_body(proposed,a[0]),canonical_body(observed,b[0])
    if left is None or right is None or left!=right:
        return 'insufficient','table_value_unverified'
    if a[0]['value']==b[0]['value']:
        return 'supports',None
    if left=='<amount>':
        return 'contradicts',None
    return 'insufficient','table_value_unverified'


def norm(text):
    text = _legacy.citation_fold(text).replace('’', "'")
    text = re.sub(r"(?<=\w)'(?=\w)", '', text)
    return ' '.join(re.findall(r'\w+', text))


def literal_lookup(text):
    """Read two common ways to state one literal numeric row/column relation."""
    body = text.removesuffix('.')
    parts = re.split(r'\s+is\s+', body, flags=re.I)
    if len(parts) != 2:
        return None
    subject, value = parts
    from ._table_hypotheses import SCALAR, QUALIFIER
    if (not SCALAR.fullmatch(value) or QUALIFIER.search(subject)
            or re.search(r'\b(?:not|never|either|approximately|about|at least|at most)\b', subject, re.I)):
        return None
    # Preserve every word of both labels; the PDF projection must then find
    # each complete label. Multiple possible grammatical divisions abstain.
    by_for = re.split(r'\s+for\s+', subject, flags=re.I)
    by_owner = re.split(r"['’]s\s+", subject, flags=re.I)
    if len(by_for) == 2 and len(by_owner) == 1:
        column, row = by_for
        column = re.sub(r'^the\s+', '', column, flags=re.I)
    elif len(by_owner) == 2 and len(by_for) == 1:
        row, column = by_owner
    else:
        return None
    if not all(label.strip() and len(label) <= 240 for label in (row, column)):
        return None
    return dict(kind='table', row=row, column=column, value=value, scope=None, year=None,
                literal_lookup=True, statement=text)


def parse_statement(text):
    """Consume the whole assertion so an extra condition cannot be discarded."""
    text = text.strip()
    if len(text)>6000:
        return None
    if not text.endswith('.'):
        return _year_table.parse(text) or literal_lookup(text)
    scoped=re.fullmatch(r'For (.+), column (.+), in (.+), the table lists (.+)\.',text,re.I)
    if scoped:
        row,column,scope,value=scoped.groups()
        return dict(kind='table',row=row,column=column,scope=scope,year=None,
                    value=value,statement=text)
    patterns = [
        ('table', r'For (.+), column (.+), the (?:(\d{4}-\d{4}) (.+) )?table lists (.+)\.'),
        ('legend', r'The diagram lists (\d{1,3}) for (.+) in legend number\.'),
        ('spatial', r'On the page image, (.+) is (left|right|above|below) of (.+)\.'),
        ('calendar', r'The diagram lists (\d{2}/\d{2}/\d{4}) for (.+) in (start|end)\.'),
        ('curriculum', r'The diagram lists (.+) for year ([1-9]\d?) in stage\.'),
        ('matrix', r'The matrix cell for (.+) and (.+) is (blank|marked with a circle)\.'),
    ]
    for kind, pattern in patterns:
        found = re.fullmatch(pattern, text, re.I)
        if not found:
            continue
        values = found.groups()
        if kind == 'table':
            row, column, year, scope, value = values
            return dict(kind=kind, row=row, column=column, year=year,
                        scope=scope, value=value, statement=text)
        if kind == 'legend':
            value, row = values
            return dict(kind=kind, row=row, value=value, statement=text)
        if kind == 'spatial':
            row, direction, other = values
            return dict(kind=kind, row=row, other=other,
                        value=direction.lower(), statement=text)
        if kind == 'calendar':
            value, row, column = values
            return dict(kind=kind, row=row, column=column.lower(), value=value,
                        statement=text)
        if kind == 'curriculum':
            row, year = values
            return dict(kind=kind, row=row, value=year, statement=text)
        row, column, value = values
        return dict(kind=kind, row=row, column=column, value=value.lower(),
                    statement=text)
    return _year_table.parse(text) or literal_lookup(text)


def _entity_tokens(text):
    text = norm(text).replace('registrars', 'registrar').replace('workers', 'worker')
    text = re.sub(r'\bdept\b', 'department', text)
    return text.split()


def same_entity(query, printed):
    """Recognize exact names and conservative abbreviations in legend entries.

    Extra service-description words are allowed only for a multiword name;
    selection must additionally be unique among all entries in the legend.
    """
    left, right = _entity_tokens(query), _entity_tokens(printed)
    if left == right:
        return True
    function_words = {'and', 'the', 'office', 'to', 'collect', 'sheets',
                      'delivery', 'service', 'agency', 'la'}
    a = [w for w in left if w not in function_words]
    b = [w for w in right if w not in function_words]
    return len(a) >= 2 and a == b


def recover_legend_quote(query, record, source):
    """Repair an abbreviated entity-only proposal using authorized parent text.

    The replacement remains subject to unique physical PDF resolution. An
    arbitrary/wrong quote is never repaired into a different entity's quote.
    """
    if query['kind'] not in ('legend', 'spatial'):
        return None
    if norm(record.quote) != norm(query['row']):
        return None
    text = '\n'.join(s.text for s in source.segments
                     if record.page is None or s.page == record.page)
    # Numbered entries may wrap onto a second line. Blank/new-number lines
    # terminate an entry, and no matching is attempted outside an entry.
    entries = []
    current = None
    for line in text.splitlines():
        match = re.match(r'^\s*(\d{1,3})[ \t\x07]+([^\d\n].*)$', line)
        if match:
            if current:
                entries.append(current)
            current = match.group(2).strip()
        elif current and line.strip() and not re.match(r'^\s*\d', line):
            current += '\n' + line.strip()
        else:
            if current:
                entries.append(current)
            current = None
    if current:
        entries.append(current)
    hits = [entry for entry in entries if same_entity(query['row'], entry)]
    return hits[0] if len(hits) == 1 and len(hits[0])<=2400 else None


def _cell(page, box, words):
    """Read all word centres in a native table cell, preserving physical lines."""
    selected = [w for w in words if box[0] <= (w[0]+w[2])/2 <= box[2]
                and box[1] <= (w[1]+w[3])/2 <= box[3]]
    lines = defaultdict(list)
    for word in selected:
        lines[word[5:7]].append(word)
    parts, bounds = [], list(box)
    for line in sorted(lines.values(), key=lambda ws:(min(w[1] for w in ws), min(w[0] for w in ws))):
        line.sort(key=lambda w:w[0])
        parts.append(' '.join(w[4] for w in line))
        for word in line:
            bounds = [min(bounds[0], word[0]), min(bounds[1], word[1]),
                      max(bounds[2], word[2]), max(bounds[3], word[3])]
    w, h = page.rect.width, page.rect.height
    # Native borders can cut through a font's ascent. Expanding to the actual
    # glyph extent retains those glyphs; completeness is rechecked downstream.
    region = [max(0,bounds[0]-.15)/w,max(0,bounds[1]-.15)/h,
              min(w,bounds[2]+.15)/w,min(h,bounds[3]+.15)/h]
    return dict(text='\n'.join(parts), parts=parts, native_box=list(box),
                cell=dict(page=page.number+1, region=region, parts=parts), box=bounds)


def _tables(page, numeric_layout=False, digest=None):
    # Store only page-derived geometry. Request authority and claim decisions
    # are recomputed. The worker owns PDF_LOCK for every access to this cache.
    key = (digest, fitz.VersionBind, page.number, tuple(page.rect), page.rotation,
           bool(fitz.TOOLS.set_small_glyph_heights()), numeric_layout)
    if digest and key in _native_tables:
        _native_tables.move_to_end(key)
        return deepcopy(_native_tables[key])
    words = page.get_text('words')
    results = []
    # No text-only inferred grids: the native line-based finder must establish
    # the cell topology. Merged and external headers retain their real boxes.
    for table in page.find_tables().tables:
        if table.row_count>256 or table.col_count>32 or table.row_count*table.col_count>4096:
            continue
        rows = [[_cell(page, box, words) if box else None for box in row.cells]
                for row in table.rows]
        headers = []
        for name, box in zip(table.header.names, table.header.cells):
            if name and box:
                headers.append(_cell(page, box, words))
        generic = {'status','statut','annee detudes','category','item','type',
                   'service','description'}
        for i, row in enumerate(rows):
            present = [cell for cell in row if cell and cell['text']]
            first = row[0]['text'] if row[0] else ''
            stub_empty = not first
            if numeric_layout:
                first = present[0]['text'] if present else ''
                stub_empty = not any(c['box'][0] < table.bbox[0] + .25 * (table.bbox[2] - table.bbox[0]) for c in present)
            title = len(present)==1 and present[0]['box'][2]-present[0]['box'][0] >= .9*(table.bbox[2]-table.bbox[0])
            declared = i==0 and not table.header.external
            if declared or title or (stub_empty and len(present)>1) or norm(first) in generic:
                headers.extend(present)
            else:
                break
        unique = {tuple(cell['cell']['region']):cell for cell in headers}
        # A full-width section heading governs subsequent rows in the same
        # native grid. It must not be mistaken for a numeric body value.
        for row in rows:
            present=[c for c in row if c and c['text']]
            if len(present)==1 and present[0]['native_box'][2]-present[0]['native_box'][0]>=.95*(table.bbox[2]-table.bbox[0]):
                unique[tuple(present[0]['cell']['region'])]=present[0]
        results.append(dict(rows=rows, headers=list(unique.values()), box=list(table.bbox), numeric_layout=numeric_layout))
    if digest and len(words) <= 20000 and sum(len(row) for t in results for row in t['rows']) <= 8192:
        _native_tables[key] = deepcopy(results)
        while len(_native_tables) > 8:
            _native_tables.popitem(last=False)
    return results


def _row_cells(query,row,index,page,table):
    """Support left-hand row keys and aligned count/price subrows of merged cells."""
    value=row[index]
    for left_index,left in enumerate(row[:index]):
        if not left:
            continue
        if left_index and (not table.get('numeric_layout') or any(c and c['text'] for c in row[:left_index])):
            cx=(left['native_box'][0]+left['native_box'][2])/2
            if not any(h['native_box'][0]<=cx<=h['native_box'][2]
                       and h['native_box'][3]<=left['native_box'][1]+.01
                       and norm(h['text']) in {'type','types','category','categories','room type','room types','description'}
                       for h in table['headers']):
                continue
        if norm(left['text'])==norm(query['row']):
            yield left,value
            continue
        labels,prices=left['parts'],value['parts']
        if len(labels)<2 or len(labels)!=len(prices):
            continue
        if not all(re.match(r'^\d+\s+[^\d\W]',label) for label in labels):
            continue
        facts=[_legacy.citation_quantity_facts(part) for part in prices]
        if not all(len(f)==1 and f[0]['unit'] in ('EUR','USD','GBP','TRY')
                   and f[0]['qualifier']=='exact' for f in facts):
            continue
        hits=[i for i,label in enumerate(labels) if norm(label)==norm(query['row'])]
        if len(hits)!=1:
            continue
        def centres(cell,parts):
            result=[]
            for part in parts:
                box=cell['native_box']
                rectangles=[r for r in page.search_for(part) if box[0]-.3<=r.x0<r.x1<=box[2]+.3
                            and box[1]-.3<=r.y0<r.y1<=box[3]+.3]
                if len(rectangles)!=1:
                    return None
                result.append((rectangles[0].y0+rectangles[0].y1)/2)
            return result
        a,b=centres(left,labels),centres(value,prices)
        if a is None or b is None or any(abs(x-y)>2 for x,y in zip(a,b)):
            continue
        subrow=hits[0]
        words=page.get_text('words')
        def split(cell,ys):
            box=list(cell['native_box'])
            box[1]=box[1] if subrow==0 else (ys[subrow-1]+ys[subrow])/2
            box[3]=box[3] if subrow==len(ys)-1 else (ys[subrow]+ys[subrow+1])/2
            return _cell(page,box,words)
        yield split(left,a),split(value,b)


def _column_headers(query,value,table,page):
    headers=[h for h in table['headers']
             if h['native_box'][3]<=value['native_box'][1]+.01]
    cx=(value['box'][0]+value['box'][2])/2
    for header in headers:
        if (norm(header['text'])==norm(query['column'])
                and header['native_box'][0]-.2<=value['native_box'][0]
                and value['native_box'][2]<=header['native_box'][2]+.2):
            yield header
    # A value spanning several leaf columns needs their complete, ordered
    # joint heading. No individual sub-column is inferred from a merged value.
    bands=defaultdict(list)
    for header in headers:
        b=header['native_box'];v=value['native_box']
        if v[0]-.2<=b[0] and b[2]<=v[2]+.2:
            bands[(round(b[1],1),round(b[3],1))].append(header)
    for group in bands.values():
        group.sort(key=lambda h:h['native_box'][0])
        if len(group)<2 or any(a['native_box'][2]>b['native_box'][0]+.2 for a,b in zip(group,group[1:])):
            continue
        text=' '.join(h['text'] for h in group)
        if norm(text)!=norm(query['column']):
            continue
        box=[min(h['native_box'][0] for h in group),min(h['native_box'][1] for h in group),
             max(h['native_box'][2] for h in group),max(h['native_box'][3] for h in group)]
        header=_cell(page,box,page.get_text('words'))
        header['cell']['parts']=[' '.join(header['parts'])]
        yield header


def table_candidates(query, page, tables):
    found = []
    for table in tables:
        for row in table['rows']:
            if not row[0]:
                continue
            for index,original_value in enumerate(row[1:],1):
                if not original_value or not original_value['text']:
                    continue
                for left,value in _row_cells(query,row,index,page,table):
                  for header in _column_headers(query,value,table,page):
                    relation = dict(row=left['text'], column=header['text'],
                                    value=value['text'])
                    boxes = [left['cell'], header['cell'], value['cell']]
                    region = [min(c['region'][0] for c in boxes), min(c['region'][1] for c in boxes),
                              max(c['region'][2] for c in boxes), max(c['region'][3] for c in boxes)]
                    spec = dict(id='physical-table',relation=relation,page=page.number+1,
                                region=region,layout=dict(row=boxes[0],column=boxes[1],value=boxes[2]))
                    # A year/scope added to the statement needs its own source
                    # anchor. Opaque benchmark aliases are not treated as facts.
                    value_box = original_value['native_box']
                    governing_headers = [
                        c for c in table['headers']
                        if c['native_box'][3] <= value_box[1] + .01
                        and c['native_box'][0] - .2 <= value_box[0]
                        and value_box[2] <= c['native_box'][2] + .2
                    ]
                    context = ' '.join(c['text'] for c in governing_headers)
                    context += ' '+row[0]['text']
                    scope = query.get('scope')
                    contains=lambda phrase:re.search(r'(?<!\w)'+re.escape(norm(phrase))+r'(?!\w)',norm(context)) is not None
                    anchored = not query.get('year') or contains(query['year'])
                    if scope:
                        scope_label=scope.replace('_',' ')
                        labels=[scope_label]
                        if norm(scope_label).split()[-1:] in [['plan'],['student'],['price'],['fee'],['service']]:
                            labels.append(scope_label+'s')
                        anchored = anchored and (norm(scope)==norm(query['row'])
                                                  or any(contains(label) for label in labels))
                    verdict,reason=cell_value_verdict(query['value'],value['text'])
                    if not anchored:
                        verdict,reason='unknown','table_scope_unresolved'
                    found.append(dict(kind='table', statement=query['statement'], spec=spec,
                                      verdict=verdict, reason=reason,
                                      observed=value['text'], region=region))
    # The proposed value cannot break a tie between equally eligible tables.
    anchored=[p for p in found if p.get('reason')!='table_scope_unresolved']
    unique = {tuple(p['spec']['layout']['value']['region']):p for p in (anchored or found)}
    return list(unique.values())


def _legend(page):
    entries = []
    visible=[span for span in page.get_texttrace()
             if span.get('opacity',1)>0 and span.get('type',0)!=3]
    for block in page.get_text('blocks'):
        match = re.fullmatch(r'\s*(\d{1,3})[ \t\x07]+(.+?)\s*',block[4],re.S)
        if match:
            if not re.match(r'[\w«]',match.group(2).lstrip()) or match.group(2).lstrip()[0].isdigit():
                continue
            letters=sum(chr(char).isalpha() for span in visible for char,gid,origin,box in span['chars']
                        if block[0]-.3<=origin[0]<=block[2]+.3 and block[1]-.3<=origin[1]<=block[3]+.3)
            if letters<sum(c.isalpha() for c in match.group(2)):
                continue
            entries.append(dict(number=match.group(1), name=match.group(2).strip(),
                                box=list(block[:4])))
    return entries


def _legend_entry(query, entries):
    hits = [e for e in entries if same_entity(query,e['name'])]
    return hits[0] if len(hits)==1 else None


def _markers(page, entries):
    """Match encoded circled glyphs to the same glyph in the numbered legend.

    Private-use Unicode values are never interpreted as decimal digits. Their
    font and glyph IDs must match a digit-labelled legend glyph on this page.
    """
    traces = [span for span in page.get_texttrace()
              if span.get('opacity',1)>0 and span.get('type',0)!=3]
    legend_top = min(e['box'][1] for e in entries)
    identity = {}
    for entry in entries:
        number = entry['number']
        if len(number)!=1:
            continue
        for span in traces:
            for char, gid, origin, box in span['chars']:
                if char==ord(number) and entry['box'][0] <= origin[0] <= entry['box'][2] and entry['box'][1] <= origin[1] <= entry['box'][3]:
                    identity[(span['font'],gid)] = number
    candidates = defaultdict(list)
    for span in traces:
        for char, gid, origin, box in span['chars']:
            number = identity.get((span['font'],gid))
            if number and box[3] < legend_top:
                candidates[number].append(list(box))
    # Multi-digit markers use ordinary text inside a separate vector circle.
    circles = []
    for drawing in page.get_drawings():
        b = list(drawing['rect']);w,h=b[2]-b[0],b[3]-b[1]
        if (3<=w<=25 and 3<=h<=25 and .85<=w/h<=1.15
                and len(drawing['items'])>=4 and all(item[0]=='c' for item in drawing['items'])):
            circles.append(b)
    for word in page.get_text('words'):
        if word[4] not in {e['number'] for e in entries if len(e['number'])>1} or word[3]>=legend_top:
            continue
        x,y=(word[0]+word[2])/2,(word[1]+word[3])/2
        visible_chars=''.join(chr(char) for span in traces for char,gid,origin,b in span['chars']
                              if word[0]-.3<=origin[0]<=word[2]+.3 and word[1]-.3<=origin[1]<=word[3]+.3)
        if word[4] not in visible_chars:
            continue
        if any(b[0]<x<b[2] and b[1]<y<b[3] and abs(x-(b[0]+b[2])/2)<(b[2]-b[0])*.35 for b in circles):
            candidates[word[4]].append(list(word[:4]))
    return {number:boxes[0] for number,boxes in candidates.items() if len(boxes)==1}


def legend_proof(query, page, entries, markers):
    entry = _legend_entry(query['row'], entries)
    if entry is None:
        return None
    if query['kind']=='legend':
        return dict(kind='legend',statement=query['statement'],observed=entry['number'],
                    verdict='supports' if query['value']==entry['number'] else 'contradicts',
                    boxes=[entry['box']],anchor_boxes=[entry['box']])
    other = _legend_entry(query['other'], entries)
    if other is None or entry['number']==other['number']:
        return None
    a,b=markers.get(entry['number']),markers.get(other['number'])
    if a is None or b is None:
        return None
    vertical = query['value'] in ('above','below')
    axis = 1 if vertical else 0
    delta = (a[axis]+a[axis+2]-b[axis]-b[axis+2])/2
    if abs(delta) < max(a[axis+2]-a[axis],b[axis+2]-b[axis])*1.2:
        return None
    actual = ('above' if delta<0 else 'below') if vertical else ('left' if delta<0 else 'right')
    return dict(kind='spatial',statement=query['statement'],observed=actual,
                verdict='supports' if query['value']==actual else 'contradicts',
                boxes=[entry['box'],other['box'],a,b],anchor_boxes=[entry['box']])


def calendar_proof(query, page, tables):
    found = []
    for table in tables:
        if not any('academic year' in norm(h['text']) or 'calendar' in norm(h['text']) for h in table['headers']):
            continue
        for row in table['rows']:
            if not row[0]:
                continue
            date_cells = [c for c in row[1:] if c]
            matches = [date for c in date_cells for date in re.findall(r'\b\d{2}/\d{2}/\d{4}\b',c['text'])]
            if len(matches)!=2:
                continue
            try:
                left,right=[datetime.strptime(s,'%d/%m/%Y') for s in matches]
            except ValueError:
                continue
            if left>=right:
                continue
            row_match = norm(row[0]['text'])==norm(query['row'])
            end_row = re.fullmatch(r'row ending (\d{2}/\d{2}/\d{4})',query['row'],re.I)
            if end_row:
                row_match = matches[1]==end_row.group(1)
            if row_match:
                actual=matches[0 if query['column']=='start' else 1]
                anchors=[list(rect) for rect in page.search_for(actual)
                         if any(c['box'][0]<=rect.x0<=rect.x1<=c['box'][2]
                                and c['box'][1]<=rect.y0<=rect.y1<=c['box'][3]
                                for c in date_cells)]
                if len(anchors)!=1:
                    continue
                found.append(dict(kind='calendar',statement=query['statement'],observed=actual,
                                  verdict='supports' if query['value']==actual else 'contradicts',
                                  boxes=[c['box'] for c in row if c],anchor_boxes=anchors))
    return found[0] if len(found)==1 else None


def matrix_proof(query, page, tables):
    """Prove visible blank cells only when the full native cell is unoccupied.

    Missing extracted text alone is insufficient. A nonuniform rendered cell
    (including a photograph or an unfamiliar mark) remains unresolved.
    """
    from ._runtime import fitz
    expression=re.fullmatch(r'The matrix cell for (.+) is (?:blank|marked with a circle)\.',
                            query['statement'],re.I).group(1)
    partitions=[(expression[:m.start()],expression[m.end():])
                for m in re.finditer(r' and ',expression,re.I)]
    found={}
    for row_name,column_name in partitions:
        for table in tables:
            for row in table['rows']:
                if not row[0] or norm(row_name)!=norm(row[0]['text']):
                    continue
                for cell in row[1:]:
                    if cell is None:
                        continue
                    cx=(cell['box'][0]+cell['box'][2])/2
                    headers=[h for h in table['headers'] if norm(column_name)==norm(h['text'])
                             and h['box'][0]<=cx<=h['box'][2]
                             and h['native_box'][3]<=cell['native_box'][1]+.01]
                    if len(headers)!=1:
                        continue
                    if cell['text']:
                        if query['value']!='blank':
                            continue
                        observed='non-empty'
                    else:
                        box=fitz.Rect(cell['box'])
                        interior=box+(.8,.8,-.8,-.8)
                        if interior.width<3 or interior.height<3:
                            continue
                        if interior.width*interior.height*4>5_000_000:
                            continue
                        # Any small foreground vector inside the cell blocks
                        # absence inference, including marks next to a border.
                        occupied=False
                        for drawing in page.get_drawings():
                            rect=drawing['rect']
                            if not (rect & (box+(.25,.25,-.25,-.25))).is_empty:
                                covers=(rect.x0<=interior.x0 and rect.y0<=interior.y0
                                        and rect.x1>=interior.x1 and rect.y1>=interior.y1)
                                if not covers and rect.width>.01 and rect.height>.01:
                                    occupied=True;break
                        if occupied:
                            continue
                        pix=page.get_pixmap(matrix=fitz.Matrix(2,2),clip=interior,
                                            colorspace=fitz.csRGB,alpha=False,annots=True)
                        pixels=pix.samples
                        if not pixels or any(max(pixels[c::3])!=min(pixels[c::3]) for c in range(3)):
                            continue
                        observed='blank'
                    actual_blank=observed=='blank'
                    expected_blank=query['value']=='blank'
                    proof=dict(kind='matrix',statement=query['statement'],observed=observed,
                               verdict='supports' if actual_blank==expected_blank else 'contradicts',
                               boxes=[row[0]['box'],headers[0]['box'],cell['box']],
                               anchor_boxes=[row[0]['box']])
                    found[tuple(cell['box'])]=proof
    return next(iter(found.values())) if len(found)==1 else None


def curriculum_proof(query, page):
    found = []
    words = page.get_text('words')
    for block in page.get_text('blocks'):
        years = re.search(r'\b([1-9]) years? of\b',block[4],re.I)
        if not years:
            continue
        prefix = block[4][:years.start()]
        a,b=norm(query['row']),norm(prefix)
        if not (a==b or b.startswith(a+' ')):
            continue
        count=int(years.group(1))
        height=(block[3]-block[1])/max(1,len(block[4].splitlines()))
        body_words=[w for w in words if block[0]<=w[0] and w[2]<=block[2]+.1
                    and block[1]<=w[1] and w[3]<=block[3]+.1
                    and not re.fullmatch('[1-9]',w[4])]
        if not body_words:
            continue
        body_right=max(w[2] for w in body_words)
        labels=[w for w in words if re.fullmatch('[1-9]',w[4])
                and body_right<w[0]<body_right+max(70,(body_right-block[0])*.8)
                and block[1]-height<=(w[1]+w[3])/2<=block[3]+height]
        values=sorted(int(w[4]) for w in labels)
        if len(values)!=count or values!=list(range(min(values),min(values)+count)):
            continue
        found.append(dict(kind='curriculum',statement=query['statement'],observed=values,
                          verdict='supports' if int(query['value']) in values else 'contradicts',
                          boxes=[list(block[:4])]+[list(w[:4]) for w in labels],
                          anchor_boxes=[list(block[:4])]))
    return found[0] if len(found)==1 else None


def discover(core, job, pdf, cancel):
    """Return worker-owned proposals; the caller cannot supply acceptance flags."""
    proposals = {}
    table_checks = dict(job.get('table_checks',{}))
    source_map = {s['parent_id']:s for s in job['sources']}
    records = {r['record_id']:r for r in job['records']}
    cache = {}
    pixel_budget = dict(pixels=0, boundaries=0)
    for record_id, statement in job.get('physical_queries',{}).items():
        cancel.check()
        query = parse_statement(statement)
        record = records.get(record_id)
        if not query or record is None or record_id in table_checks:
            continue
        source = source_map.get(record['parent_id'])
        allowed = source.get('pages',[]) if source else []
        page_number = record.get('page')
        if page_number is None and len(allowed)==1:
            page_number=allowed[0]
        if page_number not in allowed or not 1<=page_number<=len(pdf):
            continue
        page = pdf[page_number-1]
        if page_number not in cache:
            cache[page_number] = {}
        state = cache[page_number]
        kind=query['kind'];proof=None
        if page.rotation:
            from . import _row_projection, _table_hypotheses
            if (kind != 'table' or _table_hypotheses.MODE != 'stable'
                    or not _table_hypotheses.SCALAR.fullmatch(query['value'])):
                continue
            proof = _row_projection.locate_rotated(page, query, record['quote'], state)
        elif kind in ('table','calendar','matrix'):
            from . import _table_hypotheses
            numeric_layout = kind=='table' and bool(_table_hypotheses.SCALAR.fullmatch(query['value']))
            layout_key = 'numeric_tables' if numeric_layout else 'tables'
            if layout_key not in state:
                state[layout_key]=_tables(page,numeric_layout,job['document'].get('sha256'))
            tables = state[layout_key]
            if kind=='table':
                if numeric_layout and _table_hypotheses.MODE != 'repair':
                    if _table_hypotheses.MODE == 'stable':
                        from ._row_projection import locate_memo
                        if 'words' not in state:
                            state['words'] = page.get_text('words')
                        digest = job['document'].get('sha256')
                        page_key = ((digest, fitz.VersionBind, page.number, tuple(page.rect), page.rotation,
                                     bool(fitz.TOOLS.set_small_glyph_heights())) if digest else None)
                        proof = locate_memo(query, record['quote'], state['words'], tables, page_key)
                    if proof is None and query.get('literal_lookup'):
                        # These prose forms require complete printed labels and
                        # an exact full-row quotation on the projection route.
                        continue
                    if proof is None:
                        if 'table_views' not in state:
                            state['table_views'] = _table_hypotheses.extract(page, cancel, job['document'].get('sha256'))
                        proof = _table_hypotheses.resolve(query, page, state['table_views'])
                if proof is None:
                    candidates=table_candidates(query,page,tables)
                    if len(candidates)==1:
                        from ._row_projection import confirms
                        if 'words' not in state:
                            state['words'] = page.get_text('words')
                        if confirms(query, record['quote'], state['words'], candidates[0], page):
                            proof=candidates[0]
                            table_checks[record_id]=proof['spec']
                if proof is None and numeric_layout and _table_hypotheses.MODE == 'stable':
                    # Each earlier route requires its own complete proof.
                    # Preserve explicit contradictions and unresolved conditions.
                    from ._table_inference import resolve as infer_table
                    if 'table_views' not in state:
                        state['table_views'] = _table_hypotheses.extract(page, cancel, job['document'].get('sha256'))
                    if 'table_pixels' not in state:
                        from ._table_pixels import PixelEvidence
                        state['table_pixels'] = PixelEvidence(page, state['table_views'][0], cancel,
                                                             job['document'].get('sha256'), pixel_budget)
                    proof = infer_table(query, record['quote'], state['table_views'], cancel, state['table_pixels'])
            elif kind=='calendar':
                proof=calendar_proof(query,page,tables)
            else:
                proof=matrix_proof(query,page,tables)
        elif kind in ('legend','spatial'):
            if 'legend' not in state:
                state['legend']=_legend(page)
            entries=state['legend']
            if not entries:
                continue
            if kind=='spatial' and 'markers' not in state:
                state['markers']=_markers(page,entries)
            proof=legend_proof(query,page,entries,state.get('markers',{}))
        elif kind=='annual_financial_cell':
            if 'financial_lines' not in state:
                state['financial_lines']=_year_table.year_lines(page)
            proof=_year_table.resolve(query,page,state['financial_lines'],record['quote'])
        elif kind=='curriculum':
            proof=curriculum_proof(query,page)
        if proof is not None:
            proof['page']=page_number
            proof['policy']=POLICY
            proposals[record_id]=proof
    return table_checks,proposals


def _row_in_parent(core, page, indexed, proof):
    """Bind a reordered visual row to one literal authorized PDF word span.

    Source words must occur uniquely in the page's original extraction order.
    Every physical row word must lie wholly inside that span. A bag of words,
    a reconstructed parent or a span from another page cannot authorize it.
    """
    ids = proof.get('quote_word_ids', ())
    words = page.get_text('words')
    if not ids or any(i < 0 or i >= len(words) for i in ids):
        return False
    pieces, spans, offset = [], [], 0
    for word in words:
        text = word[4]
        pieces.append(text)
        spans.append((offset, offset + len(text)))
        offset += len(text) + 1
    surface, positions = core['citation_surface_index'](' '.join(pieces))
    for segment in indexed['segments']:
        if segment['page'] != page.number + 1:
            continue
        text = indexed['raw'][segment['start']:segment['end']]
        matches = core['citation_surface_occurrences'](surface, text)
        if len(matches) != 1:
            continue
        start, end = matches[0]
        lo, hi = positions[start], positions[end - 1] + 1
        if all(lo <= spans[i][0] and spans[i][1] <= hi for i in ids):
            proof['certificate']['parent_membership'] = 'unique-pdf-word-span'
            return True
    return FULL_PAGE_PARENT and _full_page_parent(page, indexed, proof, ids)


# Whether an authorized segment that is the page's complete text establishes membership (0.8.0.dev45).
FULL_PAGE_PARENT = True

# Whether a segment's literal text can stand for the row only when that text occurs once on the page
# (0.8.0.dev47). Off restores the earlier shortcut, which accepted any segment containing the text.
UNIQUE_LITERAL_PARENT = True


def _literal_parent(core, page, indexed, quote, number):
    """An authorized segment of this page contains the row's text, and the text occurs once on the page, so
    the segment's occurrence is this row. When the same text is printed twice (a repeated row, or two tables
    sharing a row), a segment holding one occurrence says nothing about which physical row was selected:
    membership is then decided by _row_in_parent, which binds the row's word ids to the authorized span."""
    from ._row_projection import surface
    q = surface(quote)
    if not any(s['page'] == number and core['citation_surface_occurrences'](
            surface(indexed['raw'][s['start']:s['end']]), q) for s in indexed['segments']):
        return False
    return not UNIQUE_LITERAL_PARENT or len(
        core['citation_surface_occurrences'](surface(page.get_text('text')), q)) == 1


def _full_page_parent(page, indexed, proof, ids):
    """Parent membership from a full-page authorization (0.8.0.dev45, Astra round 22, option C): the
    page is not rotated; one authorized segment of this page is exactly page.get_text('text') of the
    same text page; that text page's words are the words the row's ids index; and every native line
    the row touches spells exactly its words in order. A row on the page is then inside the page."""
    from collections import defaultdict
    if page.rotation:
        return False
    tp = page.get_textpage()
    words = page.get_text('words', textpage=tp)
    if not ids or any(type(i) is not int or not 0 <= i < len(words) for i in ids):
        return False
    if [tuple(w) for w in words] != [tuple(w) for w in page.get_text('words')]:
        return False
    printed = page.get_text('text', textpage=tp)
    raw = indexed['raw']
    if not printed or not any(seg['page'] == page.number + 1 and 0 <= seg['start'] < seg['end'] <= len(raw)
                              and raw[seg['start']:seg['end']] == printed for seg in indexed['segments']):
        return False
    by_line = defaultdict(list)
    for w in words:
        by_line[w[5], w[6]].append(w)
    line_text = {}
    for block in page.get_text('dict', textpage=tp)['blocks']:
        if block['type'] == 0:
            for n, line in enumerate(block['lines']):
                line_text[block['number'], n] = ''.join(span['text'] for span in line['spans'])
    touched = {tuple(words[i][5:7]) for i in ids}
    if not all(k in line_text and line_text[k].split() == [w[4] for w in sorted(by_line[k], key=lambda w: w[7])]
               for k in touched):
        return False
    proof.setdefault('certificate', {})['parent_membership'] = 'full-page-segment'
    return True


def quote_resolver(core, table_resolver, proposals, spatial_membership=()):
    """Bind a visual quote to its derived anchor, retaining strict resolution."""
    def resolve(pdf,indexed,quote,context,indexes,requested_page,highlight,entry):
        proof=proposals.get(entry.get('record_id'))
        deferred = entry.get('record_id') in spatial_membership
        from . import _dot_leaders
        spans = _dot_leaders.resolve(core,pdf,indexed,quote,context,indexes,requested_page,highlight,proof)
        if spans:
            return spans
        if not proof or proof['kind']=='table':
            if deferred:
                return []
            return table_resolver(pdf,indexed,quote,context,indexes,requested_page,highlight,entry)
        if proof['kind']=='table_inference':
            return []
        number=proof['page'];page=pdf[number-1]
        w,h=page.rect.width,page.rect.height
        from ._row_projection import surface
        full_structure_row = (proof['kind'] == 'table_structure'
                              and proof['certificate']['consistent']
                              and surface(quote) == surface(proof['row_text'])
                              and surface(context or quote) == surface(quote)
                              and (not highlight or surface(highlight) == surface(quote)))
        if proof['kind']=='table_projection' or full_structure_row:
            if (requested_page not in (None, number) or surface(quote)!=surface(proof['row_text'])
                    or surface(context or quote)!=surface(quote)
                    or (highlight and surface(highlight)!=surface(quote))):
                return []
            # Both the registered parent segment and the original page must
            # contain this row. Preserve the individual physical word boxes.
            literal_parent = _literal_parent(core, page, indexed, quote, number)
            if not literal_parent and not _row_in_parent(core,page,indexed,proof):
                return []
            rects=[[max(0,b[0]/w),max(0,b[1]/h),min(1,b[2]/w),min(1,b[3]/h)] for b in proof['quote_boxes']]
            return [dict(page=number,quote=quote,context=context or quote,rects=rects)]
        if deferred:
            return []
        anchors=[[max(0,b[0]-.25)/w,max(0,b[1]-.25)/h,
                  min(w,b[2]+.25)/w,min(h,b[3]+.25)/h] for b in proof['anchor_boxes']]
        original=core['citation_pdf_matches']
        def matches(current,*args,**kwargs):
            if current.number+1!=number:
                return []
            return [m for m in original(current,*args,**kwargs) if m['rects'] and all(
                any(b[0]<=r[0]<=r[2]<=b[2] and b[1]<=r[1]<=r[3]<=b[3] for b in anchors)
                for r in m['rects'])]
        core['citation_pdf_matches']=matches
        try:
            spans=core['citation_resolve_quote'](pdf,indexed,quote,context,indexes,requested_page,highlight)
            if proof['kind'] == 'table_structure':
                rects = [r for span in spans if span['page'] == number for r in span['rects']]
                for box in proof['value_word_boxes']:
                    expected = (box[0]/w, box[1]/h, box[2]/w, box[3]/h)
                    if not any(r[0]-.00001 <= expected[0] and r[1]-.00001 <= expected[1]
                               and expected[2] <= r[2]+.00001 and expected[3] <= r[3]+.00001 for r in rects):
                        return []
            from ._context import remember_physical_context
            remember_physical_context(core,pdf,spans,indexes)
            return spans
        finally:
            core['citation_pdf_matches']=original
    return resolve

# Leave-one-out ablation switches (0.8.0.dev44). Each defaults to True; False restores the
# dev17 behaviour of that rule family or its simplest well-defined alternative.
BOUND_COMPARISON = True
PERCENT_SPACE = True
COMPAT_DIGITS = True
EXACT_COEFFICIENTS = True


def _decimal17(raw):
    from decimal import Decimal, InvalidOperation
    raw = re.sub(r'\s+', '', raw).replace('−', '-')
    if ',' in raw and '.' in raw:
        decimal = ',' if raw.rfind(',') > raw.rfind('.') else '.'
        groups, fraction = raw.rsplit(decimal, 1)
        grouping = '.' if decimal == ',' else ','
        if not re.fullmatch(r'[+-]?\d{1,3}(?:' + re.escape(grouping) + r'\d{3})+', groups):
            return 'invalid:' + raw
        raw = groups.replace(grouping, '') + '.' + fraction
    elif ',' in raw or '.' in raw:
        separator = ',' if ',' in raw else '.'
        if raw.count(separator) > 1:
            if not re.fullmatch(r'[+-]?\d{1,3}(?:' + re.escape(separator) + r'\d{3})+', raw):
                return 'invalid:' + raw
            raw = raw.replace(separator, '')
        elif len(raw.rsplit(separator, 1)[1]) == 3:
            return 'ambiguous:' + raw
        else:
            raw = raw.replace(',', '.')
    try:
        return str(Decimal(raw).normalize())
    except InvalidOperation:
        return 'invalid:' + raw


def _comparison_facts(text):
    if EXACT_COEFFICIENTS:
        return _legacy.citation_quantity_facts(text)
    from types import FunctionType
    f = _legacy.citation_quantity_facts
    namespace = dict(f.__globals__, citation_number=_decimal17)
    return FunctionType(f.__code__, namespace, f.__name__, f.__defaults__, f.__closure__)(text)
