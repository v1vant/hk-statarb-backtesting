import csv
import json
import math
import os
import subprocess
import sys
import tempfile
import unittest
from statistics import stdev
from statarb.relative_performance import compare


class RelativePerformanceTests(unittest.TestCase):
    def test_hand_calculated_relative_path_and_tracking_error(self):
        dates=['2024-01-01','2024-01-02','2024-01-03']
        summary,rows=compare(dates,[.1,-.1,.2],[0,.1,-.1],periods_per_year=3)
        active=[.1,-.2,.3]
        self.assertAlmostEqual(summary['annualized_arithmetic_active_return'],.2)
        self.assertAlmostEqual(summary['annualized_tracking_error'],stdev(active)*math.sqrt(3))
        self.assertAlmostEqual(summary['information_ratio'],.2/(stdev(active)*math.sqrt(3)))
        self.assertAlmostEqual(rows[0]['relative_wealth'],1.1)
        self.assertAlmostEqual(rows[1]['relative_wealth'],.9)
        self.assertAlmostEqual(rows[2]['relative_wealth'],1.2)
        self.assertAlmostEqual(summary['max_relative_drawdown'],.9/1.1-1)
        self.assertEqual((summary['outperforming_bars'],summary['underperforming_bars'],summary['tied_bars']),(2,1,0))

    def test_identical_series_and_bad_inputs(self):
        dates=['2024-01-01','2024-01-02']
        summary,rows=compare(dates,[.1,-.1],[.1,-.1])
        self.assertEqual(summary['relative_wealth'],1)
        self.assertEqual(summary['max_relative_drawdown'],0)
        self.assertIsNone(summary['information_ratio'])
        self.assertEqual(summary['tied_bars'],2)
        for ds,a,b,p in [(dates,[0],[0,0],252),(dates,[0,-1],[0,0],252),
                         (dates,[0,0],[0,0],True),(['2024-01-02','2024-01-01'],[0,0],[0,0],252)]:
            with self.assertRaises(ValueError): compare(ds,a,b,p)

    def test_cli_alignment_and_overwrite_guards(self):
        with tempfile.TemporaryDirectory() as d:
            strategy=os.path.join(d,'strategy.csv'); benchmark=os.path.join(d,'benchmark.csv')
            summary=os.path.join(d,'summary.json'); daily=os.path.join(d,'relative.csv')
            for path,values in ((strategy,[110,99,118.8]),(benchmark,[100,110,99])):
                with open(path,'w',newline='') as f:
                    writer=csv.writer(f); writer.writerow(['date','equity'])
                    writer.writerows([[f'2024-01-0{i+1}',value] for i,value in enumerate(values)])
            cmd=[sys.executable,'-m','statarb.relative_performance','--csv',strategy,'--initial-equity','100',
                 '--benchmark',benchmark,'--benchmark-initial-equity','100','--output',summary,'--daily',daily]
            result=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            with open(summary) as f: info=json.load(f)
            self.assertAlmostEqual(info['relative_wealth'],1.2)
            self.assertEqual(len(info['strategy_sha256']),64)
            with open(daily,newline='') as f: self.assertEqual(len(list(csv.DictReader(f))),3)
            self.assertNotEqual(subprocess.run(cmd[:-1]+[strategy],capture_output=True).returncode,0)
            with open(benchmark,'a') as f: f.write('2024-01-04,100\n')
            self.assertNotEqual(subprocess.run(cmd,capture_output=True).returncode,0)


if __name__=='__main__': unittest.main()
