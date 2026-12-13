import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from statarb.drawdowns import drawdown_episodes


class DrawdownTests(unittest.TestCase):
    def test_multiple_recovered_and_open_episodes(self):
        dates = ['2020-01-%02d' % i for i in range(1, 8)]
        # Equity starts at 100, then 90, 80, 100, 110, 99, 110, 88.
        equity = [100, 90, 80, 100, 110, 99, 110, 88]
        result = drawdown_episodes(dates, equity[1:], 100)
        self.assertEqual(result['episode_count'], 3)
        first, second, third = result['episodes']
        self.assertIsNone(first['peak_date'])
        self.assertEqual((first['start_date'], first['trough_date'], first['recovery_date']),
                         (dates[0], dates[1], dates[2]))
        self.assertEqual(first['underwater_bars'], 2)
        self.assertAlmostEqual(first['max_drawdown'], -.2)
        self.assertEqual((second['peak_date'], second['recovery_date'], second['underwater_bars']),
                         (dates[3], dates[5], 1))
        self.assertTrue(result['open_episode'])
        self.assertIsNone(third['recovery_date'])
        self.assertEqual(result['longest_underwater_bars'], 2)
        self.assertAlmostEqual(result['max_drawdown'], -.2)

    def test_no_drawdown_and_invalid_inputs(self):
        result = drawdown_episodes(['a','b','c'], [110, 110, 121], 100)
        self.assertEqual(result['episode_count'], 0)
        self.assertEqual(result['max_drawdown'], 0)
        for dates, returns, capital in [(['a'], [-1], 100), (['a'], [100], 0),
                                        (['a','a'], [100,100], 100), ([], [], 100)]:
            with self.assertRaises(ValueError): drawdown_episodes(dates, returns, capital)

    def test_cli_uses_initial_capital_and_rejects_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            source, output = os.path.join(d,'daily.csv'), os.path.join(d,'report.json')
            with open(source,'w',newline='') as f:
                writer=csv.writer(f); writer.writerow(['date','equity'])
                writer.writerows([['2020-01-01',90],['2020-01-02',100],['2020-01-03',110]])
            cmd=[sys.executable,'-m','statarb.drawdowns','--csv',source,'--initial-equity','100','--output',output]
            result=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            with open(output) as f: report=json.load(f)
            self.assertAlmostEqual(report['max_drawdown'],-.1)
            self.assertEqual(report['episodes'][0]['recovery_date'],'2020-01-02')
            self.assertEqual(len(report['input_sha256']),64)
            cmd[-1]=source
            self.assertNotEqual(subprocess.run(cmd,capture_output=True).returncode,0)


if __name__ == '__main__': unittest.main()
