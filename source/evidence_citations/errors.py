"""Public errors; no web-provider or application imports."""


class CitationError(Exception):
    """Base class for citation package errors."""


class InvalidInput(CitationError, ValueError):
    """An input violates the documented protocol."""


class MissingPDFDependency(CitationError, ImportError):
    """The optional PyMuPDF dependency is not installed."""


class VerificationCancelled(CitationError, RuntimeError):
    """Cancellation preserves the existing engine's code/message convention."""

    def __init__(self, code="cancelled", message="Verification cancelled."):
        super().__init__(message)
        self.code = self.kod = code

    def __reduce__(self):
        return type(self), (self.code, str(self))


class VerificationTimeout(VerificationCancelled, TimeoutError):
    """A cooperative deadline expired; no partial result is published."""
    def __init__(self):
        super().__init__("deadline_exceeded", "Verification deadline exceeded.")

    def __reduce__(self):
        return type(self), ()


class CapacityExceeded(CitationError):
    """Admission was rejected before the request or PDF job was queued."""
    code = "capacity_exceeded"
