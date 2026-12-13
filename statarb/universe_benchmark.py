"""Predeclared static-weight buy-and-hold benchmark for a wide universe."""
from __future__ import annotations
import argparse
import csv
import json
import math
from dataclasses import asdict, replace
from datetime import date
from pathlib import Path
from .benchmark import buy_and_hold
from .bootstrap import file_hash
from .core import Bar, Costs
from .fees import TaxSchedule, read_schedule, read_symbol_schedules
from .metadata import SymbolDay, read_metadata
from .screen import read_universe



def resolve_weights(names, symbols=None, weights=None):
    """Validate positive static weights and return symbol order and normalized weights."""
    if symbols is not None and weights is not None:
        raise ValueError('symbols and weights cannot be combined')
    if weights is not None:
        if not isinstance(weights,dict) or not weights: raise ValueError('weights must be a nonempty symbol mapping')
        selected=list(weights)
        values=list(weights.values())
        if any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or v<=0 for v in values):
            raise ValueError('weights must be finite and positive')
        try: total=math.fsum(values)
        except OverflowError: raise ValueError('weight sum overflow') from None
        if not math.isclose(total,1.0,rel_tol=0,abs_tol=1e-12):
            raise ValueError('weights must sum to one')
        fractions=[value/total for value in values]
    else:
        selected=list(names if symbols is None else symbols)
        fractions=[1/len(selected)]*len(selected) if selected else []
    if not selected or len(selected)!=len(set(selected)) or any(name not in names for name in selected):
        raise ValueError('selected symbols must be unique members of the input')
    return selected,fractions


def read_weights(path):
    """Read an explicitly declared symbol,weight CSV."""
    weights={}
    with open(path,newline='',encoding='utf-8-sig') as f:
        reader=csv.DictReader(f); columns=reader.fieldnames or []
        if not {'symbol','weight'}.issubset(columns) or len(columns)!=len(set(columns)):
            raise ValueError('weights CSV requires unique symbol,weight columns')
        for row in reader:
            if None in row or any(value is None for value in row.values()): raise ValueError('weight row has wrong field count')
            name=row['symbol']
            if not name or name!=name.strip() or name in weights: raise ValueError('invalid or duplicate weight symbol')
            try: weights[name]=float(row['weight'])
            except ValueError: raise ValueError(f'invalid weight for {name}') from None
    if not weights: raise ValueError('weights CSV is empty')
    return weights

def universe_benchmark(names, observations, initial_equity, costs, *, symbols=None, weights=None, metadata=None,
                       symbol_fees=None, liquidate=False, dividend_withholding=0.0):
    """Buy a fixed, explicitly selected basket at first close and hold it."""
    if len(names)<2 or len(names)!=len(set(names)) or any(not isinstance(n,str) or not n for n in names):
        raise ValueError('input names must contain at least two unique nonempty symbols')
    selected,fractions=resolve_weights(names,symbols,weights)
    if isinstance(initial_equity,bool) or not isinstance(initial_equity,(int,float)) or not math.isfinite(initial_equity) or initial_equity<=0:
        raise ValueError('initial equity must be finite and positive')
    if type(liquidate) is not bool: raise ValueError('liquidate must be boolean')
    if len(observations)<3 or any(len(values)!=len(names) for _,values in observations):
        raise ValueError('at least three complete-width observations required')
    if costs.x_tax_schedule is not None or costs.y_tax_schedule is not None:
        raise ValueError('fixed-leg fee schedules are not supported; use symbol schedules')
    if symbol_fees is not None:
        if not isinstance(symbol_fees,dict): raise ValueError('symbol fee schedules must be a mapping')
        if costs.tax_schedule is not None: raise ValueError('common and symbol fee schedules cannot be combined')
        if not set(selected).issubset(symbol_fees) or any(not isinstance(v,TaxSchedule) for v in symbol_fees.values()):
            raise ValueError('symbol fee schedules must cover all selected symbols')
    if metadata is not None:
        expected={(day,name) for day,_ in observations for name in names}
        if set(metadata)!=expected or any(not isinstance(v,SymbolDay) for v in metadata.values()):
            raise ValueError('metadata must cover every input date and symbol')
    allocations=[initial_equity*weight for weight in fractions[:-1]]
    allocations.append(initial_equity-math.fsum(allocations))
    if any(not math.isfinite(amount) or amount<=0 for amount in allocations):
        raise ValueError('weight allocations must be representable and positive')
    sleeves=[]
    for name,capital in zip(selected,allocations):
        index=names.index(name); bars=[]
        for day,values in observations:
            price=values[index]
            if isinstance(price,bool) or not isinstance(price,(int,float)) or not math.isfinite(price) or price<=0:
                raise ValueError(f'missing or invalid benchmark price for {name} on {day}')
            meta=metadata[(day,name)] if metadata is not None else None
            bars.append(Bar(day,price,price,x_dividend=meta.dividend if meta else 0,
                            x_split=meta.split if meta else 1,
                            x_tradable=(meta.tradable if meta.tradable is not None else True) if meta else True,
                            x_dividend_withholding=meta.dividend_withholding if meta else None))
        sleeve_costs=replace(costs,x_tax_schedule=symbol_fees[name]) if symbol_fees is not None else costs
        try:
            rows=buy_and_hold(bars,capital,1.0,sleeve_costs,liquidate=liquidate,dividend_withholding=dividend_withholding)
        except ValueError as exc:
            raise ValueError(f'benchmark {name}: {exc}') from exc
        if rows[0]['qx']<=0: raise ValueError(f'benchmark {name}: initial shares are not representable')
        sleeves.append(rows)
    daily=[]; holdings=[]
    for i,(day,_) in enumerate(observations):
        parts=[sleeve[i] for sleeve in sleeves]
        if any(part['date']!=day for part in parts): raise ValueError('benchmark sleeve dates differ')
        row={'date':day,'equity':math.fsum(part['equity'] for part in parts),
             'cash':math.fsum(part['cash'] for part in parts),
             'fees':math.fsum(part['fees'] for part in parts),
             'dividend':math.fsum(part['dividend'] for part in parts),
             'dividend_withholding':math.fsum(part['dividend_withholding'] for part in parts)}
        daily.append(row)
        for name,part in zip(selected,parts):
            holdings.append({'date':day,'symbol':name,'shares':part['qx'],'price':part['x_price'],
                             'market_value':part['qx']*part['x_price'],'cash':part['cash'],
                             'equity':part['equity'],'fees':part['fees'],'dividend':part['dividend'],
                             'dividend_withholding':part['dividend_withholding']})
    return daily,holdings


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--csv',required=True,help='wide date,symbol close prices')
    p.add_argument('--start-date',required=True,help='first purchase date, present in input')
    p.add_argument('--end-date',help='inclusive cutoff')
    group=p.add_mutually_exclusive_group()
    group.add_argument('--symbols',nargs='+',help='predeclared equally weighted symbols; defaults to all')
    group.add_argument('--weights',help='CSV with predeclared symbol,weight rows')
    p.add_argument('--metadata',help='complete dated metadata, including actions')
    p.add_argument('--initial-equity',type=float,default=1_000_000.)
    p.add_argument('--commission-bps',type=float,default=3.); p.add_argument('--tax-bps',type=float,default=10.85)
    p.add_argument('--slippage-bps',type=float,default=5.)
    p.add_argument('--fee-schedule'); p.add_argument('--symbol-fees')
    p.add_argument('--dividend-withholding',type=float,default=0.); p.add_argument('--liquidate',action='store_true')
    p.add_argument('--output',required=True); p.add_argument('--holdings'); p.add_argument('--report')
    args=p.parse_args()
    try:
        inputs=[Path(path).resolve() for path in (args.csv,args.metadata,args.fee_schedule,args.symbol_fees,args.weights) if path]
        outputs=[Path(path).resolve() for path in (args.output,args.holdings,args.report) if path]
        if len(outputs)!=len(set(outputs)) or any(path in inputs for path in outputs):
            raise ValueError('outputs must be distinct from one another and inputs')
        if args.fee_schedule and args.symbol_fees: raise ValueError('common and symbol fee schedules cannot be combined')
        try:
            if date.fromisoformat(args.start_date).isoformat()!=args.start_date: raise ValueError
        except ValueError: raise ValueError('start date must be ISO YYYY-MM-DD') from None
        names,all_data=read_universe(args.csv,end=args.end_date,allow_missing=True)
        all_meta=read_metadata(args.metadata,names,all_data,end_date=args.end_date) if args.metadata else None
        data=[row for row in all_data if row[0]>=args.start_date]
        if not data or data[0][0]!=args.start_date: raise ValueError('start date must occur in prices')
        metadata={(day,name):all_meta[(day,name)] for day,_ in data for name in names} if all_meta is not None else None
        common=read_schedule(args.fee_schedule) if args.fee_schedule else None
        symbol_fees=read_symbol_schedules(args.symbol_fees) if args.symbol_fees else None
        costs=Costs(args.commission_bps,args.tax_bps,args.slippage_bps,tax_schedule=common)
        weights=read_weights(args.weights) if args.weights else None
        selected,fractions=resolve_weights(names,args.symbols,weights)
        daily,holdings=universe_benchmark(names,data,args.initial_equity,costs,symbols=args.symbols,weights=weights,metadata=metadata,
                                          symbol_fees=symbol_fees,liquidate=args.liquidate,dividend_withholding=args.dividend_withholding)
        report={'symbols':selected,'weighting':'specified' if weights is not None else 'equal',
                'weights':dict(zip(selected,fractions)),'weights_sha256':file_hash(args.weights) if args.weights else None,'start':daily[0]['date'],'end':daily[-1]['date'],
                'observations':len(daily),'initial_equity':args.initial_equity,'final_equity':daily[-1]['equity'],
                'liquidate':args.liquidate,'dividend_withholding':args.dividend_withholding,'costs':asdict(costs),
                'input_sha256':file_hash(args.csv),'metadata_sha256':file_hash(args.metadata) if args.metadata else None,
                'fee_schedule_sha256':file_hash(args.fee_schedule) if args.fee_schedule else None,
                'symbol_fees_sha256':file_hash(args.symbol_fees) if args.symbol_fees else None}
        with open(args.output,'w',newline='',encoding='utf-8') as f:
            writer=csv.DictWriter(f,fieldnames=daily[0]); writer.writeheader(); writer.writerows(daily)
        if args.holdings:
            with open(args.holdings,'w',newline='',encoding='utf-8') as f:
                writer=csv.DictWriter(f,fieldnames=holdings[0]); writer.writeheader(); writer.writerows(holdings)
        encoded=json.dumps(report,indent=2,allow_nan=False)
        if args.report:
            with open(args.report,'w',encoding='utf-8') as f: f.write(encoded+'\n')
    except (OSError,ValueError,TypeError,ArithmeticError) as exc: p.error(str(exc))
    print(encoded)


if __name__=='__main__': main()
