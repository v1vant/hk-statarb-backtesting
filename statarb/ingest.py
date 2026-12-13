"""Convert a canonical long-form price CSV into universe inputs without filling gaps."""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
import math
from datetime import date
from pathlib import Path
from .metadata import SymbolDay


def read_long(path, require_metadata=False):
    """Read date,symbol,close and optionally the complete SymbolDay columns."""
    records={}
    with open(path,newline='',encoding='utf-8-sig') as f:
        reader=csv.DictReader(f)
        columns=reader.fieldnames or []
        required={'date','symbol','close'}
        if require_metadata: required |= {'eligible','shortable','lot','dividend','split'}
        if not required.issubset(columns) or len(columns)!=len(set(columns)):
            raise ValueError('input requires unique columns: '+', '.join(sorted(required)))
        for line,row in enumerate(reader,2):
            if None in row: raise ValueError(f'extra values on line {line}')
            day=row['date']; symbol=row['symbol']
            try:
                if date.fromisoformat(day).isoformat()!=day: raise ValueError
            except (ValueError,TypeError):
                raise ValueError(f'invalid ISO date on line {line}') from None
            if not symbol or symbol != symbol.strip() or symbol=='date':
                raise ValueError(f'invalid symbol on line {line}')
            key=(day,symbol)
            if key in records: raise ValueError(f'duplicate date/symbol {day}, {symbol}')
            raw=row['close']
            if raw is None: raise ValueError(f'missing close field on line {line}')
            if not raw.strip(): value=None
            else:
                try: value=float(raw)
                except ValueError: raise ValueError(f'invalid close on line {line}') from None
                if not math.isfinite(value) or value<=0: raise ValueError(f'close must be positive and finite on line {line}')
            meta=None
            if require_metadata:
                def flag(name):
                    value=(row[name] or '').strip().lower()
                    if value not in ('true','false','1','0'): raise ValueError(f'invalid {name} on line {line}')
                    return value in ('true','1')
                try:
                    meta=SymbolDay(flag('eligible'),flag('shortable'),int(row['lot']),float(row['dividend']),float(row['split']),
                                   float(row['borrow_limit']) if 'borrow_limit' in columns else None,
                                   float(row['borrow_bps']) if 'borrow_bps' in columns else None,
                                   flag('recall') if 'recall' in columns else None,
                                   float(row['volume']) if 'volume' in columns else None,
                                   row['group'] if 'group' in columns else None,
                                   flag('tradable') if 'tradable' in columns else None,
                                   float(row['dividend_withholding']) if 'dividend_withholding' in columns else None)
                except (TypeError,ValueError) as exc:
                    raise ValueError(f'invalid metadata on line {line}: {exc}') from exc
            records[key]=(value,meta)
    days=sorted({key[0] for key in records})
    symbols=sorted({key[1] for key in records})
    if len(days)<3 or len(symbols)<2: raise ValueError('need at least three dates and two symbols')
    return days,symbols,records


def convert(days,symbols,records,allow_missing=False,require_metadata=False):
    """Create deterministic, sorted rows and reject missing data unless permitted."""
    prices=[]; metadata=[]; missing=0
    for day in days:
        price_row={'date':day}
        for symbol in symbols:
            record=records.get((day,symbol))
            if require_metadata and record is None:
                raise ValueError(f'missing metadata record for {day}, {symbol}; no flags are inferred')
            value=record[0] if record is not None else None
            if value is None:
                missing+=1
                if not allow_missing: raise ValueError(f'missing price for {day}, {symbol}; use --allow-missing to retain blanks')
            price_row[symbol]=value
            if require_metadata:
                m=record[1]
                if not isinstance(m,SymbolDay): raise ValueError(f'missing metadata for {day}, {symbol}')
                item={'date':day,'symbol':symbol,'eligible':int(m.eligible),'shortable':int(m.shortable),
                      'lot':m.lot,'dividend':m.dividend,'split':m.split}
                if m.borrow_limit is not None: item['borrow_limit']=m.borrow_limit
                if m.borrow_bps is not None: item['borrow_bps']=m.borrow_bps
                if m.recall is not None: item['recall']=int(m.recall)
                if m.volume is not None: item['volume']=m.volume
                if m.group is not None: item['group']=m.group
                if m.tradable is not None: item['tradable']=int(m.tradable)
                if m.dividend_withholding is not None: item['dividend_withholding']=m.dividend_withholding
                metadata.append(item)
        prices.append(price_row)
    if metadata and any(item.keys()!=metadata[0].keys() for item in metadata):
        raise ValueError('optional metadata must be complete for every date and symbol')
    return prices,metadata,missing


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--csv',required=True,help='long CSV: date,symbol,close')
    parser.add_argument('--output',required=True,help='wide price CSV')
    parser.add_argument('--metadata-output',help='write complete per-symbol metadata from input columns')
    parser.add_argument('--manifest',help='write JSON provenance report')
    parser.add_argument('--source',required=True,help='data provider and dataset identifier')
    parser.add_argument('--price-basis',required=True,choices=['raw','vendor-adjusted'])
    parser.add_argument('--allow-missing',action='store_true',help='preserve missing prices as blank cells')
    args=parser.parse_args()
    try:
        if not args.source.strip(): raise ValueError('source must be nonempty')
        if args.metadata_output and args.price_basis!='raw':
            raise ValueError('metadata output requires declared raw prices to avoid double-counting actions')
        paths=[Path(p).resolve() for p in (args.csv,args.output,args.metadata_output,args.manifest) if p]
        if len(paths)!=len(set(paths)): raise ValueError('input and output paths must be different')
        days,symbols,records=read_long(args.csv,require_metadata=bool(args.metadata_output))
        prices,metadata,missing=convert(days,symbols,records,args.allow_missing,bool(args.metadata_output))
        digest=hashlib.sha256()
        with open(args.csv,'rb') as f:
            for chunk in iter(lambda:f.read(1024*1024),b''): digest.update(chunk)
        report={'source':args.source,'price_basis':args.price_basis,'input_path':str(Path(args.csv).resolve()),
                'input_sha256':digest.hexdigest(),'start':days[0],'end':days[-1],'dates':len(days),
                'symbols':symbols,'missing_price_cells':missing,'allow_missing':args.allow_missing,
                'prices_output':str(Path(args.output).resolve()),
                'metadata_output':str(Path(args.metadata_output).resolve()) if args.metadata_output else None}
        with open(args.output,'w',newline='',encoding='utf-8') as f:
            writer=csv.DictWriter(f,fieldnames=['date',*symbols]); writer.writeheader(); writer.writerows(prices)
        if args.metadata_output:
            with open(args.metadata_output,'w',newline='',encoding='utf-8') as f:
                writer=csv.DictWriter(f,fieldnames=list(metadata[0]))
                writer.writeheader(); writer.writerows(metadata)
        if args.manifest:
            with open(args.manifest,'w',encoding='utf-8') as f: json.dump(report,f,indent=2,allow_nan=False)
    except (OSError,ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(report,indent=2,allow_nan=False))

if __name__=='__main__': main()
