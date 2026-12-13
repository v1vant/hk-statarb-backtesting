"""Walk-forward portfolio of disjoint pairs with isolated capital sleeves."""
from __future__ import annotations
import argparse
import csv
import json
import math
from dataclasses import asdict, replace
from itertools import groupby
from functools import lru_cache
from pathlib import Path
from statistics import stdev
from .bootstrap import file_hash
from .core import Config, Costs, InsolvencyError, flat_rows, metrics
from .fees import read_schedule, read_symbol_schedules
from .metadata import read_metadata
from .screen import read_universe
from .trades import FIELDS as TRADE_FIELDS, summarize, trade_ledger
from .universe import _backtest_selected, _mark_selection, _screen_formation, _validate_universe_inputs


SUM_FIELDS=('equity','cash','turnover','buy_notional','sell_notional','fees','tax','tax_x','tax_y',
            'execution_cost','impact_cost','borrow','borrow_x','borrow_y','dividend','dividend_withholding','dividend_withholding_x','dividend_withholding_y')


class SleeveInsolvencyError(InsolvencyError):
    """A portfolio sleeve became insolvent; the overall run stopped."""
    def __init__(self, error, fold, pair_id, x, y):
        super().__init__(error.day,error.stage,error.equity)
        self.fold=fold; self.pair_id=pair_id; self.x=x; self.y=y
        self.args=(f'fold {fold}, pair {pair_id} ({x}/{y}): {self.args[0]}',)


def formation_relative_volatility(names, train, candidate, metadata, strategy):
    """In-sample one-bar gross-normalized pair P&L proxy, adjusted for splits."""
    if strategy not in ('spread','ratio') or len(train)<3:
        raise ValueError('strategy must be spread or ratio and formation must contain at least three bars')
    ix,iy=names.index(candidate['x']),names.index(candidate['y'])
    beta=candidate['beta']; factor_x=factor_y=1.0; previous=None; returns=[]
    for day,values in train:
        if metadata is not None:
            factor_x*=metadata[(day,names[ix])].split
            factor_y*=metadata[(day,names[iy])].split
        x,y=values[ix]*factor_x,values[iy]*factor_y
        if not all(math.isfinite(value) and value>0 for value in (x,y)):
            raise ValueError(f'invalid split-adjusted formation prices on {day}')
        if previous is not None:
            px,py=previous
            if strategy=='spread':
                numerator=(y-py)-beta*(x-px)
                denominator=py+abs(beta)*px
                if not math.isfinite(numerator) or not math.isfinite(denominator) or denominator<=0:
                    raise ValueError(f'formation volatility overflow on {day}')
                value=numerator/denominator
            else:
                value=((y/py-1)-(x/px-1))/2
            if not math.isfinite(value): raise ValueError(f'formation volatility overflow on {day}')
            returns.append(value)
        previous=x,y
    value=stdev(returns)
    if not math.isfinite(value): raise ValueError('formation volatility is not finite')
    return value


def capped_weights(weights, cap):
    """Cap sleeve weights and redistribute proportionally; retain any excess cash."""
    if cap is None: return list(weights)
    remaining=1.0; active=list(range(len(weights))); result=[0.0]*len(weights)
    while active and remaining>0:
        total=math.fsum(weights[i] for i in active)
        if not math.isfinite(total) or total<=0: raise ValueError('invalid allocation weights')
        proposed={i:remaining*weights[i]/total for i in active}
        capped=[i for i in active if proposed[i]>cap]
        if not capped:
            for i in active: result[i]=proposed[i]
            break
        for i in capped: result[i]=cap
        remaining=max(0.0,remaining-cap*len(capped))
        active=[i for i in active if i not in capped]
    return result



def select_disjoint_pairs(candidates, max_pairs, method='greedy'):
    """Select ranked pairs; exact mode maximizes count, then minimizes rank sum.

    The candidates must already be in deterministic best-to-worst screen order.
    Exact ties use the lexicographically smallest sorted tuple of candidate ranks.
    """
    if method not in ('greedy','max_cardinality'):
        raise ValueError('pair_selection must be greedy or max_cardinality')
    if type(max_pairs) is not int or max_pairs < 1:
        raise ValueError('max_pairs must be a positive integer')
    if method == 'greedy' or max_pairs == 1:
        selected=[]; used=set()
        for candidate in candidates:
            legs={candidate['x'],candidate['y']}
            if used.isdisjoint(legs):
                selected.append(candidate); used.update(legs)
                if len(selected)==max_pairs: break
        return selected
    symbols=list(dict.fromkeys(name for c in candidates for name in (c['x'],c['y'])))
    if len(symbols)>18:
        raise ValueError('max_cardinality pair selection supports at most 18 candidate symbols')
    indices={name:i for i,name in enumerate(symbols)}
    adjacency=[[] for _ in symbols]
    for rank,candidate in enumerate(candidates):
        x,y=indices[candidate['x']],indices[candidate['y']]
        adjacency[x].append((y,rank)); adjacency[y].append((x,rank))
    def better(a,b):
        return (-len(a),sum(a),a) < (-len(b),sum(b),b)
    @lru_cache(maxsize=None)
    def solve(mask,slots):
        if not mask or not slots: return ()
        first=mask & -mask; index=first.bit_length()-1
        remaining=mask ^ first
        best=solve(remaining,slots)
        for other,rank in adjacency[index]:
            bit=1 << other
            if remaining & bit:
                proposal=tuple(sorted((rank,*solve(remaining ^ bit,slots-1))))
                if better(proposal,best): best=proposal
        return best
    return [candidates[rank] for rank in solve((1 << len(symbols))-1,max_pairs)]

def walk_forward_portfolio(names, observations, formation, test_size, config, costs, *, max_pairs=2,
                           max_q=.05, metadata=None, allow_missing=False, symbol_fees=None,
                           open_observations=None, fdr_method='bh', screen_method='cointegration',
                           max_distance=.01, allocation_method='equal', volatility_floor=.0001, same_group=False, min_avg_turnover=0.0, max_sleeve_fraction=None, pair_selection='greedy', max_half_life=None, min_half_life=None, _screen_cache=None):
    """Select disjoint pairs and allocate independent sleeves per fold.

    Returns portfolio daily rows, pair daily rows, fold reports and tail count.
    Each sleeve starts flat and closes on its fold's final selected fill. An
    insolvent sleeve halts the run; no cross-subsidy or margin is modeled.
    """
    if type(max_pairs) is not int or max_pairs<1:
        raise ValueError('max_pairs must be a positive integer')
    if pair_selection not in ('greedy','max_cardinality'):
        raise ValueError('pair_selection must be greedy or max_cardinality')
    if max_sleeve_fraction is not None and (isinstance(max_sleeve_fraction,bool) or not isinstance(max_sleeve_fraction,(int,float)) or not math.isfinite(max_sleeve_fraction) or not 0<max_sleeve_fraction<=1):
        raise ValueError('max_sleeve_fraction must be finite and in (0, 1]')
    if allocation_method not in ('equal','inverse_volatility'):
        raise ValueError('allocation_method must be equal or inverse_volatility')
    if isinstance(volatility_floor,bool) or not isinstance(volatility_floor,(int,float)) or not math.isfinite(volatility_floor) or volatility_floor<=0:
        raise ValueError('volatility_floor must be finite and positive')
    opens=_validate_universe_inputs(names,observations,formation,test_size,config,costs,max_q,
                                    metadata,allow_missing,symbol_fees,open_observations,
                                    fdr_method,screen_method,max_distance,same_group,min_avg_turnover,max_half_life,min_half_life)
    daily=[]; pair_daily=[]; folds=[]; cash=config.initial_cash; start=formation
    while len(observations)-start>=3:
        end=min(start+test_size,len(observations))
        train=observations[start-formation:start]; test=observations[start:end]
        included,excluded,candidates,eligible,turnovers=_screen_formation(names,train,metadata,screen_method,
                                                                fdr_method,max_q,max_distance,_screen_cache=_screen_cache,same_group=same_group,min_avg_turnover=min_avg_turnover,max_half_life=max_half_life,min_half_life=min_half_life)
        selected=select_disjoint_pairs(eligible,max_pairs,pair_selection)
        _mark_selection(candidates,selected,method=pair_selection,max_pairs=max_pairs)
        fold_id=len(folds)+1
        sleeves=[]; pair_reports=[]
        if selected:
            if allocation_method=='inverse_volatility':
                volatilities=[formation_relative_volatility(names,train,candidate,metadata,config.strategy) for candidate in selected]
                effective=[max(volatility,volatility_floor) for volatility in volatilities]
                smallest=min(effective)
                raw_weights=[smallest/volatility for volatility in effective]
                weights=[value/sum(raw_weights) for value in raw_weights]
            else:
                volatilities=[None]*len(selected)
                weights=[1/len(selected)]*len(selected)
            weights=capped_weights(weights,max_sleeve_fraction)
            if max_sleeve_fraction is None:
                allocations=[cash*weight for weight in weights[:-1]]
                allocations.append(cash-sum(allocations))
            else:
                allocations=[cash*weight for weight in weights]
                excess=math.fsum(allocations)-cash
                if excess>0:
                    if excess>cash*1e-12: raise ValueError('portfolio allocations exceed capital')
                    allocations[-1]-=excess
            reserve_cash=max(0.0,cash-math.fsum(allocations))
            if any(not math.isfinite(value) or value<=0 for value in allocations):
                raise ValueError('portfolio sleeve allocation is not finite and positive')
            for number,(candidate,allocation,volatility) in enumerate(zip(selected,allocations,volatilities),1):
                identifier=f'{fold_id}:{number}'
                config_for_pair=replace(config,initial_cash=allocation)
                try:
                    result=_backtest_selected(candidate,names,train,test,config_for_pair,costs,metadata,symbol_fees,opens,fold_id)
                except InsolvencyError as exc:
                    raise SleeveInsolvencyError(exc,fold_id,identifier,candidate['x'],candidate['y']) from exc
                pair_rows=[{**row,'fold':fold_id,'pair_id':identifier,'x':candidate['x'],'y':candidate['y']} for row in result]
                pair_daily.extend(pair_rows); sleeves.append(result)
                pair_reports.append({'pair_id':identifier,'selected':candidate,'initial_cash':allocation,
                                     'allocation_weight':allocation/cash,'formation_volatility':volatility,
                                     'metrics':metrics(result,allocation,config.periods_per_year),
                                     'trades':summarize(trade_ledger(pair_rows))})
        else:
            reserve_cash=cash
        fold_rows=[]
        for index,(day,_) in enumerate(test):
            parts=[sleeve[index] for sleeve in sleeves]
            if any(part['date']!=day for part in parts): raise ValueError('sleeve dates are not aligned')
            row={'date':day,**{field:sum(part.get(field,0.0) for part in parts) for field in SUM_FIELDS},
                 'reserve_cash':reserve_cash,'open_pairs':sum(part['state']!=0 for part in parts),'fold':fold_id}
            row['cash']+=reserve_cash
            row['equity']+=reserve_cash
            fold_rows.append(row)
        daily.extend(fold_rows)
        folds.append({'fold':fold_id,'formation_start':train[0][0],'formation_end':train[-1][0],
                      'test_start':test[0][0],'test_end':test[-1][0],
                      'eligible_symbols':included,'excluded_symbols':excluded,'formation_avg_turnover':turnovers,'screen_candidates':candidates,
                      'selected_pairs':pair_reports,'initial_cash':cash,'reserve_cash':reserve_cash,
                      'metrics':metrics(fold_rows,cash,config.periods_per_year)})
        cash=fold_rows[-1]['equity']; start=end
    return daily,pair_daily,folds,len(observations)-start


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--csv',required=True,help='wide date,symbol prices')
    p.add_argument('--metadata'); p.add_argument('--opens'); p.add_argument('--end-date')
    p.add_argument('--same-group',action='store_true',help='screen only within stable formation groups')
    p.add_argument('--min-avg-turnover',type=float,default=0.,help='minimum formation average daily close times share volume')
    p.add_argument('--allow-missing',action='store_true')
    p.add_argument('--formation',type=int,default=200); p.add_argument('--test-size',type=int,default=63)
    p.add_argument('--max-pairs',type=int,default=2)
    p.add_argument('--max-sleeve-fraction',type=float,help='maximum starting equity fraction allocated to any pair')
    p.add_argument('--allocation',choices=['equal','inverse_volatility'],default='equal')
    p.add_argument('--pair-selection',choices=['greedy','max_cardinality'],default='greedy')
    p.add_argument('--volatility-floor',type=float,default=.0001,help='minimum formation volatility per bar for weighting')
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
                      gross=args.gross,lot_x=args.lot_x,lot_y=args.lot_y,stop_z=args.stop_z,max_trade_loss=args.max_trade_loss,take_profit=args.take_profit,
                      max_holding_bars=args.max_holding_bars,cooldown_bars=args.cooldown_bars,
                      max_volume_fraction=args.max_volume_fraction,max_entry_imbalance=args.max_entry_imbalance,
                      borrow_day_count=args.borrow_day_count,dividend_withholding=args.dividend_withholding)
        schedule=read_schedule(args.fee_schedule) if args.fee_schedule else None
        symbol_fees=read_symbol_schedules(args.symbol_fees) if args.symbol_fees else None
        costs=Costs(args.commission_bps,args.tax_bps,args.slippage_bps,args.borrow_bps,schedule,impact_bps_at_full_volume=args.impact_bps)
        rows,pair_rows,folds,tail=walk_forward_portfolio(names,data,args.formation,args.test_size,config,costs,
                         max_pairs=args.max_pairs,max_q=args.max_q,metadata=metadata,allow_missing=args.allow_missing,
                         symbol_fees=symbol_fees,open_observations=opens,fdr_method=args.fdr_method,
                         screen_method=args.screen_method,max_distance=args.max_distance,
                         allocation_method=args.allocation,volatility_floor=args.volatility_floor,same_group=args.same_group,min_avg_turnover=args.min_avg_turnover,
                         max_sleeve_fraction=args.max_sleeve_fraction,pair_selection=args.pair_selection,max_half_life=args.max_half_life,min_half_life=args.min_half_life)
        report={'input_sha256':file_hash(args.csv),'metadata_sha256':file_hash(args.metadata) if args.metadata else None,
                'opens_sha256':file_hash(args.opens) if args.opens else None,
                'fee_schedule_sha256':file_hash(args.fee_schedule) if args.fee_schedule else None,
                'symbol_fees_sha256':file_hash(args.symbol_fees) if args.symbol_fees else None,
                'symbols':names,'input_start':data[0][0],'input_end':data[-1][0],'end_date':args.end_date,
                'formation_bars':args.formation,'test_size':args.test_size,'max_pairs':args.max_pairs,
                'pair_selection':args.pair_selection,'max_half_life':args.max_half_life,'min_half_life':args.min_half_life,'allocation_method':args.allocation,'volatility_floor':args.volatility_floor,'max_sleeve_fraction':args.max_sleeve_fraction,'same_group':args.same_group,'min_avg_turnover':args.min_avg_turnover,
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
