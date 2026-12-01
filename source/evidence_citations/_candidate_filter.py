"""Cheap, conservative screening shared by live preparation and final fallback."""
import re
from ._field_prose import field_claim


def _parts(core, unit):
    """Conservative clause proposals, never free-form semantic atomization."""
    parts = [p.strip() for p in re.split(r';|(?<!\d),(?!\d)|\b(?:ve|and|et|olup)\b', unit)]
    typed = lambda p: bool(core['citation_fields'](p) or core['citation_date_values'](p)
                          or core['citation_quantity_facts'](p))
    return parts if len(parts) > 1 and sum(typed(p) for p in parts) > 1 else [unit]


def queries(core, unit, prepared=None):
    # A supported period adjunct is not an independent numeric claim. Keep
    # fully parsed statements intact for money/year/compound fallback.
    parts = [unit] if statement_key(unit, prepared) is not None else _parts(core, unit)
    clause = field_claim(unit, allow_prefix=True)
    if clause and clause['start']:
        parts = list(dict.fromkeys([clause['span'], *parts]))
    for part in parts:
        needle = core['citation_surface_index'](part)[0]
        clause = field_claim(part)
        fields = ({clause['kind']} if clause else core['citation_fields'](part.split(':', 1)[0]) if ':' in part else set())
        yield part, needle, fields


def candidate_view(core, prepared, candidate):
    text = candidate['text']
    return (core['citation_cached'](prepared, ('fallback_surface', text),
                lambda: core['citation_surface_index'](text)[0]),
            core['citation_cached'](prepared, ('fallback_fields', text),
                lambda: core['citation_fields'](text)))


_UNPARSED = object()


def statement_key(text, prepared=None):
    from ._controlled import parse_statement
    from ._legacy import citation_cached
    return citation_cached(prepared, ('controlled-statement', text), lambda: parse_statement(text))


def may_support(needle, fields, surface, source_fields, *, prepared=None, statement=_UNPARSED):
    if (needle and needle in surface) or (fields and fields.issubset(source_fields)):
        return True
    # Parse a claim once before enumerating its candidate pool. None is a
    # cached abstention, distinct from a caller that has not parsed it yet.
    if statement is _UNPARSED:
        statement = statement_key(needle, prepared)
    if statement is None:
        return False
    return statement == statement_key(surface, prepared)
