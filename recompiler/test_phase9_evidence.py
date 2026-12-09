# SPDX-License-Identifier: GPL-3.0-or-later
import unittest
from inspect_image import Image, Segment, ImageError
from relocate import plan
from audit_exefs import _InitialTargetIndex
from phase9_evidence import exception_encoding, unknown_classification, initial_pointer_tables


class Phase9EvidenceTests(unittest.TestCase):
    def test_encoding_and_data_roles_are_independent(self):
        for word in (0, 1, 0xffff):
            self.assertEqual(exception_encoding(word), 'UDF')
        self.assertIsNone(exception_encoding(0x06000000))
        self.assertEqual(exception_encoding(0x06000000, 'cortex-a57'), 'A64-unallocated-major-group')
        self.assertIsNone(exception_encoding(0xd65f03c0, 'cortex-a57'))
        for word in (0x10000,0x01ffffff):
            self.assertIsNone(exception_encoding(word))
            self.assertEqual(exception_encoding(word,'cortex-a57'),'A64-reserved-group')
        self.assertEqual(exception_encoding(0x02000000,'cortex-a57'),'A64-unallocated-major-group')
        for word in (0xfe000000,0xffffffff):
            self.assertIsNone(exception_encoding(word))
            self.assertEqual(exception_encoding(word,'cortex-a57'),'A64-unallocated-simd-fp-group')
        # Do not classify valid scalar FP, NEON, or unmodeled SVE/SME groups.
        for word in (0x9e670000,0x4e208400,0x04000000,0x80000000):
            self.assertIsNone(exception_encoding(word,'cortex-a57'))
        item = dict(word=0, nso_prefix={}, inline_literal=None)
        self.assertIsNone(unknown_classification(item)['structural_role'])
        item['nso_prefix'] = {'mod0_pc': 8}
        self.assertEqual(unknown_classification(item)['structural_role'], 'nso-metadata-prefix')
        self.assertEqual(unknown_classification(item)['exception_if_executed'], 'UDF')
        item = dict(word=4, inline_literal={'address': 256})
        self.assertEqual(unknown_classification(item)['structural_role'], 'pc-relative-inline-literal')

    def test_named_and_anonymous_tables_keep_initial_coverage_only(self):
        im = Image('NSO0', 0, [Segment('text', 0, bytes(16), 16, 'rx'),
                               Segment('data', 4096, bytes(128), 128, 'rw')])
        def symbol(name, value, size):
            return dict(name=name, defined=True, type=1, section=1, binding=1,
                        visibility=0, value=value, size=size)
        im.symbols = [symbol('_ZTV1A', 4096, 32), symbol('_ZTV1B', 4096, 32),
                      symbol('_ZTVBad', 4100, 4)]
        def rel(slot, target):
            return dict(target=slot, type=1027, symbol_index=0, addend=target)
        im.relocations = [rel(4104, 4096), rel(4112, 4), rel(4120, 8),
                          rel(4144, 4), rel(4152, 12), rel(4168, 0)]
        mappings, _, _, writes = plan([('main', im)])
        idx = _InitialTargetIndex(mappings, {'main': ([0, 4, 8], [], {8:'unknown'})})
        report, = initial_pointer_tables(mappings, writes, idx.locate)
        table, = report['named_tables']
        self.assertEqual(table['symbols'], ['_ZTV1A', '_ZTV1B'])
        self.assertEqual(table['counts'], {'non-executable':1, 'supported':1, 'unknown':1})
        self.assertEqual(table['unique_targets'], 2)
        self.assertEqual(report['rejected_named_symbols'], 1)
        run, = report['anonymous_runs']
        self.assertEqual(run['counts'], {'supported':1, 'not-decoded':1})
        self.assertEqual(run['start'], 4144)
        self.assertEqual(len(run['exceptional']), 1)
        bad = writes.copy(); del bad[4144]
        with self.assertRaises(ImageError):initial_pointer_tables(mappings, bad, idx.locate)

if __name__ == '__main__': unittest.main()
