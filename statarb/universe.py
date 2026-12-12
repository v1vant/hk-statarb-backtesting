"""Formation-only universe screening followed by walk-forward pair backtesting."""
from __future__ import annotations
import argparse
import csv
import json
import math
import hashlib
from pathlib import Path
from dataclasses import asdict, replace
from .core import Bar, Config, Costs, backtest, metrics
from .screen import read_universe, screen
from .fees import read_schedule
from .metadata import SymbolDay, read_metadata


def walk_forward_universe(names, observations, formation, test_size, config, costs, max_q=0.05, metadata=None):
    """Choose at most one pair in each fold; remain in cash when none qualifies.

    All candidates are screened on the immediately preceding formation window.
    Choose the lowest BH-adjusted p-value, with input column order as tie-breaker,
    requiring a successful test and positive OLS hedge ratio. Folds are isolated,
    and positions are closed at each scheduled final close. A final tail shorter
    than three bars is explicitly reported, not tested.
    """
    if len(names) < 2 or len(set(names)) != len(names) or any(not name for name in names):
        raise ValueError('at least two unique nonempty names required')
    if not isinstance(formation, int) or not isinstance(test_size, int) or formation < max(20, config.lookback) or test_size < 3:
        raise ValueError('formation must be at least 20 and cover lookback; test_size must be at least three')
    if not math.isfinite(max_q) or not 0 <= max_q <= 1:
        raise ValueError('max_q must be between 0 and 1')
    if len(observations) - formation < 3:
        raise ValueError('not enough observations after formation')
    costs.tax_rates(observations[formation][0])
    # Validate direct callers too. A common date grid with no silent filling is required.
    if any(len(values) != len(names) for _, values in observations):
        raise ValueError('every observation must have one price per name')
    from .core import validate
    for ix in range(len(names)):
        validate([Bar(day, values[ix], values[ix]) for day, values in observations])
    if metadata is not None:
        expected={(day,name) for day,_ in observations for name in names}
        if set(metadata) != expected or any(not isinstance(item,SymbolDay) for item in metadata.values()):
            raise ValueError('metadata must cover every date and symbol exactly once')
    rows, folds, cash, start = [], [], config.initial_cash, formation
    while len(observations) - start >= 3:
        end = min(start + test_size, len(observations))
        train, test = observations[start-formation:start], observations[start:end]
        # Membership uses only information observed within the formation window.
        included = [name for name in names if metadata is None or
                    all(metadata[(day,name)].eligible for day,_ in train)]
        if len(included) >= 2:
            indices=[names.index(name) for name in included]
            factors=[1.0]*len(indices)
            screen_train=[]
            for day,values in train:
                for j,idx in enumerate(indices):
                    if metadata is not None: factors[j] *= metadata[(day,names[idx])].split
                screen_train.append((day,[values[idx]*factors[j] for j,idx in enumerate(indices)]))
            candidates = screen(included, screen_train)
        else:
            candidates = []
        eligible = [r for r in candidates if r['status'] == 'ok' and r['beta'] > 0 and r['p_adjusted_bh'] <= max_q]
        selected = eligible[0] if eligible else None
        fold_id = len(folds) + 1
        if selected:
            ix, iy = names.index(selected['x']), names.index(selected['y'])
            def pair(source):
                result=[]
                for day,values in source:
                    if metadata is None:
                        result.append(Bar(day, values[ix], values[iy]))
                    else:
                        x,y=metadata[(day,names[ix])],metadata[(day,names[iy])]
                        result.append(Bar(day,values[ix],values[iy],
                                          x_shortable=x.shortable,y_shortable=y.shortable,
                                          x_dividend=x.dividend,y_dividend=y.dividend,
                                          x_split=x.split,y_split=y.split,
                                          x_entry_allowed=x.eligible,y_entry_allowed=y.eligible,
                                          x_lot=x.lot,y_lot=y.lot))
                return result
            result = backtest(pair(test), selected['alpha'], selected['beta'],
                              replace(config, initial_cash=cash), costs, pair(train), liquidate=True)
        else:
            result = [{'date':day, 'equity':cash, 'cash':cash, 'qx':0.0, 'qy':0.0,
                       'state':0, 'z':None, 'turnover':0.0, 'buy_notional':0.0, 'sell_notional':0.0, 'fees':0.0, 'tax':0.0, 'execution_cost':0.0, 'borrow':0.0, 'dividend':0.0, 'x_split':1.0, 'y_split':1.0, 'reject_reason':''}
                      for day, _ in test]
        rows.extend({**row, 'fold':fold_id, 'x':selected['x'] if selected else '',
                     'y':selected['y'] if selected else ''} for row in result)
        folds.append({'fold':fold_id, 'formation_start':train[0][0], 'formation_end':train[-1][0],
                      'test_start':test[0][0], 'test_end':test[-1][0],
                      'eligible_symbols':included, 'selected':selected, 'candidates':candidates,
                      'metrics':metrics(result,cash,config.periods_per_year)})
        cash=result[-1]['equity']
        start=end
    return rows, folds, len(observations)-start


def main():
    parser=argparse.ArgumentParser(description='Formation-only screening and walk-forward pairs backtest')
    parser.add_argument('--csv',required=True,help='wide CSV: date followed by synchronized prices')
    parser.add_argument('--metadata',help='complete per-date, per-symbol metadata CSV')
    parser.add_argument('--formation',type=int,default=200)
    parser.add_argument('--test-size',type=int,default=63)
    parser.add_argument('--max-q',type=float,default=.05,help='maximum BH-adjusted p-value')
    parser.add_argument('--strategy',choices=['spread','ratio'],default='spread')
    parser.add_argument('--lookback',type=int,default=20)
    parser.add_argument('--entry',type=float,default=2.)
    parser.add_argument('--exit',type=float,default=.5)
    parser.add_argument('--commission-bps',type=float,default=3.)
    parser.add_argument('--tax-bps',type=float,default=10.85)
    parser.add_argument('--fee-schedule',help='CSV of effective_date,buy_bps,sell_bps; replaces --tax-bps')
    parser.add_argument('--slippage-bps',type=float,default=5.)
    parser.add_argument('--lot-x',type=int,help='board lot for selected x, constant across universe')
    parser.add_argument('--lot-y',type=int,help='board lot for selected y, constant across universe')
    parser.add_argument('--borrow-bps',type=float,default=300.)
    parser.add_argument('--output',default='universe-results.csv')
    parser.add_argument('--report',default='universe-report.json')
    args=parser.parse_args()
    try:
        inputs=[args.csv] + ([args.fee_schedule] if args.fee_schedule else []) + ([args.metadata] if args.metadata else [])
        paths=[Path(path).resolve() for path in (*inputs,args.output,args.report)]
        if len(set(paths)) != len(paths):
            raise ValueError('input, output, and report paths must be different')
        names, data=read_universe(args.csv)
        metadata=read_metadata(args.metadata,names,data) if args.metadata else None
        digest=hashlib.sha256()
        with open(args.csv,'rb') as source:
            for chunk in iter(lambda: source.read(1024*1024),b''):
                digest.update(chunk)
        config=Config(strategy=args.strategy,lookback=args.lookback,entry=args.entry,exit=args.exit,lot_x=args.lot_x,lot_y=args.lot_y)
        schedule=read_schedule(args.fee_schedule) if args.fee_schedule else None
        costs=Costs(args.commission_bps,args.tax_bps,args.slippage_bps,args.borrow_bps,schedule)
        rows,folds,tail=walk_forward_universe(names,data,args.formation,args.test_size,config,costs,args.max_q,metadata)
        metadata_digest=None
        if args.metadata:
            with open(args.metadata,'rb') as source:
                metadata_digest=hashlib.sha256(source.read()).hexdigest()
        report={'input_path':str(paths[0]),'input_sha256':digest.hexdigest(),
                'metadata_path':str(Path(args.metadata).resolve()) if args.metadata else None,'metadata_sha256':metadata_digest,
                'config':asdict(config),'costs':asdict(costs),
                'symbols':names,'formation_bars':args.formation,'test_size':args.test_size,'max_q':args.max_q,
                'strategy':args.strategy,'metrics':metrics(rows,config.initial_cash,config.periods_per_year),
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
