"""Explicit per-day, per-symbol research metadata; no implicit forward filling."""
from dataclasses import dataclass
import csv
from datetime import date
from math import isfinite


@dataclass(frozen=True)
class SymbolDay:
    eligible: bool
    shortable: bool
    lot: int
    dividend: float
    split: float
    borrow_limit: float | None = None
    borrow_bps: float | None = None
    recall: bool | None = None
    volume: float | None = None
    group: str | None = None
    tradable: bool | None = None
    dividend_withholding: float | None = None

    def __post_init__(self):
        if type(self.eligible) is not bool or type(self.shortable) is not bool:
            raise ValueError('eligible and shortable must be booleans')
        if type(self.lot) is not int or self.lot <= 0:
            raise ValueError('lot must be a positive integer')
        if not isfinite(self.dividend) or self.dividend < 0 or not isfinite(self.split) or self.split <= 0:
            raise ValueError('dividend must be nonnegative and split positive, both finite')
        if any(v is not None and (not isfinite(v) or v < 0) for v in (self.borrow_limit,self.borrow_bps)):
            raise ValueError('borrow limit and rate must be finite and nonnegative')
        if self.volume is not None and (not isfinite(self.volume) or self.volume < 0):
            raise ValueError('volume must be finite and nonnegative')
        if self.group is not None and (not isinstance(self.group,str) or not self.group or self.group!=self.group.strip()):
            raise ValueError('group must be nonempty text without surrounding whitespace')
        if self.recall is not None and type(self.recall) is not bool:
            raise ValueError('recall must be a boolean or None')
        if self.tradable is not None and type(self.tradable) is not bool:
            raise ValueError('tradable must be a boolean or None')
        v=self.dividend_withholding
        if v is not None and (isinstance(v,bool) or not isinstance(v,(int,float)) or not isfinite(v) or not 0<=v<=1):
            raise ValueError('dividend_withholding must be finite and in [0, 1]')


def read_metadata(path, names, observations, end_date=None):
    """Require complete records through an optional inclusive cutoff."""
    if end_date is not None:
        try:
            if date.fromisoformat(end_date).isoformat()!=end_date: raise ValueError
        except (TypeError,ValueError): raise ValueError('end_date must be ISO YYYY-MM-DD') from None
    valid_dates={day for day,_ in observations}
    valid_names=set(names)
    records={}
    with open(path,newline='',encoding='utf-8-sig') as f:
        reader=csv.DictReader(f)
        required={'date','symbol','eligible','shortable','lot','dividend','split'}
        if not required.issubset(reader.fieldnames or []) or len(set(reader.fieldnames or [])) != len(reader.fieldnames or []):
            raise ValueError('metadata requires unique date,symbol,eligible,shortable,lot,dividend,split columns')
        for row in reader:
            day,symbol=row['date'],row['symbol']
            if end_date is not None:
                try:
                    if date.fromisoformat(day).isoformat()!=day: raise ValueError
                except (TypeError,ValueError): raise ValueError('metadata dates must be ISO YYYY-MM-DD') from None
                if day>end_date: continue
            if day not in valid_dates or symbol not in valid_names:
                raise ValueError(f'unknown metadata date or symbol: {day}, {symbol}')
            key=(day,symbol)
            if key in records: raise ValueError(f'duplicate metadata: {day}, {symbol}')
            def flag(name):
                value=(row[name] or '').strip().lower()
                if value not in ('true','false','1','0'):
                    raise ValueError(f'invalid {name} for {day}, {symbol}')
                return value in ('true','1')
            try:
                records[key]=SymbolDay(flag('eligible'),flag('shortable'),int(row['lot']),float(row['dividend']),float(row['split']),
                                       float(row['borrow_limit']) if 'borrow_limit' in row else None,
                                       float(row['borrow_bps']) if 'borrow_bps' in row else None,
                                       flag('recall') if 'recall' in row else None,
                                       float(row['volume']) if 'volume' in row else None,
                                       row['group'] if 'group' in row else None,
                                       flag('tradable') if 'tradable' in row else None,
                                       float(row['dividend_withholding']) if 'dividend_withholding' in row else None)
            except (TypeError,ValueError) as exc:
                raise ValueError(f'invalid metadata for {day}, {symbol}: {exc}') from exc
    if len(records) != len(valid_dates)*len(valid_names):
        for day,_ in observations:
            for name in names:
                if (day,name) not in records:
                    raise ValueError(f'missing metadata for {day}, {name}')
    return records
