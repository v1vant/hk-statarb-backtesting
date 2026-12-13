"""Formation-only universe screening followed by walk-forward pair backtesting."""
from __future__ import annotations
import argparse
import csv
import json
import math
import hashlib
from itertools import combinations
from pathlib import Path
from dataclasses import asdict, replace
from copy import deepcopy
from .core import Bar, Config, Costs, backtest, flat_rows, metrics
from .bootstrap import file_hash
from .screen import read_universe, screen, distance_screen
from .fees import TaxSchedule, read_schedule, read_symbol_schedules
from .metadata import SymbolDay, read_metadata


def _validate_universe_inputs(names, observations, formation, test_size, config, costs, max_q,
                              metadata, allow_missing, symbol_fees, open_observations, fdr_method,
                              screen_method, max_distance, same_group=False, min_avg_turnover=0.0, max_half_life=None, min_half_life=None):
    """Validate shared universe inputs and return opens keyed by date."""
    for name,value in (('min_half_life',min_half_life),('max_half_life',max_half_life)):
        if value is not None and (isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or value<=0):
            raise ValueError(f'{name} must be finite and positive')
    if min_half_life is not None and max_half_life is not None and min_half_life>max_half_life:
        raise ValueError('min_half_life must not exceed max_half_life')
    if type(same_group) is not bool: raise ValueError('same_group must be a boolean')
    if isinstance(min_avg_turnover,bool) or not isinstance(min_avg_turnover,(int,float)) or not math.isfinite(min_avg_turnover) or min_avg_turnover<0:
        raise ValueError('min_avg_turnover must be finite and nonnegative')
    if (config.fill_at == 'open') != (open_observations is not None):
        raise ValueError('open fills require open observations; omit them for close fills')
    if costs.x_tax_schedule is not None or costs.y_tax_schedule is not None:
        raise ValueError('universe workflow does not support fixed leg-specific fee schedules')
    if len(names) < 2 or len(set(names)) != len(names) or any(not name for name in names):
        raise ValueError('at least two unique nonempty names required')
    if type(formation) is not int or type(test_size) is not int or formation < max(20, config.lookback) or test_size < 3:
        raise ValueError('formation must be at least 20 and cover lookback; test_size must be at least three')
    if not math.isfinite(max_q) or not 0 <= max_q <= 1:
        raise ValueError('max_q must be between 0 and 1')
    if fdr_method not in ('bh','by'):
        raise ValueError('fdr_method must be bh or by')
    if screen_method not in ('cointegration','distance'):
        raise ValueError('screen_method must be cointegration or distance')
    if not math.isfinite(max_distance) or max_distance < 0:
        raise ValueError('max_distance must be finite and nonnegative')
    if len(observations) - formation < 3:
        raise ValueError('not enough observations after formation')
    if symbol_fees is None:
        costs.validate_date(observations[formation][0])
    else:
        if costs.tax_schedule is not None:
            raise ValueError('symbol schedules cannot be combined with a common fee schedule')
        if set(symbol_fees)!=set(names) or any(not isinstance(s,TaxSchedule) for s in symbol_fees.values()):
            raise ValueError('symbol fee schedules must cover exactly the input symbols')
    # Validate direct callers too. Missing values are explicit, never filled.
    if any(len(values) != len(names) for _, values in observations):
        raise ValueError('every observation must have one price per name')
    from .core import validate
    validate([Bar(day,1.0,1.0) for day,_ in observations])
    for day,values in observations:
        for name,value in zip(names,values):
            if value is None and allow_missing:
                continue
            try:
                valid=value is not None and math.isfinite(value) and value > 0
            except TypeError:
                valid=False
            if not valid:
                raise ValueError(f'missing or invalid price for {name} on {day}')
    opens_by_date=None
    if open_observations is not None:
        if len(open_observations)!=len(observations):
            raise ValueError('open and close dates must match exactly')
        opens_by_date={}
        for (day,values),(close_day,_) in zip(open_observations,observations):
            if day!=close_day or len(values)!=len(names):
                raise ValueError('open and close dates and symbol counts must match exactly')
            for name,value in zip(names,values):
                if value is None: continue
                try: valid=math.isfinite(value) and value>0
                except TypeError: valid=False
                if not valid: raise ValueError(f'invalid open price for {name} on {day}')
            opens_by_date[day]=values
    if metadata is not None:
        expected={(day,name) for day,_ in observations for name in names}
        if set(metadata) != expected or any(not isinstance(item,SymbolDay) for item in metadata.values()):
            raise ValueError('metadata must cover every date and symbol exactly once')
    if same_group and (metadata is None or any(item.group is None for item in metadata.values())):
        raise ValueError('same-group screening requires complete per-symbol group metadata')
    if (config.max_volume_fraction is not None or costs.impact_bps_at_full_volume or min_avg_turnover>0) and (metadata is None or any(item.volume is None for item in metadata.values())):
        raise ValueError('volume constraint, impact or turnover filter requires complete per-symbol volume metadata')
    return opens_by_date


def _screen_formation(names, train, metadata, screen_method, fdr_method, max_q, max_distance, _screen_cache=None, same_group=False, min_avg_turnover=0.0, max_half_life=None, min_half_life=None):
    """Screen formation data and return eligible candidates in deterministic order."""
    # Missingness and membership are assessed only on the formation window.
    included=[]
    excluded={}
    turnovers={} if min_avg_turnover>0 else None
    for ix,name in enumerate(names):
        reasons=[]
        missing_price=any(values[ix] is None for _,values in train)
        if missing_price: reasons.append('missing_formation_price')
        if turnovers is not None:
            if missing_price:
                turnovers[name]=None
            else:
                notionals=[values[ix]*metadata[(day,name)].volume for day,values in train]
                if any(not math.isfinite(value) for value in notionals):
                    raise ValueError(f'formation turnover overflow for {name}')
                try: average=math.fsum(value/len(notionals) for value in notionals)
                except OverflowError: raise ValueError(f'formation turnover overflow for {name}') from None
                if not math.isfinite(average): raise ValueError(f'formation turnover overflow for {name}')
                turnovers[name]=average
                if average<min_avg_turnover: reasons.append('below_min_avg_turnover')
        if metadata is not None and any(not metadata[(day,name)].eligible for day,_ in train):
            reasons.append('ineligible_in_formation')
        if same_group and len({metadata[(day,name)].group for day,_ in train})!=1:
            reasons.append('group_changed_in_formation')
        if reasons: excluded[name]=reasons
        else: included.append(name)
    allowed_pairs=(tuple((x,y) for x,y in combinations(included,2)
                         if metadata[(train[-1][0],x)].group==metadata[(train[-1][0],y)].group)
                   if same_group else None)
    if len(included) >= 2 and (allowed_pairs is None or allowed_pairs):
        indices=[names.index(name) for name in included]
        factors=[1.0]*len(indices)
        screen_train=[]
        for day,values in train:
            for j,idx in enumerate(indices):
                if metadata is not None: factors[j] *= metadata[(day,names[idx])].split
            screen_train.append((day,[values[idx]*factors[j] for j,idx in enumerate(indices)]))
        # Private, run-local cache used by nested selection. The complete
        # formation input (including split adjustments) is part of the key.
        key=(screen_method,tuple(included),allowed_pairs,tuple((day,tuple(values)) for day,values in screen_train)) if _screen_cache is not None else None
        if _screen_cache is not None and key in _screen_cache:
            candidates=deepcopy(_screen_cache[key])
        else:
            if allowed_pairs is None:
                candidates=screen(included,screen_train) if screen_method=='cointegration' else distance_screen(included,screen_train)
            else:
                candidates=(screen(included,screen_train,allowed_pairs=allowed_pairs) if screen_method=='cointegration'
                            else distance_screen(included,screen_train,allowed_pairs=allowed_pairs))
            if _screen_cache is not None: _screen_cache[key]=deepcopy(candidates)
    else:
        candidates = []
    # Screening results may come from a run-local cache. Annotate a private
    # copy so selection decisions cannot mutate the cached formation result.
    candidates=deepcopy(candidates)
    qfield='p_adjusted_'+fdr_method if screen_method=='cointegration' else 'distance'
    threshold=max_q if screen_method=='cointegration' else max_distance
    pair_order={pair:index for index,pair in enumerate(combinations(included,2))}
    eligible=[]
    for candidate in candidates:
        reasons=[]
        if candidate.get('status')!='ok':
            reasons.append('screen_failed')
        else:
            beta=candidate.get('beta'); score=candidate.get(qfield)
            if isinstance(beta,bool) or not isinstance(beta,(int,float)) or not math.isfinite(beta) or beta<=0:
                reasons.append('invalid_hedge_ratio')
            if (isinstance(score,bool) or not isinstance(score,(int,float)) or not math.isfinite(score) or
                    score<0 or (screen_method=='cointegration' and score>1)):
                reasons.append('invalid_screen_score')
            elif score>threshold:
                reasons.append('screen_score_above_threshold')
            if min_half_life is not None or max_half_life is not None:
                half=candidate.get('half_life_bars')
                if isinstance(half,bool) or not isinstance(half,(int,float)) or not math.isfinite(half) or half<=0:
                    reasons.append('half_life_undefined')
                else:
                    if min_half_life is not None and half<min_half_life: reasons.append('half_life_below_min')
                    if max_half_life is not None and half>max_half_life: reasons.append('half_life_above_max')
        candidate['eligibility_reasons']=reasons
        candidate['eligible']=not reasons
        candidate['eligible_rank']=None
        if not reasons: eligible.append(candidate)
    eligible.sort(key=lambda r:(r[qfield],pair_order[(r['x'],r['y'])]))
    for rank,candidate in enumerate(eligible,1): candidate['eligible_rank']=rank
    return included,excluded,candidates,eligible,turnovers



def _mark_selection(candidates, selected, *, method='single', max_pairs=None):
    """Explain selection with the ranks and final selected-pair conflicts."""
    chosen={(candidate['x'],candidate['y']) for candidate in selected}
    for candidate in candidates:
        key=(candidate['x'],candidate['y'])
        candidate['selection_conflicts']=[]
        if not candidate['eligible']:
            candidate['selection_status']='ineligible'; candidate['selection_reason']='screen_ineligible'
        elif key in chosen:
            candidate['selection_status']='selected'; candidate['selection_reason']='selected'
        else:
            candidate['selection_status']='not_selected'
            if method=='single':
                candidate['selection_reason']='lower_rank'
                continue
            prior=[pair for pair in selected if pair['eligible_rank']<candidate['eligible_rank']]
            conflict_pool=prior if method=='greedy' else selected
            conflicts=[pair for pair in conflict_pool if {pair['x'],pair['y']} & {candidate['x'],candidate['y']}]
            candidate['selection_conflicts']=[{'x':pair['x'],'y':pair['y'],'eligible_rank':pair['eligible_rank']} for pair in conflicts]
            if method=='greedy':
                candidate['selection_reason']=('pair_limit_reached' if len(prior)>=max_pairs else
                                               'symbol_overlap' if conflicts else 'not_selected')
            else:
                candidate['selection_reason']=('matching_conflict' if conflicts else
                                               'pair_limit_reached' if len(selected)>=max_pairs else 'not_selected')


def _backtest_selected(selected, names, train, test, config, costs, metadata, symbol_fees, opens_by_date, fold_id):
    """Backtest one selected pair, failing on missing selected-pair execution data."""
    ix, iy = names.index(selected['x']), names.index(selected['y'])
    fold_costs=costs
    if symbol_fees is not None:
        fold_costs=replace(costs,x_tax_schedule=symbol_fees[selected['x']],y_tax_schedule=symbol_fees[selected['y']])
        try:
            fold_costs.validate_date(test[0][0])
        except ValueError as exc:
            raise ValueError(f'fee schedule for selected pair {selected["x"]}/{selected["y"]} in fold {fold_id}: {exc}') from exc
    # Do not substitute another pair using knowledge of missing future prices.
    # Abort instead of inventing a mark, fill, or liquidation.
    for day,values in test:
        for index in (ix,iy):
            if values[index] is None:
                raise ValueError(f'missing test price for selected {names[index]} on {day}; cannot value or execute fold {fold_id}')
            if opens_by_date is not None and opens_by_date[day][index] is None:
                raise ValueError(f'missing test open for selected {names[index]} on {day}; cannot execute fold {fold_id}')
    def pair(source):
        result=[]
        for day,values in source:
            x_open,y_open=(opens_by_date[day][ix],opens_by_date[day][iy]) if opens_by_date is not None else (None,None)
            if metadata is None:
                result.append(Bar(day, values[ix], values[iy],x_open=x_open,y_open=y_open))
            else:
                x,y=metadata[(day,names[ix])],metadata[(day,names[iy])]
                result.append(Bar(day,values[ix],values[iy],
                                  x_shortable=x.shortable,y_shortable=y.shortable,
                                  x_dividend=x.dividend,y_dividend=y.dividend,
                                  x_split=x.split,y_split=y.split,
                                  x_entry_allowed=x.eligible,y_entry_allowed=y.eligible,
                                  x_lot=x.lot,y_lot=y.lot,
                                  x_borrow_limit=x.borrow_limit,y_borrow_limit=y.borrow_limit,
                                  x_borrow_bps=x.borrow_bps,y_borrow_bps=y.borrow_bps,
                                  x_recall=x.recall or False,y_recall=y.recall or False,
                                  x_volume=x.volume,y_volume=y.volume,
                                  x_dividend_withholding=x.dividend_withholding,y_dividend_withholding=y.dividend_withholding,
                                  x_tradable=x.tradable if x.tradable is not None else True,
                                  y_tradable=y.tradable if y.tradable is not None else True,
                                  x_open=x_open,y_open=y_open))
        return result
    return backtest(pair(test), selected['alpha'], selected['beta'],
                      config, fold_costs, pair(train), liquidate=True)


def walk_forward_universe(names, observations, formation, test_size, config, costs, max_q=0.05, metadata=None, allow_missing=False, symbol_fees=None, open_observations=None, fdr_method='bh', screen_method='cointegration', max_distance=.01, *, same_group=False, min_avg_turnover=0.0, max_half_life=None, min_half_life=None, _screen_cache=None):
    """Choose at most one pair in each fold; remain in cash when none qualifies.

    All candidates are screened on the immediately preceding formation window.
    Choose the lowest adjusted p-value or normalized-price distance, with input order as tie-breaker,
    requiring a successful test and positive OLS hedge ratio. Folds are isolated,
    and positions are closed at the selected fill on the final bar. A final tail shorter
    than three bars is explicitly reported, not tested.
    """
    opens_by_date=_validate_universe_inputs(names,observations,formation,test_size,config,costs,max_q,
                                           metadata,allow_missing,symbol_fees,open_observations,
                                           fdr_method,screen_method,max_distance,same_group,min_avg_turnover,max_half_life,min_half_life)
    rows, folds, cash, start = [], [], config.initial_cash, formation
    while len(observations) - start >= 3:
        end = min(start + test_size, len(observations))
        train, test = observations[start-formation:start], observations[start:end]
        included,excluded,candidates,eligible,turnovers=_screen_formation(
            names,train,metadata,screen_method,fdr_method,max_q,max_distance,_screen_cache,same_group,min_avg_turnover,max_half_life,min_half_life)
        selected = eligible[0] if eligible else None
        _mark_selection(candidates,[selected] if selected else [])
        fold_id = len(folds) + 1
        if selected:
            result=_backtest_selected(selected,names,train,test,replace(config,initial_cash=cash),
                                      costs,metadata,symbol_fees,opens_by_date,fold_id)
        else:
            result = flat_rows((day for day,_ in test),cash)
        rows.extend({**row, 'fold':fold_id, 'x':selected['x'] if selected else '',
                     'y':selected['y'] if selected else ''} for row in result)
        folds.append({'fold':fold_id, 'formation_start':train[0][0], 'formation_end':train[-1][0],
                      'test_start':test[0][0], 'test_end':test[-1][0],
                      'eligible_symbols':included, 'excluded_symbols':excluded, 'formation_avg_turnover':turnovers,
                      'selected':selected, 'candidates':candidates,
                      'same_group':same_group,'screen_method':screen_method,'fdr_method':fdr_method if screen_method=='cointegration' else None,
                      'fee_policy':'per_symbol' if symbol_fees is not None else 'common',
                      'metrics':metrics(result,cash,config.periods_per_year)})
        cash=result[-1]['equity']
        start=end
    return rows, folds, len(observations)-start


def main():
    parser=argparse.ArgumentParser(description='Formation-only screening and walk-forward pairs backtest')
    parser.add_argument('--csv',required=True,help='wide CSV: date followed by synchronized prices')
    parser.add_argument('--opens',help='wide open-price CSV with the same dates and symbol columns')
    parser.add_argument('--metadata',help='complete per-date, per-symbol metadata CSV')
    parser.add_argument('--same-group',action='store_true',help='screen pairs only within stable formation-period metadata groups')
    parser.add_argument('--min-avg-turnover',type=float,default=0.,help='minimum formation average daily close times share volume')
    parser.add_argument('--allow-missing',action='store_true',help='allow blank prices; selected-pair test gaps abort the run')
    parser.add_argument('--end-date',help='inclusive ISO evaluation cutoff; later price and metadata values ignored')
    parser.add_argument('--formation',type=int,default=200)
    parser.add_argument('--test-size',type=int,default=63)
    parser.add_argument('--screen-method',choices=['cointegration','distance'],default='cointegration')
    parser.add_argument('--max-distance',type=float,default=.01,help='maximum normalized-price mean squared distance')
    parser.add_argument('--max-half-life',type=float,help='maximum formation residual AR(1) half-life in bars')
    parser.add_argument('--min-half-life',type=float,help='minimum formation residual AR(1) half-life in bars')
    parser.add_argument('--max-q',type=float,default=.05,help='maximum adjusted p-value')
    parser.add_argument('--fdr-method',choices=['bh','by'],default='bh',help='multiple-testing adjustment used for selection')
    parser.add_argument('--strategy',choices=['spread','ratio'],default='spread')
    parser.add_argument('--fill-at',choices=['close','open'],default='close')
    parser.add_argument('--signal-mode',choices=['reversion','momentum'],default='reversion')
    parser.add_argument('--signal-scale',choices=['standard','mad'],default='standard',help='mean/stdev or median/MAD signal normalization')
    parser.add_argument('--signal-lag',type=int,default=1,help='bars between signal close and fill')
    parser.add_argument('--lookback',type=int,default=20)
    parser.add_argument('--entry',type=float,default=2.)
    parser.add_argument('--exit',type=float,default=.5)
    parser.add_argument('--stop-z',type=float,help='adverse prior-close z-score stop')
    parser.add_argument('--max-trade-loss',type=float,help='exit after prior-close loss exceeds this fraction of entry equity')
    parser.add_argument('--take-profit',type=float,help='exit after prior-close gain reaches this fraction of entry equity')
    parser.add_argument('--max-holding-bars',type=int,help='maximum fill-to-fill holding intervals')
    parser.add_argument('--cooldown-bars',type=int,default=0,help='full bars after exit with no new entries')
    parser.add_argument('--commission-bps',type=float,default=3.)
    parser.add_argument('--tax-bps',type=float,default=10.85)
    parser.add_argument('--fee-schedule',help='CSV of effective_date,buy_bps,sell_bps; replaces --tax-bps')
    parser.add_argument('--symbol-fees',help='CSV symbol,effective_date,buy_bps,sell_bps; overrides common flat tax')
    parser.add_argument('--slippage-bps',type=float,default=5.)
    parser.add_argument('--impact-bps',type=float,default=0.,help='impact bps at order size equal to prior-bar volume')
    parser.add_argument('--lot-x',type=int,help='board lot for selected x, constant across universe')
    parser.add_argument('--lot-y',type=int,help='board lot for selected y, constant across universe')
    parser.add_argument('--dividend-withholding',type=float,default=0.,help='fraction withheld from long dividend credits')
    parser.add_argument('--borrow-bps',type=float,default=300.)
    parser.add_argument('--max-volume-fraction',type=float,help='maximum entry shares as fraction of prior-bar volume per leg')
    parser.add_argument('--max-entry-imbalance',type=float,help='maximum absolute net/gross notional at entry sizing prices')
    parser.add_argument('--borrow-day-count',choices=['bars','calendar'],default='bars',help='borrow accrual per bar or ACT/365 calendar days')
    parser.add_argument('--output',default='universe-results.csv')
    parser.add_argument('--report',default='universe-report.json')
    args=parser.parse_args()
    try:
        if args.symbol_fees and args.fee_schedule:
            raise ValueError('--symbol-fees and --fee-schedule cannot be combined')
        inputs=[args.csv] + ([args.opens] if args.opens else []) + ([args.fee_schedule] if args.fee_schedule else []) + ([args.symbol_fees] if args.symbol_fees else []) + ([args.metadata] if args.metadata else [])
        paths=[Path(path).resolve() for path in (*inputs,args.output,args.report)]
        if len(set(paths)) != len(paths):
            raise ValueError('input, output, and report paths must be different')
        names, data=read_universe(args.csv,end=args.end_date,allow_missing=args.allow_missing)
        if (args.fill_at=='open') != (args.opens is not None):
            raise ValueError('--fill-at open and --opens must be supplied together')
        open_data=None
        if args.opens:
            open_names,open_data=read_universe(args.opens,end=args.end_date,allow_missing=True)
            if open_names!=names: raise ValueError('open and close symbol columns must match in order')
        metadata=read_metadata(args.metadata,names,data,end_date=args.end_date) if args.metadata else None
        digest=hashlib.sha256()
        with open(args.csv,'rb') as source:
            for chunk in iter(lambda: source.read(1024*1024),b''):
                digest.update(chunk)
        config=Config(strategy=args.strategy,lookback=args.lookback,entry=args.entry,exit=args.exit,lot_x=args.lot_x,lot_y=args.lot_y,stop_z=args.stop_z,max_trade_loss=args.max_trade_loss,take_profit=args.take_profit,max_holding_bars=args.max_holding_bars,cooldown_bars=args.cooldown_bars,signal_mode=args.signal_mode,signal_scale=args.signal_scale,signal_lag=args.signal_lag,fill_at=args.fill_at,borrow_day_count=args.borrow_day_count,max_volume_fraction=args.max_volume_fraction,max_entry_imbalance=args.max_entry_imbalance,dividend_withholding=args.dividend_withholding)
        schedule=read_schedule(args.fee_schedule) if args.fee_schedule else None
        costs=Costs(args.commission_bps,args.tax_bps,args.slippage_bps,args.borrow_bps,schedule,impact_bps_at_full_volume=args.impact_bps)
        symbol_fees=read_symbol_schedules(args.symbol_fees) if args.symbol_fees else None
        rows,folds,tail=walk_forward_universe(names,data,args.formation,args.test_size,config,costs,args.max_q,metadata,args.allow_missing,symbol_fees,open_data,args.fdr_method,args.screen_method,args.max_distance,same_group=args.same_group,min_avg_turnover=args.min_avg_turnover,max_half_life=args.max_half_life,min_half_life=args.min_half_life)
        metadata_digest=None
        if args.metadata:
            with open(args.metadata,'rb') as source:
                metadata_digest=hashlib.sha256(source.read()).hexdigest()
        report={'input_path':str(paths[0]),'input_sha256':digest.hexdigest(),
                'metadata_path':str(Path(args.metadata).resolve()) if args.metadata else None,'metadata_sha256':metadata_digest,
                'symbol_fees_path':str(Path(args.symbol_fees).resolve()) if args.symbol_fees else None,
                'symbol_fees_sha256':file_hash(args.symbol_fees) if args.symbol_fees else None,
                'opens_path':str(Path(args.opens).resolve()) if args.opens else None,
                'opens_sha256':file_hash(args.opens) if args.opens else None,
                'symbol_fee_schedules':{name:asdict(symbol_fees[name]) for name in names} if symbol_fees is not None else None,
                'config':asdict(config),'costs':asdict(costs),
                'fee_policy':'per_symbol' if symbol_fees is not None else 'common',
                'end_date':args.end_date,'input_start':data[0][0],'input_end':data[-1][0],
                'allow_missing':args.allow_missing,'symbols':names,'formation_bars':args.formation,'test_size':args.test_size,'same_group':args.same_group,'min_avg_turnover':args.min_avg_turnover,'max_half_life':args.max_half_life,'min_half_life':args.min_half_life,'screen_method':args.screen_method,'max_q':args.max_q if args.screen_method=='cointegration' else None,
                'fdr_method':args.fdr_method if args.screen_method=='cointegration' else None,
                'max_distance':args.max_distance if args.screen_method=='distance' else None,
                'strategy':args.strategy,'signal_mode':args.signal_mode,'metrics':metrics(rows,config.initial_cash,config.periods_per_year),
                'untested_tail_bars':tail,'folds':folds}
        with open(args.output,'w',newline='',encoding='utf-8') as file:
            writer=csv.DictWriter(file,fieldnames=rows[0].keys()); writer.writeheader(); writer.writerows(rows)
        with open(args.report,'w',encoding='utf-8') as file:
            json.dump(report,file,indent=2,allow_nan=False)
    except (OSError,ValueError,RuntimeError) as exc:
        parser.error(str(exc))
    print(json.dumps({'folds':len(folds),'selected_folds':sum(f['selected'] is not None for f in folds),
                      'untested_tail_bars':tail,'output':args.output,'report':args.report},indent=2))

if __name__=='__main__': main()
