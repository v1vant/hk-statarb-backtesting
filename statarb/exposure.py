"""Describe end-of-bar exposure and drawdown in a daily backtest CSV."""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
import math
from datetime import date
from pathlib import Path


def exposure_report(path, initial_equity, gross_limit=1.0):
    """Calculate marked gross and net exposure relative to contemporaneous equity."""
    if not math.isfinite(initial_equity) or initial_equity <= 0:
        raise ValueError('initial equity must be finite and positive')
    if not math.isfinite(gross_limit) or gross_limit < 0:
        raise ValueError('gross limit must be finite and nonnegative')
    daily=[]; peak=initial_equity
    with open(path, newline='', encoding='utf-8-sig') as stream:
        reader=csv.DictReader(stream)
        required={'date','equity','qx','qy','x_price','y_price'}
        if not required.issubset(reader.fieldnames or []):
            raise ValueError('daily CSV requires date,equity,qx,qy,x_price,y_price')
        for row in reader:
            day=row['date']
            try:
                if date.fromisoformat(day).isoformat()!=day: raise ValueError
            except (TypeError, ValueError):
                raise ValueError('dates must be ISO YYYY-MM-DD') from None
            if daily and day<=daily[-1]['date']: raise ValueError('dates must be strictly increasing')
            try:
                equity=float(row['equity']); qx=float(row['qx']); qy=float(row['qy'])
            except (TypeError, ValueError):
                raise ValueError(f'invalid equity or quantity on {day}') from None
            if not math.isfinite(equity) or equity<=0 or not all(math.isfinite(q) for q in (qx,qy)):
                raise ValueError(f'equity must be positive and quantities finite on {day}')
            notionals=[]
            for name,q in (('x_price',qx),('y_price',qy)):
                raw=row[name]
                if (raw is None or not raw.strip()) and q==0:
                    notionals.append(0.0)
                    continue
                try: price=float(raw)
                except (TypeError, ValueError): raise ValueError(f'invalid {name} on {day}') from None
                if not math.isfinite(price) or price<=0: raise ValueError(f'{name} must be finite and positive on {day}')
                notionals.append(q*price)
            x,y=notionals
            gross=(abs(x)+abs(y))/equity
            net=(x+y)/equity
            peak=max(peak,equity)
            drawdown=equity/peak-1
            if not all(math.isfinite(v) for v in (x,y,gross,net,drawdown)):
                raise ValueError(f'exposure overflow on {day}')
            daily.append({'date':day,'equity':equity,'x_notional':x,'y_notional':y,
                          'gross_exposure':gross,'net_exposure':net,'drawdown':drawdown,
                          'gross_limit_exceeded':gross>gross_limit})
    if not daily: raise ValueError('daily CSV is empty')
    maximum=max(daily,key=lambda r:r['gross_exposure'])
    minimum=min(daily,key=lambda r:r['drawdown'])
    return {'initial_equity':initial_equity,'gross_limit':gross_limit,'start':daily[0]['date'],
            'end':daily[-1]['date'],'bars':len(daily),
            'invested_bars':sum(r['gross_exposure']>0 for r in daily),
            'bars_above_gross_limit':sum(r['gross_limit_exceeded'] for r in daily),
            'maximum_gross_exposure':maximum['gross_exposure'], 'maximum_gross_date':maximum['date'],
            'maximum_absolute_net_exposure':max(abs(r['net_exposure']) for r in daily),
            'maximum_drawdown':minimum['drawdown'],'maximum_drawdown_date':minimum['date'],
            'daily':daily}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--csv',required=True,help='daily backtest result CSV')
    parser.add_argument('--initial-equity',required=True,type=float)
    parser.add_argument('--gross-limit',type=float,default=1.0,help='report bars above this multiple of equity')
    parser.add_argument('--output',required=True,help='JSON exposure report')
    args=parser.parse_args()
    try:
        if Path(args.csv).resolve()==Path(args.output).resolve(): raise ValueError('output must differ from input')
        result=exposure_report(args.csv,args.initial_equity,args.gross_limit)
        with open(args.csv,'rb') as stream:
            digest=hashlib.sha256()
            for chunk in iter(lambda:stream.read(1024*1024),b''): digest.update(chunk)
            result['input_sha256']=digest.hexdigest()
        with open(args.output,'w',encoding='utf-8') as stream: json.dump(result,stream,indent=2,allow_nan=False); stream.write('\n')
    except (OSError,ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps({k:v for k,v in result.items() if k!='daily'},indent=2))


if __name__=='__main__': main()
