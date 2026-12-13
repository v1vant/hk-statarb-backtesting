"""Rerun a fixed pair strategy across fee and borrow scenarios."""
from __future__ import annotations
import argparse
import json
import math
from dataclasses import asdict
from pathlib import Path
from .bootstrap import file_hash
from .core import Config, Costs, InsolvencyError, metrics, validate
from .data import read_csv, synthetic, require_volume
from .fees import TaxRate, TaxSchedule, read_schedule
from .trades import summarize, trade_ledger
from .walkforward import walk_forward


def scale_costs(base, fee_scale, borrow_scale):
    """Scale all proportional transaction charges separately from borrow."""
    if not all(math.isfinite(v) and v>=0 for v in (fee_scale,borrow_scale)):
        raise ValueError('multipliers must be finite and non-negative')
    def scaled(schedule):
        if schedule is None: return None
        return TaxSchedule(tuple(TaxRate(r.effective_date,r.buy_bps*fee_scale,r.sell_bps*fee_scale)
                                 for r in schedule.rates))
    return Costs(base.commission_bps*fee_scale,base.tax_bps*fee_scale,
                 base.slippage_bps*fee_scale,base.annual_borrow_bps*borrow_scale,scaled(base.tax_schedule),
                 base.specific_borrow_scale*borrow_scale,scaled(base.x_tax_schedule),scaled(base.y_tax_schedule),base.impact_bps_at_full_volume*fee_scale)


def run_sensitivity(bars, formation, test_size, config, base_costs, fee_scales, borrow_scales):
    """Run all predeclared scenarios; insolvencies remain visible, not discarded."""
    validate(bars)
    if type(formation) is not int or type(test_size) is not int or formation<max(3,config.lookback) or test_size<3:
        raise ValueError('formation must cover lookback; test_size must be at least three')
    if len(bars)-formation<3: raise ValueError('not enough test bars')
    if not fee_scales or not borrow_scales or len(fee_scales)*len(borrow_scales)>100:
        raise ValueError('supply between 1 and 100 scenarios')
    if len(set(fee_scales))!=len(fee_scales) or len(set(borrow_scales))!=len(borrow_scales):
        raise ValueError('duplicate scenario multipliers are not allowed')
    # Validate every scenario and schedule before running or writing any report.
    prepared=[(f,b,scale_costs(base_costs,f,b)) for f in fee_scales for b in borrow_scales]
    base_costs.validate_date(bars[formation].date)
    if config.fill_at=='open' and any(bar.x_open is None or bar.y_open is None for bar in bars[formation:]):
        raise ValueError('open fills require x_open and y_open on every test bar')
    scenarios=[]
    for fee_scale,borrow_scale,costs in prepared:
        scenario={'fee_scale':fee_scale,'borrow_scale':borrow_scale,'costs':asdict(costs)}
        try:
            rows,folds,tail=walk_forward(bars,formation,test_size,config,costs)
            scenario.update(status='ok',metrics=metrics(rows,config.initial_cash,config.periods_per_year),
                            trades=summarize(trade_ledger(rows)),folds=folds,untested_tail_bars=tail)
        except InsolvencyError as exc:
            scenario.update(status='insolvent',error={'date':exc.day,'stage':exc.stage,'equity':exc.equity})
        scenarios.append(scenario)
    return {'config':asdict(config),'base_costs':asdict(base_costs),'formation_bars':formation,'test_size':test_size,
            'input_start':bars[0].date,'input_end':bars[-1].date,'scenario_count':len(scenarios),'scenarios':scenarios}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--csv',help='pair CSV; omit for synthetic data')
    parser.add_argument('--formation',type=int,default=200)
    parser.add_argument('--test-size',type=int,default=63)
    parser.add_argument('--strategy',choices=['spread','ratio'],default='spread')
    parser.add_argument('--signal-mode',choices=['reversion','momentum'],default='reversion')
    parser.add_argument('--signal-scale',choices=['standard','mad'],default='standard',help='mean/stdev or median/MAD signal normalization')
    parser.add_argument('--signal-lag',type=int,default=1,help='bars between signal close and fill')
    parser.add_argument('--fill-at',choices=['close','open'],default='close')
    parser.add_argument('--lookback',type=int,default=20)
    parser.add_argument('--entry',type=float,default=2.)
    parser.add_argument('--exit',type=float,default=.5)
    parser.add_argument('--gross',type=float,default=1.)
    parser.add_argument('--initial-cash',type=float,default=1_000_000.)
    parser.add_argument('--lot-x',type=int)
    parser.add_argument('--lot-y',type=int)
    parser.add_argument('--stop-z',type=float)
    parser.add_argument('--max-trade-loss',type=float,help='exit after prior-close loss exceeds this fraction of entry equity')
    parser.add_argument('--take-profit',type=float,help='exit after prior-close gain reaches this fraction of entry equity')
    parser.add_argument('--max-holding-bars',type=int)
    parser.add_argument('--cooldown-bars',type=int,default=0)
    parser.add_argument('--commission-bps',type=float,default=3.)
    parser.add_argument('--tax-bps',type=float,default=10.85)
    parser.add_argument('--fee-schedule',help='CSV of effective_date,buy_bps,sell_bps')
    parser.add_argument('--fee-schedule-x',help='override common schedule for x')
    parser.add_argument('--fee-schedule-y',help='override common schedule for y')
    parser.add_argument('--slippage-bps',type=float,default=5.)
    parser.add_argument('--impact-bps',type=float,default=0.,help='impact bps at order size equal to prior-bar volume')
    parser.add_argument('--dividend-withholding',type=float,default=0.,help='fraction withheld from long dividend credits')
    parser.add_argument('--borrow-bps',type=float,default=300.)
    parser.add_argument('--max-volume-fraction',type=float,help='maximum entry shares as fraction of prior-bar volume per leg')
    parser.add_argument('--max-entry-imbalance',type=float,help='maximum absolute net/gross notional at entry sizing prices')
    parser.add_argument('--borrow-day-count',choices=['bars','calendar'],default='bars',help='borrow accrual per bar or ACT/365 calendar days')
    parser.add_argument('--fee-scales',type=float,nargs='+',default=[0.,1.,2.])
    parser.add_argument('--borrow-scales',type=float,nargs='+',default=[0.,1.,2.])
    parser.add_argument('--output',help='optional JSON report; also printed to stdout')
    args=parser.parse_args()
    try:
        inputs=[Path(p).resolve() for p in (args.csv,args.fee_schedule,args.fee_schedule_x,args.fee_schedule_y) if p]
        if args.output and Path(args.output).resolve() in inputs: raise ValueError('output must differ from input files')
        bars=read_csv(args.csv) if args.csv else synthetic()
        if args.max_volume_fraction is not None or args.impact_bps: require_volume(bars)
        config=Config(lookback=args.lookback,strategy=args.strategy,signal_mode=args.signal_mode,signal_scale=args.signal_scale,signal_lag=args.signal_lag,fill_at=args.fill_at,borrow_day_count=args.borrow_day_count,max_volume_fraction=args.max_volume_fraction,max_entry_imbalance=args.max_entry_imbalance,
                      entry=args.entry,exit=args.exit,gross=args.gross,initial_cash=args.initial_cash,
                      lot_x=args.lot_x,lot_y=args.lot_y,stop_z=args.stop_z,max_trade_loss=args.max_trade_loss,take_profit=args.take_profit,
                      max_holding_bars=args.max_holding_bars,cooldown_bars=args.cooldown_bars,dividend_withholding=args.dividend_withholding)
        schedule=read_schedule(args.fee_schedule) if args.fee_schedule else None
        x_schedule=read_schedule(args.fee_schedule_x) if args.fee_schedule_x else None
        y_schedule=read_schedule(args.fee_schedule_y) if args.fee_schedule_y else None
        costs=Costs(args.commission_bps,args.tax_bps,args.slippage_bps,args.borrow_bps,schedule,
                    x_tax_schedule=x_schedule,y_tax_schedule=y_schedule,impact_bps_at_full_volume=args.impact_bps)
        report=run_sensitivity(bars,args.formation,args.test_size,config,costs,args.fee_scales,args.borrow_scales)
        report.update(data='csv' if args.csv else 'synthetic',input_sha256=file_hash(args.csv) if args.csv else None,
                      fee_schedule_sha256=file_hash(args.fee_schedule) if args.fee_schedule else None,
                      fee_schedule_x_sha256=file_hash(args.fee_schedule_x) if args.fee_schedule_x else None,
                      fee_schedule_y_sha256=file_hash(args.fee_schedule_y) if args.fee_schedule_y else None)
        encoded=json.dumps(report,indent=2,allow_nan=False)
        if args.output:
            with open(args.output,'w',encoding='utf-8') as f: f.write(encoded+'\n')
    except (OSError,ValueError) as exc:
        parser.error(str(exc))
    print(encoded)

if __name__=='__main__': main()
