import csv
from dataclasses import replace
import os
import json
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from statarb import Bar, Config, Costs, backtest
from statarb.data import read_csv, synthetic
from statarb.ingest import convert, read_long
from statarb.metadata import SymbolDay, read_metadata
from statarb.sensitivity import run_sensitivity, scale_costs
from statarb.universe import walk_forward_universe

class BorrowModelTests(unittest.TestCase):
    def setUp(self):
        self.history=[Bar('2020-01-01',10,10),Bar('2020-01-02',10,10),Bar('2020-01-03',10,13)]
        self.bars=[Bar('2020-01-06',10,13),Bar('2020-01-07',10,13),Bar('2020-01-08',10,13)]
        self.cfg=Config(lookback=3,entry=1,exit=.1,initial_cash=1000)

    def test_quantity_limit_is_checked_after_lot_rounding_atomically(self):
        cfg=replace(self.cfg,lot_x=10,lot_y=10)
        bars=[replace(b,y_borrow_limit=39) for b in self.bars]
        rows=backtest(bars,0,1,cfg,Costs(),self.history)
        self.assertEqual(rows[0]['reject_reason'],'borrow_limit')
        self.assertEqual((rows[0]['qx'],rows[0]['qy'],rows[0]['turnover']),(0,0,0))
        bars=[replace(b,y_borrow_limit=40) for b in self.bars]
        rows=backtest(bars,0,1,cfg,Costs(),self.history)
        self.assertEqual((rows[0]['qx'],rows[0]['qy']),(40,-40))

    def test_split_day_limits_use_post_split_share_units(self):
        cfg=replace(self.cfg,lot_y=10)
        bars=[Bar('2020-01-06',10,6.5,y_split=2,y_borrow_limit=79),
              Bar('2020-01-07',10,6.5,y_borrow_limit=79),Bar('2020-01-08',10,6.5,y_borrow_limit=79)]
        rows=backtest(bars,0,1,cfg,Costs(),self.history)
        self.assertEqual(rows[0]['reject_reason'],'borrow_limit')
        bars[0]=replace(bars[0],y_borrow_limit=80)
        rows=backtest(bars,0,1,cfg,Costs(),self.history)
        self.assertEqual(rows[0]['qy'],-80)

    def test_recall_forces_pair_exit_and_blocks_new_borrow(self):
        bars=[self.bars[0],replace(self.bars[1],y_recall=True),self.bars[2]]
        rows=backtest(bars,0,1,self.cfg,Costs(commission_bps=100),self.history)
        self.assertEqual(rows[0]['state'],-1)
        self.assertEqual(rows[1]['state'],0)
        self.assertEqual(rows[1]['exit_reason'],'borrow_recall')
        self.assertEqual((rows[1]['qx'],rows[1]['qy']),(0,0))
        self.assertGreater(rows[1]['fees'],0)
        bars=[replace(self.bars[0],y_recall=True),*self.bars[1:]]
        rows=backtest(bars,0,1,self.cfg,Costs(),self.history)
        self.assertEqual(rows[0]['reject_reason'],'borrow_recall_pending')
        self.assertEqual(rows[0]['turnover'],0)
        bars=[self.bars[0],replace(self.bars[1],x_recall=True),self.bars[2]]
        rows=backtest(bars,0,1,self.cfg,Costs(),self.history)
        self.assertEqual(rows[1]['state'],-1) # x is long, so x recall is irrelevant

    def test_recall_priority_and_invalid_inputs(self):
        bars=[self.bars[0],replace(self.bars[1],y_recall=True),self.bars[2]]
        rows=backtest(bars,0,1,replace(self.cfg,max_holding_bars=1),Costs(),self.history)
        self.assertEqual(rows[1]['exit_reason'],'borrow_recall')
        bars=[self.bars[0],self.bars[1],replace(self.bars[2],y_recall=True)]
        rows=backtest(bars,0,1,self.cfg,Costs(),self.history,liquidate=True)
        self.assertEqual(rows[2]['exit_reason'],'fold_end')
        for field,value in (('x_borrow_limit',-1),('y_borrow_bps',float('nan')),('x_recall',1)):
            bad=[replace(self.bars[0],**{field:value}),*self.bars[1:]]
            with self.assertRaises(ValueError): backtest(bad,0,1,self.cfg,Costs(),self.history)
        with self.assertRaises(ValueError): Costs(specific_borrow_scale=-1)

    def test_prior_close_specific_rate_and_scale(self):
        bars=[replace(self.bars[0],y_borrow_bps=25200),replace(self.bars[1],y_borrow_bps=0),self.bars[2]]
        costs=Costs(annual_borrow_bps=100,specific_borrow_scale=2)
        rows=backtest(bars,0,1,self.cfg,costs,self.history)
        expected=(1000/23)*13*25200*2/10000/252
        self.assertAlmostEqual(rows[1]['borrow_y'],expected)
        self.assertEqual(rows[1]['borrow_x'],0)
        self.assertAlmostEqual(rows[1]['borrow'],expected)
        changed=list(bars); changed[1]=replace(changed[1],y_borrow_bps=25200)
        later=backtest(changed,0,1,self.cfg,costs,self.history)
        self.assertEqual(rows[1]['borrow'],later[1]['borrow'])
        self.assertGreater(later[2]['borrow'],rows[2]['borrow'])
        fallback=backtest(self.bars,0,1,self.cfg,Costs(annual_borrow_bps=25200),self.history)
        self.assertAlmostEqual(fallback[1]['borrow'],expected/2)

    def test_calendar_borrow_charges_elapsed_days_at_prior_rate(self):
        bars=[replace(self.bars[0],date='2020-01-10',y_borrow_bps=3650),
              replace(self.bars[1],date='2020-01-13',y_borrow_bps=0),
              replace(self.bars[2],date='2020-01-14',y_borrow_bps=0)]
        cfg=replace(self.cfg,borrow_day_count='calendar')
        rows=backtest(bars,0,1,cfg,Costs(),self.history)
        notional=(1000/23)*13
        self.assertAlmostEqual(rows[1]['borrow'],notional*.365*3/365)
        self.assertEqual(rows[2]['borrow'],0)
        bar_rows=backtest(bars,0,1,self.cfg,Costs(),self.history)
        self.assertAlmostEqual(bar_rows[1]['borrow'],notional*.365/252)
        with self.assertRaises(ValueError): replace(cfg,borrow_day_count='invalid')

    def test_calendar_option_reported_in_pair_cli(self):
        with tempfile.TemporaryDirectory() as directory:
            out=os.path.join(directory,'daily.csv')
            result=subprocess.run([sys.executable,'-m','statarb','--borrow-day-count','calendar',
                                   '--output',out],check=True,capture_output=True,text=True)
            self.assertEqual(json.loads(result.stdout)['borrow_day_count'],'calendar')

    def test_borrow_sensitivity_scales_symbol_specific_rates(self):
        bars=[replace(b,x_borrow_bps=300,y_borrow_bps=300) for b in synthetic(130)]
        cfg=Config(lookback=10,entry=1.2,exit=.3,initial_cash=10000)
        base=Costs(annual_borrow_bps=500)
        report=run_sensitivity(bars,80,25,cfg,base,[0],[0,1,2])
        borrows=[s['metrics']['borrow'] for s in report['scenarios']]
        self.assertEqual(borrows[0],0)
        self.assertGreater(borrows[1],0); self.assertGreater(borrows[2],borrows[1])
        self.assertEqual(scale_costs(base,1,2).specific_borrow_scale,2)

    def test_pair_csv_optional_fields_are_strict(self):
        with tempfile.TemporaryDirectory() as directory:
            path=os.path.join(directory,'pair.csv')
            with open(path,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['date','x','y','y_borrow_limit','y_borrow_bps','y_recall'])
                for i,b in enumerate(self.bars): w.writerow([b.date,b.x,b.y,100,250,i==1])
            rows=read_csv(path)
            self.assertEqual((rows[1].y_borrow_limit,rows[1].y_borrow_bps,rows[1].y_recall),(100,250,True))
            with open(path,'a') as f: f.write('2020-01-09,10,13,,250,false\n')
            with self.assertRaisesRegex(ValueError,'requires a value'): read_csv(path)

    def test_end_to_end_borrow_inputs_in_cli(self):
        bars=synthetic(130)
        with tempfile.TemporaryDirectory() as directory:
            pair=os.path.join(directory,'pair.csv'); report=os.path.join(directory,'sensitivity.json')
            with open(pair,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['date','x','y','x_borrow_bps','y_borrow_bps'])
                for b in bars: w.writerow([b.date,b.x,b.y,300,600])
            subprocess.run([sys.executable,'-m','statarb.sensitivity','--csv',pair,'--formation','80','--test-size','25','--lookback','10','--entry','1.2','--fee-scales','0','--borrow-scales','0','1','--output',report],check=True,capture_output=True,text=True)
            with open(report) as f: scenarios=json.load(f)['scenarios']
            self.assertEqual(scenarios[0]['metrics']['borrow'],0)
            self.assertGreater(scenarios[1]['metrics']['borrow'],0)
            try: import statsmodels
            except ImportError: return
            source=os.path.join(directory,'long.csv'); wide=os.path.join(directory,'wide.csv'); meta=os.path.join(directory,'meta.csv'); results=os.path.join(directory,'results.csv'); detail=os.path.join(directory,'detail.json')
            with open(source,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['date','symbol','close','eligible','shortable','lot','dividend','split','borrow_limit','borrow_bps','recall'])
                for b in bars:
                    for symbol,price in (('X',b.x),('Y',b.y)):
                        w.writerow([b.date,symbol,price,1,1,1,0,1,0,300,0])
            subprocess.run([sys.executable,'-m','statarb.ingest','--csv',source,'--output',wide,'--metadata-output',meta,'--source','synthetic','--price-basis','raw'],check=True,capture_output=True,text=True)
            subprocess.run([sys.executable,'-m','statarb.universe','--csv',wide,'--metadata',meta,'--formation','80','--test-size','25','--lookback','10','--entry','1.2','--max-q','1','--output',results,'--report',detail],check=True,capture_output=True,text=True)
            with open(results,newline='') as f: rows=list(csv.DictReader(f))
            self.assertTrue(any(row['reject_reason']=='borrow_limit' for row in rows))
            self.assertTrue(all(float(row['turnover'])==0 for row in rows))

    def test_optional_long_metadata_roundtrip_and_universe_recall(self):
        bars=synthetic(130); names=['X','Y']
        observations=[(b.date,[b.x,b.y]) for b in bars]
        metadata={(d,n):SymbolDay(True,True,1,0,1,10000,300,False) for d,_ in observations for n in names}
        cfg=Config(lookback=10,entry=1.2,exit=.3,initial_cash=10000)
        selected={'x':'X','y':'Y','alpha':10,'beta':1.2,'p_adjusted_bh':.001,'status':'ok'}
        with patch('statarb.universe.screen',return_value=[selected]):
            baseline,_,_=walk_forward_universe(names,observations,80,25,cfg,Costs(),metadata=metadata)
            i=next(i for i in range(1,24) if baseline[i-1]['state']!=0)
            short='X' if baseline[i-1]['qx']<0 else 'Y'
            day=observations[80+i][0]
            updated=dict(metadata); updated[(day,short)]=replace(updated[(day,short)],recall=True)
            rows,_,_=walk_forward_universe(names,observations,80,25,cfg,Costs(),metadata=updated)
        self.assertEqual(rows[i]['exit_reason'],'borrow_recall')
        with tempfile.TemporaryDirectory() as directory:
            path=os.path.join(directory,'long.csv'); output=os.path.join(directory,'meta.csv')
            with open(path,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['date','symbol','close','eligible','shortable','lot','dividend','split','borrow_limit','borrow_bps','recall'])
                for day,values in observations[:3]:
                    for name,price in zip(names,values): w.writerow([day,name,price,1,1,1,0,1,100,300,1 if name=='X' else 0])
            days,syms,records=read_long(path,True)
            _,meta,_=convert(days,syms,records,require_metadata=True)
            with open(output,'w',newline='') as f:
                w=csv.DictWriter(f,fieldnames=list(meta[0])); w.writeheader(); w.writerows(meta)
            loaded=read_metadata(output,syms,observations[:3])
            self.assertEqual((loaded[(days[0],'X')].borrow_limit,loaded[(days[0],'X')].borrow_bps,loaded[(days[0],'X')].recall),(100,300,True))
            with open(output) as f: contents=f.read()
            with open(output,'w') as f: f.write(contents.replace(',100.0,300.0,1',',,300.0,1',1))
            with self.assertRaises(ValueError): read_metadata(output,syms,observations[:3])

if __name__=='__main__': unittest.main()
