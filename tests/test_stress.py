import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from statarb.stress import read_scenarios, stress


class StressTests(unittest.TestCase):
    def setUp(self):
        self.exposure={'daily':[{'date':'2024-01-02','equity':1000,'gross_exposure':.4,'net_exposure':0,
                                 'symbol_notionals':{'A':100,'B':-100,'C':100,'D':-100}},
                                {'date':'2024-01-03','equity':970,'gross_exposure':0,'net_exposure':0,
                                 'symbol_notionals':{'A':0,'B':0,'C':0,'D':0}}]}
        self.scenarios={'diverge':{'A':-.1,'B':.2,'C':0,'D':0},
                        'extreme':{'A':-1,'B':10,'C':-1,'D':10}}

    def test_signed_mark_to_market_and_insolvency(self):
        summary,rows=stress(self.exposure,self.scenarios)
        self.assertEqual(len(rows),4)
        self.assertAlmostEqual(rows[0]['shock_pnl'],-30)
        self.assertAlmostEqual(rows[0]['shock_return'],-.03)
        self.assertAlmostEqual(rows[0]['stressed_equity'],970)
        self.assertEqual(rows[1]['shock_pnl'],0)
        self.assertEqual(summary['scenarios'][0]['worst_date'],'2024-01-02')
        self.assertTrue(rows[2]['nonpositive_equity'])
        self.assertEqual(summary['scenarios'][1]['nonpositive_equity_bars'],1)

    def test_rejects_missing_invalid_and_inconsistent_inputs(self):
        with self.assertRaisesRegex(ValueError,'missing shocks'):
            stress(self.exposure,{'missing':{'A':0}})
        for bad in (-1.01,float('nan'),True):
            with self.assertRaises(ValueError): stress(self.exposure,{'bad':dict(self.scenarios['diverge'],A=bad)})
        tampered={'daily':[dict(self.exposure['daily'][0],gross_exposure=.1)]}
        with self.assertRaisesRegex(ValueError,'gross_exposure does not reconcile'):
            stress(tampered,self.scenarios)
        with self.assertRaises(ValueError): stress({'daily':[]},self.scenarios)
        with self.assertRaises(ValueError): stress(self.exposure,{})

    def test_group_shocks_match_symbol_shocks_and_reclassification(self):
        rows=[dict(row) for row in self.exposure['daily']]
        rows[0]['group_exposures']={'bank':{'long':.2,'short':0.,'gross':.2,'net':.2},
                                    'other':{'long':0.,'short':.2,'gross':.2,'net':-.2}}
        rows[1]=dict(rows[0],date='2024-01-03',group_exposures={
            'bank':{'long':0.,'short':.2,'gross':.2,'net':-.2},
            'other':{'long':.2,'short':0.,'gross':.2,'net':.2}})
        groups={'shock':{'bank':-.1,'other':.2,'unused':0}}
        summary,daily=stress({'daily':rows},groups,shock_unit='group')
        self.assertEqual(summary['shock_unit'],'group')
        self.assertEqual(summary['scenarios'][0]['unused_groups'],['unused'])
        self.assertAlmostEqual(daily[0]['shock_return'],-.06)
        self.assertAlmostEqual(daily[1]['shock_return'],.06)
        symbols={'shock':{'A':-.1,'C':-.1,'B':.2,'D':.2}}
        _,symbol_daily=stress({'daily':[rows[0]]},symbols)
        self.assertAlmostEqual(symbol_daily[0]['shock_pnl'],daily[0]['shock_pnl'])
        with self.assertRaisesRegex(ValueError,'missing shocks'):
            stress({'daily':rows},{'bad':{'bank':-.1}},shock_unit='group')
        with self.assertRaisesRegex(ValueError,'group exposures required'):
            stress(self.exposure,groups,shock_unit='group')
        broken=[dict(row) for row in rows]
        broken[0]['group_exposures']={'bank':{'long':.2,'short':0,'gross':.3,'net':.2}}
        with self.assertRaisesRegex(ValueError,'components do not reconcile'):
            stress({'daily':broken},groups,shock_unit='group')

    def test_group_scenarios_cli(self):
        row=dict(self.exposure['daily'][0],group_exposures={
            'bank':{'long':.2,'short':0,'gross':.2,'net':.2},
            'other':{'long':0,'short':.2,'gross':.2,'net':-.2}})
        with tempfile.TemporaryDirectory() as d:
            exposure=os.path.join(d,'exposure.json'); scenarios=os.path.join(d,'scenarios.csv'); output=os.path.join(d,'out.json')
            with open(exposure,'w') as f: json.dump({'daily':[row]},f)
            with open(scenarios,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['scenario','group','shock']); w.writerows([['shock','bank',-.1],['shock','other',.2]])
            cmd=[sys.executable,'-m','statarb.stress','--exposure',exposure,'--group-scenarios',scenarios,'--output',output]
            proc=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(proc.returncode,0,proc.stderr)
            with open(output) as f: report=json.load(f)
            self.assertAlmostEqual(report['scenarios'][0]['worst_shock_return'],-.06)
            self.assertEqual(report['shock_unit'],'group')
            self.assertNotEqual(subprocess.run(cmd+['--scenarios',scenarios],capture_output=True).returncode,0)

    def test_cli_summary_daily_and_guards(self):
        with tempfile.TemporaryDirectory() as d:
            exposure=os.path.join(d,'exposure.json'); scenarios=os.path.join(d,'scenarios.csv')
            output=os.path.join(d,'stress.json'); daily=os.path.join(d,'daily.csv')
            with open(exposure,'w') as f: json.dump(self.exposure,f)
            with open(scenarios,'w',newline='') as f:
                writer=csv.writer(f); writer.writerow(['scenario','symbol','shock'])
                writer.writerows([name,symbol,shock] for name,shocks in self.scenarios.items() for symbol,shock in shocks.items())
            cmd=[sys.executable,'-m','statarb.stress','--exposure',exposure,'--scenarios',scenarios,
                 '--output',output,'--daily',daily]
            proc=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(proc.returncode,0,proc.stderr)
            with open(output) as f: info=json.load(f)
            self.assertEqual(len(info['scenarios_sha256']),64)
            with open(daily,newline='') as f: self.assertEqual(len(list(csv.DictReader(f))),4)
            self.assertNotEqual(subprocess.run(cmd[:-1]+[scenarios],capture_output=True).returncode,0)
            with open(scenarios,'a') as f: f.write('diverge,A,0\n')
            with self.assertRaisesRegex(ValueError,'duplicate shock'): read_scenarios(scenarios)


if __name__=='__main__': unittest.main()
