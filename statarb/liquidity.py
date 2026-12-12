"""Compare simulated fixed-pair share orders with prior observed volume."""
from __future__ import annotations
import argparse
import bisect
import csv
import json
import math
from datetime import date
from pathlib import Path
from .bootstrap import file_hash


def _day(value):
    try:
        parsed=date.fromisoformat(value)
        if parsed.isoformat()!=value: raise ValueError
        return parsed
    except (TypeError,ValueError):
        raise ValueError('dates must be ISO YYYY-MM-DD') from None


def _number(value, name, day, *, positive=False):
    try: number=float(value)
    except (TypeError,ValueError): raise ValueError(f'invalid {name} on {day}') from None
    if not math.isfinite(number) or (positive and number<=0):
        raise ValueError(f'invalid {name} on {day}')
    return number


def read_volumes(path):
    days=[]; values=[]
    with open(path,newline='',encoding='utf-8-sig') as stream:
        reader=csv.DictReader(stream); columns=reader.fieldnames or []
        if not {'date','x_volume','y_volume'}.issubset(columns) or len(columns)!=len(set(columns)):
            raise ValueError('volume CSV requires unique date,x_volume,y_volume columns')
        for row in reader:
            if None in row: raise ValueError('extra volume CSV fields')
            day=_day(row['date'])
            if days and day<=days[-1]: raise ValueError('volume dates must be strictly increasing')
            x=_number(row['x_volume'],'x_volume',day); y=_number(row['y_volume'],'y_volume',day)
            if min(x,y)<0: raise ValueError(f'volumes must be nonnegative on {day}')
            days.append(day); values.append((x,y))
    if not days: raise ValueError('volume CSV is empty')
    return days,values


def liquidity_report(result_path, volume_path, threshold=.05, max_age_days=7):
    if not math.isfinite(threshold) or threshold<0: raise ValueError('threshold must be finite and nonnegative')
    if type(max_age_days) is not int or max_age_days<1: raise ValueError('max_age_days must be a positive integer')
    volume_dates,volumes=read_volumes(volume_path)
    events=[]; previous=[0.0,0.0]; last=None; count=0
    with open(result_path,newline='',encoding='utf-8-sig') as stream:
        reader=csv.DictReader(stream); columns=reader.fieldnames or []
        if not {'date','qx','qy','x_split','y_split'}.issubset(columns) or len(columns)!=len(set(columns)):
            raise ValueError('daily result requires unique date,qx,qy,x_split,y_split columns')
        if 'x' in columns or 'y' in columns:
            raise ValueError('only fixed-pair results are supported; universe results may change symbols')
        for row in reader:
            if None in row: raise ValueError('extra daily result fields')
            day=_day(row['date'])
            if last is not None and day<=last: raise ValueError('daily result dates must be strictly increasing')
            previous_result_date=last
            last=day; count+=1
            quantities=[_number(row['qx'],'qx',day),_number(row['qy'],'qy',day)]
            splits=[_number(row['x_split'],'x_split',day,positive=True),_number(row['y_split'],'y_split',day,positive=True)]
            position=bisect.bisect_left(volume_dates,day)-1
            for i,leg in enumerate(('x','y')):
                order=quantities[i]-previous[i]*splits[i]
                if not math.isfinite(order): raise ValueError(f'order quantity overflow on {day}')
                if order==0: continue
                source=volume_dates[position] if position>=0 else None
                age=(day-source).days if source else None
                usable = source is not None and age<=max_age_days and (previous_result_date is None or source==previous_result_date)
                observed=volumes[position][i]*splits[i] if usable else None
                if observed is not None and not math.isfinite(observed): raise ValueError(f'volume overflow on {day}')
                ratio=abs(order)/observed if observed else None
                if ratio is not None and not math.isfinite(ratio): raise ValueError(f'participation overflow on {day}')
                status='missing_prior_volume' if observed is None else 'zero_prior_volume' if observed==0 else 'ok'
                events.append({'date':day.isoformat(),'leg':leg,'signed_shares':order,
                               'volume_date':source.isoformat() if source else None,'volume_age_days':age,
                               'prior_volume_in_current_shares':observed,'order_to_volume':ratio,
                               'status':status,'above_threshold':ratio>threshold if ratio is not None else None})
            previous=quantities
    if not count: raise ValueError('daily result is empty')
    return {'threshold':threshold,'max_age_days':max_age_days,'order_legs':len(events),
            'above_threshold':sum(e['above_threshold'] is True for e in events),
            'unassessed':sum(e['status']!='ok' for e in events),'events':events}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--csv',required=True,help='fixed-pair daily backtest CSV, starting flat')
    parser.add_argument('--volumes',required=True,help='date,x_volume,y_volume in historical share units')
    parser.add_argument('--threshold',type=float,default=.05)
    parser.add_argument('--max-age-days',type=int,default=7)
    parser.add_argument('--output',required=True)
    args=parser.parse_args()
    try:
        if Path(args.output).resolve() in (Path(args.csv).resolve(),Path(args.volumes).resolve()):
            raise ValueError('output must differ from input files')
        report=liquidity_report(args.csv,args.volumes,args.threshold,args.max_age_days)
        report.update(result_sha256=file_hash(args.csv),volume_sha256=file_hash(args.volumes))
        with open(args.output,'w',encoding='utf-8') as stream:
            json.dump(report,stream,indent=2,allow_nan=False); stream.write('\n')
    except (OSError,ValueError) as exc: parser.error(str(exc))
    print(json.dumps({k:v for k,v in report.items() if k!='events'},indent=2))


if __name__=='__main__': main()
