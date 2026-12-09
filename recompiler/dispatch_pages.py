# SPDX-License-Identifier: GPL-3.0-or-later
"""Bound native run-table searches to a small, immutable PC-page window."""
from bisect import bisect_left, bisect_right

PAGE_SHIFT = 12
PAGE_SIZE = 1 << PAGE_SHIFT


def page_windows(runs, run_bytes):
    """Return (first_page, [(lo, hi), ...]) or None for sparse layouts.

    lo includes the preceding run, which may straddle the page boundary.
    hi is exclusive. The original run bounds still decide membership.
    Cap both the total memory and relative overhead; never span huge holes.
    """
    if len(runs) < 32:
        return None
    starts = [r[0] for r in runs]
    first = starts[0] >> PAGE_SHIFT
    last = (runs[-1][0] + 4 * (runs[-1][2] - 1)) >> PAGE_SHIFT
    pages = last - first + 1
    page_bytes = 4 if len(runs) <= 0xffff else 8
    if pages > 131072 or pages * page_bytes > len(runs) * run_bytes:
        return None
    return first, [(max(0, bisect_right(starts, p << PAGE_SHIFT) - 1),
                    bisect_left(starts, (p + 1) << PAGE_SHIFT))
                   for p in range(first, last + 1)]
