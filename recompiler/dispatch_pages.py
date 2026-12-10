# SPDX-License-Identifier: GPL-3.0-or-later
"""Bound native run-table searches to a small, immutable PC-page window."""
from bisect import bisect_left, bisect_right

PAGE_SHIFT = 12
PAGE_SIZE = 1 << PAGE_SHIFT


def page_windows(runs, run_bytes):
    """Return (first_page, [(lo, hi), ...]) for runs with increasing starts.

    lo includes the preceding run, which may straddle the page boundary.
    hi is exclusive. The original run bounds still decide membership.
    Return None for sparse layouts. Cap both the total memory and relative overhead; never span huge holes.
    """
    n = len(runs)
    if n < 32:
        return None
    first = runs[0][0] >> PAGE_SHIFT
    last = (runs[-1][0] + 4 * (runs[-1][2] - 1)) >> PAGE_SHIFT
    pages = last - first + 1
    page_bytes = 4 if n <= 0xffff else 8
    if pages > 131072 or pages * page_bytes > n * run_bytes:
        return None
    starts = [r[0] for r in runs]
    if n > 32 * pages:
        # With very few pages per run, the existing bisect path is already
        # dominated by collecting starts rather than constructing windows.
        return first, [(max(0, bisect_right(starts, p << PAGE_SHIFT) - 1),
                        bisect_left(starts, (p + 1) << PAGE_SHIFT))
                       for p in range(first, last + 1)]
    windows = []
    cursor = 0
    start = first << PAGE_SHIFT
    for _ in range(pages):
        # The prior upper bound is the current page's lower bound. A run
        # starting exactly here replaces its predecessor.
        lo = cursor
        if cursor and (cursor == n or starts[cursor] != start):
            lo -= 1
        start += PAGE_SIZE
        cursor = bisect_left(starts, start, cursor)
        windows.append((lo, cursor))
    return first, windows
