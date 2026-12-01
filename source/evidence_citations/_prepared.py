"""Request-local immutable text indexes, shared by records from the same source."""
from dataclasses import dataclass


@dataclass(frozen=True)
class PreparedAnswer:
    surface: str
    tables: tuple


class PreparedRequest:
    def __init__(self, core, answer, *, literal=False):
        self.core = core
        self.answer = PreparedAnswer(
            core["citation_surface_index"](answer if literal else core["citation_gorunur_metin"](answer))[0],
            () if literal else tuple(tuple(cells) for line in answer.splitlines()
                                     if (cells := core["citation_table_cells"](line))))
        self.sources = {}
        self._answer_matches, self._source_matches = {}, {}
        self.match_hits = {"answer":0,"source":0}
        self._retained_positions = 0

    def _remember(self, cache, key, positions):
        if len(positions) <= 4096 and self._retained_positions + len(positions) <= 16384:
            cache[key] = positions
            self._retained_positions += len(positions)
        return positions

    def answer_matches(self,claim):
        if claim in self._answer_matches:
            self.match_hits['answer']+=1
            return self._answer_matches[claim]
        return self._remember(self._answer_matches,claim,
            self.core['citation_surface_occurrences'](self.answer.surface,claim))

    def source_matches(self,source,page,quote,context):
        key=(source.id,page,quote,context)
        if key in self._source_matches:
            self.match_hits['source']+=1
            return self._source_matches[key]
        surface=self.source(source,page)
        scopes=self.core['citation_surface_occurrences'](surface,context)
        positions=self.core['citation_surface_occurrences'](surface,quote)
        return self._remember(self._source_matches,key,contained_ranges(positions,scopes))

    def source(self, source, page=None):
        key = (source.id, page)
        if key not in self.sources:
            segments = source.segments
            if page is not None:
                segments = tuple(s for s in segments if s.page == page)
            text = "\n".join(s.text for s in segments) if segments else source.passage
            self.sources[key] = self.core["citation_surface_index"](text)[0]
        return self.sources[key]


def contained_ranges(positions, scopes):
    """Linear sweep of sorted intervals; avoid a quote x context nested scan."""
    scopes = iter(scopes)
    current = next(scopes, None)
    furthest = -1
    result = []
    for start, end in positions:
        while current is not None and current[0] <= start:
            furthest = max(furthest, current[1])
            current = next(scopes, None)
        if end <= furthest:
            result.append((start, end))
    return result
