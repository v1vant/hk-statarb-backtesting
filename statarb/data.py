import csv
import random
from datetime import date, timedelta
from .core import Bar, validate

def read_csv(path, end_date=None):
    if end_date is not None:
        try:
            if date.fromisoformat(end_date).isoformat()!=end_date: raise ValueError
        except (TypeError,ValueError): raise ValueError('end_date must be ISO YYYY-MM-DD') from None
    with open(path, newline='', encoding='utf-8-sig') as f:
        reader=csv.DictReader(f)
        columns=reader.fieldnames or []
        if not {'date','x','y'}.issubset(columns): raise ValueError('CSV requires date,x,y columns')
        if len(set(columns)) != len(columns) or any(not column for column in columns):
            raise ValueError('CSV column names must be nonempty and unique')
        def flag(row, name, default=True):
            if name not in row: return default
            value = (row[name] or '').strip().lower()
            if value not in ('true', 'false', '1', '0'):
                raise ValueError(f'{name} must be true, false, 1, or 0')
            return value in ('true', '1')
        def number(row, name, default):
            return float(row[name]) if name in row else default
        def optional_price(row, name):
            value=row.get(name)
            return None if value is None or not value.strip() else float(value)
        def optional_borrow(row, name):
            if name not in row: return None
            try: return float(row[name])
            except (ValueError, TypeError): raise ValueError(f'{name} requires a value on every row') from None
        bars=[]
        previous_day=''
        for r in reader:
            day=r['date']
            try:
                if date.fromisoformat(day).isoformat()!=day: raise ValueError
            except (TypeError,ValueError): raise ValueError('dates must be ISO YYYY-MM-DD') from None
            if day<=previous_day: raise ValueError('dates must be strictly increasing')
            previous_day=day
            # Validate date ordering across the file, but do not parse values after the cutoff.
            if end_date is not None and day>end_date: continue
            if None in r or any(value is None for value in r.values()):
                raise ValueError(f'CSV row has wrong number of values on {day}')
            try:
                x,y=float(r['x']),float(r['y'])
            except (TypeError, ValueError):
                raise ValueError(f'invalid x or y price on {day}') from None
            bars.append(Bar(day,x,y,flag(r,'x_shortable'),flag(r,'y_shortable'),
                            number(r,'x_dividend',0.0),number(r,'y_dividend',0.0),
                            number(r,'x_split',1.0),number(r,'y_split',1.0),
                            x_open=optional_price(r,'x_open'),y_open=optional_price(r,'y_open'),
                            x_borrow_limit=optional_borrow(r,'x_borrow_limit'),y_borrow_limit=optional_borrow(r,'y_borrow_limit'),
                            x_borrow_bps=optional_borrow(r,'x_borrow_bps'),y_borrow_bps=optional_borrow(r,'y_borrow_bps'),
                            x_recall=flag(r,'x_recall',False),y_recall=flag(r,'y_recall',False),
                            x_volume=optional_borrow(r,'x_volume'),y_volume=optional_borrow(r,'y_volume'),
                            x_tradable=flag(r,'x_tradable'),y_tradable=flag(r,'y_tradable'),
                            x_dividend_withholding=optional_borrow(r,'x_dividend_withholding'),
                            y_dividend_withholding=optional_borrow(r,'y_dividend_withholding')))
    validate(bars)
    return bars

def require_volume(bars):
    """Require a complete daily volume grid for CLI volume-constrained runs."""
    for bar in bars:
        if bar.x_volume is None or bar.y_volume is None:
            raise ValueError(f'volume constraint requires x_volume and y_volume on every row; missing on {bar.date}')


def synthetic(n=500, seed=42):
    rng=random.Random(seed); x=100.; residual=0.; out=[]; day=date(2020,1,1)
    while len(out)<n:
        if day.weekday()<5:
            x=max(5,x+rng.gauss(0,0.7)); residual=0.8*residual+rng.gauss(0,1)
            y=10+1.2*x+residual
            # Synthetic opens equal the previous close; this is not real gap data.
            x_open,y_open=(out[-1].x,out[-1].y) if out else (x,y)
            out.append(Bar(day.isoformat(),x,y,x_open=x_open,y_open=y_open))
        day+=timedelta(days=1)
    return out
