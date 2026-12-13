"""Predeclared equal-capital buy-and-hold benchmark for a wide universe."""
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


def universe_benchmark(names, observations, initial_equity, costs, *, symbols=None, metadata=None,
                       symbol_fees=None, liquidate=False, dividend_withholding=0.0):
    """Buy a fixed, explicitly selected basket at first close and hold it."""
    if len(names)<2 or len(names)!=len(set(names)) or any(not isinstance(n,str) or not n for n in names):
        raise ValueError('input names must contain at least two unique nonempty symbols')
    selected=list(names if symbols is None else symbols)
    if not selected or len(selected)!=len(set(selected)) or any(name not in names for name in selected):
        raise ValueError('selected symbols must be unique members of the input')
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
    cash_per_symbol=initial_equity/len(selected)
    allocations=[cash_per_symbol]*(len(selected)-1)+[initial_equity-cash_per_symbol*(len(selected)-1)]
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
    p.add_argument('--symbols',nargs='+',help='predeclared symbols in input; defaults to all')
    p.add_argument('--metadata',help='complete dated metadata, including actions')
    p.add_argument('--initial-equity',type=float,default=1_000_000.)
    p.add_argument('--commission-bps',type=float,default=3.); p.add_argument('--tax-bps',type=float,default=10.85)
    p.add_argument('--slippage-bps',type=float,default=5.)
    p.add_argument('--fee-schedule'); p.add_argument('--symbol-fees')
    p.add_argument('--dividend-withholding',type=float,default=0.); p.add_argument('--liquidate',action='store_true')
    p.add_argument('--output',required=True); p.add_argument('--holdings'); p.add_argument('--report')
    args=p.parse_args()
    try:
        inputs=[Path(path).resolve() for path in (args.csv,args.metadata,args.fee_schedule,args.symbol_fees) if path]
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
        daily,holdings=universe_benchmark(names,data,args.initial_equity,costs,symbols=args.symbols,metadata=metadata,
                                          symbol_fees=symbol_fees,liquidate=args.liquidate,dividend_withholding=args.dividend_withholding)
        report={'symbols':args.symbols if args.symbols is not None else names,'start':daily[0]['date'],'end':daily[-1]['date'],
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
