import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import date, timedelta
from statarb.market_exposure import rolling_market_exposure


class MarketExposureTests(unittest.TestCase):
    def setUp(self):
        self.dates=[(date(2024,1,1)+timedelta(days=i)).isoformat() for i in range(8)]
        self.market=[-.02,.01,.03,-.01,.02,.04,-.03,.01]
        self.strategy=[.001+2*x for x in self.market]

    def test_known_beta_and_no_future_returns(self):
        rows=rolling_market_exposure(self.dates,self.strategy,self.market,4)
        self.assertEqual(rows[3]['status'],'warmup')
        self.assertAlmostEqual(rows[4]['beta'],2)
        self.assertAlmostEqual(rows[4]['intercept_per_bar'],.001)
        self.assertAlmostEqual(rows[4]['correlation'],1)
        self.assertEqual(rows[4]['training_end'],self.dates[3])
        changed=list(self.strategy); changed[4]=.7
        revised=rolling_market_exposure(self.dates,changed,self.market,4)
        self.assertEqual(rows[:5],revised[:5])
        self.assertNotEqual(rows[5]['beta'],revised[5]['beta'])

    def test_flat_benchmark_and_invalid_inputs(self):
        rows=rolling_market_exposure(self.dates,self.strategy,[0]*8,4)
        self.assertEqual(rows[4]['status'],'zero_benchmark_variance')
        self.assertIsNone(rows[4]['beta'])
        for window in (2,8,True,4.0):
            with self.assertRaises(ValueError): rolling_market_exposure(self.dates,self.strategy,self.market,window)
        with self.assertRaises(ValueError): rolling_market_exposure(self.dates,self.strategy[:-1],self.market,4)
        with self.assertRaises(ValueError): rolling_market_exposure(self.dates,[float('nan')]*8,self.market,4)

    def test_reference_ols(self):
        try:
            import numpy as np
            import statsmodels.api as sm
        except ImportError: self.skipTest('optional statsmodels not installed')
        rows=rolling_market_exposure(self.dates,self.strategy,self.market,4)
        fitted=sm.OLS(self.strategy[:4],sm.add_constant(np.array(self.market[:4]))).fit()
        self.assertAlmostEqual(rows[4]['intercept_per_bar'],fitted.params[0])
        self.assertAlmostEqual(rows[4]['beta'],fitted.params[1])

    def test_cli_alignment_and_protection(self):
        with tempfile.TemporaryDirectory() as d:
            strategy=os.path.join(d,'strategy.csv'); market=os.path.join(d,'market.csv'); out=os.path.join(d,'report.json')
            for path,returns in ((strategy,self.strategy),(market,self.market)):
                with open(path,'w',newline='') as f:
                    w=csv.writer(f); w.writerow(['date','equity']); equity=100
                    for day,r in zip(self.dates,returns): equity*=1+r; w.writerow([day,equity])
            cmd=[sys.executable,'-m','statarb.market_exposure','--csv',strategy,'--initial-equity','100',
                 '--benchmark',market,'--benchmark-initial-equity','100','--window','4','--output',out]
            proc=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(proc.returncode,0,proc.stderr)
            with open(out) as f: report=json.load(f)
            self.assertEqual(report['defined_windows'],4)
            self.assertAlmostEqual(report['daily'][4]['beta'],2)
            self.assertNotEqual(subprocess.run(cmd[:-1]+[strategy],capture_output=True).returncode,0)
            with open(market,'a') as f: f.write('2024-01-09,100\n')
            bad=subprocess.run(cmd,capture_output=True,text=True)
            self.assertNotEqual(bad.returncode,0)
            self.assertIn('dates must match exactly',bad.stderr)


if __name__=='__main__': unittest.main()
