import csv
import json
import os
import random
import subprocess
import sys
import tempfile
import unittest
from statarb.bootstrap import block_indices, bootstrap, quantile, read_equity, statistics

class BootstrapTests(unittest.TestCase):
    def test_statistics_and_quantile(self):
        s=statistics([.1,-.1],252)
        self.assertAlmostEqual(s['annualized_mean_return'],0)
        self.assertAlmostEqual(s['annualized_volatility'],(.02**.5)*(252**.5))
        self.assertEqual(s['sharpe'],0)
        self.assertEqual(quantile([20,0,10],.25),5)
        self.assertEqual(quantile([20,0,10],.5),10)
        self.assertEqual(quantile([20,0,10],1),20)

    def test_block_sampling_is_circular_and_reproducible(self):
        first=block_indices(8,3,random.Random(42))
        self.assertEqual(first,block_indices(8,3,random.Random(42)))
        self.assertEqual(len(first),8)
        for start in (0,3):
            self.assertEqual(first[start+1],(first[start]+1)%8)
            self.assertEqual(first[start+2],(first[start]+2)%8)

    def test_zero_volatility_and_identical_paired_series(self):
        result=bootstrap([0.0]*10,block_size=3,samples=25)
        self.assertIsNone(result['statistics']['sharpe']['estimate'])
        self.assertIsNone(result['statistics']['sharpe']['lower'])
        self.assertEqual(result['statistics']['sharpe']['defined_samples'],0)
        data=[.01,-.005,.003,-.004,.001]*5
        a=bootstrap(data,other=data,block_size=3,samples=100,seed=3)
        self.assertEqual(a,bootstrap(data,other=data,block_size=3,samples=100,seed=3))
        for stats in a['statistics'].values():
            self.assertEqual((stats['estimate'],stats['lower'],stats['upper']),(0,0,0))

    def test_undefined_sharpe_replicates_are_counted(self):
        result=bootstrap([0.0,0.0,0.1],block_size=1,samples=200,seed=10)
        self.assertGreater(result['statistics']['sharpe']['defined_samples'],0)
        self.assertLess(result['statistics']['sharpe']['defined_samples'],200)
        self.assertEqual(result['statistics']['annualized_mean_return']['defined_samples'],200)

    def test_bad_inputs_and_date_alignment(self):
        with self.assertRaises(ValueError): bootstrap([0,0],block_size=3)
        with self.assertRaises(ValueError): bootstrap([0,0],samples=1)
        with self.assertRaises(ValueError): bootstrap([0,0],confidence=1)
        with self.assertRaises(ValueError): bootstrap([0,0],other=[0])
        with self.assertRaises(ValueError): statistics([-1,0])
        with tempfile.TemporaryDirectory() as directory:
            path=os.path.join(directory,'daily.csv')
            with open(path,'w',newline='') as f:
                writer=csv.writer(f); writer.writerow(['date','equity']); writer.writerows([['2020-01-01',110],['2020-01-02',99]])
            dates,returns=read_equity(path,100)
            self.assertEqual(dates,['2020-01-01','2020-01-02'])
            self.assertAlmostEqual(returns[0],.1); self.assertAlmostEqual(returns[1],-.1)
            with open(path,'a') as f: f.write('2020-01-02,90\n')
            with self.assertRaisesRegex(ValueError,'strictly increasing'): read_equity(path,100)

    def test_cli_pair_comparison_and_output_guard(self):
        with tempfile.TemporaryDirectory() as directory:
            first=os.path.join(directory,'a.csv'); second=os.path.join(directory,'b.csv'); output=os.path.join(directory,'report.json')
            for path in (first,second):
                subprocess.run([sys.executable,'-m','statarb','--output',path],check=True,capture_output=True,text=True)
            p=subprocess.run([sys.executable,'-m','statarb.bootstrap','--csv',first,'--initial-equity','1000000','--compare',second,'--compare-initial-equity','1000000','--block-size','10','--samples','100','--output',output],check=True,capture_output=True,text=True)
            result=json.loads(p.stdout)
            with open(output) as f: self.assertEqual(json.load(f),result)
            self.assertEqual(result['observations'],300)
            self.assertEqual(result['statistics']['sharpe']['lower'],0)
            self.assertEqual(result['statistics']['sharpe']['upper'],0)
            p=subprocess.run([sys.executable,'-m','statarb.bootstrap','--csv',first,'--initial-equity','1000000','--output',first],capture_output=True,text=True)
            self.assertNotEqual(p.returncode,0)
            with open(first) as f: self.assertIn('equity',f.readline())
            with open(second,newline='') as f: rows=list(csv.reader(f))
            rows[1][0]='2019-01-01'
            with open(second,'w',newline='') as f: csv.writer(f).writerows(rows)
            p=subprocess.run([sys.executable,'-m','statarb.bootstrap','--csv',first,'--initial-equity','1000000','--compare',second,'--compare-initial-equity','1000000'],capture_output=True,text=True)
            self.assertNotEqual(p.returncode,0)
            self.assertIn('dates must match exactly',p.stderr)

if __name__=='__main__': unittest.main()
