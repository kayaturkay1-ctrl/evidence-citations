"""Small, offset-preserving projection of the supported Markdown syntax.

Formatting delimiters are zero-width, never invented spaces. This is deliberately
not a general HTML/CommonMark renderer; source/PDF text is not normalized here.
"""
import re

_SKIP = '\u200b'


def projection(text):
    chars = list(text)

    def hide(start, end, *, block=False):
        for index in range(start, end):
            if text[index] not in '\r\n':
                chars[index] = ' ' if block else _SKIP

    offset, fence = 0, None
    for line in text.splitlines(keepends=True):
        match = re.match(r'^ {0,3}(`{3,}|~{3,})', line)
        if match:
            run = match.group(1)
            if fence is None:
                fence = run
            elif run[0] == fence[0] and len(run) >= len(fence):
                fence = None
            hide(offset, offset + len(line), block=True)
        elif fence is not None:
            hide(offset, offset + len(line), block=True)
        offset += len(line)

    active = ''.join(chars)
    for match in re.finditer(r'\[([^\]\n]+)\]\([^\)\n]+\)', active):
        hide(match.start(), match.start(1))
        hide(match.end(1), match.end())
    for pattern in (r'\*\*|__|~~|`+',
                    r'(?m)^\s{0,3}(?:#{1,6}\s+|[-*+]\s+|\d+[.)]\s+)'):
        for match in re.finditer(pattern, active):
            hide(match.start(), match.end())
    # Only paired emphasis, never an identifier underscore or a numeric operator.
    for pattern in (r'(?<![\\*])\*(?![\s*])([^*\n]*?\S)\*(?!\*)',
                    r'(?<![\w\\_])_(?![\s_])([^_\n]*?\S)_(?!\w)'):
        for match in re.finditer(pattern, active):
            hide(match.start(), match.start(1))
            hide(match.end(1), match.end())
    for match in re.finditer(r'<[^>]+>', active):
        hide(match.start(), match.end(), block=True)
    return ''.join(chars)


def visible_text(text):
    return projection(text).replace(_SKIP, '')
