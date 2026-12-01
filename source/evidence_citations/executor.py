"""A caller-owned process pool with shared admission across engine instances."""
from concurrent.futures import ProcessPoolExecutor
import multiprocessing
import threading
from .errors import CapacityExceeded, InvalidInput


class SharedPDFExecutor(ProcessPoolExecutor):
    """Bound all pending/running jobs submitted through this shared executor.

    Engine-local limits still apply. A running job keeps its shared slot after
    caller cancellation until its future completes. No PDF objects cross IPC.
    """
    def __init__(self, *, max_workers=2, max_pending=32):
        if type(max_workers) is not int or max_workers<1:
            raise InvalidInput('max_workers must be a positive integer')
        if type(max_pending) is not int or not 1<=max_pending<=4096:
            raise InvalidInput('max_pending must be between 1 and 4096')
        self._slots=threading.BoundedSemaphore(max_pending)
        self._metrics_lock=threading.Lock()
        self._pending=0
        self.max_pending=max_pending
        super().__init__(max_workers=max_workers,mp_context=multiprocessing.get_context('spawn'))

    @property
    def pending_jobs(self):
        with self._metrics_lock: return self._pending

    def _release(self, future=None):
        with self._metrics_lock: self._pending-=1
        self._slots.release()

    def submit(self, fn, /, *args, **kwargs):
        if not self._slots.acquire(blocking=False):
            raise CapacityExceeded('Shared PDF executor capacity exceeded')
        with self._metrics_lock: self._pending+=1
        try:
            future=super().submit(fn,*args,**kwargs)
        except BaseException:
            self._release()
            raise
        future.add_done_callback(self._release)
        return future
