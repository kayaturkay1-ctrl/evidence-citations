"""Picklable PDF job. Each request owns its namespace, caches and document handle."""
import os
import threading
import time

from ._runtime import PDF_LOCK, fitz
from ._control import RequestControl, controlled_lock
from ._page_cache import PageIndexes
from .compat import bind_namespace
from ._context import pdf_context_check
from ._tables import table_checker
from ._table_layout import layout_quote_resolver
from ._job_cache import install_job_cache
from ._physical_relations import discover, quote_resolver
from .errors import VerificationCancelled


def verify_pdf_job(job, cancel=None):
    document = job["document"]
    cancel = RequestControl(cancel, deadline=job.get("deadline"))
    registry = {"lock": threading.RLock(), "active": None,
                "documents": {document["id"]: document}}
    core = bind_namespace(registry)
    prepared = core["citation_prepare_context"](cancel)
    diagnostics = {"worker_pid": os.getpid()}
    table_decisions = diagnostics.setdefault('table_decisions', {})
    install_job_cache(core,diagnostics)
    outcomes = {}
    started=time.perf_counter()
    # PyMuPDF is not thread safe. Separate processes own independent locks;
    # the default in-process path still serializes only the PDF work.
    with controlled_lock(PDF_LOCK, cancel):
        acquired=time.perf_counter()
        diagnostics["pdf_wait_ms"]=round((acquired-started)*1000,3)
        # Cache identity includes backend/extraction/normalization contracts.
        prefix = (job.get("cache_namespace"), document.get("sha256"),
                  str(fitz.VersionBind), "rawdict-dual-order-no-images", "surface-3")
        budget = job.get("cache_bytes", 0) if all(prefix[:2]) else 0
        indexes = PageIndexes(prefix, budget)
        core["citation_check_cancel"](prepared)
        checks, proposals = job.get('table_checks',{}), {}
        if job.get('physical_queries'):
            try:
                with fitz.open(document['path']) as pdf:
                    checks, proposals = discover(core, job, pdf, cancel)
            except VerificationCancelled:
                raise
            except (ValueError,RuntimeError,TypeError,IndexError) as error:
                # Optional extraction may fail on a malformed/unsupported page;
                # it cannot certify a claim or disable the ordinary verifier.
                diagnostics['physical_relation_error']=type(error).__name__
                checks,proposals=job.get('table_checks',{}),{}
        diagnostics['physical_relations'] = proposals
        check_geometry = table_checker(core, checks, diagnostics)
        linked = core["citation_authored_records"](
            job["answer"], job["sources"], "", document["id"],
            diagnostics, prepared, indexes, include_rects=True,
            records=job["records"], outcomes=outcomes,
            context_check=pdf_context_check(core, job["alignment"], table_decisions, proposals),
            evidence_check=check_geometry,
            quote_resolver=quote_resolver(core,layout_quote_resolver(core,checks),proposals,
                                          job.get('spatial_membership', ())),
            literal_quotes=job.get('literal_quotes', False),
        )
        diagnostics.update(indexes.metrics())
        diagnostics["pdf_ms"]=round((time.perf_counter()-acquired)*1000,3)
    diagnostics["record_outcomes"] = outcomes
    return linked, diagnostics
