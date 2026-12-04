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


def gpu_sample(root, proc=Path('/proc')):
    """Keep per-DRM-client counters; do not sum memory across shared clients or with PSS."""
    clients = {}
    unreadable = 0
    unidentifiable = 0
    for pid in sorted(descendants(root, proc)):
        try:
            entries = list((proc / str(pid) / 'fdinfo').iterdir())
        except OSError:
            unreadable += 1
            continue
        for entry in sorted(entries):
            try:
                raw = entry.read_text()
            except OSError:
                unreadable += 1
                continue
            drm = {}
            for line in raw.splitlines():
                key, sep, value = line.partition(':')
                if sep and key.startswith('drm-'):
                    drm[key] = value.strip()
            if not drm:
                continue
            if not drm.get('drm-driver') or not drm.get('drm-client-id', '').isdigit():
                unidentifiable += 1
                continue
            # drm-client-id is unique globally, or within drm-pdev when present.
            key = (drm['drm-driver'], drm.get('drm-pdev', ''), drm['drm-client-id'])
            record = clients.setdefault(key, {'driver': key[0], 'device': key[1],
                                              'client_id': key[2], 'owners': [], 'counters': {}})
            record['owners'].append({'pid': pid, 'fd': entry.name})
            # Readings from duplicate descriptors may differ slightly in time.
            # Keep the most recently read record, rather than adding duplicate counters.
            record['counters'] = {k: v for k, v in drm.items()
                                  if k not in ('drm-driver', 'drm-pdev', 'drm-client-id')}
    pressure = {}
    for resource in ('cpu', 'memory', 'io'):
        try:
            pressure[resource] = (proc / 'pressure' / resource).read_text().strip()
        except OSError:
            pressure[resource] = None
    return {'clients': list(clients.values()), 'unreadable': unreadable,
            'unidentifiable': unidentifiable, 'system_pressure': pressure}


def frame_stats(values):
    if not values or any(not math.isfinite(x) or x <= 0 for x in values):
        raise ValueError('frame durations must be positive finite milliseconds')
    n = len(values)
    slowest = sorted(values, reverse=True)[:math.ceil(n * .01)]
    return dict(frames=n, mean_fps=1000 / statistics.mean(values),
                low_1pct_fps=1000 / statistics.mean(slowest),
                worst_ms=max(values), over_200ms=sum(x > 200 for x in values))


def present_stats(path, first, last):
    """Analyse an explicitly selected contiguous renderer frame range.

    These are native queue-present return intervals, not scanout timestamps.
    Reject gaps: missing samples may hide failed presents or frame generation.
    """
    if first < 0 or last < first:
        raise ValueError('invalid inclusive frame range')
    values = []
    peak_used = 0
    capacity = None
    overflow_start = overflow_end = None
    expected = first
    with path.open(newline='') as f:
        for row in csv.DictReader(f):
            frame = int(row['frame'])
            if frame < first:
                continue
            if frame > last:
                break
            if frame != expected:
                raise ValueError(f'non-contiguous native frame range: expected {expected}, got {frame}')
            expected += 1
            values.append(float(row['interval_ms']))
            used = int(row['ring_used_bytes'])
            cap = int(row['ring_capacity_bytes'])
            overflow = int(row['ring_overflows'])
            if not 0 <= used <= cap or cap <= 0 or overflow < 0:
                raise ValueError('invalid upload-ring counters')
            if capacity is None:
                capacity = cap
                overflow_start = overflow
            if capacity != cap or (overflow_end is not None and overflow < overflow_end):
                raise ValueError('upload-ring counters changed or reset during range')
            peak_used = max(peak_used, used)
            overflow_end = overflow
    if expected != last + 1:
        raise ValueError(f'incomplete native frame range: ended before {last}')
    return dict(**frame_stats(values), first_frame=first, last_frame=last,
                peak_ring_used_bytes=peak_used, ring_capacity_bytes=capacity,
                ring_overflows_at_first_frame=overflow_start,
                additional_ring_overflows=overflow_end - overflow_start)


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
    present = sub.add_parser('present', help='analyse contiguous native present CSV frame range')
    present.add_argument('input', type=Path)
    present.add_argument('--first', type=int, required=True)
    present.add_argument('--last', type=int, required=True)
    gpu = sub.add_parser('gpu', help='sample per-client Linux DRM fdinfo and system PSI as JSONL')
    gpu.add_argument('pid', type=int)
    gpu.add_argument('output', type=Path)
    gpu.add_argument('--seconds', type=float, default=180)
    gpu.add_argument('--interval', type=float, default=1)
    args = parser.parse_args()
    if args.mode == 'present':
        try:
            print(json.dumps(present_stats(args.input, args.first, args.last), indent=2))
        except (OSError, ValueError, KeyError) as exc:
            parser.exit(1, f'{exc}\n')
        return
    if args.mode == 'frames':
        print(json.dumps(frame_stats([float(x) for x in args.input.read_text().splitlines() if x.strip()]), indent=2))
        return
    if args.pid <= 0 or not all(math.isfinite(x) and x > 0 for x in (args.seconds, args.interval)):
        parser.error('positive PID, interval and duration required')
    if args.mode == 'gpu':
        start = time.monotonic()
        samples = 0
        with args.output.open('x') as f:
            while Path(f'/proc/{args.pid}').exists() and time.monotonic() - start < args.seconds:
                row = dict(elapsed_s=round(time.monotonic() - start, 3), **gpu_sample(args.pid))
                f.write(json.dumps(row) + '\n')
                f.flush()
                samples += 1
                time.sleep(args.interval)
        if not samples:
            parser.exit(1, 'no GPU samples collected\n')
        return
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
