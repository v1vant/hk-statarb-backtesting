"""Nested strategy selection for disjoint multi-pair portfolios."""
from __future__ import annotations
import argparse
import csv
import json
from dataclasses import asdict, replace
from itertools import groupby
from pathlib import Path
from .bootstrap import file_hash
from .core import Config, Costs, InsolvencyError, flat_rows, metrics
from .fees import read_schedule, read_symbol_schedules
from .metadata import SymbolDay, read_metadata
from .nested import candidate_status, prepare_candidates, validate_drawdown_limit
from .portfolio import SUM_FIELDS, SleeveInsolvencyError, walk_forward_portfolio
from .screen import read_universe
from .trades import FIELDS as TRADE_FIELDS, trade_ledger


def nested_portfolio(names, observations, formation, validation, test_size, base, costs, specs, *,
                     objective='sharpe', min_trades=1, max_validation_drawdown=None, max_pairs=2, max_q=.05, metadata=None,
                     allow_missing=False, symbol_fees=None, open_observations=None,
                     fdr_method='bh', screen_method='cointegration', max_distance=.01,
                     same_group=False, min_avg_turnover=0., allocation_method='equal',
                     volatility_floor=.0001, max_sleeve_fraction=None, pair_selection='greedy', max_half_life=None, min_half_life=None):
    """Select a strategy on inner portfolio validation, then re-screen the outer portfolio."""
    candidates=prepare_candidates(specs,base)
    if objective not in ('sharpe','total_return'): raise ValueError('objective must be sharpe or total_return')
    if type(min_trades) is not int or min_trades<0: raise ValueError('min_trades must be a nonnegative integer')
    validate_drawdown_limit(max_validation_drawdown)
    if any(type(v) is not int for v in (formation,validation,test_size)) or validation<3 or test_size<3:
        raise ValueError('formation, validation and test_size must be integers; validation and test_size must be at least three')
    if formation-validation<max(20,max(c.lookback for _,c in candidates)):
        raise ValueError('inner formation must be at least 20 and cover all candidate lookbacks')
    if len(observations)-formation<3: raise ValueError('not enough outer test bars')
    if (base.fill_at=='open') != (open_observations is not None):
        raise ValueError('open fills require open observations; omit them for close fills')
    if open_observations is not None and (len(open_observations)!=len(observations) or
            any(a[0]!=b[0] for a,b in zip(open_observations,observations))):
        raise ValueError('open and close dates must match exactly')
    if metadata is not None:
        expected={(day,name) for day,_ in observations for name in names}
        if set(metadata)!=expected or any(not isinstance(value,SymbolDay) for value in metadata.values()):
            raise ValueError('metadata must cover every date and symbol exactly once')
    def run(start,end,train_length,test_length,config,screen_cache):
        data=observations[start:end]
        subset=({(day,name):metadata[(day,name)] for day,_ in data for name in names} if metadata is not None else None)
        opens=open_observations[start:end] if open_observations is not None else None
        return walk_forward_portfolio(names,data,train_length,test_length,config,costs,max_pairs=max_pairs,max_q=max_q,
                    metadata=subset,allow_missing=allow_missing,symbol_fees=symbol_fees,open_observations=opens,
                    fdr_method=fdr_method,screen_method=screen_method,max_distance=max_distance,same_group=same_group,
                    min_avg_turnover=min_avg_turnover,allocation_method=allocation_method,volatility_floor=volatility_floor,
                    max_sleeve_fraction=max_sleeve_fraction,pair_selection=pair_selection,max_half_life=max_half_life,min_half_life=min_half_life,_screen_cache=screen_cache)
    rows=[]; pair_rows=[]; folds=[]; cash=base.initial_cash; start=formation
    while len(observations)-start>=3:
        end=min(start+test_size,len(observations)); train_start=start-formation; inner_length=formation-validation
        choices=[]; best=None; screen_cache={}
        for ident,template in candidates:
            config=replace(template,initial_cash=cash)
            try:
                inner,inner_pairs,inner_folds,_=run(train_start,start,inner_length,validation,config,screen_cache)
            except InsolvencyError as exc:
                error={'date':exc.day,'stage':exc.stage,'equity':exc.equity}
                if isinstance(exc,SleeveInsolvencyError): error.update(pair_id=exc.pair_id,x=exc.x,y=exc.y)
                choices.append({'id':ident,'status':'insolvent','score':None,'error':error})
                continue
            performance=metrics(inner,cash,config.periods_per_year)
            trades=[trade for _,group in groupby(inner_pairs,key=lambda row:row['pair_id'])
                    for trade in trade_ledger(list(group))]
            count=sum(trade['status']=='closed' for trade in trades)
            score=performance[objective]
            status=candidate_status(performance,objective,count,min_trades,max_validation_drawdown)
            choices.append({'id':ident,'status':status,'score':score if status=='ok' else None,
                            'validation_metrics':performance,'closed_trades':count,
                            'validation_pairs':inner_folds[0]['selected_pairs'],
                            'validation_reserve_cash':inner_folds[0]['reserve_cash'],
                            'screen_candidates':inner_folds[0]['screen_candidates'],
                            'excluded_symbols':inner_folds[0]['excluded_symbols'],
                            'formation_avg_turnover':inner_folds[0]['formation_avg_turnover']})
            if status=='ok' and (best is None or score>best[0]): best=(score,ident,config)
        fold_id=len(folds)+1
        if best is None:
            selected=None; outer_pairs=[]; outer_screen=[]; excluded={}; eligible=[]; turnover=None; reserve=cash
            result=[]
            for day,_ in observations[start:end]:
                row={'date':day,**{field:(cash if field in ('equity','cash') else 0.0) for field in SUM_FIELDS},
                     'reserve_cash':cash,'open_pairs':0,'fold':fold_id,'candidate':''}
                result.append(row)
        else:
            _,selected,config=best
            result,outer_details,outer_folds,_=run(train_start,end,formation,end-start,config,screen_cache)
            outer=outer_folds[0]; reserve=outer['reserve_cash']; outer_screen=outer['screen_candidates']
            excluded=outer['excluded_symbols']; eligible=outer['eligible_symbols']; turnover=outer['formation_avg_turnover']
            ids={pair['pair_id']:f'{fold_id}:{i}' for i,pair in enumerate(outer['selected_pairs'],1)}
            outer_pairs=[{**pair,'pair_id':ids[pair['pair_id']]} for pair in outer['selected_pairs']]
            pair_rows.extend({**row,'fold':fold_id,'pair_id':ids[row['pair_id']],'candidate':selected} for row in outer_details)
            result=[{**row,'fold':fold_id,'candidate':selected} for row in result]
        rows.extend(result)
        folds.append({'fold':fold_id,'inner_train_start':observations[train_start][0],
                      'inner_train_end':observations[start-validation-1][0],
                      'validation_start':observations[start-validation][0],'validation_end':observations[start-1][0],
                      'formation_start':observations[train_start][0],'formation_end':observations[start-1][0],
                      'test_start':observations[start][0],'test_end':observations[end-1][0],
                      'selected_strategy':selected,'selection_score':best[0] if best else None,'candidates':choices,
                      'eligible_symbols':eligible,'excluded_symbols':excluded,'formation_avg_turnover':turnover,
                      'screen_candidates':outer_screen,'selected_pairs':outer_pairs,'initial_cash':cash,'reserve_cash':reserve,
                      'metrics':metrics(result,cash,base.periods_per_year)})
        cash=result[-1]['equity']; start=end
    return rows,pair_rows,folds,len(observations)-start


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--csv',required=True,help='wide date,symbol prices'); p.add_argument('--candidates',required=True)
    p.add_argument('--metadata'); p.add_argument('--opens'); p.add_argument('--end-date')
    p.add_argument('--same-group',action='store_true'); p.add_argument('--min-avg-turnover',type=float,default=0.)
    p.add_argument('--allow-missing',action='store_true'); p.add_argument('--fill-at',choices=['open','close'],default='close')
    p.add_argument('--formation',type=int,default=200); p.add_argument('--validation',type=int,default=63); p.add_argument('--test-size',type=int,default=63)
    p.add_argument('--objective',choices=['sharpe','total_return'],required=True); p.add_argument('--min-trades',type=int,default=1)
    p.add_argument('--max-validation-drawdown',type=float,help='maximum inner-validation drawdown as a positive fraction')
    p.add_argument('--max-pairs',type=int,default=2); p.add_argument('--max-sleeve-fraction',type=float)
    p.add_argument('--pair-selection',choices=['greedy','max_cardinality'],default='greedy')
    p.add_argument('--allocation',choices=['equal','inverse_volatility'],default='equal'); p.add_argument('--volatility-floor',type=float,default=.0001)
    p.add_argument('--screen-method',choices=['cointegration','distance'],default='cointegration')
    p.add_argument('--max-half-life',type=float,help='maximum formation residual AR(1) half-life in bars')
    p.add_argument('--min-half-life',type=float,help='minimum formation residual AR(1) half-life in bars')
    p.add_argument('--max-q',type=float,default=.05); p.add_argument('--fdr-method',choices=['bh','by'],default='bh'); p.add_argument('--max-distance',type=float,default=.01)
    p.add_argument('--initial-cash',type=float,default=1_000_000.); p.add_argument('--gross',type=float,default=1.)
    p.add_argument('--lot-x',type=int); p.add_argument('--lot-y',type=int); p.add_argument('--max-volume-fraction',type=float)
    p.add_argument('--signal-scale',choices=['standard','mad'],default='standard',help='default normalization; candidates may override')
    p.add_argument('--signal-lag',type=int,default=1,help='default delay; candidates may override')
    p.add_argument('--max-entry-imbalance',type=float,help='default entry imbalance limit; candidates may override')
    p.add_argument('--max-trade-loss',type=float,help='default prior-close loss stop; candidates may override')
    p.add_argument('--take-profit',type=float,help='default prior-close profit target; candidates may override')
    p.add_argument('--commission-bps',type=float,default=3.); p.add_argument('--tax-bps',type=float,default=10.85)
    p.add_argument('--slippage-bps',type=float,default=5.); p.add_argument('--impact-bps',type=float,default=0.)
    p.add_argument('--dividend-withholding',type=float,default=0.,help='fraction withheld from long dividend credits')
    p.add_argument('--borrow-bps',type=float,default=300.); p.add_argument('--borrow-day-count',choices=['bars','calendar'],default='bars')
    p.add_argument('--fee-schedule'); p.add_argument('--symbol-fees')
    p.add_argument('--output',required=True); p.add_argument('--pair-daily',required=True); p.add_argument('--report',required=True); p.add_argument('--trades')
    args=p.parse_args()
    try:
        if args.fee_schedule and args.symbol_fees: raise ValueError('common and symbol fee schedules cannot be combined')
        inputs=[Path(v).resolve() for v in (args.csv,args.candidates,args.metadata,args.opens,args.fee_schedule,args.symbol_fees) if v]
        outputs=[Path(v).resolve() for v in (args.output,args.pair_daily,args.report,args.trades) if v]
        if len(set(outputs))!=len(outputs) or any(path in inputs for path in outputs):
            raise ValueError('outputs must be distinct from one another and all inputs')
        names,data=read_universe(args.csv,end=args.end_date,allow_missing=args.allow_missing)
        opens=None
        if args.opens:
            open_names,opens=read_universe(args.opens,end=args.end_date,allow_missing=True)
            if open_names!=names: raise ValueError('open and close symbol columns must match in order')
        metadata=read_metadata(args.metadata,names,data,end_date=args.end_date) if args.metadata else None
        with open(args.candidates,encoding='utf-8') as f: specs=json.load(f)
        base=Config(initial_cash=args.initial_cash,gross=args.gross,fill_at=args.fill_at,lot_x=args.lot_x,lot_y=args.lot_y,
                    max_volume_fraction=args.max_volume_fraction,borrow_day_count=args.borrow_day_count,
                    signal_scale=args.signal_scale,signal_lag=args.signal_lag,max_entry_imbalance=args.max_entry_imbalance,
                    max_trade_loss=args.max_trade_loss,take_profit=args.take_profit,dividend_withholding=args.dividend_withholding)
        common=read_schedule(args.fee_schedule) if args.fee_schedule else None
        symbol_fees=read_symbol_schedules(args.symbol_fees) if args.symbol_fees else None
        costs=Costs(args.commission_bps,args.tax_bps,args.slippage_bps,args.borrow_bps,common,impact_bps_at_full_volume=args.impact_bps)
        rows,pairs,folds,tail=nested_portfolio(names,data,args.formation,args.validation,args.test_size,base,costs,specs,
                    objective=args.objective,min_trades=args.min_trades,max_validation_drawdown=args.max_validation_drawdown,
                    max_pairs=args.max_pairs,max_q=args.max_q,
                    metadata=metadata,allow_missing=args.allow_missing,symbol_fees=symbol_fees,open_observations=opens,
                    fdr_method=args.fdr_method,screen_method=args.screen_method,max_distance=args.max_distance,
                    same_group=args.same_group,min_avg_turnover=args.min_avg_turnover,allocation_method=args.allocation,
                    volatility_floor=args.volatility_floor,max_sleeve_fraction=args.max_sleeve_fraction,pair_selection=args.pair_selection,max_half_life=args.max_half_life,min_half_life=args.min_half_life)
        report={'input_sha256':file_hash(args.csv),'candidates_sha256':file_hash(args.candidates),
                'metadata_sha256':file_hash(args.metadata) if args.metadata else None,
                'opens_sha256':file_hash(args.opens) if args.opens else None,
                'fee_schedule_sha256':file_hash(args.fee_schedule) if args.fee_schedule else None,
                'symbol_fees_sha256':file_hash(args.symbol_fees) if args.symbol_fees else None,
                'symbols':names,'input_start':data[0][0],'input_end':data[-1][0],'end_date':args.end_date,
                'formation_bars':args.formation,'validation':args.validation,'test_size':args.test_size,
                'objective':args.objective,'min_trades':args.min_trades,'max_validation_drawdown':args.max_validation_drawdown,
                'max_pairs':args.max_pairs,
                'pair_selection':args.pair_selection,'allocation_method':args.allocation,'volatility_floor':args.volatility_floor,'max_sleeve_fraction':args.max_sleeve_fraction,
                'screen_method':args.screen_method,'fdr_method':args.fdr_method if args.screen_method=='cointegration' else None,
                'max_q':args.max_q if args.screen_method=='cointegration' else None,
                'max_distance':args.max_distance if args.screen_method=='distance' else None,
                'same_group':args.same_group,'min_avg_turnover':args.min_avg_turnover,'max_half_life':args.max_half_life,'min_half_life':args.min_half_life,'allow_missing':args.allow_missing,
                'fee_policy':'per_symbol' if symbol_fees is not None else 'common','base_config':asdict(base),
                'costs':asdict(costs),'candidate_specs':specs,
                'effective_candidate_configs':{ident:asdict(config) for ident,config in prepare_candidates(specs,base)},'metrics':metrics(rows,base.initial_cash,base.periods_per_year),
                'untested_tail_bars':tail,'folds':folds}
        with open(args.output,'w',newline='',encoding='utf-8') as f:
            writer=csv.DictWriter(f,fieldnames=rows[0].keys()); writer.writeheader(); writer.writerows(rows)
        fields=list(pairs[0]) if pairs else list(flat_rows(['2000-01-01'],1)[0])+['fold','pair_id','x','y','candidate']
        with open(args.pair_daily,'w',newline='',encoding='utf-8') as f:
            writer=csv.DictWriter(f,fieldnames=fields); writer.writeheader(); writer.writerows(pairs)
        if args.trades:
            with open(args.trades,'w',newline='',encoding='utf-8') as f:
                writer=csv.DictWriter(f,fieldnames=['pair_id','candidate',*TRADE_FIELDS]); writer.writeheader()
                for pair_id,group in groupby(pairs,key=lambda row:row['pair_id']):
                    pair=list(group)
                    writer.writerows({'pair_id':pair_id,'candidate':pair[0]['candidate'],**trade} for trade in trade_ledger(pair))
        with open(args.report,'w',encoding='utf-8') as f: json.dump(report,f,indent=2,allow_nan=False); f.write('\n')
    except (OSError,ValueError,TypeError,RuntimeError) as exc: p.error(str(exc))
    print(json.dumps({'folds':len(folds),'selected_folds':sum(f['selected_strategy'] is not None for f in folds),
                      'untested_tail_bars':tail,'output':args.output,'pair_daily':args.pair_daily,
                      'report':args.report,'trades':args.trades},indent=2))


if __name__=='__main__': main()
