"""Lazy PDF dependency and one process-wide lock for our PyMuPDF calls."""
import importlib
import threading

from .errors import MissingPDFDependency


PDF_LOCK = threading.RLock()


class _LazyPDF:
    def __getattr__(self, name):
        try:
            module = importlib.import_module("pymupdf")
        except ImportError as exc:
            raise MissingPDFDependency(
                "PDF verification requires PyMuPDF. Install evidence-citations[pdf]."
            ) from exc
        return getattr(module, name)


fitz = _LazyPDF()
