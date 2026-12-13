import argparse, csv, hashlib, json, sys
from dataclasses import asdict
from .core import Config, Costs, backtest, fit_ols, metrics
from .data import read_csv, synthetic, require_volume
from .walkforward import walk_forward
from .fees import read_schedule
from pathlib import Path

def file_hash(path):
    if path is None: return None
    digest=hashlib.sha256()
    with open(path,'rb') as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b''): digest.update(chunk)
    return digest.hexdigest()


def main():
    p=argparse.ArgumentParser(description='Out-of-sample fixed-hedge pairs backtest')
    p.add_argument('--csv',help='CSV with date,x,y; omit for synthetic demonstration')
    p.add_argument('--formation',type=int,default=200)
    p.add_argument('--strategy',choices=['spread','ratio'],default='spread')
    p.add_argument('--signal-mode',choices=['reversion','momentum'],default='reversion')
    p.add_argument('--signal-scale',choices=['standard','mad'],default='standard',help='mean/stdev or median/MAD signal normalization')
    p.add_argument('--signal-lag',type=int,default=1,help='bars between signal close and fill')
    p.add_argument('--fill-at',choices=['open','close'],default='close',help='open requires x_open,y_open on each test row')
    p.add_argument('--walk-forward-bars',type=int,help='refit on rolling formation windows; liquidate at each test fold end')
    p.add_argument('--lookback',type=int,default=20)
    p.add_argument('--entry',type=float,default=2.0)
    p.add_argument('--exit',type=float,default=0.5)
    p.add_argument('--stop-z',type=float,help='adverse prior-close z-score stop')
    p.add_argument('--max-trade-loss',type=float,help='exit after prior-close loss exceeds this fraction of entry equity')
    p.add_argument('--take-profit',type=float,help='exit after prior-close gain reaches this fraction of entry equity')
    p.add_argument('--max-holding-bars',type=int,help='maximum fill-to-fill holding intervals')
    p.add_argument('--cooldown-bars',type=int,default=0,help='full bars after exit with no new entries')
    p.add_argument('--commission-bps',type=float,default=3)
    p.add_argument('--fee-schedule',help='CSV effective_date,buy_bps,sell_bps; replaces --tax-bps')
    p.add_argument('--fee-schedule-x',help='override common schedule for x')
    p.add_argument('--fee-schedule-y',help='override common schedule for y')
    p.add_argument('--tax-bps',type=float,default=10.85,help='approximate HK per-side tax/levy/fee in bps; verify for your dates and instrument')
    p.add_argument('--slippage-bps',type=float,default=5)
    p.add_argument('--impact-bps',type=float,default=0.,help='impact bps at order size equal to prior-bar volume')
    p.add_argument('--lot-x',type=int,help='board lot for x; omit for fractional shares')
    p.add_argument('--lot-y',type=int,help='board lot for y; omit for fractional shares')
    p.add_argument('--dividend-withholding',type=float,default=0.,help='fraction withheld from long dividend credits')
    p.add_argument('--borrow-bps',type=float,default=300)
    p.add_argument('--max-volume-fraction',type=float,help='maximum entry shares as fraction of prior-bar volume per leg')
    p.add_argument('--max-entry-imbalance',type=float,help='maximum absolute net/gross notional at entry sizing prices')
    p.add_argument('--borrow-day-count',choices=['bars','calendar'],default='bars',help='borrow accrual per bar or ACT/365 calendar days')
    p.add_argument('--output',default='results.csv')
    p.add_argument('--report',help='optional JSON experiment report with configuration and hashes')
    a=p.parse_args()
    input_paths=[Path(path).resolve() for path in (a.csv,a.fee_schedule,a.fee_schedule_x,a.fee_schedule_y) if path]
    outputs=[Path(a.output).resolve()]+([Path(a.report).resolve()] if a.report else [])
    if len(set(outputs))!=len(outputs) or any(path in input_paths for path in outputs):
        p.error('output and report paths must be distinct from one another and input files')
    hashes={name:file_hash(path) for name,path in (('prices',a.csv),('fee_schedule',a.fee_schedule),
                                                   ('fee_schedule_x',a.fee_schedule_x),('fee_schedule_y',a.fee_schedule_y))} if a.report else None
    bars=read_csv(a.csv) if a.csv else synthetic()
    if a.max_volume_fraction is not None or a.impact_bps: require_volume(bars)
    if a.formation < max(3,a.lookback) or len(bars)-a.formation < 3: p.error('formation must cover lookback and leave at least three test bars')
    train,test=bars[:a.formation],bars[a.formation:]
    config=Config(lookback=a.lookback,strategy=a.strategy,entry=a.entry,exit=a.exit,lot_x=a.lot_x,lot_y=a.lot_y,stop_z=a.stop_z,max_trade_loss=a.max_trade_loss,take_profit=a.take_profit,max_holding_bars=a.max_holding_bars,cooldown_bars=a.cooldown_bars,signal_mode=a.signal_mode,signal_scale=a.signal_scale,signal_lag=a.signal_lag,fill_at=a.fill_at,borrow_day_count=a.borrow_day_count,max_volume_fraction=a.max_volume_fraction,max_entry_imbalance=a.max_entry_imbalance,dividend_withholding=a.dividend_withholding)
    alpha,beta=fit_ols(train) if a.strategy == "spread" else (0.0,1.0)
    schedule=read_schedule(a.fee_schedule) if a.fee_schedule else None
    x_schedule=read_schedule(a.fee_schedule_x) if a.fee_schedule_x else None
    y_schedule=read_schedule(a.fee_schedule_y) if a.fee_schedule_y else None
    costs=Costs(a.commission_bps,a.tax_bps,a.slippage_bps,a.borrow_bps,schedule,
                x_tax_schedule=x_schedule,y_tax_schedule=y_schedule,impact_bps_at_full_volume=a.impact_bps)
    if a.walk_forward_bars is not None:
        rows,folds,tail=walk_forward(bars,a.formation,a.walk_forward_bars,config,costs)
    else:
        rows=backtest(test,alpha,beta,config,costs,train)
        folds,tail=[],0
    with open(a.output,'w',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=rows[0].keys()); writer.writeheader(); writer.writerows(rows)
    summary={'strategy':a.strategy,'signal_mode':a.signal_mode,'signal_scale':a.signal_scale,'signal_lag':a.signal_lag,'fill_at':a.fill_at,'borrow_day_count':a.borrow_day_count,'data':'csv' if a.csv else 'synthetic','formation_end':train[-1].date,'test_start':test[0].date,'alpha':alpha,'beta':beta,'costs':asdict(costs),'metrics':metrics(rows,config.initial_cash,config.periods_per_year),'folds':folds,'untested_tail_bars':tail,'output':a.output}
    if a.report:
        report={**summary,'schema_version':1,'config':asdict(config),'formation_bars':a.formation,
                'walk_forward_bars':a.walk_forward_bars,'input_start':bars[0].date,'input_end':bars[-1].date,
                'result_start':rows[0]['date'],'result_end':rows[-1]['date'],
                'input_sha256':hashes,'output_sha256':file_hash(a.output),
                'synthetic_parameters':{'n':500,'seed':42} if not a.csv else None,
                'python_version':sys.version.split()[0]}
        with open(a.report,'w',encoding='utf-8') as stream:
            json.dump(report,stream,indent=2,allow_nan=False); stream.write('\n')
    print(json.dumps(summary,indent=2,allow_nan=False))
def cli():
    try:
        main()
    except (OSError, ValueError) as exc:
        print(f'error: {exc}', file=sys.stderr)
        sys.exit(2)


if __name__=='__main__': cli()
