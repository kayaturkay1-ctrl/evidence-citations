"""Cooperative request deadlines and bounded admission."""
from contextlib import contextmanager
import math
import time
from .errors import InvalidInput, VerificationTimeout, VerificationCancelled


class RequestControl:
    def __init__(self, cancel=None, timeout=None, *, deadline=None):
        if timeout is not None and (isinstance(timeout, bool) or
                not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0):
            raise InvalidInput("timeout must be a finite positive number of seconds")
        if cancel is not None and not callable(getattr(cancel, "is_set", None)):
            raise InvalidInput("cancel must provide is_set()")
        self.cancel = cancel
        self.deadline = deadline if deadline is not None else (time.monotonic() + timeout if timeout else None)

    def is_set(self):
        if self.cancel is not None and self.cancel.is_set():
            return True
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise VerificationTimeout()
        return False

    def check(self):
        if self.is_set():
            raise VerificationCancelled()


@contextmanager
def controlled_lock(lock, cancel):
    while not lock.acquire(timeout=0.05):
        if cancel is not None and cancel.is_set():
            raise VerificationCancelled()
    try:
        if cancel is not None and cancel.is_set():
            raise VerificationCancelled()
        yield
    finally:
        lock.release()
