#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
import unittest
from validate_aot_coverage import validate

GOOD = '''=== RECOMP EXECUTION COVERAGE ===
  static blocks executed : 40000
  SVCs to HLE            : 3
  static -> JIT          : 0 (0 lookup miss, 0 unimplemented opcode)
  JIT -> static          : 0
  unresolved import traps: 0
  blocks per transition  : no transitions - fully static
=== END RECOMP EXECUTION COVERAGE ===
'''

def add_counter(line):
    return GOOD.replace('=== END RECOMP EXECUTION COVERAGE ===', line + '\n=== END RECOMP EXECUTION COVERAGE ===')

class CoverageTest(unittest.TestCase):
    def test_positive(self):
        self.assertEqual(validate(GOOD), 40000)
        self.assertEqual(validate(add_counter('  threads killed with no JIT fallback: 0')), 40000)
        self.assertEqual(validate(GOOD.replace('\n', '\r\n')), 40000)

    def test_rejections(self):
        cases = [('', 'empty'), ('fully static', 'phrase only'), (GOOD+GOOD, 'duplicate report'),
                 (GOOD.replace('40000', '0'), 'zero execution'),
                 (GOOD.replace('40000', '-4'), 'negative counter'),
                 (GOOD.replace('40000', '4e4'), 'noninteger counter'),
                 (GOOD.replace('40000', '40,000'), 'malformed counter'),
                 (GOOD.replace('0 (0 lookup', '1 (0 lookup'), 'transition'),
                 (GOOD.replace('0 lookup miss', '1 lookup miss'), 'lookup miss'),
                 (GOOD.replace('0 unimplemented', '1 unimplemented'), 'unsupported opcode'),
                 (GOOD.replace('JIT -> static          : 0', 'JIT -> static          : 1'), 'JIT return'),
                 (GOOD.replace('import traps: 0', 'import traps: 1'), 'import trap'),
                 (add_counter('  threads killed with no JIT fallback: 1'), 'killed thread'),
                 (add_counter('  threads killed with no JIT fallback: x'), 'malformed optional counter'),
                 (add_counter('  static blocks executed : 1'), 'duplicate counter'),
                 (GOOD.replace('  unresolved import traps: 0\n',''), 'missing counter'),
                 (GOOD.replace('  SVCs to HLE            : 3\n',''), 'missing SVC counter'),
                 (GOOD.replace('no transitions - fully static','1.0'), 'no static verdict'),
                 (GOOD.replace('=== END RECOMP EXECUTION COVERAGE ===',''), 'truncated report'),
                 (GOOD+'extra data\n', 'trailing content')]
        for report, why in cases:
            with self.subTest(why=why), self.assertRaises(ValueError):
                validate(report)
        print(f'PASS {len(cases)} invalid coverage reports rejected')

if __name__ == '__main__':
    unittest.main()
