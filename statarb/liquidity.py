"""Compare simulated share orders with prior observed volume."""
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


def read_symbol_volumes(path):
    """Read wide symbol-keyed daily volume; blank cells remain missing."""
    days=[]; values=[]
    with open(path,newline='',encoding='utf-8-sig') as stream:
        reader=csv.DictReader(stream); columns=reader.fieldnames or []
        if len(columns)<2 or columns[0]!='date' or len(columns)!=len(set(columns)) or any(not name for name in columns):
            raise ValueError('symbol volume CSV requires date followed by unique symbol columns')
        for row in reader:
            if None in row: raise ValueError('extra volume CSV fields')
            day=_day(row['date'])
            if days and day<=days[-1]: raise ValueError('volume dates must be strictly increasing')
            data={}
            for name in columns[1:]:
                raw=row[name]
                if raw is None: raise ValueError(f'missing volume field for {name} on {day}')
                if not raw.strip():
                    data[name]=None
                    continue
                value=_number(raw,name,day)
                if value<0: raise ValueError(f'volumes must be nonnegative on {day}')
                data[name]=value
            days.append(day); values.append(data)
    if not days: raise ValueError('volume CSV is empty')
    return days,values


def liquidity_report_rows(reader, columns, volume_dates, volumes, threshold=.05, max_age_days=7, *, symbol_volumes=False):
    """Evaluate chronological rows for one fixed pair or sequential universe."""
    if not math.isfinite(threshold) or threshold<0: raise ValueError('threshold must be finite and nonnegative')
    if type(max_age_days) is not int or max_age_days<1: raise ValueError('max_age_days must be a positive integer')
    events=[]; previous=[0.0,0.0]; previous_symbols=None; last=None; count=0
    if not {'date','qx','qy','x_split','y_split'}.issubset(columns) or len(columns)!=len(set(columns)):
        raise ValueError('daily result requires unique date,qx,qy,x_split,y_split columns')
    if symbol_volumes and not {'x','y'}.issubset(columns):
        raise ValueError('symbol volumes require universe result x and y columns')
    if not symbol_volumes and ('x' in columns or 'y' in columns):
        raise ValueError('fixed-pair volumes require fixed-pair results; use symbol volumes for universe results')
    for row in reader:
        if None in row: raise ValueError('extra daily result fields')
        day=_day(row['date'])
        if last is not None and day<=last: raise ValueError('daily result dates must be strictly increasing')
        previous_result_date=last
        last=day; count+=1
        quantities=[_number(row['qx'],'qx',day),_number(row['qy'],'qy',day)]
        splits=[_number(row['x_split'],'x_split',day,positive=True),_number(row['y_split'],'y_split',day,positive=True)]
        symbols=(row['x'],row['y']) if symbol_volumes else None
        if symbol_volumes:
            if any(quantities) and (not all(symbols) or symbols[0]==symbols[1]):
                raise ValueError(f'invalid selected symbols on {day}')
            if any(previous) and symbols!=previous_symbols:
                raise ValueError(f'pair changed while a position was open on {day}')
        position=bisect.bisect_left(volume_dates,day)-1
        for i,leg in enumerate(('x','y')):
            order=quantities[i]-previous[i]*splits[i]
            if not math.isfinite(order): raise ValueError(f'order quantity overflow on {day}')
            if order==0: continue
            source=volume_dates[position] if position>=0 else None
            age=(day-source).days if source else None
            usable = source is not None and age<=max_age_days and (previous_result_date is None or source==previous_result_date)
            raw_volume=(volumes[position].get(symbols[i]) if symbol_volumes else volumes[position][i]) if usable else None
            observed=raw_volume*splits[i] if raw_volume is not None else None
            if observed is not None and not math.isfinite(observed): raise ValueError(f'volume overflow on {day}')
            ratio=abs(order)/observed if observed else None
            if ratio is not None and not math.isfinite(ratio): raise ValueError(f'participation overflow on {day}')
            status='missing_prior_volume' if observed is None else 'zero_prior_volume' if observed==0 else 'ok'
            event={'date':day.isoformat(),'leg':leg,'signed_shares':order,
                           'volume_date':source.isoformat() if source else None,'volume_age_days':age,
                           'prior_volume_in_current_shares':observed,'order_to_volume':ratio,
                           'status':status,'above_threshold':ratio>threshold if ratio is not None else None}
            if symbol_volumes: event['symbol']=symbols[i]
            events.append(event)
        previous=quantities
        previous_symbols=symbols
    if not count: raise ValueError('daily result is empty')
    return {'threshold':threshold,'max_age_days':max_age_days,'order_legs':len(events),
            'above_threshold':sum(e['above_threshold'] is True for e in events),
            'unassessed':sum(e['status']!='ok' for e in events),'events':events}



def liquidity_report(result_path, volume_path, threshold=.05, max_age_days=7, *, symbol_volumes=False):
    volume_dates,volumes=(read_symbol_volumes(volume_path) if symbol_volumes else read_volumes(volume_path))
    with open(result_path,newline='',encoding='utf-8-sig') as stream:
        reader=csv.DictReader(stream)
        return liquidity_report_rows(reader,reader.fieldnames or [],volume_dates,volumes,threshold,max_age_days,
                                     symbol_volumes=symbol_volumes)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--csv',required=True,help='daily backtest CSV, starting flat')
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--volumes',help='fixed-pair date,x_volume,y_volume in historical share units')
    group.add_argument('--symbol-volumes',help='wide date,symbol columns for universe results')
    parser.add_argument('--threshold',type=float,default=.05)
    parser.add_argument('--max-age-days',type=int,default=7)
    parser.add_argument('--output',required=True)
    args=parser.parse_args()
    try:
        volume_path=args.volumes or args.symbol_volumes
        if Path(args.output).resolve() in (Path(args.csv).resolve(),Path(volume_path).resolve()):
            raise ValueError('output must differ from input files')
        report=liquidity_report(args.csv,volume_path,args.threshold,args.max_age_days,symbol_volumes=bool(args.symbol_volumes))
        report.update(result_sha256=file_hash(args.csv),volume_sha256=file_hash(volume_path))
        with open(args.output,'w',encoding='utf-8') as stream:
            json.dump(report,stream,indent=2,allow_nan=False); stream.write('\n')
    except (OSError,ValueError) as exc: parser.error(str(exc))
    print(json.dumps({k:v for k,v in report.items() if k!='events'},indent=2))


if __name__=='__main__': main()
