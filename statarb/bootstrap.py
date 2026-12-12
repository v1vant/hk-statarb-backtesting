"""Circular block resampling of backtest returns; descriptive research only."""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
import math
import random
from datetime import date
from pathlib import Path
from statistics import mean, stdev


def read_equity(path, initial_equity):
    """Read a daily equity CSV and include the first return from initial equity."""
    if not math.isfinite(initial_equity) or initial_equity <= 0:
        raise ValueError('initial equity must be finite and positive')
    dates=[]; returns=[]; previous=initial_equity
    with open(path,newline='',encoding='utf-8-sig') as f:
        reader=csv.DictReader(f)
        if not {'date','equity'}.issubset(reader.fieldnames or []):
            raise ValueError('daily CSV requires date and equity columns')
        for row in reader:
            day=row['date']
            try:
                if date.fromisoformat(day).isoformat()!=day: raise ValueError
            except (TypeError,ValueError): raise ValueError('dates must be ISO YYYY-MM-DD') from None
            if dates and day<=dates[-1]: raise ValueError('dates must be strictly increasing')
            try: equity=float(row['equity'])
            except (TypeError,ValueError): raise ValueError(f'invalid equity on {day}') from None
            if not math.isfinite(equity) or equity <= 0: raise ValueError(f'equity must be finite and positive on {day}')
            result=equity/previous-1
            if not math.isfinite(result) or result <= -1: raise ValueError(f'invalid equity return on {day}')
            dates.append(day); returns.append(result); previous=equity
    if len(returns)<2: raise ValueError('at least two daily returns required')
    return dates,returns


def statistics(returns, periods_per_year=252):
    """Arithmetic annualized mean, volatility and zero-risk-free Sharpe."""
    if len(returns)<2 or any(not math.isfinite(r) or r<=-1 for r in returns):
        raise ValueError('at least two finite returns greater than -1 required')
    if type(periods_per_year) is not int or periods_per_year<=0:
        raise ValueError('periods_per_year must be a positive integer')
    annual_mean=mean(returns)*periods_per_year
    volatility=stdev(returns)*math.sqrt(periods_per_year)
    sharpe=annual_mean/volatility if volatility else None
    if not math.isfinite(annual_mean) or not math.isfinite(volatility) or (sharpe is not None and not math.isfinite(sharpe)):
        raise ValueError('return statistics overflowed')
    return {'annualized_mean_return':annual_mean,'annualized_volatility':volatility,'sharpe':sharpe}


def quantile(values, probability):
    """Linearly interpolated empirical quantile."""
    if not values or not 0<=probability<=1: raise ValueError('invalid quantile inputs')
    values=sorted(values)
    index=(len(values)-1)*probability
    low=math.floor(index); high=math.ceil(index)
    return values[low]+(values[high]-values[low])*(index-low)


def block_indices(length, block_size, rng):
    """Draw circular fixed-length blocks and truncate to the original length."""
    indices=[]
    while len(indices)<length:
        start=rng.randrange(length)
        indices.extend((start+i)%length for i in range(min(block_size,length-len(indices))))
    return indices


def bootstrap(returns, *, other=None, block_size=5, samples=1000, seed=42, confidence=.95, periods_per_year=252):
    """Return percentile intervals; if provided, paired comparison is A minus B."""
    if type(samples) is not int or samples<2: raise ValueError('samples must be an integer at least 2')
    if type(block_size) is not int or not 1<=block_size<=len(returns): raise ValueError('block_size must be between 1 and return count')
    if not math.isfinite(confidence) or not 0<confidence<1: raise ValueError('confidence must be between 0 and 1')
    point=statistics(returns,periods_per_year)
    if other is not None:
        if len(other)!=len(returns): raise ValueError('paired returns must have equal length')
        point_other=statistics(other,periods_per_year)
        points={key:(point[key]-point_other[key] if point[key] is not None and point_other[key] is not None else None) for key in point}
    else:
        points=point
    distributions={key:[] for key in points}
    rng=random.Random(seed)
    for _ in range(samples):
        indices=block_indices(len(returns),block_size,rng)
        a=statistics([returns[i] for i in indices],periods_per_year)
        b=statistics([other[i] for i in indices],periods_per_year) if other is not None else None
        for key,value in a.items():
            if b is not None:
                value=value-b[key] if value is not None and b[key] is not None else None
            if value is not None: distributions[key].append(value)
    tail=(1-confidence)/2
    results={}
    for key,values in distributions.items():
        results[key]={'estimate':points[key],'lower':quantile(values,tail) if values else None,
                      'upper':quantile(values,1-tail) if values else None,'defined_samples':len(values)}
    return {'method':'circular fixed-block percentile bootstrap', 'comparison':'A minus B' if other is not None else None,
            'observations':len(returns),'block_size':block_size,'samples':samples,'seed':seed,
            'confidence':confidence,'periods_per_year':periods_per_year,'statistics':results}


def file_hash(path):
    digest=hashlib.sha256()
    with open(path,'rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''): digest.update(chunk)
    return digest.hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--csv',required=True,help='daily result A with date,equity')
    parser.add_argument('--initial-equity',required=True,type=float)
    parser.add_argument('--compare',help='optional daily result B, with exactly matching dates')
    parser.add_argument('--compare-initial-equity',type=float)
    parser.add_argument('--block-size',type=int,default=5)
    parser.add_argument('--samples',type=int,default=1000)
    parser.add_argument('--seed',type=int,default=42)
    parser.add_argument('--confidence',type=float,default=.95)
    parser.add_argument('--periods-per-year',type=int,default=252)
    parser.add_argument('--output',help='optional JSON report; also prints to stdout')
    args=parser.parse_args()
    try:
        if (args.compare is None) != (args.compare_initial_equity is None):
            raise ValueError('--compare and --compare-initial-equity must be supplied together')
        inputs=[Path(args.csv).resolve()] + ([Path(args.compare).resolve()] if args.compare else [])
        if args.output and Path(args.output).resolve() in inputs: raise ValueError('output must differ from input')
        dates,returns=read_equity(args.csv,args.initial_equity)
        other=None
        if args.compare:
            other_dates,other=read_equity(args.compare,args.compare_initial_equity)
            if dates!=other_dates: raise ValueError('paired result dates must match exactly')
        result=bootstrap(returns,other=other,block_size=args.block_size,samples=args.samples,seed=args.seed,
                         confidence=args.confidence,periods_per_year=args.periods_per_year)
        result.update(start=dates[0],end=dates[-1],input_sha256=file_hash(args.csv),initial_equity=args.initial_equity,
                      compare_sha256=file_hash(args.compare) if args.compare else None,
                      compare_initial_equity=args.compare_initial_equity)
        encoded=json.dumps(result,indent=2,allow_nan=False)
        if args.output:
            with open(args.output,'w',encoding='utf-8') as f: f.write(encoded+'\n')
    except (OSError,ValueError) as exc:
        parser.error(str(exc))
    print(encoded)

if __name__=='__main__': main()
