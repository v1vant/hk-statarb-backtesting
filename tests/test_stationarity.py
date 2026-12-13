import csv
import importlib.util
import json
import math
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import warnings
from dataclasses import replace
from statarb.data import synthetic
from statarb.stationarity import diagnose


class DependencyTests(unittest.TestCase):
    def test_optional_dependency_error_is_actionable(self):
        with patch.dict(sys.modules,{'statsmodels':None}):
            with self.assertRaisesRegex(RuntimeError,'optional screening dependencies'):
                diagnose(synthetic(40))


@unittest.skipUnless(importlib.util.find_spec('statsmodels'),'optional statsmodels not installed')
class StationarityTests(unittest.TestCase):
    def test_matches_statsmodels_for_levels_and_differences(self):
        from statsmodels.tsa.stattools import adfuller, kpss
        bars=synthetic(100)
        report=diagnose(bars,regression='c',adf_maxlag=3)
        levels=[math.log(b.x) for b in bars]
        differences=[b-a for a,b in zip(levels,levels[1:])]
        for label,values in [('log_level',levels),('log_difference',differences)]:
            result=report['series']['x'][label]
            with warnings.catch_warnings():
                warnings.simplefilter('ignore')
                adf=adfuller(values,maxlag=3,regression='c',autolag='AIC')
                kp=kpss(values,regression='c',nlags='auto')
            self.assertAlmostEqual(result['adf']['statistic'],adf[0])
            self.assertAlmostEqual(result['adf']['p_value'],adf[1])
            self.assertEqual(result['adf']['lags'],adf[2])
            self.assertAlmostEqual(result['kpss']['statistic'],kp[0])
            self.assertAlmostEqual(result['kpss']['p_value'],kp[1])
            self.assertEqual(result['kpss']['lags'],kp[2])
        json.dumps(report,allow_nan=False)

    def test_split_adjustments_and_failed_constant_series(self):
        bars=synthetic(100)
        split=[replace(b,x=b.x if i<50 else b.x/2,x_split=2 if i==50 else 1) for i,b in enumerate(bars)]
        original=diagnose(bars,adf_maxlag=3)
        changed=diagnose(split,adf_maxlag=3)
        self.assertEqual(original['series'],changed['series'])
        constant=[replace(b,x=10) for b in bars]
        failed=diagnose(constant,adf_maxlag=3)
        self.assertEqual(failed['series']['x']['log_level']['adf']['status'],'failed')
        json.dumps(failed,allow_nan=False)
        self.assertEqual(failed['series']['y']['log_level']['adf']['status'],'ok')
        for kwargs in ({'regression':'bad'},{'adf_maxlag':-1},{'adf_maxlag':True}):
            with self.assertRaises(ValueError): diagnose(bars,**kwargs)
        with self.assertRaises(ValueError): diagnose(bars[:29])

    def test_cli_formation_cutoff_and_path_protection(self):
        bars=synthetic(100)
        with tempfile.TemporaryDirectory() as d:
            source=os.path.join(d,'pair.csv'); report=os.path.join(d,'report.json')
            with open(source,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['date','x','y'])
                w.writerows([b.date,b.x,b.y if i<80 else 'invalid'] for i,b in enumerate(bars))
            cmd=[sys.executable,'-m','statarb.stationarity','--csv',source,'--formation-end',bars[79].date,
                 '--adf-maxlag','3','--output',report]
            result=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            with open(report) as f: info=json.load(f)
            self.assertEqual(info['formation_end'],bars[79].date)
            self.assertEqual(info['observations'],80)
            self.assertEqual(len(info['input_sha256']),64)
            self.assertNotEqual(subprocess.run(cmd[:-1]+[source],capture_output=True).returncode,0)


if __name__=='__main__': unittest.main()
