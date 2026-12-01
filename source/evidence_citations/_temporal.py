"""Inclusive-day interval union and overlap, independent of record order."""
from datetime import date


def evidence_window(claim, source, as_of=None):
    if as_of:
        return (as_of, as_of)
    if claim.valid_from and claim.valid_to:
        left = max(claim.valid_from, source.valid_from or claim.valid_from)
        right = min(claim.valid_to, source.valid_to or claim.valid_to)
        return (left, right) if left <= right else ()
    return None


def overlaps(left, right):
    return left is None or right is None or max(left[0],right[0]) <= min(left[1],right[1])


def covers(claim, windows, as_of=None):
    if not windows: return False
    if as_of or not (claim.valid_from and claim.valid_to): return True
    cursor = date.fromisoformat(claim.valid_from).toordinal()
    target = date.fromisoformat(claim.valid_to).toordinal()
    for left,right in sorted(windows):
        start,end = date.fromisoformat(left).toordinal(), date.fromisoformat(right).toordinal()
        if start > cursor: return False
        cursor = max(cursor,end+1)
        if cursor > target: return True
    return False
