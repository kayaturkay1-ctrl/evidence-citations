"""Bounded process-local LRU of plain glyph indexes; never retain PDF handles.

The namespace isolates engine instances, including callers sharing a process
pool. All operations run under the process-local PDF_LOCK. The smallest active
job budget applies to total retained data; no namespace gets an unbounded cache.
"""
from collections import OrderedDict
import sys

_CACHE = OrderedDict()
_BYTES = 0
MAX_CACHE_BYTES = 64 * 1024 * 1024


def _size(value, seen=None):
    seen = set() if seen is None else seen
    ident = id(value)
    if ident in seen:
        return 0
    seen.add(ident)
    total = sys.getsizeof(value)
    if isinstance(value, (tuple, list)):
        total += sum(_size(item, seen) for item in value)
    if hasattr(value, 'views'):
        total += _size(value.views, seen)
    if hasattr(value, 'line_bounds'):
        total += _size(value.line_bounds, seen)
    return total


class PageIndexes(dict):
    def __init__(self, prefix, budget):
        super().__init__()
        self.prefix, self.budget = prefix, budget
        self.hits = self.misses = 0
        self._trim(budget)

    @staticmethod
    def _trim(budget):
        global _BYTES
        while _CACHE and _BYTES > budget:
            _, (_, size) = _CACHE.popitem(last=False)
            _BYTES -= size

    def __contains__(self, page):
        if dict.__contains__(self, page):
            return True
        key = self.prefix + (page,)
        if self.budget and key in _CACHE:
            value, _ = _CACHE[key]
            _CACHE.move_to_end(key)
            dict.__setitem__(self, page, value)
            self.hits += 1
            return True
        self.misses += 1
        return False

    def __setitem__(self, page, value):
        global _BYTES
        dict.__setitem__(self, page, value)
        if not self.budget:
            return
        key = self.prefix + (page,)
        size = _size(value) + _size(key)
        if size > self.budget:
            return
        previous = _CACHE.pop(key, None)
        if previous:
            _BYTES -= previous[1]
        self._trim(self.budget - size)
        _CACHE[key] = (value, size)
        _BYTES += size

    def metrics(self):
        return {"page_cache_hits": self.hits, "page_cache_misses": self.misses,
                "page_cache_bytes": _BYTES, "page_cache_entries": len(_CACHE)}
