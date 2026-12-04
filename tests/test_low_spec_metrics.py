# SPDX-License-Identifier: GPL-3.0-or-later
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest

script = Path(__file__).resolve().parent.parent / 'tools' / 'low-spec-metrics.py'
if not script.exists():  # standalone test directory
    script = Path(__file__).with_name('low-spec-metrics.py')
spec = importlib.util.spec_from_file_location('low_spec_metrics', script)
metrics = importlib.util.module_from_spec(spec)
spec.loader.exec_module(metrics)


class MetricsTests(unittest.TestCase):
    def test_constant(self):
        self.assertEqual(metrics.frame_stats([16] * 100)['mean_fps'], 62.5)

    def test_slow_tail(self):
        result = metrics.frame_stats([16] * 99 + [201])
        self.assertAlmostEqual(result['low_1pct_fps'], 1000 / 201)
        self.assertEqual(result['over_200ms'], 1)

    def test_bad_durations(self):
        for values in ([], [0], [-1], [float('nan')], [float('inf')]):
            with self.subTest(values=values), self.assertRaises(ValueError):
                metrics.frame_stats(values)

    def test_tree_and_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'meminfo').write_text('MemAvailable: 1200 kB\nSwapTotal: 900 kB\nSwapFree: 600 kB\n')
            (root / 'vmstat').write_text('pswpin 2\npswpout 9\n')
            for pid, parent in ((1, 0), (2, 1), (3, 2), (4, 0)):
                p = root / str(pid)
                p.mkdir()
                (p / 'stat').write_text(f'{pid} (process (name)) S {parent} 0')
                if pid != 3:
                    (p / 'smaps_rollup').write_text('Pss: 100 kB\nSwapPss: 20 kB\n')
            result = metrics.sample(1, root)
            self.assertEqual(metrics.descendants(1, root), {1, 2, 3})
            self.assertEqual(result['processes'], 2)
            self.assertEqual(result['missing'], 1)
            self.assertEqual(result['pss_kib'], 200)
            self.assertEqual(result['swap_pss_kib'], 40)
            self.assertEqual(result['swap_used_kib'], 300)
            self.assertEqual(result['pswpout_pages'], 9)

    def present_file(self, root, rows):
        file = root / 'present.csv'
        file.write_text('frame,interval_ms,ring_used_bytes,ring_capacity_bytes,ring_overflows\n'
                        + ''.join(','.join(map(str, row)) + '\n' for row in rows))
        return file

    def test_present_range(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = self.present_file(Path(tmp), [(5, 8, 10, 100, 1), (6, 16, 40, 100, 2),
                                               (7, 32, 50, 100, 3), (8, 8, 60, 100, 4)])
            r = metrics.present_stats(p, 6, 7)
            self.assertAlmostEqual(r['mean_fps'], 1000 / 24)
            self.assertAlmostEqual(r['low_1pct_fps'], 1000 / 32)
            self.assertEqual(r['peak_ring_used_bytes'], 50)
            self.assertEqual(r['additional_ring_overflows'], 1)
            self.assertEqual(r['ring_overflows_at_first_frame'], 2)

    def test_present_rejects_gaps_and_missing_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = self.present_file(Path(tmp), [(5, 16, 10, 100, 0), (7, 16, 10, 100, 0)])
            with self.assertRaisesRegex(ValueError, 'non-contiguous'):
                metrics.present_stats(p, 5, 7)
            with self.assertRaisesRegex(ValueError, 'incomplete'):
                metrics.present_stats(p, 7, 8)

    def test_present_rejects_invalid_ring_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = self.present_file(Path(tmp), [(5, 16, 101, 100, 0)])
            with self.assertRaisesRegex(ValueError, 'invalid upload-ring'):
                metrics.present_stats(p, 5, 5)

    def test_present_rejects_counter_reset(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = self.present_file(Path(tmp), [(5, 16, 10, 100, 2), (6, 16, 10, 100, 1)])
            with self.assertRaisesRegex(ValueError, 'reset'):
                metrics.present_stats(p, 5, 6)

    @unittest.skipUnless(Path('/proc/self/smaps_rollup').exists(), 'Linux procfs required')
    def test_live(self):
        result = metrics.sample(os.getpid())
        self.assertGreater(result['pss_kib'], 0)
        self.assertGreaterEqual(result['processes'], 1)


if __name__ == '__main__':
    unittest.main()
