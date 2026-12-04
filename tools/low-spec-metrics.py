#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Linux process-tree memory samples and separate frame-time statistics."""
import argparse
import csv
import json
import math
import os
from pathlib import Path
import statistics
import time


def fields(path):
    result = {}
    for line in path.read_text().splitlines():
        key, sep, value = line.partition(':')
        if sep and value.strip().split() and value.strip().split()[0].isdigit():
            result[key] = int(value.strip().split()[0])
    return result


def descendants(root, proc):
    parents = {}
    for p in proc.iterdir():
        if not p.name.isdigit():
            continue
        try:
            # stat comm may contain spaces and parentheses; the last ')' ends it.
            tail = (p / 'stat').read_text().rsplit(')', 1)[1].split()
            parents.setdefault(int(tail[1]), []).append(int(p.name))
        except (OSError, ValueError, IndexError):
            continue
    todo, seen = [root], set()
    while todo:
        pid = todo.pop()
        if pid in seen:
            continue
        seen.add(pid)
        todo.extend(parents.get(pid, ()))
    return seen


def sample(root, proc=Path('/proc')):
    memory = fields(proc / 'meminfo')
    vm = dict(line.split() for line in (proc / 'vmstat').read_text().splitlines())
    pss = swap_pss = count = missing = 0
    for pid in descendants(root, proc):
        try:
            m = fields(proc / str(pid) / 'smaps_rollup')
            if 'Pss' not in m or 'SwapPss' not in m:
                missing += 1
                continue
            pss += m['Pss']
            swap_pss += m['SwapPss']
            count += 1
        except OSError:
            missing += 1
    return dict(processes=count, missing=missing, pss_kib=pss, swap_pss_kib=swap_pss,
                mem_available_kib=memory['MemAvailable'],
                swap_used_kib=memory['SwapTotal'] - memory['SwapFree'],
                pswpin_pages=int(vm['pswpin']), pswpout_pages=int(vm['pswpout']))


def frame_stats(values):
    if not values or any(not math.isfinite(x) or x <= 0 for x in values):
        raise ValueError('frame durations must be positive finite milliseconds')
    n = len(values)
    slowest = sorted(values, reverse=True)[:math.ceil(n * .01)]
    return dict(frames=n, mean_fps=1000 / statistics.mean(values),
                low_1pct_fps=1000 / statistics.mean(slowest),
                worst_ms=max(values), over_200ms=sum(x > 200 for x in values))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='mode', required=True)
    mem = sub.add_parser('memory', help='sample an existing Linux engine PID and its descendants')
    mem.add_argument('pid', type=int)
    mem.add_argument('output', type=Path)
    mem.add_argument('--seconds', type=float, default=180)
    mem.add_argument('--interval', type=float, default=1)
    frames = sub.add_parser('frames', help='one measured native frame duration in ms per line')
    frames.add_argument('input', type=Path)
    args = parser.parse_args()
    if args.mode == 'frames':
        print(json.dumps(frame_stats([float(x) for x in args.input.read_text().splitlines() if x.strip()]), indent=2))
        return
    if args.pid <= 0 or not all(math.isfinite(x) and x > 0 for x in (args.seconds, args.interval)):
        parser.error('positive PID, interval and duration required')
    start = time.monotonic()
    with args.output.open('x', newline='') as f:
        writer = None
        while Path(f'/proc/{args.pid}').exists() and time.monotonic() - start < args.seconds:
            row = dict(elapsed_s=round(time.monotonic() - start, 3), **sample(args.pid))
            if writer is None:
                writer = csv.DictWriter(f, fieldnames=row)
                writer.writeheader()
            writer.writerow(row)
            f.flush()
            time.sleep(args.interval)
    if writer is None:
        parser.exit(1, 'no samples collected\n')


if __name__ == '__main__':
    main()
