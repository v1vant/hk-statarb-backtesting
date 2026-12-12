import csv
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import date, timedelta
from statarb.core import Bar
from statarb.diagnostics import rolling_diagnostics, residual_persistence


def series():
    return [Bar((date(2020, 1, 1)+timedelta(days=i)).isoformat(), 100+i,
                20+2*(100+i)+(i % 3)) for i in range(12)]


class DiagnosticTests(unittest.TestCase):
    def test_residual_persistence_and_undefined_cases(self):
        phi, half_life, status = residual_persistence([4, 2, 1, .5, .25])
        self.assertAlmostEqual(phi, .5)
        self.assertAlmostEqual(half_life, 1)
        self.assertEqual(status, 'ok')
        phi, half_life, status = residual_persistence([1, 1, 1, 1])
        self.assertIsNone(phi)
        self.assertIsNone(half_life)
        self.assertEqual(status, 'zero_variance')
        for values in ([1, 2, 4, 8], [1, -1, 1, -1]):
            phi, half_life, status = residual_persistence(values)
            self.assertIsNotNone(phi)
            self.assertIsNone(half_life)
            self.assertEqual(status, 'outside_zero_one')
        with self.assertRaises(ValueError): residual_persistence([1, float('nan'), 3])

    def test_known_fit_and_causality(self):
        bars = series()
        perfect = [Bar(b.date, b.x, 20+2*b.x) for b in bars]
        rows = rolling_diagnostics(perfect, 5)
        self.assertEqual(len(rows), 8)
        self.assertAlmostEqual(rows[0]['alpha'], 20)
        self.assertAlmostEqual(rows[0]['beta'], 2)
        self.assertAlmostEqual(rows[0]['residual_std'], 0)
        altered = bars[:8] + [Bar(b.date, b.x, b.y*2) for b in bars[8:]]
        self.assertEqual(rolling_diagnostics(bars, 5)[:4], rolling_diagnostics(altered, 5)[:4])

    def test_split_continuity_and_failed_windows(self):
        bars = series()
        split = [Bar(b.date, b.x if i < 6 else b.x/2, b.y,
                     x_split=2 if i == 6 else 1) for i, b in enumerate(bars)]
        self.assertEqual(rolling_diagnostics(bars, 5), rolling_diagnostics(split, 5))
        flat = [Bar(b.date, 100, b.y) for b in bars]
        self.assertTrue(all(r['status'].startswith('failed:') and r['beta'] is None
                            for r in rolling_diagnostics(flat, 5)))
        for value in (2, 13, 3.5, True):
            with self.assertRaises(ValueError): rolling_diagnostics(bars, value)

    def test_cli_ignores_future_values_and_protects_input(self):
        with tempfile.TemporaryDirectory() as directory:
            source = os.path.join(directory, 'pair.csv')
            output = os.path.join(directory, 'out.csv')
            with open(source, 'w', newline='') as stream:
                writer = csv.writer(stream); writer.writerow(['date','x','y'])
                for b in series()[:8]: writer.writerow([b.date,b.x,b.y])
                writer.writerow(['2020-01-09','bad','bad'])
            cmd = [sys.executable, '-m', 'statarb.diagnostics', '--csv', source,
                   '--formation-end', '2020-01-08', '--window', '5', '--output', output]
            result = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            with open(output, newline='') as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(len(rows), 4)
            self.assertEqual(rows[-1]['end'], '2020-01-08')
            self.assertNotEqual(subprocess.run(cmd[:-1]+[source], capture_output=True).returncode, 0)


if __name__ == '__main__': unittest.main()
