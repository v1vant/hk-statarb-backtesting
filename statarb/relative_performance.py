"""Descriptive comparison of aligned strategy and benchmark equity curves."""
from __future__ import annotations
import argparse
import csv
import json
import math
from datetime import date
from pathlib import Path
from statistics import mean, stdev
from .bootstrap import file_hash, read_equity


def compare(dates, strategy, benchmark, periods_per_year=252):
    """Compare matched simple returns, including the first return from initial equity."""
    if len(dates)<2 or len(strategy)!=len(dates) or len(benchmark)!=len(dates):
        raise ValueError('at least two aligned dates and returns required')
    if type(periods_per_year) is not int or periods_per_year<1:
        raise ValueError('periods_per_year must be a positive integer')
    previous=''
    for day in dates:
        try:
            if date.fromisoformat(day).isoformat()!=day or day<=previous: raise ValueError
        except (TypeError,ValueError): raise ValueError('dates must be strictly increasing ISO dates') from None
        previous=day
    if any(not math.isfinite(r) or r<=-1 for r in (*strategy,*benchmark)):
        raise ValueError('returns must be finite and greater than -1')
    active=[a-b for a,b in zip(strategy,benchmark)]
    annual_active=mean(active)*periods_per_year
    tracking_error=stdev(active)*math.sqrt(periods_per_year)
    information_ratio=annual_active/tracking_error if tracking_error else None
    relative=peak=1.0; worst=0.0; rows=[]
    for day,a,b,delta in zip(dates,strategy,benchmark,active):
        relative *= (1+a)/(1+b)
        if not math.isfinite(relative) or relative<=0:
            raise ValueError(f'relative wealth overflow or underflow on {day}')
        peak=max(peak,relative)
        drawdown=relative/peak-1
        worst=min(worst,drawdown)
        rows.append({'date':day,'strategy_return':a,'benchmark_return':b,
                     'active_return':delta,'relative_wealth':relative,'relative_drawdown':drawdown})
    if any(not math.isfinite(x) for x in (annual_active,tracking_error,worst)) or (information_ratio is not None and not math.isfinite(information_ratio)):
        raise ValueError('comparison statistics overflowed')
    n=len(active)
    summary={'observations':n,'periods_per_year':periods_per_year,
             'mean_active_return_per_bar':mean(active),'annualized_arithmetic_active_return':annual_active,
             'annualized_tracking_error':tracking_error,'information_ratio':information_ratio,
             'outperforming_bars':sum(r>0 for r in active),'underperforming_bars':sum(r<0 for r in active),
             'tied_bars':sum(r==0 for r in active),'relative_wealth':relative,
             'total_relative_return':relative-1,'max_relative_drawdown':worst}
    return summary,rows


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--csv',required=True,help='strategy daily date,equity CSV')
    parser.add_argument('--initial-equity',required=True,type=float)
    parser.add_argument('--benchmark',required=True,help='benchmark daily date,equity CSV')
    parser.add_argument('--benchmark-initial-equity',required=True,type=float)
    parser.add_argument('--periods-per-year',type=int,default=252)
    parser.add_argument('--output',required=True,help='JSON summary')
    parser.add_argument('--daily',help='optional CSV of daily active returns and relative wealth')
    args=parser.parse_args()
    try:
        inputs=[Path(x).resolve() for x in (args.csv,args.benchmark)]
        outputs=[Path(x).resolve() for x in (args.output,args.daily) if x]
        if len(outputs)!=len(set(outputs)) or any(out in inputs for out in outputs):
            raise ValueError('outputs must be distinct from inputs and each other')
        dates,strategy=read_equity(args.csv,args.initial_equity)
        benchmark_dates,benchmark=read_equity(args.benchmark,args.benchmark_initial_equity)
        if dates!=benchmark_dates: raise ValueError('strategy and benchmark dates must match exactly')
        result,rows=compare(dates,strategy,benchmark,args.periods_per_year)
        result.update(start=dates[0],end=dates[-1],initial_equity=args.initial_equity,
                      benchmark_initial_equity=args.benchmark_initial_equity,
                      strategy_sha256=file_hash(args.csv),benchmark_sha256=file_hash(args.benchmark))
        encoded=json.dumps(result,indent=2,allow_nan=False)
        if args.daily:
            with open(args.daily,'w',newline='',encoding='utf-8') as f:
                writer=csv.DictWriter(f,fieldnames=rows[0]); writer.writeheader(); writer.writerows(rows)
        with open(args.output,'w',encoding='utf-8') as f: f.write(encoded+'\n')
    except (OSError,ValueError,TypeError,ArithmeticError) as exc:
        parser.error(str(exc))
    print(encoded)


if __name__=='__main__': main()
