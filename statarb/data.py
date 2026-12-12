import csv
import random
from datetime import date, timedelta
from .core import Bar, validate

def read_csv(path):
    with open(path, newline='', encoding='utf-8-sig') as f:
        reader=csv.DictReader(f)
        if not {'date','x','y'}.issubset(reader.fieldnames or []): raise ValueError('CSV requires date,x,y columns')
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
        bars=[Bar(r['date'],float(r['x']),float(r['y']),flag(r,'x_shortable'),flag(r,'y_shortable'),
                  number(r,'x_dividend',0.0),number(r,'y_dividend',0.0),
                  number(r,'x_split',1.0),number(r,'y_split',1.0),
                  x_open=optional_price(r,'x_open'),y_open=optional_price(r,'y_open'),
                  x_borrow_limit=optional_borrow(r,'x_borrow_limit'),y_borrow_limit=optional_borrow(r,'y_borrow_limit'),
                  x_borrow_bps=optional_borrow(r,'x_borrow_bps'),y_borrow_bps=optional_borrow(r,'y_borrow_bps'),
                  x_recall=flag(r,'x_recall',False),y_recall=flag(r,'y_recall',False)) for r in reader]
    validate(bars)
    return bars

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
