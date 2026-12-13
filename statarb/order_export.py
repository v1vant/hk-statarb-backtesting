"""Reconstruct per-leg simulated transactions for external cost analysis."""
from __future__ import annotations

import argparse
import csv
import json
import math
from collections import defaultdict
from bisect import bisect_right
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from .bootstrap import file_hash
from .liquidity import _day, _number
from .trades import trade_ledger

FIELDS=('date','symbol','side','consideration_hkd','stamp_eligible','pair_id','fold','leg','signed_shares','fill_price')


@dataclass(frozen=True)
class ClassificationSchedule:
    """Immutable, effective-date stamp classifications for one symbol."""
    entries: tuple

    def __post_init__(self):
        object.__setattr__(self,'entries',tuple(self.entries))
        if not self.entries: raise ValueError('classification schedule is empty')
        previous=''
        for item in self.entries:
            if not isinstance(item,(tuple,list)) or len(item)!=2:
                raise ValueError('classification schedule entries require date and boolean')
            day,flag=item
            _day(day)
            if day<=previous or type(flag) is not bool:
                raise ValueError('classification dates must increase and flags must be booleans')
            previous=day
        object.__setattr__(self,'entries',tuple((day,flag) for day,flag in self.entries))

    def at(self, day):
        index=bisect_right([entry[0] for entry in self.entries],day)-1
        if index<0: raise ValueError(f'stamp classification does not cover {day}')
        return self.entries[index][1]


def read_classifications(path):
    """Read symbol classifications, optionally effective-dated."""
    result={}
    with open(path,newline='',encoding='utf-8-sig') as f:
        reader=csv.DictReader(f); columns=reader.fieldnames or []
        if not {'symbol','stamp_eligible'}.issubset(columns) or len(columns)!=len(set(columns)):
            raise ValueError('classifications require unique symbol,stamp_eligible columns')
        dated='effective_date' in columns
        for row in reader:
            if None in row: raise ValueError('extra classification fields')
            name=row['symbol']; flag=(row['stamp_eligible'] or '').strip().lower()
            if not name or name!=name.strip(): raise ValueError('invalid classification symbol')
            if flag not in ('0','1','true','false'): raise ValueError('invalid stamp_eligible classification')
            if dated:
                result.setdefault(name,[]).append((row['effective_date'],flag in ('1','true')))
            else:
                if name in result: raise ValueError('duplicate classification symbol')
                result[name]=flag in ('1','true')
    if not result: raise ValueError('classifications are empty')
    return {name:ClassificationSchedule(entries) for name,entries in result.items()} if dated else result


def reconstruct(rows, classifications, *, fixed_symbols=None):
    """Recover orders from full starting-flat pair, universe, or sleeve rows."""
    if not rows: raise ValueError('daily result is empty')
    if not isinstance(classifications,dict) or any(not isinstance(k,str) or not k or k!=k.strip() or type(v) is not bool and not isinstance(v,ClassificationSchedule) for k,v in classifications.items()):
        raise ValueError('classifications must map nonempty symbols to booleans or schedules')
    if fixed_symbols is not None and (len(fixed_symbols)!=2 or not all(fixed_symbols) or fixed_symbols[0]==fixed_symbols[1]):
        raise ValueError('fixed symbols must contain two distinct names')
    groups=defaultdict(list)
    has_ids='pair_id' in rows[0]
    has_symbols='x' in rows[0] or 'y' in rows[0]
    if has_symbols and fixed_symbols is not None: raise ValueError('fixed symbols cannot be combined with symbol columns')
    if not has_symbols and fixed_symbols is None: raise ValueError('fixed-pair results require two explicit symbols')
    for row in rows:
        if None in row: raise ValueError('extra daily CSV fields')
        key=row.get('pair_id','') if has_ids else ''
        if has_ids and not key: raise ValueError('pair_id must be nonempty for sleeve rows')
        groups[key].append(row)
    events=[]
    for pair_id,items in groups.items():
        items.sort(key=lambda r:r['date']) if has_ids else None
        trade_ledger(items)  # validates state, identity and chronological order
        previous=[0.0,0.0]; previous_symbols=None
        for row in items:
            day=_day(row['date']).isoformat()
            symbols=(row.get('x',''),row.get('y','')) if has_symbols else tuple(fixed_symbols)
            q=[_number(row.get('qx'),'qx',day),_number(row.get('qy'),'qy',day)]
            splits=[_number(row.get('x_split'),'x_split',day,positive=True),
                    _number(row.get('y_split'),'y_split',day,positive=True)]
            if any(previous) and symbols!=previous_symbols:
                raise ValueError(f'pair changed while position open on {day}')
            quantities=[q[i]-previous[i]*splits[i] for i in (0,1)]
            if not all(math.isfinite(x) for x in quantities): raise ValueError(f'order quantity overflow on {day}')
            if any(quantities) and (not all(symbols) or symbols[0]==symbols[1]):
                raise ValueError(f'invalid traded symbols on {day}')
            turnover=0.0
            for i,leg in enumerate(('x','y')):
                quantity=quantities[i]
                if not quantity: continue
                fill=_number(row.get(leg+'_fill'),leg+'_fill',day,positive=True)
                notional=abs(quantity*fill)
                if not math.isfinite(notional) or notional<=0: raise ValueError(f'invalid order notional on {day}')
                if symbols[i] not in classifications: raise ValueError(f'missing stamp classification for {symbols[i]}')
                # The fee estimator accepts up to eight decimal places. This is
                # a post-hoc approximation of floating-point simulated notionals.
                amount=Decimal(str(notional)).quantize(Decimal('.00000001'),rounding=ROUND_HALF_UP)
                if amount<=0: raise ValueError(f'order notional rounds to zero on {day}')
                classification=classifications[symbols[i]]
                try:
                    liable=classification.at(day) if isinstance(classification,ClassificationSchedule) else classification
                except ValueError as exc:
                    raise ValueError(f'{symbols[i]}: {exc}') from exc
                events.append({'date':day,'symbol':symbols[i],'side':'buy' if quantity>0 else 'sell',
                    'consideration_hkd':str(amount),'stamp_eligible':'1' if liable else '0',
                    'pair_id':pair_id,'fold':row.get('fold',''),'leg':leg,
                    'signed_shares':quantity,'fill_price':fill})
                turnover+=notional
            recorded=_number(row.get('turnover'),'turnover',day)
            if recorded<0 or not math.isclose(turnover,recorded,rel_tol=1e-9,abs_tol=1e-7):
                raise ValueError(f'reconstructed turnover does not match daily result on {day}')
            previous=q; previous_symbols=symbols
    events.sort(key=lambda e:(e['date'],e['pair_id'],e['leg']))
    return events


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--csv',required=True,help='daily pair, universe, or portfolio pair-sleeve CSV, starting flat')
    parser.add_argument('--classifications',required=True,help='symbol,stamp_eligible CSV with optional effective_date')
    parser.add_argument('--fixed-symbols',nargs=2,metavar=('X','Y'),help='required for fixed-pair results')
    parser.add_argument('--output',required=True,help='transaction CSV for hk_fee_estimate')
    args=parser.parse_args()
    try:
        if Path(args.output).resolve() in (Path(args.csv).resolve(),Path(args.classifications).resolve()):
            raise ValueError('output must differ from inputs')
        with open(args.csv,newline='',encoding='utf-8-sig') as f:
            reader=csv.DictReader(f); columns=reader.fieldnames or []
            required={'date','qx','qy','x_split','y_split','x_fill','y_fill','turnover'}
            if not required.issubset(columns) or len(columns)!=len(set(columns)):
                raise ValueError('daily result lacks required unique order columns')
            rows=list(reader)
        classifications=read_classifications(args.classifications)
        events=reconstruct(rows,classifications,fixed_symbols=args.fixed_symbols)
        with open(args.output,'w',newline='',encoding='utf-8') as f:
            writer=csv.DictWriter(f,fieldnames=FIELDS); writer.writeheader(); writer.writerows(events)
        print(json.dumps({'transactions':len(events),'input_sha256':file_hash(args.csv),
                          'classifications_sha256':file_hash(args.classifications),'output':args.output},indent=2))
    except (OSError,ValueError,TypeError,ArithmeticError) as exc:
        parser.error(str(exc))


if __name__=='__main__': main()
