"""Exercise the dependency-free research pipeline as a user would run it."""
import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from statarb.data import synthetic


class ResearchPipelineTests(unittest.TestCase):
    def test_universe_pipeline_reconciles_across_reports(self):
        bars=synthetic(130)
        with tempfile.TemporaryDirectory() as directory:
            def path(name): return os.path.join(directory,name)
            long=path('long.csv'); wide=path('wide.csv'); meta=path('meta.csv'); manifest=path('manifest.json')
            opens=path('opens.csv'); volumes=path('volumes.csv'); fees=path('fees.csv')
            daily=path('daily.csv'); report=path('universe.json'); ledger=path('ledger.csv')
            exposure=path('exposure.json'); liquidity=path('liquidity.json'); bootstrap=path('bootstrap.json')
            with open(long,'w',newline='') as p,open(opens,'w',newline='') as o,open(volumes,'w',newline='') as v:
                pw,ow,vw=csv.writer(p),csv.writer(o),csv.writer(v)
                pw.writerow(['date','symbol','close','eligible','shortable','lot','dividend','split','volume'])
                ow.writerow(['date','X','Y']); vw.writerow(['date','X','Y'])
                for i,b in enumerate(bars):
                    x=b.x/2 if i>=40 else b.x
                    x_open=b.x_open/2 if i>=40 else b.x_open
                    pw.writerow([b.date,'X',x,1,1,1,0,2 if i==40 else 1,100000])
                    pw.writerow([b.date,'Y',b.y,1,1,1,0,1,100000])
                    ow.writerow([b.date,x_open,b.y_open]); vw.writerow([b.date,100000,100000])
            with open(fees,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['symbol','effective_date','buy_bps','sell_bps'])
                w.writerow(['X','2019-01-01',1,2]); w.writerow(['Y','2019-01-01',3,4])
            def run(module,*args):
                result=subprocess.run([sys.executable,'-m',module,*args],capture_output=True,text=True)
                self.assertEqual(result.returncode,0,f'{module}: {result.stderr}')
                return json.loads(result.stdout)
            run('statarb.ingest','--csv',long,'--output',wide,'--metadata-output',meta,
                '--manifest',manifest,'--source','synthetic','--price-basis','raw')
            run('statarb.universe','--csv',wide,'--metadata',meta,'--opens',opens,'--fill-at','open',
                '--symbol-fees',fees,'--screen-method','distance','--max-distance','1',
                '--formation','80','--test-size','25','--lookback','10','--entry','1.2',
                '--max-volume-fraction','.1','--impact-bps','100','--borrow-day-count','calendar',
                '--output',daily,'--report',report)
            trades=run('statarb.trades','--csv',daily,'--output',ledger)
            run('statarb.exposure','--csv',daily,'--initial-equity','1000000','--output',exposure)
            run('statarb.liquidity','--csv',daily,'--symbol-volumes',volumes,'--output',liquidity)
            run('statarb.bootstrap','--csv',daily,'--initial-equity','1000000',
                '--samples','20','--block-size','5','--output',bootstrap)
            with open(daily,newline='') as f: daily_rows=list(csv.DictReader(f))
            with open(report) as f: details=json.load(f)
            with open(exposure) as f: exposures=json.load(f)
            with open(liquidity) as f: volumes_report=json.load(f)
            with open(bootstrap) as f: boot=json.load(f)
            self.assertEqual(len(daily_rows),50)
            self.assertEqual(len(details['folds']),2)
            self.assertTrue(all(f['selected'] is not None for f in details['folds']))
            self.assertGreater(trades['summary']['closed_trades'],0)
            self.assertAlmostEqual(trades['summary']['closed_net_pnl'],float(daily_rows[-1]['equity'])-1000000,places=6)
            self.assertAlmostEqual(exposures['maximum_drawdown'],details['metrics']['max_drawdown'])
            self.assertEqual(volumes_report['unassessed'],0)
            self.assertGreater(volumes_report['order_legs'],0)
            self.assertGreater(details['metrics']['impact_cost'],0)
            self.assertAlmostEqual(trades['summary']['closed_impact_cost'],details['metrics']['impact_cost'])
            self.assertAlmostEqual(trades['summary']['closed_tax'],details['metrics']['tax'])
            self.assertEqual(boot['observations'],50)
            candidates=path('candidates.json'); nested_daily=path('nested.csv'); nested_report=path('nested.json')
            with open(candidates,'w') as f:
                json.dump([{'id':'spread','strategy':'spread','signal_mode':'reversion',
                            'lookback':10,'entry':1.2,'exit':.3},
                           {'id':'ratio','strategy':'ratio','signal_mode':'reversion',
                            'lookback':10,'entry':1.2,'exit':.3}],f)
            run('statarb.nested_universe','--csv',wide,'--metadata',meta,'--opens',opens,'--fill-at','open',
                '--symbol-fees',fees,'--screen-method','distance','--max-distance','1','--candidates',candidates,
                '--formation','80','--validation','20','--test-size','25','--objective','total_return',
                '--min-trades','0','--max-volume-fraction','.1','--impact-bps','100',
                '--output',nested_daily,'--report',nested_report)
            nested_trades=run('statarb.trades','--csv',nested_daily,'--output',path('nested-trades.csv'))
            with open(nested_report) as f: nested_details=json.load(f)
            self.assertEqual(len(nested_details['folds']),2)
            self.assertTrue(all(fold['selected'] is not None for fold in nested_details['folds']))
            self.assertAlmostEqual(nested_trades['summary']['closed_net_pnl'],
                                   nested_details['metrics']['total_return']*1000000,places=6)
            portfolio_daily=path('nested-portfolio.csv'); portfolio_pairs=path('nested-pairs.csv')
            portfolio_report=path('nested-portfolio.json'); portfolio_trades=path('nested-portfolio-trades.csv')
            run('statarb.nested_portfolio','--csv',wide,'--metadata',meta,'--opens',opens,'--fill-at','open',
                '--symbol-fees',fees,'--screen-method','distance','--max-distance','1','--candidates',candidates,
                '--formation','80','--validation','20','--test-size','25','--objective','total_return',
                '--min-trades','0','--max-volume-fraction','.1','--impact-bps','100',
                '--borrow-day-count','calendar','--max-sleeve-fraction','.4',
                '--output',portfolio_daily,'--pair-daily',portfolio_pairs,'--report',portfolio_report,
                '--trades',portfolio_trades)
            run('statarb.portfolio_exposure','--portfolio',portfolio_daily,'--pair-daily',portfolio_pairs,
                '--selection-report',portfolio_report,'--output',path('nested-portfolio-exposure.json'))
            run('statarb.portfolio_liquidity','--portfolio',portfolio_daily,'--pair-daily',portfolio_pairs,
                '--selection-report',portfolio_report,'--symbol-volumes',volumes,
                '--output',path('nested-portfolio-liquidity.json'))
            with open(portfolio_report) as f: portfolio_details=json.load(f)
            with open(portfolio_trades,newline='') as f: portfolio_ledger=list(csv.DictReader(f))
            self.assertEqual(len(portfolio_details['folds']),2)
            self.assertTrue(all(fold['selected_strategy'] is not None for fold in portfolio_details['folds']))
            self.assertTrue(all(fold['reserve_cash'] > 0 for fold in portfolio_details['folds']))
            self.assertGreater(portfolio_details['metrics']['impact_cost'],0)
            self.assertAlmostEqual(sum(float(t['net_pnl']) for t in portfolio_ledger),
                                   portfolio_details['metrics']['total_return']*1000000,places=6)
            self.assertAlmostEqual(sum(float(t['impact_cost']) for t in portfolio_ledger),
                                   portfolio_details['metrics']['impact_cost'])
            for row in daily_rows:
                if row['signal_date']: self.assertLess(row['signal_date'],row['date'])
                if row['sizing_date']: self.assertLess(row['sizing_date'],row['date'])


if __name__=='__main__': unittest.main()
