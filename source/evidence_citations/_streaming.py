"""Incremental visible patches, with canonical final reconciliation.

Completed, balanced blocks are cleaned once. The unfinished block is revisable;
ordinary long lines checkpoint at word boundaries. Snapshot clients still pay
for copying their full visible string, but no longer rescan its committed prefix.
"""
from dataclasses import dataclass
import re
from . import _legacy
from .errors import InvalidInput


@dataclass(frozen=True)
class TextPatch:
    """Replace visible text[start:end] with text (Python character offsets)."""
    start: int
    end: int
    text: str

    def apply(self, current):
        if not isinstance(current, str) or not 0 <= self.start <= self.end <= len(current):
            raise InvalidInput("Patch does not apply to this snapshot")
        return current[:self.start] + self.text + current[self.end:]


def _balanced(text):
    fence = None
    parts = []
    for line in text.splitlines(keepends=True):
        match = re.match(r'^ {0,3}(`{3,}|~{3,})', line)
        if match:
            run = match[1]
            if fence is None:
                fence = run
            elif run[0] == fence[0] and len(run) >= len(fence) and not line[match.end():].strip():
                fence = None
            continue
        if fence is None:
            parts.append(line)
    if fence is not None:
        return False
    outside = re.sub(r'(?<!`)(`+)(?!`)[\s\S]*?(?<!`)\1(?!`)|"[^"\n]*"|“[^”\n]*”|‘[^’\n]*’', '', ''.join(parts))
    return '`' not in outside


class IncrementalStreamCleaner:
    """Emit append/replacement patches during streaming and an exact final patch.

    Clients must apply replacements (not concatenate patch.text). Open markup
    can revise the unfinished block. max_chars bounds retained raw input.
    """
    def __init__(self, *, max_chars=500_000):
        if type(max_chars) is not int or max_chars < 1:
            raise InvalidInput("max_chars must be a positive integer")
        self.max_chars = max_chars
        self._chunks = []
        self._size = self._base = self._length = 0
        self._tail = self._shown = self._whitespace = ''
        self._midline = self._blocked = self._finished = False
        self._fence = None
        self._complex_fallback = False

    @property
    def raw(self):
        return ''.join(self._chunks)

    def _clean(self, text, *, streaming=False, complete=False):
        # Ordinary prose needs no protocol/Markdown regex pipeline. Keep all
        # ambiguous control starts on the canonical path, including partial c/i/t.
        if (not re.search(r'[`~\[\]"“”‘’#*_\ue200\ue201\ue202\ufffd\u25a1]', text)
                and 'cite' not in text.casefold()
                and not re.search(r'(?m)^\s*[kKwW]', text)
                and not (streaming and re.search(r'(?<!\S)c(?:i(?:t(?:e\??)?)?)?\s*$', text, re.I))):
            return text if complete else text.rstrip()
        # A checkpoint inside a long line must not turn an interior word into
        # a source-heading at the beginning of a new logical line.
        prefix = 'x ' if self._midline else ''
        value = _legacy.kaynak_notunu_duzelt(prefix + text + ('X' if complete else ''), False, (), '', akis=streaming)
        if prefix and value.startswith(prefix):
            value = value[len(prefix):]
        elif prefix and value == prefix.rstrip():
            value = ''
        if complete and value.endswith('X'):
            value = value[:-1]
        return value

    def feed(self, delta):
        if self._finished:
            raise InvalidInput("Stream already finalized")
        if not isinstance(delta, str) or self._size + len(delta) > self.max_chars:
            raise InvalidInput("Invalid delta or stream size limit exceeded")
        if not delta:
            return TextPatch(self._length, self._length, '')
        self._chunks.append(delta)
        self._size += len(delta)
        if self._complex_fallback:
            value = _legacy.kaynak_notunu_duzelt(self.raw, False, (), '', akis=True)
            patch = TextPatch(0, self._length, value)
            self._length = len(value)
            return patch
        if self._blocked:
            return TextPatch(self._length, self._length, '')
        start, previous, emitted = self._base, self._shown, []
        self._tail += delta

        def commit(value):
            value = self._whitespace + value
            body = value.rstrip()
            self._whitespace = value[len(body):]
            self._base += len(body)
            emitted.append(body)

        while self._tail:
            if self._fence is not None:
                boundary = self._tail.find('\n') + 1
                if not boundary:
                    break
                line = self._tail[:boundary]
                closing = re.match(r'^ {0,3}(`{3,}|~{3,})', line)
                if closing and closing[1][0] == self._fence[0] and len(closing[1]) >= len(self._fence):
                    if line[closing.end():].strip():
                        # Legacy display and protocol masking disagree for an
                        # invalid closing fence with trailing text. Preserve
                        # exact compatibility via the canonical fallback.
                        self._complex_fallback = True
                        value = _legacy.kaynak_notunu_duzelt(self.raw, False, (), '', akis=True)
                        patch = TextPatch(0, self._length, value)
                        self._length = len(value)
                        return patch
                    self._fence = None
                commit(line)
                self._tail = self._tail[boundary:]
                continue
            opening = re.match(r'^ {0,3}(`{3,}|~{3,})', self._tail) if not self._midline else None
            first_end = self._tail.find('\n') + 1
            if opening and first_end:
                self._fence = opening[1]
                commit(self._tail[:first_end])
                self._tail = self._tail[first_end:]
                continue
            boundary = self._tail.rfind('\n') + 1
            if not boundary:
                break
            block = self._tail[:boundary]
            if not _balanced(block):
                fence = re.search(r'(?m)^ {0,3}(?:`{3,}|~{3,})', block)
                if fence and fence.start() and _balanced(block[:fence.start()]):
                    boundary = fence.start()
                    block = block[:boundary]
                else:
                    break
            masked = _legacy.citation_protocol_mask(block)
            parents = list(re.finditer(r'\[\[PDF_PARENTS:[\s\S]*?(?:\]\]|$)', masked))
            if '[[PDF_CITATIONS:' in masked:
                commit(self._clean(block))
                self._tail, self._blocked = '', True
            elif not parents or all(m.group().endswith(']]') for m in parents):
                commit(self._clean(block, complete=True))
                self._tail = self._tail[boundary:]
                self._midline = False
            else:
                break
        # Keep a generous lexical tail for split control words. Quotes, code,
        # internal notes and potential source headings stay fully revisable.
        if (self._fence is None and len(self._tail) > 1024 and '\n' not in self._tail
                and not re.search(r'[\[\]`~"“”‘’\ue200\ue201\ue202\ufffd\u25a1]', self._tail)
                and 'cite' not in self._tail.casefold()
                and (self._midline or not re.match(r'^[\s#*_]*(?:kaynak|web)\b', self._tail, re.I))):
            cut = self._tail.rfind(' ', 0, len(self._tail)-128)
            if cut > 0 and self._tail[:cut].strip():
                commit(self._clean(self._tail[:cut+1], complete=True))
                self._tail = self._tail[cut+1:]
                self._midline = True
        rendered = (self._tail.rstrip() if self._fence is not None else self._clean(self._tail, streaming=True)) if self._tail else ''
        self._shown = (self._whitespace + rendered).rstrip() if rendered else ''
        current = ''.join(emitted) + self._shown
        common = 0
        for left, right in zip(previous, current):
            if left != right:
                break
            common += 1
        patch = TextPatch(start + common, self._length, current[common:])
        self._length = self._base + len(self._shown)
        return patch

    def finish(self):
        self._finished = True
        final = _legacy.kaynak_notunu_duzelt(self.raw, False, (), '')
        patch = TextPatch(0, self._length, final)
        self._length = len(final)
        return patch
