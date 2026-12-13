"""Rerun universe selection across capital, transaction-cost and borrow scenarios."""
from __future__ import annotations
import argparse
import json
import math
from dataclasses import asdict, replace
from itertools import groupby, product
from pathlib import Path
from .bootstrap import file_hash
from .core import Config, Costs, InsolvencyError, metrics
from .fees import TaxRate, TaxSchedule, read_schedule, read_symbol_schedules
from .metadata import read_metadata
from .portfolio import SleeveInsolvencyError, walk_forward_portfolio
from .screen import read_universe
from .sensitivity import scale_costs
from .trades import summarize, trade_ledger
from .universe import walk_forward_universe


def _scales(values, name, positive=False):
    if not values or any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v)
                         or (v<=0 if positive else v<0) for v in values):
        raise ValueError(f'{name} must contain finite {"positive" if positive else "nonnegative"} numbers')
    if len(set(values))!=len(values): raise ValueError(f'{name} must not contain duplicates')


def _scale_symbol_fees(schedules, multiplier):
    if schedules is None: return None
    if any(not isinstance(schedule,TaxSchedule) for schedule in schedules.values()):
        raise ValueError('symbol schedules must be TaxSchedule instances')
    return {name:TaxSchedule(tuple(TaxRate(rate.effective_date,rate.buy_bps*multiplier,rate.sell_bps*multiplier)
                                   for rate in schedule.rates)) for name,schedule in schedules.items()}


def universe_sensitivity(names, observations, formation, test_size, config, base_costs,
                         capital_scales, fee_scales, borrow_scales, *, max_q=.05, metadata=None,
                         allow_missing=False, symbol_fees=None, open_observations=None,
                         fdr_method='bh', screen_method='cointegration', max_distance=.01, same_group=False, min_avg_turnover=0.0,
                         portfolio_pairs=None, allocation_method='equal', volatility_floor=.0001, max_sleeve_fraction=None, pair_selection='greedy', max_half_life=None, min_half_life=None):
    """Run a predeclared grid; screen only on formation data and preserve insolvencies."""
    if portfolio_pairs is not None and (type(portfolio_pairs) is not int or portfolio_pairs<1):
        raise ValueError('portfolio_pairs must be a positive integer or None')
    if portfolio_pairs is None and (allocation_method!='equal' or max_sleeve_fraction is not None or pair_selection!='greedy'):
        raise ValueError('allocation, sleeve limit or pair selection requires portfolio_pairs')
    _scales(capital_scales,'capital_scales',positive=True)
    _scales(fee_scales,'fee_scales'); _scales(borrow_scales,'borrow_scales')
    if len(capital_scales)*len(fee_scales)*len(borrow_scales)>100:
        raise ValueError('at most 100 scenarios are supported')
    prepared=[]
    for capital_scale,fee_scale,borrow_scale in product(capital_scales,fee_scales,borrow_scales):
        initial_cash=config.initial_cash*capital_scale
        if not math.isfinite(initial_cash) or initial_cash<=0: raise ValueError('scaled capital must be finite and positive')
        prepared.append((capital_scale,fee_scale,borrow_scale,replace(config,initial_cash=initial_cash),
                         scale_costs(base_costs,fee_scale,borrow_scale),_scale_symbol_fees(symbol_fees,fee_scale)))
    cache={}; scenarios=[]
    for capital_scale,fee_scale,borrow_scale,scenario_config,costs,fees in prepared:
        result={'capital_scale':capital_scale,'fee_scale':fee_scale,'borrow_scale':borrow_scale,
                'initial_cash':scenario_config.initial_cash,'costs':asdict(costs)}
        try:
            if portfolio_pairs is None:
                rows,folds,tail=walk_forward_universe(names,observations,formation,test_size,scenario_config,costs,max_q,
                                                      metadata,allow_missing,fees,open_observations,fdr_method,
                                                      screen_method,max_distance,same_group=same_group,
                                                      min_avg_turnover=min_avg_turnover,max_half_life=max_half_life,min_half_life=min_half_life,_screen_cache=cache)
                ledger=trade_ledger(rows)
            else:
                rows,pair_rows,folds,tail=walk_forward_portfolio(
                    names,observations,formation,test_size,scenario_config,costs,max_pairs=portfolio_pairs,max_q=max_q,
                    metadata=metadata,allow_missing=allow_missing,symbol_fees=fees,open_observations=open_observations,
                    fdr_method=fdr_method,screen_method=screen_method,max_distance=max_distance,
                    allocation_method=allocation_method,volatility_floor=volatility_floor,
                    same_group=same_group,min_avg_turnover=min_avg_turnover,
                    max_sleeve_fraction=max_sleeve_fraction,pair_selection=pair_selection,max_half_life=max_half_life,min_half_life=min_half_life,_screen_cache=cache)
                ledger=[trade for _,group in groupby(pair_rows,key=lambda row:row['pair_id'])
                        for trade in trade_ledger(list(group))]
            result.update(status='ok',metrics=metrics(rows,scenario_config.initial_cash,config.periods_per_year),
                          trades=summarize(ledger),folds=folds,untested_tail_bars=tail)
        except InsolvencyError as exc:
            error={'date':exc.day,'stage':exc.stage,'equity':exc.equity}
            if isinstance(exc,SleeveInsolvencyError):
                error.update(fold=exc.fold,pair_id=exc.pair_id,x=exc.x,y=exc.y)
            result.update(status='insolvent',error=error)
        scenarios.append(result)
    return {'config':asdict(config),'base_costs':asdict(base_costs),'symbols':names,
            'formation_bars':formation,'test_size':test_size,'screen_method':screen_method,
            'engine':'portfolio' if portfolio_pairs is not None else 'universe','portfolio_pairs':portfolio_pairs,
            'pair_selection':pair_selection if portfolio_pairs is not None else None,
            'allocation_method':allocation_method if portfolio_pairs is not None else None,
            'volatility_floor':volatility_floor if portfolio_pairs is not None else None,
            'max_sleeve_fraction':max_sleeve_fraction if portfolio_pairs is not None else None,
            'max_q':max_q if screen_method=='cointegration' else None,
            'fdr_method':fdr_method if screen_method=='cointegration' else None,
            'max_distance':max_distance if screen_method=='distance' else None,
            'same_group':same_group,'min_avg_turnover':min_avg_turnover,'max_half_life':max_half_life,'min_half_life':min_half_life,'allow_missing':allow_missing,'fee_policy':'per_symbol' if symbol_fees is not None else 'common',
            'base_symbol_fees':{name:asdict(schedule) for name,schedule in symbol_fees.items()} if symbol_fees is not None else None,
            'input_start':observations[0][0],'input_end':observations[-1][0],
            'scenario_count':len(scenarios),'scenarios':scenarios}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--csv',required=True,help='wide date,symbol price CSV')
    p.add_argument('--metadata'); p.add_argument('--opens'); p.add_argument('--end-date')
    p.add_argument('--same-group',action='store_true',help='screen only within stable formation groups')
    p.add_argument('--min-avg-turnover',type=float,default=0.,help='minimum formation average daily close times share volume')
    p.add_argument('--allow-missing',action='store_true')
    p.add_argument('--formation',type=int,default=200); p.add_argument('--test-size',type=int,default=63)
    p.add_argument('--portfolio-pairs',type=int,help='rerun a disjoint multi-pair portfolio with this maximum pair count')
    p.add_argument('--max-sleeve-fraction',type=float,help='maximum starting equity fraction allocated to any pair')
    p.add_argument('--allocation',choices=['equal','inverse_volatility'],default='equal')
    p.add_argument('--pair-selection',choices=['greedy','max_cardinality'],default='greedy')
    p.add_argument('--volatility-floor',type=float,default=.0001)
    p.add_argument('--screen-method',choices=['cointegration','distance'],default='cointegration')
    p.add_argument('--max-q',type=float,default=.05); p.add_argument('--fdr-method',choices=['bh','by'],default='bh')
    p.add_argument('--max-distance',type=float,default=.01)
    p.add_argument('--max-half-life',type=float,help='maximum formation residual AR(1) half-life in bars')
    p.add_argument('--min-half-life',type=float,help='minimum formation residual AR(1) half-life in bars')
    p.add_argument('--strategy',choices=['spread','ratio'],default='spread')
    p.add_argument('--signal-mode',choices=['reversion','momentum'],default='reversion')
    p.add_argument('--signal-scale',choices=['standard','mad'],default='standard'); p.add_argument('--signal-lag',type=int,default=1)
    p.add_argument('--fill-at',choices=['close','open'],default='close')
    p.add_argument('--lookback',type=int,default=20); p.add_argument('--entry',type=float,default=2.); p.add_argument('--exit',type=float,default=.5)
    p.add_argument('--initial-cash',type=float,default=1_000_000.); p.add_argument('--gross',type=float,default=1.)
    p.add_argument('--lot-x',type=int); p.add_argument('--lot-y',type=int)
    p.add_argument('--stop-z',type=float); p.add_argument('--max-trade-loss',type=float); p.add_argument('--take-profit',type=float)
    p.add_argument('--max-holding-bars',type=int); p.add_argument('--cooldown-bars',type=int,default=0)
    p.add_argument('--max-volume-fraction',type=float); p.add_argument('--max-entry-imbalance',type=float)
    p.add_argument('--commission-bps',type=float,default=3.); p.add_argument('--tax-bps',type=float,default=10.85)
    p.add_argument('--slippage-bps',type=float,default=5.); p.add_argument('--impact-bps',type=float,default=0.)
    p.add_argument('--dividend-withholding',type=float,default=0.,help='fraction withheld from long dividend credits')
    p.add_argument('--borrow-bps',type=float,default=300.); p.add_argument('--borrow-day-count',choices=['bars','calendar'],default='bars')
    p.add_argument('--fee-schedule'); p.add_argument('--symbol-fees')
    p.add_argument('--capital-scales',type=float,nargs='+',default=[1.])
    p.add_argument('--fee-scales',type=float,nargs='+',default=[0.,1.,2.])
    p.add_argument('--borrow-scales',type=float,nargs='+',default=[0.,1.,2.])
    p.add_argument('--output',required=True,help='JSON report')
    args=p.parse_args()
    try:
        if args.fee_schedule and args.symbol_fees: raise ValueError('common and symbol fee schedules cannot be combined')
        inputs=[Path(v).resolve() for v in (args.csv,args.metadata,args.opens,args.fee_schedule,args.symbol_fees) if v]
        if Path(args.output).resolve() in inputs: raise ValueError('output must differ from input files')
        names,data=read_universe(args.csv,end=args.end_date,allow_missing=args.allow_missing)
        opens=None
        if args.opens:
            open_names,opens=read_universe(args.opens,end=args.end_date,allow_missing=True)
            if open_names!=names: raise ValueError('open and close symbol columns must match in order')
        metadata=read_metadata(args.metadata,names,data,end_date=args.end_date) if args.metadata else None
        config=Config(strategy=args.strategy,signal_mode=args.signal_mode,signal_scale=args.signal_scale,signal_lag=args.signal_lag,
                      fill_at=args.fill_at,lookback=args.lookback,entry=args.entry,exit=args.exit,initial_cash=args.initial_cash,
                      gross=args.gross,lot_x=args.lot_x,lot_y=args.lot_y,stop_z=args.stop_z,max_trade_loss=args.max_trade_loss,take_profit=args.take_profit,
                      max_holding_bars=args.max_holding_bars,cooldown_bars=args.cooldown_bars,
                      max_volume_fraction=args.max_volume_fraction,max_entry_imbalance=args.max_entry_imbalance,
                      borrow_day_count=args.borrow_day_count,dividend_withholding=args.dividend_withholding)
        schedule=read_schedule(args.fee_schedule) if args.fee_schedule else None
        symbol_fees=read_symbol_schedules(args.symbol_fees) if args.symbol_fees else None
        costs=Costs(args.commission_bps,args.tax_bps,args.slippage_bps,args.borrow_bps,schedule,impact_bps_at_full_volume=args.impact_bps)
        report=universe_sensitivity(names,data,args.formation,args.test_size,config,costs,args.capital_scales,args.fee_scales,
                                    args.borrow_scales,max_q=args.max_q,metadata=metadata,allow_missing=args.allow_missing,
                                    symbol_fees=symbol_fees,open_observations=opens,fdr_method=args.fdr_method,
                                    screen_method=args.screen_method,max_distance=args.max_distance,same_group=args.same_group,min_avg_turnover=args.min_avg_turnover,
                                    portfolio_pairs=args.portfolio_pairs,allocation_method=args.allocation,volatility_floor=args.volatility_floor,
                                    pair_selection=args.pair_selection,max_half_life=args.max_half_life,min_half_life=args.min_half_life,
                                    max_sleeve_fraction=args.max_sleeve_fraction)
        report.update(end_date=args.end_date,input_sha256=file_hash(args.csv),
                      metadata_sha256=file_hash(args.metadata) if args.metadata else None,
                      opens_sha256=file_hash(args.opens) if args.opens else None,
                      fee_schedule_sha256=file_hash(args.fee_schedule) if args.fee_schedule else None,
                      symbol_fees_sha256=file_hash(args.symbol_fees) if args.symbol_fees else None)
        encoded=json.dumps(report,indent=2,allow_nan=False)
        with open(args.output,'w',encoding='utf-8') as f: f.write(encoded+'\n')
    except (OSError,ValueError,TypeError,RuntimeError) as exc: p.error(str(exc))
    print(json.dumps({'scenario_count':report['scenario_count'],
                      'insolvent_scenarios':sum(s['status']=='insolvent' for s in report['scenarios']),
                      'output':args.output},indent=2))


if __name__=='__main__': main()
