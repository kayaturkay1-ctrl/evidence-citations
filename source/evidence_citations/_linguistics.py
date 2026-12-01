"""Conservative text views; source bytes and citation coordinates stay intact."""
import re

_ABBREVIATION = re.compile(
    r'(?:\b(?:mr|mrs|ms|dr|prof|assoc|mme|mlle|pr|fig|art|av|sn|müh|muh|böl|bol|no|vb|vs|etc|e\.g|i\.e)|\b[A-ZÇĞİÖŞÜ])\.$',
    re.I,
)
_BOUNDARY = re.compile(r'[.!?;]["”’\')\]»]*\s+')
_NUMERIC_CHAIN = re.compile(r'(?<![\w.])\d{1,9}(?:\.[ \t]*\d{1,9}){2,}(?!\d)')


def is_sentence_boundary(text, position):
    """Classify punctuation using bounded context, without changing offsets."""
    char = text[position]
    if char != '.':
        return char in '!?;'
    left = text[max(0, position-40):position+1]
    # Ellipses and abbreviations are not proof of an independent assertion.
    if (position and text[position-1] == '.') or text[position+1:position+2] == '.':
        return False
    if _ABBREVIATION.search(left):
        return False
    # Preserve a leading list marker and spaced numeric/date/version components.
    if re.search(r'(?:^|\n)[ \t]*\d{1,6}\.$', left):
        return False
    if position and text[position-1].isdigit():
        base = max(0, position-40)
        if any(m.start() <= position-base < m.end()
               for m in _NUMERIC_CHAIN.finditer(text[base:position+41])):
            return False
        if (re.search(r'\b(?:version|ver|v)\s*\d+\.$', left, re.I)
                and re.match(r'[ \t]*\d', text[position+1:position+18])):
            return False
    return True


def sentence_boundaries(text, *, clauses=False):
    for match in _BOUNDARY.finditer(text):
        if (clauses or text[match.start()] != ';') and is_sentence_boundary(text, match.start()):
            yield match


def ends_sentence(text):
    match = re.search(r'[.!?]["”’\')\]»]*$', text)
    return bool(match and is_sentence_boundary(text, match.start()))


def sentences(text):
    """Split sentence starts including dates, but preserve abbreviations/decimals."""
    start = 0
    for match in sentence_boundaries(text):
        if not re.match(r'["“‘\'(]*[^\W_]', text[match.end():match.end()+16]):
            continue
        yield text[start:match.end()].strip()
        start = match.end()
    if text[start:].strip():
        yield text[start:].strip()


def semantic_lines(text):
    """Join probable soft PDF wraps with spaces, preserving character offsets.

    Blank lines, bullets, table delimiters, label rows, titles and sentence ends
    remain boundaries. This is a semantic view only, never a rewritten quote.
    """
    text = str(text or '')
    chars = list(text)
    previous = -1
    for match in re.finditer(r'\n', text):
        p = match.start()
        following = text.find('\n', p+1)
        left = text[previous+1:p].strip()
        right = text[p+1:following if following >= 0 else len(text)].strip()
        previous = p
        if not left or not right or ends_sentence(left):
            continue
        if re.match(r'(?:[>•\x07*+]|-\s|\d+[.)]\s)', right):
            continue
        if any(c in left + right for c in ('\t', '|')) or ':' in right or left.endswith(':'):
            continue
        if re.search(r'\S {3,}\S', left + right):
            continue
        if left.isupper() or right.isupper():
            continue
        # Stacked table/list subjects are not prose continuations (e.g.
        # "insurance\nparking\nis mandatory"). A short lower-case line alone
        # is insufficient evidence of a soft wrap.
        connectors = {'is','are','was','were','be','been','and','or','of','the','a','an',
                      'from','either','to','for','in','with','ve','ile','bir','de','et','est'}
        if (len(right.split()) == 1 and right.lower() not in connectors
                and left.split()[-1].lower() not in connectors and not left.endswith(',')):
            continue
        # Lower-case continuation is the strong signal; digits may continue an
        # open parenthesis, but must not merge independent amount rows.
        if right[:1].islower() or (left.endswith('(') and right[:1].isdigit()):
            chars[p] = ' '
    return ''.join(chars)
