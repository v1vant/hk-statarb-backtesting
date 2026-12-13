"""Nested walk-forward selection among predeclared strategies for a fixed pair."""
from __future__ import annotations
import argparse
import csv
import json
import math
from dataclasses import asdict, replace
from datetime import date
from pathlib import Path
from .bootstrap import file_hash
from .core import Config, Costs, InsolvencyError, backtest, fit_ols, flat_rows, metrics, validate
from .data import read_csv, synthetic, require_volume
from .fees import read_schedule
from .trades import trade_ledger

REQUIRED={'id','strategy','signal_mode','lookback','entry','exit'}
OPTIONAL={'stop_z','max_holding_bars','cooldown_bars','signal_scale','signal_lag','max_entry_imbalance','max_trade_loss','take_profit'}


def prepare_candidates(specs, base):
    """Validate explicit candidates; order breaks tied scores deterministically."""
    if not isinstance(specs,list) or not 1<=len(specs)<=32:
        raise ValueError('candidates must be a list of 1 to 32 objects')
    out=[]; seen=set()
    for spec in specs:
        if not isinstance(spec,dict) or not REQUIRED.issubset(spec) or set(spec)-REQUIRED-OPTIONAL:
            raise ValueError('candidate fields must include id,strategy,signal_mode,lookback,entry,exit and optional signal_scale, signal_lag and risk controls only')
        ident=spec['id']
        if not isinstance(ident,str) or not ident.strip() or ident!=ident.strip() or ident in seen:
            raise ValueError('candidate ids must be unique nonempty strings without surrounding whitespace')
        seen.add(ident)
        if type(spec['lookback']) is not int or spec['lookback']<2:
            raise ValueError(f'candidate {ident} lookback must be an integer of at least two')
        for key in ('entry','exit','stop_z'):
            value=spec.get(key)
            if value is not None and (isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value)):
                raise ValueError(f'candidate {ident} {key} must be finite')
        if spec['entry'] is None or spec['exit'] is None:
            raise ValueError(f'candidate {ident} entry and exit are required')
        try: config=replace(base,**{key:value for key,value in spec.items() if key!='id'})
        except (TypeError,ValueError) as exc: raise ValueError(f'invalid candidate {ident}: {exc}') from exc
        out.append((ident,config))
    return out



def validate_drawdown_limit(limit):
    """Validate an optional maximum drawdown expressed as a positive fraction."""
    if limit is not None and (isinstance(limit,bool) or not isinstance(limit,(int,float)) or
                              not math.isfinite(limit) or not 0<=limit<=1):
        raise ValueError('max_validation_drawdown must be a finite fraction in [0, 1]')


def candidate_status(performance, objective, trades, min_trades, max_validation_drawdown):
    """Apply predeclared eligibility rules before comparing validation scores."""
    if trades<min_trades: return 'insufficient_trades'
    if max_validation_drawdown is not None and -performance['max_drawdown']>max_validation_drawdown:
        return 'excess_drawdown'
    return 'undefined_score' if performance[objective] is None else 'ok'

def nested_walk_forward(bars, formation, validation, test_size, base, costs, specs, objective='sharpe', min_trades=1, *, max_validation_drawdown=None):
    """Select on past validation only, then refit and trade the next outer fold."""
    validate(bars)
    candidates=prepare_candidates(specs,base)
    if objective not in ('sharpe','total_return'): raise ValueError('objective must be sharpe or total_return')
    if type(min_trades) is not int or min_trades<0: raise ValueError('min_trades must be a non-negative integer')
    validate_drawdown_limit(max_validation_drawdown)
    if any(type(v) is not int for v in (formation,validation,test_size)) or validation<3 or test_size<3:
        raise ValueError('formation, validation and test_size must be integers; validation and test_size must be at least three')
    if formation-validation < max(3,max(c.lookback for _,c in candidates)):
        raise ValueError('inner formation must cover every candidate lookback')
    if len(bars)-formation<3: raise ValueError('not enough outer test bars')
    costs.validate_date(bars[formation-validation].date)
    remainder=(len(bars)-formation)%test_size
    used_end=len(bars)-remainder if remainder in (1,2) else len(bars)
    if base.fill_at=='open' and any(b.x_open is None or b.y_open is None for b in bars[formation-validation:used_end]):
        raise ValueError('open fills require opens on all inner validation and outer test bars')
    rows=[]; folds=[]; start=formation; cash=base.initial_cash
    while len(bars)-start>=3:
        end=min(start+test_size,len(bars))
        full_train=bars[start-formation:start]
        inner_train=full_train[:-validation]
        inner_test=full_train[-validation:]
        outer=bars[start:end]
        choices=[]; best=None
        for ident,template in candidates:
            config=replace(template,initial_cash=cash)
            try:
                alpha,beta=fit_ols(inner_train) if config.strategy=='spread' else (0.0,1.0)
            except ValueError as exc:
                choices.append({'id':ident,'status':'fit_error','error':str(exc),'score':None})
                continue
            try:
                inner=backtest(inner_test,alpha,beta,config,costs,inner_train,liquidate=True)
            except InsolvencyError as exc:
                choices.append({'id':ident,'status':'insolvent','error':{'date':exc.day,'stage':exc.stage,'equity':exc.equity},'score':None})
                continue
            performance=metrics(inner,cash,config.periods_per_year)
            trades=len([t for t in trade_ledger(inner) if t['status']=='closed'])
            score=performance[objective]
            status=candidate_status(performance,objective,trades,min_trades,max_validation_drawdown)
            choices.append({'id':ident,'status':status,'score':score if status=='ok' else None,
                            'validation_metrics':performance,'closed_trades':trades,'alpha':alpha,'beta':beta})
            if status=='ok' and (best is None or score>best[0]):
                best=(score,ident,config)
        fold_id=len(folds)+1
        if best is None:
            selected=None; outer_alpha=outer_beta=None
            result=flat_rows((b.date for b in outer),cash)
        else:
            score,selected,config=best
            outer_alpha,outer_beta=fit_ols(full_train) if config.strategy=='spread' else (0.0,1.0)
            result=backtest(outer,outer_alpha,outer_beta,config,costs,full_train,liquidate=True)
        rows.extend({**row,'fold':fold_id,'candidate':selected or ''} for row in result)
        folds.append({'fold':fold_id,'inner_train_start':inner_train[0].date,'inner_train_end':inner_train[-1].date,
                      'validation_start':inner_test[0].date,'validation_end':inner_test[-1].date,
                      'outer_train_start':full_train[0].date,'outer_train_end':full_train[-1].date,
                      'test_start':outer[0].date,'test_end':outer[-1].date,
                      'selected':selected,'selection_score':best[0] if best else None,'candidates':choices,
                      'outer_alpha':outer_alpha,'outer_beta':outer_beta,
                      'metrics':metrics(result,cash,base.periods_per_year)})
        cash=result[-1]['equity']; start=end
    return rows,folds,len(bars)-start


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--csv',help='fixed pair CSV; omit for synthetic data')
    p.add_argument('--candidates',required=True,help='JSON list of predeclared candidate objects')
    p.add_argument('--formation',type=int,default=200)
    p.add_argument('--validation',type=int,default=63)
    p.add_argument('--test-size',type=int,default=63)
    p.add_argument('--objective',required=True,choices=['sharpe','total_return'])
    p.add_argument('--min-trades',type=int,default=1)
    p.add_argument('--max-validation-drawdown',type=float,help='maximum inner-validation drawdown as a positive fraction')
    p.add_argument('--end-date',help='inclusive ISO date; later prices excluded from all calculations')
    p.add_argument('--fill-at',choices=['open','close'],default='close')
    p.add_argument('--signal-scale',choices=['standard','mad'],default='standard',help='default normalization; candidates may override')
    p.add_argument('--signal-lag',type=int,default=1,help='default delay; candidates may override')
    p.add_argument('--initial-cash',type=float,default=1_000_000.)
    p.add_argument('--gross',type=float,default=1.)
    p.add_argument('--lot-x',type=int); p.add_argument('--lot-y',type=int)
    p.add_argument('--commission-bps',type=float,default=3.)
    p.add_argument('--tax-bps',type=float,default=10.85)
    p.add_argument('--slippage-bps',type=float,default=5.)
    p.add_argument('--impact-bps',type=float,default=0.,help='impact bps at order size equal to prior-bar volume')
    p.add_argument('--dividend-withholding',type=float,default=0.,help='fraction withheld from long dividend credits')
    p.add_argument('--borrow-bps',type=float,default=300.)
    p.add_argument('--max-volume-fraction',type=float,help='maximum entry shares as fraction of prior-bar volume per leg')
    p.add_argument('--max-entry-imbalance',type=float,help='maximum absolute net/gross notional at entry sizing prices')
    p.add_argument('--max-trade-loss',type=float,help='default prior-close loss stop; candidates may override')
    p.add_argument('--take-profit',type=float,help='default prior-close profit target; candidates may override')
    p.add_argument('--borrow-day-count',choices=['bars','calendar'],default='bars',help='borrow accrual per bar or ACT/365 calendar days')
    p.add_argument('--fee-schedule'); p.add_argument('--fee-schedule-x'); p.add_argument('--fee-schedule-y')
    p.add_argument('--output',default='nested-results.csv')
    p.add_argument('--report',default='nested-report.json')
    args=p.parse_args()
    try:
        inputs=[Path(v).resolve() for v in (args.csv,args.candidates,args.fee_schedule,args.fee_schedule_x,args.fee_schedule_y) if v]
        outputs=[Path(args.output).resolve(),Path(args.report).resolve()]
        if outputs[0]==outputs[1] or any(out in inputs for out in outputs):
            raise ValueError('output paths must be distinct from one another and all inputs')
        with open(args.candidates,encoding='utf-8') as f: specs=json.load(f)
        if args.end_date:
            try:
                if date.fromisoformat(args.end_date).isoformat()!=args.end_date: raise ValueError
            except ValueError: raise ValueError('--end-date must be ISO YYYY-MM-DD') from None
        bars=read_csv(args.csv,end_date=args.end_date) if args.csv else synthetic()
        if args.end_date and not args.csv:
            bars=[bar for bar in bars if bar.date<=args.end_date]
        if args.max_volume_fraction is not None or args.impact_bps: require_volume(bars)
        base=Config(initial_cash=args.initial_cash,gross=args.gross,fill_at=args.fill_at,signal_scale=args.signal_scale,signal_lag=args.signal_lag,borrow_day_count=args.borrow_day_count,max_volume_fraction=args.max_volume_fraction,max_entry_imbalance=args.max_entry_imbalance,max_trade_loss=args.max_trade_loss,take_profit=args.take_profit,lot_x=args.lot_x,lot_y=args.lot_y,dividend_withholding=args.dividend_withholding)
        common=read_schedule(args.fee_schedule) if args.fee_schedule else None
        xs=read_schedule(args.fee_schedule_x) if args.fee_schedule_x else None
        ys=read_schedule(args.fee_schedule_y) if args.fee_schedule_y else None
        costs=Costs(args.commission_bps,args.tax_bps,args.slippage_bps,args.borrow_bps,common,x_tax_schedule=xs,y_tax_schedule=ys,impact_bps_at_full_volume=args.impact_bps)
        rows,folds,tail=nested_walk_forward(bars,args.formation,args.validation,args.test_size,base,costs,specs,args.objective,args.min_trades,
                                            max_validation_drawdown=args.max_validation_drawdown)
        report={'data':'csv' if args.csv else 'synthetic','input_sha256':file_hash(args.csv) if args.csv else None,
                'candidate_sha256':file_hash(args.candidates),'fee_schedule_sha256':file_hash(args.fee_schedule) if args.fee_schedule else None,
                'fee_schedule_x_sha256':file_hash(args.fee_schedule_x) if args.fee_schedule_x else None,
                'fee_schedule_y_sha256':file_hash(args.fee_schedule_y) if args.fee_schedule_y else None,
                'end_date':args.end_date,'input_start':bars[0].date,'input_end':bars[-1].date,
                'formation':args.formation,'validation':args.validation,'test_size':args.test_size,
                'objective':args.objective,'min_trades':args.min_trades,'max_validation_drawdown':args.max_validation_drawdown,'base_config':asdict(base),
                'candidate_specs':specs,'effective_candidate_configs':{ident:asdict(config) for ident,config in prepare_candidates(specs,base)},
                'costs':asdict(costs),'metrics':metrics(rows,base.initial_cash,base.periods_per_year),
                'untested_tail_bars':tail,'folds':folds}
        with open(args.output,'w',newline='',encoding='utf-8') as f:
            writer=csv.DictWriter(f,fieldnames=rows[0].keys()); writer.writeheader(); writer.writerows(rows)
        with open(args.report,'w',encoding='utf-8') as f: json.dump(report,f,indent=2,allow_nan=False)
    except (OSError,ValueError,TypeError) as exc:
        p.error(str(exc))
    print(json.dumps({'folds':len(folds),'selected_folds':sum(f['selected'] is not None for f in folds),
                      'untested_tail_bars':tail,'output':args.output,'report':args.report},indent=2))

if __name__=='__main__': main()
