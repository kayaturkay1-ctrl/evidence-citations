"""Independent verifier with explicit source authorization and per-instance state."""
from collections import defaultdict, OrderedDict
from concurrent.futures import ProcessPoolExecutor, TimeoutError
import multiprocessing
import hashlib
import json
import os
from pathlib import Path
import threading
import uuid
import time
import asyncio
from dataclasses import asdict
from copy import deepcopy

from . import _legacy
from ._runtime import PDF_LOCK, fitz
from ._pdf_worker import verify_pdf_job
from ._context import POLICY_VERSION as CONTEXT_POLICY, text_context_check
from ._controlled import POLICY as CONTROLLED_POLICY
from .limits import MAX_SOURCE_TEXT_CHARS
from .compat import bind_namespace
from .errors import InvalidInput, CapacityExceeded, VerificationCancelled
from ._control import RequestControl, controlled_lock
from ._prepared import PreparedRequest, contained_ranges
from ._page_cache import MAX_CACHE_BYTES
from .models import AuditEntry, CitationRecord, CoverageUnit, Document, DocumentFingerprint, Source, VerificationResult
from .protocol import clean_answer, parse_records, _unique_keys

POLICY_VERSION = CONTROLLED_POLICY + '+' + CONTEXT_POLICY


def _digest(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _fingerprint(path):
    stat = os.stat(path)
    return DocumentFingerprint(stat.st_dev, stat.st_ino, stat.st_size,
                               stat.st_mtime_ns, stat.st_ctime_ns)


def _can_cache_hash(fingerprint):
    # POSIX ctime changes even if a writer restores size and mtime. Windows
    # creation time and filesystems without reliable metadata need full hashing.
    return os.name == "posix" and fingerprint.inode != 0 and fingerprint.ctime_ns > 0


class CitationEngine:
    """Verify explicitly supplied evidence; never fetch, rank or generate sources.

    strict: parent text, consistency and a unique physical PDF location required.
    text_only: deterministic text checks, without a PDF renderer or coordinates.

    deterministic alignment requires exact, field or controlled-statement rules to support
    the claim. model_authored is an opt-in compatibility policy for translations
    and paraphrases: it trusts the model's semantic alignment while still checking
    location and explicit value/condition constraints. It is not an entailment model.
    """
    def __init__(self, *, mode="strict", alignment="deterministic",
                 integrity="auto", pdf_workers=0, pdf_executor=None,
                 max_pending=32, pdf_cache_bytes=16 * 1024 * 1024):
        if mode not in ("strict", "text_only"):
            raise InvalidInput("mode must be strict or text_only")
        if alignment not in ("deterministic", "model_authored"):
            raise InvalidInput("alignment must be deterministic or model_authored")
        if mode == "text_only" and alignment != "deterministic":
            raise InvalidInput("text_only requires deterministic alignment")
        if integrity not in ("auto", "sha256"):
            raise InvalidInput("integrity must be auto or sha256")
        if type(pdf_workers) is not int or pdf_workers < 0:
            raise InvalidInput("pdf_workers must be a non-negative integer")
        if pdf_executor is not None and not isinstance(pdf_executor, ProcessPoolExecutor):
            raise InvalidInput("pdf_executor must be a ProcessPoolExecutor")
        if pdf_executor is not None and pdf_workers:
            raise InvalidInput("Use pdf_workers or pdf_executor, not both")
        if type(max_pending) is not int or not 1 <= max_pending <= 4096:
            raise InvalidInput("max_pending must be an integer from 1 to 4096")
        if type(pdf_cache_bytes) is not int or not 0 <= pdf_cache_bytes <= MAX_CACHE_BYTES:
            raise InvalidInput("pdf_cache_bytes must be between 0 and 67108864")
        self._admission = threading.BoundedSemaphore(max_pending)
        self._pdf_admission = threading.BoundedSemaphore(max_pending)
        self._cache_namespace = uuid.uuid4().hex
        self._pdf_cache_bytes = pdf_cache_bytes
        self.mode, self.alignment, self.integrity = mode, alignment, integrity
        self._lock = threading.RLock()
        self._registry = {"lock": self._lock, "documents": {}, "active": None}
        self._documents = {}
        self._locations = OrderedDict()
        self._core = bind_namespace(self._registry)
        self._closed = False
        self._executor_lock = threading.Lock()
        self._pdf_workers = pdf_workers
        self._executor = pdf_executor
        self._owns_executor = pdf_executor is None

    def _ensure_open(self):
        if self._closed:
            raise InvalidInput("CitationEngine is closed")

    def register_pdf(self, path, *, document_id=None, version=None):
        """Register an immutable local PDF. Use a new ID after changing the file."""
        path = str(Path(path).expanduser().resolve())
        if document_id is None:
            document_id = uuid.uuid4().hex
        if not isinstance(document_id, str) or not document_id or len(document_id) > 512:
            raise InvalidInput("document_id must contain 1–512 characters")
        if version is not None and not isinstance(version, str):
            raise InvalidInput("version must be a string or None")
        with self._lock:
            self._ensure_open()
            if document_id in self._documents:
                raise InvalidInput("Document ID already registered; use a new ID for a new version")
        # Hashing and PDF I/O never hold the registry lock.
        before = _fingerprint(path)
        digest = _digest(path)
        with PDF_LOCK:
            with fitz.open(path) as pdf:
                if pdf.needs_pass or not pdf.page_count:
                    raise InvalidInput("PDF is empty or requires a password")
                pages = pdf.page_count
        if before != _fingerprint(path):
            raise InvalidInput("Document changed while registering")
        signature = (path, before.size, before.mtime_ns)
        document = Document(document_id, path, digest, version, pages, signature, before)
        with self._lock:
            self._ensure_open()
            if document_id in self._documents:
                raise InvalidInput("Document ID already registered; use a new ID for a new version")
            self._documents[document_id] = document
            self._registry["documents"][document_id] = {
                "id": document_id, "path": path, "signature": signature,
            }
        return document

    def find_tables(self, document_id, *, pages=None, timeout=None, cancel=None):
        """Locate PyMuPDF table regions in a registered PDF. Pages are one-based.

        With pages omitted the complete document is scanned. Each result gives
        the page, detection method, and normalized rectangle in display space.
        """
        control = RequestControl(cancel, timeout)
        with self._lock:
            self._ensure_open()
            document = self._documents.get(document_id)
        error = self._document_error(document)
        if error:
            raise InvalidInput(error)
        if pages is None:
            selected = range(1,document.pages+1)
        elif type(pages) is int:
            selected = [pages]
        else:
            try:
                selected = list(pages)
            except TypeError as exc:
                raise InvalidInput("pages must be a page number or an iterable of page numbers") from exc
        if any(type(n) is not int or not 1<=n<=document.pages for n in selected):
            raise InvalidInput("Pages must be one-based integers inside the registered PDF")
        results = []
        with controlled_lock(PDF_LOCK,control):
            pdf = fitz.open(document.path)
        try:
            for n in dict.fromkeys(selected):
                with controlled_lock(PDF_LOCK,control):
                    page = pdf[n-1]
                    bounds = page.rect
                    for table in page.find_tables().tables:
                        if table.row_count < 2 or table.col_count < 2:
                            continue
                        rect = fitz.Rect(table.bbox) & bounds
                        if not rect.is_empty:
                            results.append(dict(page=n, method="ruled", region=[
                                rect.x0 / bounds.width, rect.y0 / bounds.height,
                                rect.x1 / bounds.width, rect.y1 / bounds.height,
                            ]))
        finally:
            with PDF_LOCK:
                pdf.close()
        control.check()
        error = self._document_error(document)
        if error:
            raise InvalidInput(error)
        return results

    def remove_document(self, document_id):
        """Forget a registration. In-flight requests retain their snapshot."""
        with self._lock:
            self._registry["documents"].pop(document_id, None)
            for key in [key for key, row in self._locations.items() if row['document_id'] == document_id]:
                self._locations.pop(key, None)
            return self._documents.pop(document_id, None) is not None

    def clear(self):
        with self._lock:
            self._documents.clear()
            self._registry["documents"].clear()
            self._locations.clear()

    def verify_answer(self, raw_answer, *, sources, citations=None, annotations=None,
                      as_of=None, allow_model_alignment=True, fallback=True,
                      cancel=None, timeout=None, preparation=None, source_pool_complete=True, capture_replay=False):
        """Own candidate recovery, physical proof, claim decisions and coverage.

        Only caller-supplied Sources authorize evidence. Model declarations never
        authorize a document. Model paraphrases may be located but remain unknown.
        """
        from .answer import verify_answer
        control = RequestControl(cancel, timeout)
        control.check()
        if not self._admission.acquire(blocking=False):
            raise CapacityExceeded('Verification request capacity exceeded')
        started = time.monotonic()
        try:
            result = verify_answer(self, raw_answer, sources=sources, citations=citations,
                annotations=annotations, as_of=as_of, allow_model_alignment=allow_model_alignment,
                fallback=fallback, cancel=control, preparation=preparation, source_pool_complete=source_pool_complete,
                capture_replay=capture_replay)
            control.check()
            self._remember_locations(result.citations)
            result.diagnostics['elapsed_ms'] = round((time.monotonic()-started)*1000, 3)
            return result
        finally:
            self._admission.release()

    async def averify_answer(self, raw_answer, *, sources, citations=None, annotations=None,
                             as_of=None, allow_model_alignment=True, fallback=True,
                             cancel=None, timeout=None, source_pool_complete=True, capture_replay=False):
        from .answer import verify_answer
        def run(control):
            result = verify_answer(self, raw_answer, sources=sources, citations=citations,
                annotations=annotations, as_of=as_of, allow_model_alignment=allow_model_alignment,
                fallback=fallback, cancel=control, source_pool_complete=source_pool_complete,
                capture_replay=capture_replay)
            control.check()
            self._remember_locations(result.citations)
            return result
        return await self._async_request(run, cancel, timeout)

    def _remember_locations(self, rows):
        with self._lock:
            for row in rows:
                if not row.get('location_verified'):
                    continue
                key = uuid.uuid4().hex
                row['location_id'] = key
                self._locations[key] = {'document_id':row['document_id'],
                    'source_id':row['source_id'], 'parent_id':row['parent_id'],
                    'spans':deepcopy(row.get('spans', []))}
            while len(self._locations) > 2048:
                self._locations.popitem(last=False)

    def location(self, location_id, *, document_id, parent_id, page=None):
        """Return server-owned rectangles only while the registered PDF is intact."""
        import copy
        with self._lock:
            row = self._locations.get(location_id)
            document = self._documents.get(document_id)
            if row is None or row['document_id'] != document_id or row['parent_id'] != parent_id:
                return None
            spans = copy.deepcopy(row['spans'])
        error = self._document_error(document)
        if error:
            raise InvalidInput(error)
        return [s for s in spans if page is None or s['page'] == page]

    def document_status(self, document_id):
        with self._lock:
            document = self._documents.get(document_id)
        return self._document_error(document)

    def close(self, *, wait=True):
        """Stop accepting work and shut down an owned process pool.

        Call after request handlers finish. An external executor remains owned by
        its caller. wait=False does not forcibly terminate running PDF jobs.
        """
        with self._lock:
            self._closed = True
        with self._executor_lock:
            executor, self._executor = self._executor, None
        if executor is not None and self._owns_executor:
            executor.shutdown(wait=wait, cancel_futures=True)

    def __enter__(self):
        with self._lock:
            self._ensure_open()
        return self

    def __exit__(self, *exc):
        self.close()

    def _document_error(self, document):
        if document is None:
            return "document_unavailable"
        try:
            fingerprint = _fingerprint(document.path)
            if fingerprint != document.fingerprint:
                return "document_changed"
            if self.integrity == "sha256" or not _can_cache_hash(fingerprint):
                if _digest(document.path) != document.sha256 or _fingerprint(document.path) != fingerprint:
                    return "document_changed"
        except OSError:
            return "document_unavailable"
        return None

    def _read_registered_page(self, document_id, page, cancel):
        with self._lock:
            document = self._documents.get(document_id)
        cancel.check()
        if self._document_error(document) or page>document.pages:
            return None
        try:
            with controlled_lock(PDF_LOCK, cancel), fitz.open(document.path) as pdf:
                text = pdf[page-1].get_text('text')
        except VerificationCancelled:
            raise
        except (OSError, RuntimeError, ValueError, IndexError):
            return None
        cancel.check()
        return text if self._document_error(document) is None else None

    def _verify_pdf(self, job, prepared):
        # Only pool creation/submission is serialized, never worker execution.
        if not self._pdf_admission.acquire(blocking=False):
            raise CapacityExceeded("PDF job capacity exceeded")
        future = None
        try:
            with self._executor_lock:
                self._ensure_open()
                if self._executor is None and self._pdf_workers:
                    self._executor = ProcessPoolExecutor(
                        max_workers=self._pdf_workers,
                        mp_context=multiprocessing.get_context("spawn"),
                    )
                future = self._executor.submit(verify_pdf_job, job) if self._executor else None
            if future is None:
                return verify_pdf_job(job, prepared.get("cancel"))
            # A timed-out running job retains capacity until it actually finishes.
            future.add_done_callback(lambda _: self._pdf_admission.release())
        finally:
            if future is None:
                self._pdf_admission.release()
        try:
            while True:
                self._core["citation_check_cancel"](prepared)
                try:
                    result = future.result(timeout=0.05)
                    self._core["citation_check_cancel"](prepared)
                    return result
                except TimeoutError:
                    if future.done():
                        return future.result()  # propagate a worker's own TimeoutError
        except BaseException:
            # Queued jobs can be cancelled; an executing process finishes its
            # current job, but its result is never published to this request.
            future.cancel()
            raise

    @staticmethod
    def _sources(sources):
        if not isinstance(sources, (list, tuple)) or len(sources) > 4096:
            raise InvalidInput("sources must be a list of at most 4096 authorized sources")
        result, parent_keys = {}, set()
        total_chars = 0
        for value in sources:
            try:
                source = value if isinstance(value, Source) else Source(**value)
            except TypeError as exc:
                raise InvalidInput("Invalid source fields") from exc
            total_chars += len(source.passage) + len(source.title) + len(source.id) + len(source.document_id or "")
            total_chars += sum(len(segment.text) for segment in source.segments)
            if total_chars > MAX_SOURCE_TEXT_CHARS:
                raise InvalidInput("payload_limit_exceeded: authorized source text exceeds 4000000 characters")
            total_chars += len(json.dumps({"scope": asdict(source.scope),
                "facts": [asdict(f) for f in source.facts], "tables": [asdict(t) for t in source.tables]}, ensure_ascii=False))
            if total_chars > MAX_SOURCE_TEXT_CHARS:
                raise InvalidInput("payload_limit_exceeded: source annotations exceed text budget")
            parent_key = (source.document_id, source.parent_id)
            if source.id in result or parent_key in parent_keys:
                raise InvalidInput("Source IDs and parent IDs within a document must be unique")
            result[source.id] = source
            parent_keys.add(parent_key)
        return result

    def _precheck(self, answer, record, source, request=None, alignment=None, *,
                  literal_quotes=False, support_details=None, prepared=None, defer_membership=False):
        alignment = self.alignment if alignment is None else alignment
        core = self._core
        claim = (record.answer if literal_quotes else core["citation_gorunur_metin"](record.answer)).strip()
        quote = record.quote.strip()
        request = request or PreparedRequest(core, answer)
        normalized = request.answer.surface
        matches = request.answer_matches(claim)
        if not matches or (record.occurrence is not None and record.occurrence > len(matches)):
            return "answer_anchor_missing"
        if record.table_row is None and len(matches) > 1 and record.occurrence is None:
            return "answer_anchor_ambiguous"
        if record.table_row is not None:
            tables = request.answer.tables
            key = [core["citation_surface_index"](cell)[0] for cell in record.table_row]
            rows = [cells for cells in tables if [core["citation_surface_index"](cell)[0] for cell in cells] == key]
            if len(rows) != 1 or core["citation_surface_index"](claim)[0] != key[-1]:
                return "table_row_not_unique"
        if record.supports is not None and core["citation_literal_span"](claim, record.supports) is None:
            return "unsupported_anchor"
        context = record.context or quote
        if core["citation_literal_span"](context, quote) is None:
            return "invalid_context"
        segments = source.segments
        if self.mode == "text_only" and record.page is not None:
            segments = tuple(segment for segment in segments if segment.page == record.page)
            if not segments:
                return "page_metadata_missing"
        surface = request.source(source, record.page if self.mode == "text_only" else None)
        targets = request.source_matches(source,record.page if self.mode == "text_only" else None,quote,context)
        if not targets and not defer_membership:
            return "quote_not_in_parent"
        # PDF mode resolves repetitions against page/context and physical positions.
        if len(targets) > 1 and self.mode == "text_only":
            return "quote_in_parent_ambiguous"
        if self.mode == "strict" and (not source.segments or any(segment.page is None for segment in source.segments)):
            return "page_metadata_missing"
        if literal_quotes:
            # Internal graph proof: establish the quote's location as plain PDF
            # text. Claim semantics are evaluated separately against this quote.
            if core['citation_surface_index'](claim)[0] != core['citation_surface_index'](quote)[0]:
                return 'literal_quote_anchor_mismatch'
            return None
        if alignment == "deterministic":
            target = " | ".join(record.table_row) if record.table_row else record.supports or claim
            from ._multilingual import multilingual_evidence
            translated = None if record.table_row else multilingual_evidence(target, quote)
            if translated:
                if support_details is not None:
                    support_details.update(translated)
                return None
            issue = core["citation_value_issue"](target, quote, prepared)
            if issue:
                return issue
            # A complete identical claim needs no word-count heuristic once the
            # strict path also verifies its parent and unique physical location.
            exact_claim = self.mode == "strict" and (
                core["citation_surface_index"](target)[0] == core["citation_surface_index"](quote)[0])
            if not exact_claim:
                evidence = core["citation_evidence"](target, {"text": quote}, prepared)
                if evidence is None:
                    return "deterministic_support_missing"
                if support_details is not None:
                    support_details.update(evidence.get('support_details', {}))
        return None

    def verify(self, answer, *, sources, citations, cancel=None, timeout=None):
        """Verify one request with bounded admission and a cooperative deadline."""
        control = RequestControl(cancel, timeout)
        control.check()
        if not self._admission.acquire(blocking=False):
            raise CapacityExceeded("Verification request capacity exceeded")
        started = time.monotonic()
        try:
            result = self._verify(answer, sources=sources, citations=citations, cancel=control)
            control.check()
            result.diagnostics["elapsed_ms"] = round((time.monotonic() - started) * 1000, 3)
            return result
        finally:
            self._admission.release()

    async def _async_request(self, run_call, cancel, timeout):
        local = threading.Event()
        outer = RequestControl(cancel, timeout)
        outer.check()
        if not self._admission.acquire(blocking=False):
            raise CapacityExceeded("Verification request capacity exceeded")
        class Combined:
            def is_set(self):
                return local.is_set() or outer.is_set()
        control = RequestControl(Combined(), deadline=outer.deadline)
        state_lock = threading.Lock()
        state = {'started':False, 'released':False}
        def release():
            with state_lock:
                if not state['released']:
                    state['released'] = True
                    self._admission.release()
        def run():
            with state_lock:
                state['started'] = True
            started = time.monotonic()
            try:
                control.check()
                result = run_call(control)
                control.check()
                result.diagnostics["elapsed_ms"] = round((time.monotonic() - started) * 1000, 3)
                return result
            finally:
                release()
        try:
            task = asyncio.create_task(asyncio.to_thread(run))
        except BaseException:
            release()
            raise
        def scheduled_done(done):
            with state_lock:
                if not state['started']:
                    local.set()
                    if not state['released']:
                        state['released'] = True
                        self._admission.release()
        task.add_done_callback(scheduled_done)
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            local.set()
            # Retrieve a detached worker's eventual exception after cancellation.
            task.add_done_callback(lambda done: None if done.cancelled() else done.exception())
            raise

    async def averify(self, answer, *, sources, citations, cancel=None, timeout=None):
        """Async facade with admission before scheduling and cooperative cancellation."""
        return await self._async_request(lambda control: self._verify(
            answer, sources=sources, citations=citations, cancel=control), cancel, timeout)

    async def averify_claims(self, answer, *, sources, citations, claims, links,
                             groups=(), as_of=None, cancel=None, timeout=None):
        """Async claim graph verification with the same admission/cancellation contract."""
        from ._graph import verify_graph
        return await self._async_request(lambda control: verify_graph(self, answer,
            sources=sources, citations=citations, claims=claims, links=links,
            groups=groups, as_of=as_of, cancel=control), cancel, timeout)

    def _verify(self, answer, *, sources, citations, cancel=None, table_checks=None, alignment=None,
                _literal_quotes=False, _physical_queries=None):
        """External/structured API. Only ``sources`` authorizes evidence.

        citations accepts CitationRecord objects, dictionaries or separate JSON.
        Validation errors raise InvalidInput. Evidence failures are audit results.
        A model cannot register a document or authorize a source via its output.
        """
        # High-level answer verification selects its physical-proof policy per
        # request; concurrent callers never mutate the engine configuration.
        alignment = self.alignment if alignment is None else alignment
        # Internal proof text is derived from at most 256 already validated
        # quotes (2400 chars each); it is not an additional user answer/payload.
        answer_limit = 256 * 2401 if _literal_quotes else 500_000
        if not isinstance(answer, str) or len(answer) > answer_limit:
            raise InvalidInput("Answer must be a string of at most 500000 characters")
        if _literal_quotes:
            if (not isinstance(citations, (list, tuple)) or len(citations) > 256
                    or not all(isinstance(row, CitationRecord) and row.record_id for row in citations)):
                raise InvalidInput('Invalid internal quote records')
            records = list(citations)
        else:
            records = parse_records(citations)
        source_map = self._sources(sources)
        visible = answer if _literal_quotes else clean_answer(answer)
        result = VerificationResult(visible, self.mode,
                                    diagnostics={"schema_version": "1", "policy_version": POLICY_VERSION,
                                                 "alignment": alignment, "integrity": self.integrity, "documents": {}})
        with self._lock:
            self._ensure_open()
            documents = {source.document_id: self._documents.get(source.document_id) for source in source_map.values()}
        result.diagnostics["document_fingerprints"] = {
            key: {"sha256": doc.sha256, "version": doc.version} if doc else None
            for key, doc in documents.items() if key is not None}
        prepared = self._core["citation_prepare_context"](cancel)
        request = PreparedRequest(self._core, visible, literal=_literal_quotes)
        grouped = defaultdict(list)
        spatial_membership = set()
        for index, record in enumerate(records):
            self._core["citation_check_cancel"](prepared)
            audit = AuditEntry(index, record.source_id, False, record_id=record.record_id)
            result.audit.append(audit)
            source = source_map.get(record.source_id)
            if source is None:
                audit.reasons.append("source_not_authorized")
                continue
            reason = (self._precheck(visible, record, source, request, alignment, literal_quotes=True)
                      if _literal_quotes else self._precheck(visible, record, source, request, alignment,
                          support_details=audit.support_details, prepared=prepared))
            if reason == "quote_not_in_parent" and _literal_quotes and self.mode == "strict":
                from ._physical_relations import parse_statement
                query = parse_statement((_physical_queries or {}).get(record.record_id, ""))
                if query and query['kind'] == 'table':
                    reason = self._precheck(visible, record, source, request, alignment,
                                           literal_quotes=True, defer_membership=True)
                    if reason is None:
                        spatial_membership.add(record.record_id)
            if reason:
                audit.reasons.append(reason)
                if reason in ("value_or_condition_conflict", "quantity_support_missing", "period_support_missing"):
                    audit.support_verdict, audit.support_basis = "insufficient", "deterministic"
                continue
            if self.mode == "text_only":
                if record.page is not None and record.page not in {s.page for s in source.segments}:
                    audit.reasons.append("page_metadata_missing")
                    continue
                verdict, reason = text_context_check(self._core, record, source, request.source(source, record.page))
                audit.support_verdict, audit.support_basis = verdict, "deterministic+" + POLICY_VERSION
                if reason:
                    audit.reasons.append(reason)
                    continue
                row = record.legacy(source.parent_id)
                row.pop("record_id", None)
                row.update(source_id=source.id, document_id=source.document_id,
                           verified=True, location_verified=False, method="deterministic-text",
                           alignment=alignment, record_ids=[record.record_id],
                           support_verdict=verdict, support_basis=audit.support_basis, accepted=True)
                result.citations.append(row)
                audit.accepted = True
            else:
                grouped[source.document_id].append((index, record, source))
        for document_id, group in grouped.items():
            self._core["citation_check_cancel"](prepared)
            document = documents.get(document_id)
            error = self._document_error(document)
            if error:
                for index, _, _ in group:
                    result.audit[index].reasons.append(error)
                continue
            document_sources = {source.parent_id: source for _, _, source in group}
            linked, diagnostics = self._verify_pdf({
                "answer": visible, "sources": [s.legacy() for s in document_sources.values()],
                "records": [record.legacy(source.parent_id) for _, record, source in group],
                "alignment": alignment,
                "literal_quotes": _literal_quotes,
                "spatial_membership": [r.record_id for _, r, _ in group if r.record_id in spatial_membership],
                "table_checks": table_checks or {},
                "physical_queries": {r.record_id:(_physical_queries or {})[r.record_id]
                                     for _,r,_ in group if r.record_id in (_physical_queries or {})},
                "document": {"id": document.id, "path": document.path, "signature": document.signature,
                             "sha256": document.sha256},
                "deadline": getattr(cancel, "deadline", None),
                "cache_namespace": self._cache_namespace, "cache_bytes": self._pdf_cache_bytes,
            }, prepared)
            error = self._document_error(document)
            if error:
                linked = []
                diagnostics.update(linked=0, integrity_error=error)
            result.diagnostics["documents"][document_id] = diagnostics
            for row in linked:
                source = document_sources[row["parent_id"]]
                row.update(source_id=source.id, document_id=document_id,
                           document_hash=document.sha256, document_version=document.version,
                           alignment=alignment)
            result.citations.extend(linked)
            outcomes = diagnostics.pop("record_outcomes", {})
            for index, record, source in group:
                audit = result.audit[index]
                if error:
                    audit.reasons.append(error)
                    continue
                outcome = outcomes.get(record.record_id)
                if outcome is None:
                    audit.reasons.append("verification_outcome_missing")
                    continue
                audit.accepted = outcome["accepted"]
                audit.location_verified = outcome["location_verified"]
                audit.support_verdict = outcome["support_verdict"]
                audit.support_basis = outcome["support_basis"]
                audit.reasons.extend(outcome["reasons"])
        # Keep rule provenance per record: PDF rows can merge several records.
        semantic = {a.record_id: a.support_details for a in result.audit if a.support_details}
        for audit in result.audit:
            if audit.support_details and audit.support_verdict == 'supports':
                audit.support_basis = 'deterministic+' + POLICY_VERSION
        for row in result.citations:
            details = {rid: semantic[rid] for rid in row.get('record_ids', []) if rid in semantic}
            if details:
                row['support_details'] = details
                if row.get('support_verdict') == 'supports':
                    row['support_basis'] = 'deterministic+' + POLICY_VERSION
        self._core["citation_check_cancel"](prepared)
        result.coverage = [] if _literal_quotes else self._coverage(visible, result.citations, request)
        result.diagnostics.update(records=len(records), linked=len(result.citations),
                                  answer_indexes=1, source_indexes=len(request.sources),
                                  match_cache_hits=dict(request.match_hits))
        return result

    def verify_claims(self, answer, *, sources, citations, claims, links, groups=(),
                      as_of=None, cancel=None, timeout=None):
        """Verify an application-annotated claim graph, including opposing evidence.

        Source facts, scopes and table geometry are trusted application inputs.
        Quotes still require authorization and, in strict mode, physical proof.
        This API does not automatically extract entities, facts or claim graphs.
        """
        from ._graph import verify_graph
        control = RequestControl(cancel, timeout)
        control.check()
        if not self._admission.acquire(blocking=False):
            raise CapacityExceeded("Verification request capacity exceeded")
        started = time.monotonic()
        try:
            result = verify_graph(self, answer, sources=sources, citations=citations,
                claims=claims, links=links, groups=groups, as_of=as_of, cancel=control)
            result.diagnostics["elapsed_ms"] = round((time.monotonic() - started) * 1000, 3)
            return result
        finally:
            self._admission.release()

    def verify_inline(self, raw_answer, *, sources, cancel=None, timeout=None):
        """Read the existing PDF_PARENTS/PDF_CITATIONS protocol from model output.

        Inline parent IDs must be globally unique in this call. Prefer source_id
        records with verify() for multiple documents with overlapping parent IDs.
        """
        if not isinstance(raw_answer, str) or len(raw_answer) > 500_000:
            raise InvalidInput("Raw answer must be a string of at most 500000 characters")
        source_map = self._sources(sources)
        by_parent = {}
        for source in source_map.values():
            if source.parent_id in by_parent:
                raise InvalidInput("Inline protocol requires unique parent IDs across documents")
            by_parent[source.parent_id] = source
        selected = _legacy.runtime_kaynaklar(raw_answer, set(by_parent), {}, {}, "")
        allowed = {row["parent_id"] for row in selected}
        parsed = _legacy.citation_metadata_records(raw_answer)
        # Empty JSON and malformed/truncated JSON must not be silently confused.
        marker = "[[PDF_CITATIONS:"
        position = _legacy.citation_protocol_mask(raw_answer).find(marker)
        if position < 0:
            raise InvalidInput("Inline answer has no complete citation metadata")
        payload = raw_answer[position + len(marker):].lstrip()
        try:
            data, end = json.JSONDecoder(object_pairs_hook=_unique_keys).raw_decode(payload)
        except InvalidInput:
            raise
        except (ValueError, RecursionError) as exc:
            raise InvalidInput("Incomplete inline citation JSON") from exc
        if len(payload) > 250_000 or not payload[end:].lstrip().startswith("]]") or not isinstance(data, dict) or not isinstance(data.get("citations"), list) or len(data["citations"]) > 256 or len(parsed) != len(data["citations"]):
            raise InvalidInput("Invalid inline citation envelope")
        records = []
        for row in parsed:
            row = dict(row)
            parent = row.pop("parent_id", None)
            if type(parent) is not int or parent not in allowed or parent not in by_parent:
                raise InvalidInput("Inline citation references an unauthorized parent")
            if "source_id" in row:
                raise InvalidInput("Inline records use parent_id, not source_id")
            row["source_id"] = by_parent[parent].id
            records.append(row)
        return self.verify(clean_answer(raw_answer), sources=list(source_map.values()), citations=records, cancel=cancel, timeout=timeout)

    def _coverage(self, answer, citations, request):
        result, cursor = [], 0
        for unit in self._core["citation_units"](answer):
            normalized = self._core["citation_normalize"](unit)
            found = next(((i, end) for i, (start, end) in enumerate(request.answer_matches(unit), 1)
                          if start >= cursor), None)
            occurrence = found[0] if found else None
            if found:
                cursor = found[1]
            matches = [row for row in citations if row.get("support_verdict") == "supports" and not row.get("table_row")
                       and found is not None
                       and self._core["citation_normalize"](row["answer"]) == normalized
                       and row.get("occurrence") in (None, occurrence)]
            full = any(not row.get("supports") or self._core["citation_normalize"](row["supports"]) == normalized for row in matches)
            # Do not count a subclaim or an unanalysed table as a fully verified sentence.
            status = "verified" if full else "partially_supported" if matches else "unsupported"
            result.append(CoverageUnit(unit, status, sorted({row["source_id"] for row in matches})))
        return result
