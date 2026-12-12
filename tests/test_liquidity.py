import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from statarb.liquidity import liquidity_report


class LiquidityTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.daily=os.path.join(self.tmp.name,'daily.csv'); self.volume=os.path.join(self.tmp.name,'volume.csv')
        with open(self.daily,'w',newline='') as f:
            w=csv.writer(f); w.writerow(['date','qx','qy','x_split','y_split'])
            w.writerows([['2024-01-02',10,-20,1,1],['2024-01-03',20,-20,2,1],
                         ['2024-01-04',0,0,1,1]])
        with open(self.volume,'w',newline='') as f:
            w=csv.writer(f); w.writerow(['date','x_volume','y_volume'])
            w.writerows([['2024-01-01',100,200],['2024-01-02',100,0],['2024-01-03',200,0],['2024-01-04',99999,99999]])

    def test_prior_volume_and_split_do_not_generate_phantom_order(self):
        report=liquidity_report(self.daily,self.volume,.05)
        self.assertEqual(report['order_legs'],4)
        self.assertEqual(report['above_threshold'],3)
        self.assertEqual(report['unassessed'],1)
        first,last=report['events'][0],report['events'][-1]
        self.assertEqual(first['volume_date'],'2024-01-01')
        self.assertEqual(first['order_to_volume'],.1)
        self.assertEqual(last['status'],'zero_prior_volume')
        self.assertIsNone(last['order_to_volume'])
        self.assertTrue(all(event['date']!='2024-01-03' for event in report['events']))

    def test_split_day_entry_converts_previous_volume_to_current_units(self):
        with open(self.daily,'w',newline='') as f:
            w=csv.writer(f); w.writerow(['date','qx','qy','x_split','y_split'])
            w.writerow(['2024-01-03',20,0,2,1])
        event=liquidity_report(self.daily,self.volume)['events'][0]
        self.assertEqual(event['prior_volume_in_current_shares'],200)
        self.assertEqual(event['order_to_volume'],.1)

    def test_missing_and_stale_volume_are_unassessed(self):
        with open(self.volume,'w',newline='') as f:
            w=csv.writer(f); w.writerow(['date','x_volume','y_volume']); w.writerow(['2023-12-01',100,200])
        report=liquidity_report(self.daily,self.volume,max_age_days=7)
        self.assertEqual(report['unassessed'],4)
        self.assertTrue(all(e['status']=='missing_prior_volume' for e in report['events']))

    def test_does_not_bridge_a_missing_previous_bar_volume(self):
        with open(self.volume,'w',newline='') as f:
            w=csv.writer(f); w.writerow(['date','x_volume','y_volume'])
            w.writerow(['2024-01-01',100,200]); w.writerow(['2024-01-02',100,200])
        report=liquidity_report(self.daily,self.volume)
        self.assertTrue(all(e['status']=='missing_prior_volume' for e in report['events'][-2:]))

    def test_cli_and_universe_rejected(self):
        out=os.path.join(self.tmp.name,'report.json')
        cmd=[sys.executable,'-m','statarb.liquidity','--csv',self.daily,'--volumes',self.volume,'--output',out]
        proc=subprocess.run(cmd,capture_output=True,text=True)
        self.assertEqual(proc.returncode,0,proc.stderr)
        with open(out) as f: self.assertEqual(len(json.load(f)['volume_sha256']),64)
        self.assertNotEqual(subprocess.run(cmd[:-1]+[self.volume],capture_output=True).returncode,0)
        with open(self.daily,'w') as f: f.write('date,qx,qy,x_split,y_split,x,y\n2024-01-02,0,0,1,1,X,Y\n')
        with self.assertRaisesRegex(ValueError,'fixed-pair'): liquidity_report(self.daily,self.volume)


if __name__=='__main__': unittest.main()
