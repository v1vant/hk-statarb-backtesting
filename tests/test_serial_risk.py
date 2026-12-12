import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from statarb.serial_risk import serial_risk


class SerialRiskTests(unittest.TestCase):
    def test_hand_calculated_autocovariance_and_weights(self):
        result=serial_risk([.01,.02,.03,.04],1,periods_per_year=4)
        self.assertAlmostEqual(result['autocovariances'][0],.000125)
        self.assertAlmostEqual(result['autocovariances'][1],.00003125)
        self.assertAlmostEqual(result['autocorrelations'][1],.25)
        self.assertAlmostEqual(result['long_run_variance_per_bar'],.00015625)
        self.assertGreater(result['bartlett_annualized_volatility'],result['naive_annualized_volatility'])
        self.assertLess(result['bartlett_sharpe'],result['naive_sharpe'])
        zero_lag=serial_risk([.01,.02,.03,.04],0)
        self.assertEqual(zero_lag['bartlett_sharpe'],zero_lag['naive_sharpe'])

    def test_zero_variance_and_invalid_inputs(self):
        result=serial_risk([0,0,0],1)
        self.assertIsNone(result['bartlett_sharpe'])
        self.assertEqual(result['autocorrelations'],[None,None])
        for data,lags,periods in (([0,0],2,252),([0,-1],0,252),([0,0],True,252),([0,0],0,0)):
            with self.assertRaises(ValueError): serial_risk(data,lags,periods)

    def test_matches_statsmodels_hac_intercept(self):
        try:
            import numpy as np
            import statsmodels.api as sm
            from statsmodels.stats.sandwich_covariance import cov_hac
        except ImportError: self.skipTest('optional statsmodels not installed')
        returns=[.01,-.02,.03,.04,.02,-.01,.01,.02]
        model=sm.OLS(returns,np.ones((len(returns),1))).fit()
        reference=cov_hac(model,nlags=3,use_correction=False)[0,0]*len(returns)
        self.assertAlmostEqual(serial_risk(returns,3)['long_run_variance_per_bar'],reference)

    def test_cli_and_input_protection(self):
        with tempfile.TemporaryDirectory() as d:
            source=os.path.join(d,'equity.csv'); report=os.path.join(d,'risk.json')
            with open(source,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['date','equity']); w.writerows([['2024-01-01',101],['2024-01-02',100],['2024-01-03',102]])
            cmd=[sys.executable,'-m','statarb.serial_risk','--csv',source,'--initial-equity','100','--lags','1','--output',report]
            proc=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(proc.returncode,0,proc.stderr)
            with open(report) as f: self.assertEqual(json.load(f)['observations'],3)
            self.assertNotEqual(subprocess.run(cmd[:-1]+[source],capture_output=True).returncode,0)


if __name__=='__main__': unittest.main()
