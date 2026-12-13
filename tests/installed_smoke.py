"""Smoke-test the installed distribution outside the source checkout.

Called explicitly after installation by CI; intentionally not a unittest module.
All inputs are synthetic and no network is used.
"""
import csv
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def main():
    with tempfile.TemporaryDirectory() as directory:
        root=Path(directory)
        def path(name): return str(root/name)
        def run(module,*args):
            result=subprocess.run([sys.executable,'-I','-m',module,*args],cwd=directory,
                                  capture_output=True,text=True)
            if result.returncode:
                raise RuntimeError(f'{module} failed ({result.returncode}):\n{result.stderr}')
            return result.stdout
        located=subprocess.run([sys.executable,'-I','-c','import statarb; print(statarb.__file__)'],
                               cwd=directory,capture_output=True,text=True)
        if located.returncode: raise RuntimeError(located.stderr)
        installed_path=Path(located.stdout.strip()).resolve()
        checkout=Path(__file__).resolve().parents[1]
        if installed_path.is_relative_to(checkout):
            raise RuntimeError('smoke test requires a non-editable installation outside the checkout')
        modules=['statarb','statarb.attach_volume','statarb.attribution','statarb.audit','statarb.benchmark','statarb.bootstrap',
                 'statarb.diagnostics','statarb.drawdowns','statarb.expand_metadata','statarb.exposure','statarb.hk_fee_estimate',
                 'statarb.ingest','statarb.liquidity','statarb.merge_csv','statarb.manifest','statarb.market_exposure','statarb.nested',
                 'statarb.nested_portfolio','statarb.nested_universe','statarb.order_export',
                 'statarb.portfolio','statarb.portfolio_exposure','statarb.portfolio_liquidity',
                 'statarb.relative_performance','statarb.screen','statarb.sensitivity','statarb.serial_risk','statarb.stationarity','statarb.stress','statarb.trades',
                 'statarb.universe','statarb.universe_benchmark','statarb.universe_sensitivity']
        for module in modules: run(module,'--help')
        generator='''import csv, sys
from datetime import date, timedelta
from statarb.data import synthetic
first, second=synthetic(130,42),synthetic(130,8)
origin=date.fromisoformat(first[0].date)
with open(sys.argv[1],'w',newline='') as p, open(sys.argv[2],'w',newline='') as v:
    prices, volumes=csv.writer(p),csv.writer(v)
    prices.writerow(['date','X','Y','Z','W']); volumes.writerow(['date','X','Y','Z','W'])
    for a,b in zip(first,second):
        day=(date(2024,1,1)+(date.fromisoformat(a.date)-origin)).isoformat()
        prices.writerow([day,a.x,a.y,b.x,b.y]); volumes.writerow([day,100000,100000,100000,100000])
'''
        generated=subprocess.run([sys.executable,'-I','-c',generator,path('wide.csv'),path('volumes.csv')],
                                 cwd=directory,capture_output=True,text=True)
        if generated.returncode: raise RuntimeError(generated.stderr)
        with open(path('candidates.json'),'w',encoding='utf-8') as f:
            json.dump([{'id':'ratio','strategy':'ratio','signal_mode':'reversion',
                        'lookback':10,'entry':1.2,'exit':.3}],f)
        with open(path('classes.csv'),'w',newline='',encoding='utf-8') as f:
            writer=csv.writer(f); writer.writerow(['symbol','effective_date','stamp_eligible'])
            writer.writerows([[s,'2023-01-01',1] for s in ('X','Y','Z','W')])
        with open(path('wide.csv'),newline='',encoding='utf-8') as f: price_rows=list(csv.DictReader(f))
        for symbol in ('X','Y'):
            with open(path(symbol+'.csv'),'w',newline='',encoding='utf-8') as f:
                writer=csv.writer(f); writer.writerow(['Date','Close','Volume'])
                writer.writerows([row['date'],row[symbol],100000] for row in price_rows)
        run('statarb.merge_csv','--symbol','X',path('X.csv'),'--symbol','Y',path('Y.csv'),
            '--source','synthetic','--price-basis','raw','--date-column','Date','--close-column','Close',
            '--volume-column','Volume','--output',path('merged.csv'),
            '--volumes',path('merged-volumes.csv'),'--manifest',path('merge.json'))
        with open(path('merge.json'),encoding='utf-8') as f: merged=json.load(f)
        if merged['dates']!=len(price_rows) or merged['missing']['X']['close']:
            raise RuntimeError('installed merge adapter produced unexpected coverage')
        with open(path('reference.csv'),'w',newline='',encoding='utf-8') as f:
            writer=csv.writer(f); writer.writerow(['symbol','effective_date','eligible','shortable','lot','known_date'])
            writer.writerows([[symbol,'2023-01-01',1,1,1,'2022-12-31'] for symbol in ('X','Y')])
        with open(path('actions.csv'),'w',newline='',encoding='utf-8') as f:
            writer=csv.writer(f); writer.writerow(['date','symbol','dividend','split'])
            for row in price_rows:
                for symbol in ('X','Y'): writer.writerow([row['date'],symbol,0,1])
        run('statarb.expand_metadata','--prices',path('merged.csv'),'--reference',path('reference.csv'),
            '--actions',path('actions.csv'),'--output',path('metadata.csv'))
        run('statarb.attach_volume','--prices',path('merged.csv'),'--metadata',path('metadata.csv'),
            '--volumes',path('merged-volumes.csv'),'--output',path('metadata-with-volume.csv'))
        run('statarb.audit','--csv',path('wide.csv'),'--output',path('audit.json'))
        run('statarb.nested_portfolio','--csv',path('wide.csv'),'--candidates',path('candidates.json'),
            '--formation','80','--validation','20','--test-size','25','--objective','total_return',
            '--min-trades','0','--screen-method','distance','--max-distance','1','--max-pairs','2',
            '--pair-selection','max_cardinality','--output',path('daily.csv'),
            '--pair-daily',path('sleeves.csv'),'--report',path('portfolio.json'),'--trades',path('trades.csv'))
        with open(path('groups.csv'),'w',newline='',encoding='utf-8') as f:
            writer=csv.writer(f); writer.writerow(['date','symbol','group'])
            for row in price_rows:
                for symbol in ('X','Y','Z','W'): writer.writerow([row['date'],symbol,'A' if symbol in ('X','Y') else 'B'])
        run('statarb.portfolio_exposure','--portfolio',path('daily.csv'),'--pair-daily',path('sleeves.csv'),
            '--selection-report',path('portfolio.json'),'--group-metadata',path('groups.csv'),'--output',path('exposure.json'))
        with open(path('scenarios.csv'),'w',newline='',encoding='utf-8') as f:
            writer=csv.writer(f); writer.writerow(['scenario','symbol','shock'])
            writer.writerows([['down',symbol,-.1] for symbol in ('X','Y','Z','W')])
        run('statarb.stress','--exposure',path('exposure.json'),'--scenarios',path('scenarios.csv'),
            '--output',path('stress.json'))
        with open(path('group-scenarios.csv'),'w',newline='',encoding='utf-8') as f:
            writer=csv.writer(f); writer.writerow(['scenario','group','shock'])
            writer.writerows([['sector','A',-.1],['sector','B',.1]])
        run('statarb.stress','--exposure',path('exposure.json'),'--group-scenarios',path('group-scenarios.csv'),
            '--output',path('group-stress.json'))
        run('statarb.attribution','--portfolio',path('daily.csv'),'--pair-daily',path('sleeves.csv'),
            '--selection-report',path('portfolio.json'),'--output',path('attribution.json'),
            '--pair-summary',path('pair-summary.csv'))
        run('statarb.portfolio_liquidity','--portfolio',path('daily.csv'),'--pair-daily',path('sleeves.csv'),
            '--selection-report',path('portfolio.json'),'--symbol-volumes',path('volumes.csv'),
            '--output',path('liquidity.json'))
        run('statarb.order_export','--csv',path('sleeves.csv'),'--classifications',path('classes.csv'),
            '--output',path('orders.csv'))
        run('statarb.hk_fee_estimate','--csv',path('orders.csv'),'--output',path('fees.json'))
        run('statarb.drawdowns','--csv',path('daily.csv'),'--initial-equity','1000000','--output',path('drawdowns.json'))
        with open(path('weights.csv'),'w',newline='',encoding='utf-8') as f:
            writer=csv.writer(f); writer.writerow(['symbol','weight'])
            writer.writerows([['X',.4],['Y',.3],['Z',.2],['W',.1]])
        run('statarb.universe_benchmark','--csv',path('wide.csv'),'--start-date',price_rows[80]['date'],
            '--weights',path('weights.csv'),'--liquidate','--output',path('benchmark.csv'))
        run('statarb.relative_performance','--csv',path('daily.csv'),'--initial-equity','1000000',
            '--benchmark',path('benchmark.csv'),'--benchmark-initial-equity','1000000','--output',path('relative.json'))
        with open(path('portfolio.json'),encoding='utf-8') as f: report=json.load(f)
        with open(path('fees.json'),encoding='utf-8') as f: fees=json.load(f)
        if len(report['folds'])!=2 or fees['transactions']<=0:
            raise RuntimeError('installed pipeline did not produce expected folds and transactions')
        print(f"Installed-package smoke: {len(modules)} command help screens, {len(report['folds'])} folds, {fees['transactions']} simulated leg transactions")


if __name__=='__main__': main()
