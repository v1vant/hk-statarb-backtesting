import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from statarb.benchmark import buy_and_hold
from statarb.core import Bar, Costs
from statarb.fees import TaxRate, TaxSchedule


class BenchmarkTests(unittest.TestCase):
    def setUp(self):
        self.bars=[Bar('2024-01-02',10,20,x_dividend=50,x_split=2),
                   Bar('2024-01-03',5,20,x_split=2,x_dividend=1,y_dividend=2),
                   Bar('2024-01-04',6,20)]

    def test_actions_and_no_first_day_entitlement(self):
        rows=buy_and_hold(self.bars,1000,.5,Costs())
        self.assertAlmostEqual(rows[0]['equity'],1000)
        self.assertEqual((rows[0]['qx'],rows[0]['qy'],rows[0]['dividend']),(50,25,0))
        self.assertEqual((rows[1]['qx'],rows[1]['qy'],rows[1]['dividend']),(100,25,150))
        self.assertAlmostEqual(rows[1]['equity'],1150)
        self.assertAlmostEqual(rows[2]['equity'],1250)

    def test_allocations_include_leg_specific_buy_costs(self):
        schedule=TaxSchedule((TaxRate('2020-01-01',100,0),))
        rows=buy_and_hold(self.bars,1000,.5,Costs(commission_bps=100,x_tax_schedule=schedule))
        self.assertAlmostEqual(rows[0]['qx'],500/1.02/10)
        self.assertAlmostEqual(rows[0]['qy'],500/1.01/20)
        self.assertAlmostEqual(rows[0]['cash'],0)
        self.assertAlmostEqual(rows[0]['equity'],1000-rows[0]['fees'])
        self.assertEqual(buy_and_hold(self.bars,1000,0,Costs())[0]['qx'],0)
        for weight in (-1,2,float('nan')):
            with self.assertRaises(ValueError): buy_and_hold(self.bars,1000,weight,Costs())

    def test_rejects_unsupported_impact_and_unavailable_entry(self):
        with self.assertRaisesRegex(ValueError,'does not support volume-dependent impact'):
            buy_and_hold(self.bars,1000,.5,Costs(impact_bps_at_full_volume=1))
        blocked=[replace(self.bars[0],x_tradable=False),*self.bars[1:]]
        with self.assertRaisesRegex(ValueError,'entry execution unavailable'):
            buy_and_hold(blocked,1000,.5,Costs())
        self.assertEqual(buy_and_hold(blocked,1000,0,Costs())[0]['qx'],0)
        later=[self.bars[0],replace(self.bars[1],x_tradable=False),self.bars[2]]
        self.assertEqual(len(buy_and_hold(later,1000,.5,Costs())),3)

    def test_optional_liquidation_costs_and_unavailable_exit(self):
        schedule=TaxSchedule((TaxRate('2020-01-01',100,200),))
        costs=Costs(commission_bps=100,tax_schedule=schedule)
        held=buy_and_hold(self.bars,1000,.5,costs)
        sold=buy_and_hold(self.bars,1000,.5,costs,liquidate=True)
        self.assertEqual((sold[-1]['qx'],sold[-1]['qy']),(0,0))
        expected=(held[-1]['qx']*self.bars[-1].x+held[-1]['qy']*self.bars[-1].y)*.03
        self.assertAlmostEqual(sold[-1]['fees'],expected)
        self.assertAlmostEqual(sold[-1]['equity'],held[-1]['equity']-expected)
        self.assertAlmostEqual(sold[-1]['cash'],sold[-1]['equity'])
        blocked=[*self.bars[:-1],replace(self.bars[-1],y_tradable=False)]
        with self.assertRaisesRegex(ValueError,'exit execution unavailable'):
            buy_and_hold(blocked,1000,.5,costs,liquidate=True)
        self.assertEqual(len(buy_and_hold(blocked,1000,.5,costs)),3)
        with self.assertRaises(ValueError): buy_and_hold(self.bars,1000,.5,costs,liquidate=1)

    def test_cli_rejects_unavailable_entry(self):
        with tempfile.TemporaryDirectory() as d:
            source=os.path.join(d,'prices.csv'); output=os.path.join(d,'out.csv')
            with open(source,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['date','x','y','x_tradable'])
                w.writerows([[b.date,b.x,b.y,0 if i==0 else 1] for i,b in enumerate(self.bars)])
            cmd=[sys.executable,'-m','statarb.benchmark','--csv',source,'--start-date','2024-01-02','--liquidate','--output',output]
            proc=subprocess.run(cmd,capture_output=True,text=True)
            self.assertNotEqual(proc.returncode,0)
            self.assertIn('entry execution unavailable',proc.stderr)
            self.assertFalse(os.path.exists(output))

    def test_cli_alignment_and_input_protection(self):
        with tempfile.TemporaryDirectory() as d:
            source=os.path.join(d,'prices.csv'); output=os.path.join(d,'benchmark.csv')
            with open(source,'w',newline='') as stream:
                w=csv.writer(stream); w.writerow(['date','x','y'])
                for b in self.bars: w.writerow([b.date,b.x,b.y])
            cmd=[sys.executable,'-m','statarb.benchmark','--csv',source,'--start-date','2024-01-02','--liquidate','--output',output]
            result=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(json.loads(result.stdout)['bars'],3)
            self.assertTrue(json.loads(result.stdout)['liquidate'])
            self.assertGreater(json.loads(result.stdout)['exit_fees'],0)
            with open(output,newline='') as stream: self.assertEqual(len(list(csv.DictReader(stream))),3)
            self.assertNotEqual(subprocess.run(cmd[:-1]+[source],capture_output=True).returncode,0)
            cmd[cmd.index('2024-01-02')]='2024-01-01'
            self.assertNotEqual(subprocess.run(cmd,capture_output=True).returncode,0)


if __name__=='__main__': unittest.main()
