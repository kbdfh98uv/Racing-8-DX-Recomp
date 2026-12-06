#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Validate observed runtime coverage, never infer coverage from an export report."""
import argparse
import re
from pathlib import Path


def validate(report: str) -> int:
    start = '=== RECOMP EXECUTION COVERAGE ==='
    end = '=== END RECOMP EXECUTION COVERAGE ==='
    if report.count(start) != 1 or report.count(end) != 1:
        raise ValueError('missing or duplicate execution coverage boundary')
    before, separator, body = report.partition(start)
    body, separator2, after = body.partition(end)
    if not separator or not separator2 or before.strip() or after.strip():
        raise ValueError('unexpected content outside execution coverage report')
    report = body

    def field(label, pattern=r'([0-9]+)', optional=False):
        lines = re.findall(r'^\s*' + re.escape(label) + r'\s*:[ \t]*(.*)$', report, re.M)
        if optional and not lines:
            return None
        if len(lines) != 1:
            raise ValueError('missing or duplicate counter: ' + label)
        match = re.fullmatch(pattern, lines[0].strip())
        if not match:
            raise ValueError('malformed counter: ' + label)
        return match.groups()

    blocks = int(field('static blocks executed')[0])
    if blocks <= 0:
        raise ValueError('no observed native block execution')
    field('SVCs to HLE')
    transitions = field('static -> JIT', r'([0-9]+) \(([0-9]+) lookup miss, ([0-9]+) unimplemented opcode\)')
    if any(int(value) for value in transitions):
        raise ValueError('static execution had lookup misses or unsupported instructions')
    for label in ('JIT -> static', 'unresolved import traps', 'threads killed with no JIT fallback'):
        value = field(label, optional=label.startswith('threads killed'))
        if value is not None and int(value[0]):
            raise ValueError('nonzero counter: ' + label)
    field('blocks per transition', r'(no transitions - fully static)')
    return blocks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('report', type=Path)
    args = parser.parse_args()
    try:
        blocks = validate(args.report.read_text(encoding='utf-8'))
    except (OSError, UnicodeError, ValueError) as exc:
        parser.exit(1, 'FAIL: ' + str(exc) + '\n')
    print(f'PASS observed AOT coverage: {blocks} native blocks, zero transitions, misses, unhandled opcodes or import traps')


if __name__ == '__main__':
    main()
