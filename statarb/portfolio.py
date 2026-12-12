"""Walk-forward portfolio of disjoint pairs with isolated equal-capital sleeves."""
from __future__ import annotations
import argparse
import csv
import json
from dataclasses import asdict, replace
from itertools import groupby
from pathlib import Path
from .bootstrap import file_hash
from .core import Config, Costs, flat_rows, metrics
from .fees import read_schedule, read_symbol_schedules
from .metadata import read_metadata
from .screen import read_universe
from .trades import FIELDS as TRADE_FIELDS, summarize, trade_ledger
from .universe import _backtest_selected, _screen_formation, _validate_universe_inputs


SUM_FIELDS=('equity','cash','turnover','buy_notional','sell_notional','fees','tax','tax_x','tax_y',
            'execution_cost','impact_cost','borrow','borrow_x','borrow_y','dividend')


def walk_forward_portfolio(names, observations, formation, test_size, config, costs, *, max_pairs=2,
                           max_q=.05, metadata=None, allow_missing=False, symbol_fees=None,
                           open_observations=None, fdr_method='bh', screen_method='cointegration',
                           max_distance=.01):
    """Select disjoint pairs greedily; allocate equal independent sleeves per fold.

    Returns portfolio daily rows, pair daily rows, fold reports and tail count.
    Each sleeve starts flat and closes on its fold's final selected fill. An
    insolvent sleeve halts the run; no cross-subsidy or margin is modeled.
    """
    if type(max_pairs) is not int or max_pairs<1:
        raise ValueError('max_pairs must be a positive integer')
    opens=_validate_universe_inputs(names,observations,formation,test_size,config,costs,max_q,
                                    metadata,allow_missing,symbol_fees,open_observations,
                                    fdr_method,screen_method,max_distance)
    daily=[]; pair_daily=[]; folds=[]; cash=config.initial_cash; start=formation
    while len(observations)-start>=3:
        end=min(start+test_size,len(observations))
        train=observations[start-formation:start]; test=observations[start:end]
        included,excluded,candidates,eligible=_screen_formation(names,train,metadata,screen_method,
                                                                fdr_method,max_q,max_distance)
        selected=[]; used=set()
        for candidate in eligible:
            legs={candidate['x'],candidate['y']}
            if used.isdisjoint(legs):
                selected.append(candidate); used.update(legs)
                if len(selected)==max_pairs: break
        fold_id=len(folds)+1
        sleeves=[]; pair_reports=[]
        if selected:
            allocation=cash/len(selected)
            for number,candidate in enumerate(selected,1):
                identifier=f'{fold_id}:{number}'
                config_for_pair=replace(config,initial_cash=allocation)
                result=_backtest_selected(candidate,names,train,test,config_for_pair,costs,metadata,symbol_fees,opens,fold_id)
                pair_rows=[{**row,'fold':fold_id,'pair_id':identifier,'x':candidate['x'],'y':candidate['y']} for row in result]
                pair_daily.extend(pair_rows); sleeves.append(result)
                pair_reports.append({'pair_id':identifier,'selected':candidate,'initial_cash':allocation,
                                     'metrics':metrics(result,allocation,config.periods_per_year),
                                     'trades':summarize(trade_ledger(pair_rows))})
        else:
            sleeves=[flat_rows((day for day,_ in test),cash)]
        fold_rows=[]
        for index,(day,_) in enumerate(test):
            parts=[sleeve[index] for sleeve in sleeves]
            if any(part['date']!=day for part in parts): raise ValueError('sleeve dates are not aligned')
            row={'date':day,**{field:sum(part.get(field,0.0) for part in parts) for field in SUM_FIELDS},
                 'open_pairs':sum(part['state']!=0 for part in parts),'fold':fold_id}
            fold_rows.append(row)
        daily.extend(fold_rows)
        folds.append({'fold':fold_id,'formation_start':train[0][0],'formation_end':train[-1][0],
                      'test_start':test[0][0],'test_end':test[-1][0],
                      'eligible_symbols':included,'excluded_symbols':excluded,'screen_candidates':candidates,
                      'selected_pairs':pair_reports,'initial_cash':cash,
                      'metrics':metrics(fold_rows,cash,config.periods_per_year)})
        cash=fold_rows[-1]['equity']; start=end
    return daily,pair_daily,folds,len(observations)-start


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--csv',required=True,help='wide date,symbol prices')
    p.add_argument('--metadata'); p.add_argument('--opens'); p.add_argument('--end-date')
    p.add_argument('--allow-missing',action='store_true')
    p.add_argument('--formation',type=int,default=200); p.add_argument('--test-size',type=int,default=63)
    p.add_argument('--max-pairs',type=int,default=2)
    p.add_argument('--screen-method',choices=['cointegration','distance'],default='cointegration')
    p.add_argument('--max-q',type=float,default=.05); p.add_argument('--fdr-method',choices=['bh','by'],default='bh')
    p.add_argument('--max-distance',type=float,default=.01)
    p.add_argument('--strategy',choices=['spread','ratio'],default='spread')
    p.add_argument('--signal-mode',choices=['reversion','momentum'],default='reversion')
    p.add_argument('--signal-scale',choices=['standard','mad'],default='standard'); p.add_argument('--signal-lag',type=int,default=1)
    p.add_argument('--fill-at',choices=['close','open'],default='close')
    p.add_argument('--lookback',type=int,default=20); p.add_argument('--entry',type=float,default=2.); p.add_argument('--exit',type=float,default=.5)
    p.add_argument('--initial-cash',type=float,default=1_000_000.); p.add_argument('--gross',type=float,default=1.)
    p.add_argument('--lot-x',type=int); p.add_argument('--lot-y',type=int)
    p.add_argument('--stop-z',type=float); p.add_argument('--max-trade-loss',type=float)
    p.add_argument('--max-holding-bars',type=int); p.add_argument('--cooldown-bars',type=int,default=0)
    p.add_argument('--max-volume-fraction',type=float); p.add_argument('--max-entry-imbalance',type=float)
    p.add_argument('--commission-bps',type=float,default=3.); p.add_argument('--tax-bps',type=float,default=10.85)
    p.add_argument('--slippage-bps',type=float,default=5.); p.add_argument('--impact-bps',type=float,default=0.)
    p.add_argument('--borrow-bps',type=float,default=300.); p.add_argument('--borrow-day-count',choices=['bars','calendar'],default='bars')
    p.add_argument('--fee-schedule'); p.add_argument('--symbol-fees')
    p.add_argument('--output',required=True,help='portfolio daily CSV')
    p.add_argument('--pair-daily',required=True,help='pair sleeve daily CSV; dates repeat across pairs')
    p.add_argument('--report',required=True,help='fold JSON report')
    p.add_argument('--trades',help='optional pair trade ledger CSV')
    args=p.parse_args()
    try:
        if args.fee_schedule and args.symbol_fees: raise ValueError('common and symbol fee schedules cannot be combined')
        input_paths=[Path(v).resolve() for v in (args.csv,args.metadata,args.opens,args.fee_schedule,args.symbol_fees) if v]
        outputs=[Path(v).resolve() for v in (args.output,args.pair_daily,args.report,args.trades) if v]
        if len(set(outputs))!=len(outputs) or any(path in input_paths for path in outputs):
            raise ValueError('outputs must be distinct from one another and all inputs')
        names,data=read_universe(args.csv,end=args.end_date,allow_missing=args.allow_missing)
        opens=None
        if args.opens:
            open_names,opens=read_universe(args.opens,end=args.end_date,allow_missing=True)
            if open_names!=names: raise ValueError('open and close symbol columns must match in order')
        metadata=read_metadata(args.metadata,names,data,end_date=args.end_date) if args.metadata else None
        config=Config(strategy=args.strategy,signal_mode=args.signal_mode,signal_scale=args.signal_scale,signal_lag=args.signal_lag,
                      fill_at=args.fill_at,lookback=args.lookback,entry=args.entry,exit=args.exit,initial_cash=args.initial_cash,
                      gross=args.gross,lot_x=args.lot_x,lot_y=args.lot_y,stop_z=args.stop_z,max_trade_loss=args.max_trade_loss,
                      max_holding_bars=args.max_holding_bars,cooldown_bars=args.cooldown_bars,
                      max_volume_fraction=args.max_volume_fraction,max_entry_imbalance=args.max_entry_imbalance,
                      borrow_day_count=args.borrow_day_count)
        schedule=read_schedule(args.fee_schedule) if args.fee_schedule else None
        symbol_fees=read_symbol_schedules(args.symbol_fees) if args.symbol_fees else None
        costs=Costs(args.commission_bps,args.tax_bps,args.slippage_bps,args.borrow_bps,schedule,impact_bps_at_full_volume=args.impact_bps)
        rows,pair_rows,folds,tail=walk_forward_portfolio(names,data,args.formation,args.test_size,config,costs,
                         max_pairs=args.max_pairs,max_q=args.max_q,metadata=metadata,allow_missing=args.allow_missing,
                         symbol_fees=symbol_fees,open_observations=opens,fdr_method=args.fdr_method,
                         screen_method=args.screen_method,max_distance=args.max_distance)
        report={'input_sha256':file_hash(args.csv),'metadata_sha256':file_hash(args.metadata) if args.metadata else None,
                'opens_sha256':file_hash(args.opens) if args.opens else None,
                'fee_schedule_sha256':file_hash(args.fee_schedule) if args.fee_schedule else None,
                'symbol_fees_sha256':file_hash(args.symbol_fees) if args.symbol_fees else None,
                'symbols':names,'input_start':data[0][0],'input_end':data[-1][0],'end_date':args.end_date,
                'formation_bars':args.formation,'test_size':args.test_size,'max_pairs':args.max_pairs,
                'screen_method':args.screen_method,'fdr_method':args.fdr_method if args.screen_method=='cointegration' else None,
                'max_q':args.max_q if args.screen_method=='cointegration' else None,
                'max_distance':args.max_distance if args.screen_method=='distance' else None,
                'allow_missing':args.allow_missing,'fee_policy':'per_symbol' if symbol_fees is not None else 'common',
                'config':asdict(config),'costs':asdict(costs),'metrics':metrics(rows,config.initial_cash,config.periods_per_year),
                'untested_tail_bars':tail,'folds':folds}
        with open(args.output,'w',newline='',encoding='utf-8') as f:
            writer=csv.DictWriter(f,fieldnames=rows[0].keys()); writer.writeheader(); writer.writerows(rows)
        pair_fields=list(pair_rows[0]) if pair_rows else list(flat_rows(['2000-01-01'],1)[0])+['fold','pair_id','x','y']
        with open(args.pair_daily,'w',newline='',encoding='utf-8') as f:
            writer=csv.DictWriter(f,fieldnames=pair_fields); writer.writeheader(); writer.writerows(pair_rows)
        if args.trades:
            with open(args.trades,'w',newline='',encoding='utf-8') as f:
                writer=csv.DictWriter(f,fieldnames=['pair_id',*TRADE_FIELDS]); writer.writeheader()
                for pair_id,group in groupby(pair_rows,key=lambda r:r['pair_id']):
                    writer.writerows({'pair_id':pair_id,**trade} for trade in trade_ledger(list(group)))
        with open(args.report,'w',encoding='utf-8') as f: json.dump(report,f,indent=2,allow_nan=False); f.write('\n')
    except (OSError,ValueError,TypeError,RuntimeError) as exc: p.error(str(exc))
    print(json.dumps({'folds':len(folds),'selected_pairs':sum(len(f['selected_pairs']) for f in folds),
                      'untested_tail_bars':tail,'output':args.output,'pair_daily':args.pair_daily,
                      'report':args.report,'trades':args.trades},indent=2))


if __name__=='__main__': main()
