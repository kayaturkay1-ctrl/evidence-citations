"""Public application boundary for text preparation and PDF presentation.

These adapters do not install or clone legacy verifier functions in a host app.
Evidence acceptance is available exclusively through CitationEngine.
"""
from . import _legacy
from ._runtime import PDF_LOCK
from .protocol import clean_answer, generation_instructions
from .models import Source, Segment


def clean_display(text, web_used=False, parents=(), title='', *, akis=False):
    return clean_answer(text, streaming=akis)


def collect_sources(raw, parent_ids, passages, metadata, title, response=None, baglam=False):
    """Collect supplied retrieval data and real web annotations, without judging it."""
    rows = _legacy.runtime_kaynaklar('', parent_ids, passages, metadata, title, response, baglam=True)
    for row in rows:
        if row['kind'] == 'pdf':
            details = metadata.get(row['parent_id'], {})
            row.update(document_id=details.get('document_id'),
                       title=details.get('title') or title,
                       role='retrieved')
    return rows


def source_from_mapping(row, document_id):
    identity = row.get('document_id') or document_id
    return Source(id=row.get('source_id') or f"pdf:{identity}:{row['parent_id']}",
        parent_id=row['parent_id'], passage=row.get('passage',''), document_id=identity,
        title=row.get('title',''), segments=tuple(Segment(**s) for s in row.get('segments',[])),
        scope=row.get('scope', {}), facts=row.get('facts', ()), tables=row.get('tables', ()))


def inline_instructions():
    return generation_instructions(protocol='inline')


def completed_answer(raw, response):
    """Reconcile a completed response with its streamed prefix, without API calls.

    Only assistant output is eligible. A divergent snapshot is reported and is
    never spliced into the streamed answer or used to invent citation metadata.
    """
    def get(obj, name, default=None):
        return obj.get(name, default) if isinstance(obj, dict) else getattr(obj, name, default)
    final = get(response, 'output_text', '')
    if not isinstance(final, str) or not final:
        parts = []
        for item in get(response, 'output', ()) or ():
            if get(item, 'type') != 'message' or get(item, 'role') != 'assistant':
                continue
            for content in get(item, 'content', ()) or ():
                value = get(content, 'text') if get(content, 'type') == 'output_text' else None
                if isinstance(value, str):
                    parts.append(value)
        final = ''.join(parts)
    use_final = bool(final and len(final) <= 500_000 and (not raw.strip() or final.startswith(raw)))
    diagnostics = dict(stream_chars=len(raw), snapshot_chars=len(final),
                       used_snapshot=use_final and final != raw,
                       snapshot_mismatch=bool(final and raw.strip() and not final.startswith(raw)))
    return (final if use_final else raw), diagnostics


def prepare_start(sources, cancel=None):
    return _legacy.citation_prepare_start(sources, cancel)


prepare_feed = _legacy.citation_prepare_feed
prepare_stop = _legacy.citation_prepare_stop
prepare_context = _legacy.citation_prepare_context
check_cancel = _legacy.citation_check_cancel
visible_text = _legacy.citation_gorunur_metin
pdf_index = _legacy.citation_pdf_index
pdf_matches = _legacy.citation_pdf_matches
literal_span = _legacy.citation_literal_span
surface_index = _legacy.citation_surface_index
