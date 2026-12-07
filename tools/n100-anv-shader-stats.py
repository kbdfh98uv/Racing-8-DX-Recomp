#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Summarize Intel brw shader compiler diagnostics, NOT runtime EU occupancy."""
import argparse
import json
import re
import sys
from collections import defaultdict

# brw_generator.cpp emits two versions of this diagnostic (assembly / debug log).
STAT = re.compile(
    r"\bSIMD(8|16|32) shader:\s*(\d+)\s+(?:instructions|inst)[.,]\s*"
    r"(\d+)\s+loops[.,]\s*(\d+)\s+cycles[.,]\s*"
    r"(\d+):(\d+)\s+spills:fills,\s*(\d+)\s+sends\b"
)
HEADER = re.compile(r"Native code for (.*?) \(src_hash (0x[0-9a-fA-F]+)\) \(sha1 ([0-9a-fA-F]+)\)")
STAGE = re.compile(r"\b(VS|TCS|TES|GS|FS|CS|PS|MS|TS|MESH|TASK)\s+SIMD", re.I)
FIELDS = ("instructions", "loops", "estimated_cycles", "spills", "fills", "sends")

def summarize(lines):
    rows = defaultdict(lambda: {"records": 0, "records_with_spills": 0,
                               **dict.fromkeys(FIELDS, 0)})
    seen = set()
    pending = None
    unmatched = 0
    for line in lines:
        header = HEADER.search(line)
        if header:
            pending = header.groups()
            continue
        match = STAT.search(line)
        if not match:
            if "spills:fills" in line:
                unmatched += 1
            pending = None
            continue
        width, *counts = map(int, match.groups())
        stage = STAGE.search(line)
        if pending:
            shader, src, sha = pending
            key = (shader, src, sha, width)
            pending = None
            if key in seen:
                continue
            seen.add(key)
        else:
            shader = stage.group(1).upper() if stage else "unknown"
        bucket = rows[(shader, width)]
        bucket["records"] += 1
        bucket["records_with_spills"] += int(counts[3] > 0)
        for name, value in zip(FIELDS, counts):
            bucket[name] += value
    return {
        "kind": "static_compiler_diagnostics",
        "unmatched_records": unmatched,
        "identified_variants": len(seen),
        "groups": [{"stage_or_shader": stage, "simd": width, **data}
                   for (stage, width), data in sorted(rows.items())],
        "warning": "Counts describe compiled variants, not execution frequency, "
                   "hardware occupancy, physical register allocation or measured GPU cycles. "
                   "Records without identity cannot be deduplicated."
    }

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", help="Intel compiler stderr log, or - for stdin")
    args = parser.parse_args()
    if args.log == "-":
        result = summarize(sys.stdin)
    else:
        with open(args.log, encoding="utf-8", errors="replace") as stream:
            result = summarize(stream)
    print(json.dumps(result, indent=2))
    return 0 if result["groups"] and not result["unmatched_records"] else 2

if __name__ == "__main__":
    sys.exit(main())
