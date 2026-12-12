"""Causal rolling regression of strategy returns on benchmark returns."""
from __future__ import annotations
import argparse
import json
import math
from datetime import date
from pathlib import Path
from statistics import mean
from .bootstrap import file_hash, read_equity


def rolling_market_exposure(dates, strategy, benchmark, window):
    """Fit strategy return = intercept + beta * benchmark return through t-1."""
    n=len(dates)
    if len(strategy)!=n or len(benchmark)!=n:
        raise ValueError('return series and dates must have equal length')
    if type(window) is not int or window<3 or window>=n:
        raise ValueError('window must be an integer at least 3 and less than observations')
    last=''
    for day in dates:
        try:
            if date.fromisoformat(day).isoformat()!=day: raise ValueError
        except (TypeError,ValueError): raise ValueError('dates must be ISO YYYY-MM-DD') from None
        if day<=last: raise ValueError('dates must be strictly increasing')
        last=day
    if any(not math.isfinite(r) or r<=-1 for r in (*strategy,*benchmark)):
        raise ValueError('returns must be finite and greater than -1')
    rows=[]
    for i,day in enumerate(dates):
        row={'date':day,'training_start':None,'training_end':None,
             'beta':None,'intercept_per_bar':None,'correlation':None,'status':'warmup'}
        if i>=window:
            x=benchmark[i-window:i]; y=strategy[i-window:i]
            mx,my=mean(x),mean(y)
            dx=[value-mx for value in x]; dy=[value-my for value in y]
            var_x=sum(value*value for value in dx)
            var_y=sum(value*value for value in dy)
            covariance=sum(a*b for a,b in zip(dx,dy))
            row.update(training_start=dates[i-window],training_end=dates[i-1])
            if not all(math.isfinite(v) for v in (mx,my,var_x,var_y,covariance)):
                raise ValueError(f'return statistics overflow on {day}')
            if var_x<=1e-20:
                row['status']='zero_benchmark_variance'
            else:
                beta=covariance/var_x
                intercept=my-beta*mx
                corr=covariance/(math.sqrt(var_x)*math.sqrt(var_y)) if var_y>1e-20 else None
                if not all(math.isfinite(v) for v in (beta,intercept)) or (corr is not None and not math.isfinite(corr)):
                    raise ValueError(f'regression overflow on {day}')
                row.update(beta=beta,intercept_per_bar=intercept,
                           correlation=max(-1,min(1,corr)) if corr is not None else None,status='ok')
        rows.append(row)
    return rows


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--csv',required=True,help='strategy daily CSV with date,equity')
    parser.add_argument('--initial-equity',required=True,type=float)
    parser.add_argument('--benchmark',required=True,help='benchmark daily CSV with date,equity')
    parser.add_argument('--benchmark-initial-equity',required=True,type=float)
    parser.add_argument('--window',required=True,type=int,help='trailing returns per regression')
    parser.add_argument('--output',required=True,help='JSON report')
    args=parser.parse_args()
    try:
        inputs=(Path(args.csv).resolve(),Path(args.benchmark).resolve())
        if Path(args.output).resolve() in inputs: raise ValueError('output must differ from inputs')
        dates,strategy=read_equity(args.csv,args.initial_equity)
        market_dates,benchmark=read_equity(args.benchmark,args.benchmark_initial_equity)
        if dates!=market_dates: raise ValueError('strategy and benchmark dates must match exactly')
        rows=rolling_market_exposure(dates,strategy,benchmark,args.window)
        result={'start':dates[0],'end':dates[-1],'observations':len(dates),'window':args.window,
                'initial_equity':args.initial_equity,'benchmark_initial_equity':args.benchmark_initial_equity,
                'strategy_sha256':file_hash(args.csv),'benchmark_sha256':file_hash(args.benchmark),
                'defined_windows':sum(r['status']=='ok' for r in rows),'daily':rows}
        with open(args.output,'w',encoding='utf-8') as f: json.dump(result,f,indent=2,allow_nan=False); f.write('\n')
    except (OSError,ValueError) as exc: parser.error(str(exc))
    print(json.dumps({k:v for k,v in result.items() if k!='daily'},indent=2))


if __name__=='__main__': main()
