# SPDX-License-Identifier: GPL-3.0-or-later
import io
import struct
import unittest
import zipfile
from audit_dossier import direct_target, plt_got, read, unique


class DossierEvidenceTests(unittest.TestCase):
    def test_direct_branch_signed_offsets_and_link(self):
        text = struct.pack('<3I', 0x94000002, 0x17ffffff, 0xd65f03c0)
        self.assertEqual(direct_target(text, 0, True), 8)
        self.assertEqual(direct_target(text, 4, False), 0)
        for pc, link in [(0, False), (4, True), (8, None), (2, None), (12, None), (-4, None)]:
            with self.subTest(pc=pc, link=link), self.assertRaises(ValueError):
                direct_target(text, pc, link)

    def test_plt_checks_each_instruction_and_matching_offset(self):
        words = [0x90000010, 0xf9400611, 0x91002210, 0xd61f0220]
        self.assertEqual(plt_got(struct.pack('<4I', *words), 0), 8)
        for index, mask in [(0, 1), (1, 1), (2, 1 << 10), (3, 1 << 5)]:
            changed = words.copy()
            changed[index] ^= mask
            with self.subTest(index=index), self.assertRaises(ValueError):
                plt_got(struct.pack('<4I', *changed), 0)
        with self.assertRaises(ValueError):
            plt_got(bytes(12), 0)

    def test_duplicate_keys_fail_closed(self):
        self.assertEqual(unique([(1, 'a'), (2, 'b')]), {1: 'a', 2: 'b'})
        with self.assertRaises(ValueError):
            unique([(1, 'a'), (1, 'a')])

    def test_archive_size_and_missing_member(self):
        with zipfile.ZipFile(io.BytesIO(), 'w') as z:
            z.writestr('a', b'abcd')
            self.assertEqual(read(z, 'a', 4), b'abcd')
            for name, size in [('a', 3), ('b', 4)]:
                with self.assertRaises(ValueError):
                    read(z, name, size)


if __name__ == '__main__':
    unittest.main()
