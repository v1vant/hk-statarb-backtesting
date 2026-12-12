import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from statarb.liquidity import liquidity_report


class UniverseLiquidityTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.daily=os.path.join(self.tmp.name,'daily.csv'); self.volume=os.path.join(self.tmp.name,'volumes.csv')
        with open(self.daily,'w',newline='') as f:
            w=csv.writer(f); w.writerow(['date','qx','qy','x_split','y_split','x','y'])
            w.writerows([['2024-01-02',10,-20,1,1,'A','B'],['2024-01-03',0,0,1,1,'A','B'],
                         ['2024-01-04',5,-6,1,1,'C','A'],['2024-01-05',0,0,1,1,'C','A']])
        with open(self.volume,'w',newline='') as f:
            w=csv.writer(f); w.writerow(['date','A','B','C'])
            w.writerows([['2024-01-01',100,200,10],['2024-01-02',100,200,10],
                         ['2024-01-03',100,200,10],['2024-01-04',100,200,'']])

    def test_volume_follows_symbols_across_flat_pair_change(self):
        report=liquidity_report(self.daily,self.volume,symbol_volumes=True)
        events=report['events']
        self.assertEqual([e['symbol'] for e in events],['A','B','A','B','C','A','C','A'])
        self.assertAlmostEqual(events[0]['order_to_volume'],.1)
        self.assertAlmostEqual(events[4]['order_to_volume'],.5)
        self.assertEqual(events[6]['status'],'missing_prior_volume')
        self.assertEqual(report['unassessed'],1)

    def test_pair_change_with_open_position_rejected(self):
        with open(self.daily,'w',newline='') as f:
            w=csv.writer(f); w.writerow(['date','qx','qy','x_split','y_split','x','y'])
            w.writerows([['2024-01-02',10,-20,1,1,'A','B'],['2024-01-03',0,0,1,1,'C','A']])
        with self.assertRaisesRegex(ValueError,'changed while a position was open'):
            liquidity_report(self.daily,self.volume,symbol_volumes=True)

    def test_cli_symbol_volume_mode(self):
        out=os.path.join(self.tmp.name,'report.json')
        cmd=[sys.executable,'-m','statarb.liquidity','--csv',self.daily,'--symbol-volumes',self.volume,'--output',out]
        result=subprocess.run(cmd,capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        with open(out) as f: report=json.load(f)
        self.assertEqual(report['order_legs'],8)
        self.assertEqual(len(report['volume_sha256']),64)
        self.assertNotEqual(subprocess.run(cmd[:-1]+[self.volume],capture_output=True).returncode,0)


if __name__=='__main__': unittest.main()
