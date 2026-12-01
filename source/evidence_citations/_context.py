"""Conservative, local context guards. These rules are not general entailment.

Scope is anchored to the located quote, not every negation in a parent. The
physical PDF text is authoritative even if a caller submits a cropped passage.
"""
import re

from . import _legacy
from ._prepared import contained_ranges
from ._pdf_text import select_view, column_context, closed_paragraph
from ._linguistics import sentence_boundaries, ends_sentence


POLICY_VERSION = "context-rules-11-physical-paragraphs"
_ANAPHORIC_TAIL = re.compile(
    r'\s*(?:(?:(?:but|however|yet)[,\s]+)?(?:this|that|the)\s+'
    r'(?:figure|claim|statement|report|assertion)|'
    r'(?:cette|cet|ce)\s+(?:affirmation|d[eé]claration|assertion|chiffre|citation|information))\b', re.I)
_TERMINAL_LINK = re.compile(r'\s+https?://[a-z0-9.-]+(?:/[a-z0-9._/%~/-]*)?\s*', re.I)


def matching_ranges(core, surface, quote, context):
    scopes = core["citation_surface_occurrences"](surface, context or quote)
    return contained_ranges(core["citation_surface_occurrences"](surface, quote), scopes)


def _outside_context(text, start, end):
    # Bound work and stop at sentence/clause boundaries outside the quote.
    left = text[max(0, start - 1200):start]
    boundaries = list(sentence_boundaries(left, clauses=True))
    if boundaries:
        left = left[boundaries[-1].end():]
    # If the located span already includes a real sentence terminator, a new
    # independent sentence is not a suffix of this assertion. Classify the
    # punctuation in the original text, not after stripping it from a claim.
    right = text[end:end + 1200]
    quote_end = text[max(start, end-80):end]
    # French quotation marks can be separated from final punctuation by a space.
    # Apply the typography rule only when the complete quote includes its opener.
    if text[start:end].lstrip().startswith('«'):
        quote_end = re.sub(r'([.!?])[^\S\r\n]+»$', r'\1»', quote_end)
    if ends_sentence(quote_end) and not _ANAPHORIC_TAIL.match(_legacy.citation_fold(right)):
        right = ''
    boundary = next(sentence_boundaries(right), None)
    # The match may stop just before the source's final period. The same
    # immediate anaphoric correction must apply with or without that period.
    if (boundary and not right[:boundary.start()].strip(" \t\r\n\"'’”»).,:;—–-")
            and _ANAPHORIC_TAIL.match(_legacy.citation_fold(right[boundary.end():]))):
        right = right[boundary.end():]
        boundary = next(sentence_boundaries(right), None)
    if boundary:
        right = right[:boundary.start() + 1]
    return _legacy.citation_fold(left), _legacy.citation_fold(right)


def context_guard(text, start, end, *, complete_end=False, table_heading=None, paragraph_end=False):
    prefix, suffix = _outside_context(text, start, end)
    # A complete enrolment instruction can precede the verified menu heading.
    # The instruction governs registration. Preserve any other prefix, including
    # added eligibility, fee or validity conditions, and always check the suffix.
    if table_heading:
        heading = _legacy.citation_fold(table_heading).strip()
        registration = (
            r'if you (?:choose|select) a meal plan, you must '
            r'(?:subscribe to it|register for it) on https?://[a-z0-9.-]+'
            r'(?:/[a-z0-9._/-]*)?'
        )
        if re.fullmatch(registration + r'\s+' + re.escape(heading), prefix.strip()):
            prefix = heading
    suffix = suffix.lstrip(" \t\r\n\"'’”»).,:;—–-")
    refuted_before = (
        r"\b(?:false|incorrect|untrue|wrong)\s*(?:(?:that|claim|statement)\s*)?:?\s*[\"'‘“«]*$"
        r"|\bnot\s+true\s+that\s*[\"'‘“«]*$"
        r"|\bnot\s+the\s+case\s+that\s*[\"'‘“«]*$"
        r"|\bnever\s+(?:been\s+)?true\s+that\s*[\"'‘“«]*$"
        r"|\b(?:myth|misconception)\s+that\s*[\"'‘“«]*$"
        r"|\b(?:myth|misconception)\s*:\s*[\"'‘“«]*$"
        r"|\b(?:yanlis(?:tir)?|dogru degildir|faux|errone)\s*:\s*[\"'‘“«]*$"
    )
    refuted_after = (
        r"^(?:(?:is|was)\s+(?:false|incorrect|untrue|wrong|a myth)\b"
        r"|(?:iddiasi\s+)?(?:yanlistir|dogru degildir)\b"
        r"|est\s+(?:faux|fausse|incorrecte?|erronee?|inexacte?)\b)"
    )
    if (re.search(refuted_before, prefix) or re.search(refuted_after, suffix)
            or re.search(r'^(?:this|that|the)\s+(?:figure|claim|statement|assertion)\s+(?:is|was)\s+(?:false|incorrect|untrue|wrong)\b', suffix)
            or re.search(r'^(?:cette|cet|ce)\s+(?:affirmation|declaration|assertion|chiffre|citation|information)\s+(?:est|etait)\s+(?:faux|fausse|incorrecte?|erronee?|inexacte?)\b', suffix)):
        return "contradicts", "context_refutes_claim"
    # Reported denial and questions do not assert the embedded proposition.
    # Do not infer that a speaker's denial proves the opposite proposition.
    if (re.search(r"\b(?:den(?:y|ies|ied)|disput(?:e|es|ed)|reject(?:s|ed)?)\s+(?:(?:the\s+)?claim\s+)?that\s*[\"'‘“«]*$", prefix)
            or re.search(r"\b(?:is|was|could|can|might)\s+it\s+(?:be\s+)?true\s+that\s*[\"'‘“«]*$", prefix)
            or re.search(r"\b(?:whether|wonder(?:s|ed)?\s+if)\s*[\"'‘“«]*$", prefix)
            or suffix.startswith('?')
            or (end > start and text[start:end].rstrip().endswith('?'))):
        return "unknown", "context_not_asserted"
    # A qualifier outside the quoted claim cannot silently become unconditional.
    scope = (r"\b(?:only\s+(?:for|if|when|after|before|during|until)|if|unless|except|provided\s+that|subject\s+to|"
             r"sadece|yalnizca|eger|kosuluyla|sartiyla|haric|"
             r"uniquement|seulement|sauf|a condition que)\b")
    if re.search(scope, prefix) or re.search(r"^(?:but\s+|however[, ]+)?" + scope, suffix):
        return "insufficient", "context_scope_missing"
    if paragraph_end and re.search(scope+r'|\bonly\s+to\b',suffix):
        return 'insufficient','context_scope_missing'
    unasserted = (r"\b(?:example|hypothetical|allegation|rumou?r|someone\s+(?:claims|says)|"
                  r"old\s+policy|previous\s+policy|historical|"
                  r"ornek|varsayim|eski\s+kural|eski\s+politika|"
                  r"exemple|hypothese|ancienne\s+politique)\s*:\s*[\"'‘“«]*$")
    if re.search(unasserted, prefix):
        return "unknown", "context_not_asserted"
    # These tails qualify this assertion; their presence does not establish
    # the opposite assertion either. Keep denial distinct from contradiction.
    if (re.search(r"\baccording\s+to\b[^.!?;]{0,500}\b(?:forecast|projection|prediction|rumou?r|allegation|hypothesis)\b[^.!?;]*$", prefix)
            or re.search(r"^(?:according\s+to|as\s+(?:stated|reported|predicted)\s+(?:by|in))\b[^.!?;]{0,500}\b(?:forecast|projection|prediction|rumou?r|allegation|hypothesis)\b", suffix)
            or re.search(r"^(?:(?:but|however|although|yet)\s+)?(?:this|that|the)\s+(?:figure|claim|statement|report|assertion)\s+(?:(?:is|was|has\s+been|had\s+been)\s+)?(?:(?:later|subsequently|officially)\s+)?(?:denied|disputed|rejected|retracted|withdrawn)\b", suffix)):
        return "unknown", "context_not_asserted"
    # Literal containment is not entailment. An unparsed continuation of a
    # prose assertion must be retained in the claim or proven by a complete
    # controlled rule. Do not whitelist conjunctions or reporting phrases.
    if paragraph_end and (re.match(r'^(?:this|that|these|those|it|they|ce|cet|cette|cela)\b',suffix)
                          or re.search(r'\b(?:not|false|incorrect|denied|retracted|faux|fausse)\b',suffix)):
        return 'insufficient','context_continuation_unverified'
    if complete_end and not paragraph_end and re.search(r"\w", suffix) and not _TERMINAL_LINK.fullmatch(text[end:]):
        return "insufficient", "context_continuation_unverified"
    return "supports", None


def prose_span(text):
    """Field labels/cells retain their dedicated proof; prose needs a closed tail."""
    return (len(_legacy.citation_normalize(text).split()) >= 4
            and not (':' in text and _legacy.citation_fields(text.split(':', 1)[0])))


def pdf_context_check(core, alignment, table_decisions=None, physical_relations=None):
    def check(entry, spans, indexes):
        proof=(physical_relations or {}).get(entry.get('record_id'))
        if proof and proof['kind']=='annual_financial_cell' and proof.get('reason'):
            return 'insufficient', proof['policy'], proof['reason']
        # These complete assertions describe visible layout. Their anchors have
        # been resolved inside worker-derived regions by the strict resolver.
        if proof and proof['kind']!='table':
            return 'supports', proof['policy'], None
        # This is worker-owned output of physical verification, never a flag
        # accepted from citation JSON. Partial/invalid layouts cannot opt out.
        table = (table_decisions or {}).get(entry.get('record_id'), {})
        closed_cell = (table.get('verified') is True
                       and table.get('method') == 'explicit-cell-layout'
                       and table.get('complete_cell_text') is True)
        decisions = []
        for span in spans:
            surface = select_view(indexes[span["page"]], span.get("text_order"))[0]
            targets = matching_ranges(core, surface, span["quote"], span["context"])
            if len(targets) > 1:
                targets = core.get("_physical_context_ranges", {}).get(location_key(span), targets)
            if len(targets) != 1:
                return "unknown", POLICY_VERSION, "context_location_unresolved"
            paragraph=closed_paragraph(select_view(indexes[span['page']],span.get('text_order')), *targets[0])
            text, start, end = column_context(
                select_view(indexes[span["page"]], span.get("text_order")), *targets[0],
                line_bounds=getattr(indexes[span["page"]], 'line_bounds', None))
            decisions.append(context_guard(text, start, end,
                complete_end=not closed_cell and not entry.get('table_row') and prose_span(text[start:end]),
                table_heading=table.get('column_heading') if closed_cell else None,
                paragraph_end=bool(paragraph)))
        # The decision must not depend on source/page enumeration order.
        for verdict in ("contradicts", "insufficient", "unknown"):
            for value, reason in decisions:
                if value == verdict:
                    return verdict, POLICY_VERSION, reason
        if alignment == "model_authored":
            return "unknown", "model_authored", None
        return "supports", "deterministic+" + POLICY_VERSION, None
    return check


def location_key(span):
    return (span['page'], span['quote'], span['context'],
            tuple(tuple(rect) for rect in span['rects']), span.get('text_order', 'position'))


def remember_physical_context(core, pdf, spans, indexes):
    """Keep context attached to the resolved glyphs when printed text repeats."""
    locations = core.setdefault('_physical_context_ranges', {})
    for span in spans:
        surface, glyphs = select_view(indexes[span['page']], span.get('text_order'))
        targets = matching_ranges(core, surface, span['quote'], span['context'])
        if len(targets) <= 1:
            continue
        selected = []
        for start, end in targets:
            matches = core['citation_pdf_matches'](
                pdf[span['page']-1], span['quote'], '',
                (surface[start:end], glyphs[start:end]))
            if len(matches) == 1 and matches[0]['rects'] == span['rects']:
                selected.append((start, end))
        # All context guards still run on the full physical page, not a crop.
        locations[location_key(span)] = selected


def text_context_check(core, record, source, surface=None):
    segments = source.segments
    if record.page is not None:
        segments = tuple(s for s in segments if s.page == record.page)
    text = "\n".join(s.text for s in segments) if segments else source.passage
    if surface is None:
        surface = core["citation_surface_index"](text)[0]
    targets = matching_ranges(core, surface, record.quote, record.context)
    if len(targets) != 1:
        return "unknown", "context_location_unresolved"
    start, end = targets[0]
    return context_guard(surface, start, end,
                         complete_end=not record.table_row and prose_span(surface[start:end]))
