import csv
import random
from datetime import date, timedelta
from .core import Bar, validate

def read_csv(path):
    with open(path, newline='', encoding='utf-8-sig') as f:
        reader=csv.DictReader(f)
        if not {'date','x','y'}.issubset(reader.fieldnames or []): raise ValueError('CSV requires date,x,y columns')
        bars=[Bar(r['date'],float(r['x']),float(r['y'])) for r in reader]
    validate(bars)
    return bars

def synthetic(n=500, seed=42):
    rng=random.Random(seed); x=100.; residual=0.; out=[]; day=date(2020,1,1)
    while len(out)<n:
        if day.weekday()<5:
            x=max(5,x+rng.gauss(0,0.7)); residual=0.8*residual+rng.gauss(0,1)
            out.append(Bar(day.isoformat(),x,10+1.2*x+residual))
        day+=timedelta(days=1)
    return out
