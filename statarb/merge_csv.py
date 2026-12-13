"""Merge user-supplied per-symbol daily CSVs without filling missing observations."""
from __future__ import annotations

import argparse
import csv
import json
import math
from datetime import date
from pathlib import Path
from .audit import read_sessions
from .bootstrap import file_hash


def _read(path, *, require_opens, require_volumes, column_map):
    data={}; previous=''
    with open(path,newline='',encoding='utf-8-sig') as f:
        reader=csv.DictReader(f); columns=reader.fieldnames or []
        required={column_map['date'],column_map['close']} | ({column_map['open']} if require_opens else set()) | ({column_map['volume']} if require_volumes else set())
        if not required.issubset(columns) or len(columns)!=len(set(columns)) or any(not name for name in columns):
            raise ValueError('symbol CSV requires unique mapped date/close and requested open/volume columns')
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise ValueError('symbol CSV row has the wrong number of fields')
            day=row[column_map['date']]
            try:
                if date.fromisoformat(day).isoformat()!=day or day<=previous: raise ValueError
            except (TypeError,ValueError): raise ValueError('symbol dates must be strictly increasing ISO dates') from None
            previous=day
            values={}
            for field in ('close',*(['open'] if require_opens else []),*(['volume'] if require_volumes else [])):
                raw=row[column_map[field]].strip()
                if not raw:
                    values[field]=None
                    continue
                try: value=float(raw)
                except ValueError: raise ValueError(f'invalid {field} on {day}') from None
                if not math.isfinite(value) or value<0 or (field!='volume' and value==0):
                    raise ValueError(f'invalid {field} on {day}')
                values[field]=value
            data[day]=values
    if not data: raise ValueError('symbol CSV is empty')
    return data


def merge(entries, *, expected_sessions=None, require_opens=False, require_volumes=False, column_map=None):
    """Return aligned rows in input symbol order; blanks remain None."""
    if column_map is None: column_map={'date':'date','close':'close','open':'open','volume':'volume'}
    if (not isinstance(column_map,dict) or set(column_map)!={'date','close','open','volume'} or
            any(not isinstance(v,str) or not v or v!=v.strip() for v in column_map.values()) or
            len(set(column_map.values()))!=len(column_map)):
        raise ValueError('column map must provide four distinct nonempty column names')
    if len(entries)<2: raise ValueError('at least two symbol files are required')
    names=[name for name,_ in entries]
    if len(names)!=len(set(names)) or any(not isinstance(name,str) or not name or name!=name.strip() or name=='date' for name in names):
        raise ValueError('symbols must be unique, nonempty text and cannot be date')
    paths=[Path(path).resolve() for _,path in entries]
    if len(paths)!=len(set(paths)): raise ValueError('each symbol requires a different input file')
    by_symbol={name:_read(path,require_opens=require_opens,require_volumes=require_volumes,column_map=column_map) for (name,_),path in zip(entries,paths)}
    observed={day for data in by_symbol.values() for day in data}
    if expected_sessions is None:
        days=sorted(observed)
    else:
        days=list(expected_sessions); previous=''
        for day in days:
            try:
                if date.fromisoformat(day).isoformat()!=day or day<=previous: raise ValueError
            except (TypeError,ValueError): raise ValueError('expected sessions must be strictly increasing ISO dates') from None
            previous=day
        if observed-set(days): raise ValueError('symbol data contains dates outside the supplied calendar')
    if len(days)<3: raise ValueError('at least three output dates are required')
    fields=['close']+(['open'] if require_opens else [])+(['volume'] if require_volumes else [])
    output={field:[] for field in fields}; missing={name:{field:0 for field in fields} for name in names}
    for day in days:
        for field in fields:
            values=[]
            for name in names:
                value=by_symbol[name].get(day,{}).get(field)
                values.append(value)
                if value is None: missing[name][field]+=1
            output[field].append((day,values))
    return names,output,missing


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--symbol',nargs=2,action='append',metavar=('SYMBOL','CSV'),required=True)
    p.add_argument('--expected-sessions',help='optional CSV with every expected date in the supplied period')
    p.add_argument('--source',required=True,help='data provider and dataset description')
    p.add_argument('--price-basis',required=True,choices=['raw','vendor-adjusted'])
    p.add_argument('--date-column',default='date'); p.add_argument('--close-column',default='close')
    p.add_argument('--open-column',default='open'); p.add_argument('--volume-column',default='volume')
    p.add_argument('--output',required=True,help='wide close CSV')
    p.add_argument('--opens',help='optional wide open CSV')
    p.add_argument('--volumes',help='optional wide share-volume CSV')
    p.add_argument('--manifest',required=True,help='JSON provenance and coverage report')
    args=p.parse_args()
    try:
        if not args.source.strip(): raise ValueError('source must be nonempty')
        inputs=[Path(path).resolve() for _,path in args.symbol]
        if args.expected_sessions: inputs.append(Path(args.expected_sessions).resolve())
        outputs=[Path(path).resolve() for path in (args.output,args.opens,args.volumes,args.manifest) if path]
        if len(outputs)!=len(set(outputs)) or any(path in inputs for path in outputs):
            raise ValueError('outputs must be distinct from one another and all inputs')
        sessions=read_sessions(args.expected_sessions) if args.expected_sessions else None
        column_map={'date':args.date_column,'close':args.close_column,'open':args.open_column,'volume':args.volume_column}
        names,results,missing=merge(args.symbol,expected_sessions=sessions,require_opens=bool(args.opens),
                                    require_volumes=bool(args.volumes),column_map=column_map)
        report={'source':args.source,'price_basis':args.price_basis,'column_map':column_map,'symbols':names,
                'start':results['close'][0][0],'end':results['close'][-1][0],'dates':len(results['close']),
                'calendar':'supplied' if sessions is not None else 'union_of_observed_dates',
                'calendar_sha256':file_hash(args.expected_sessions) if args.expected_sessions else None,
                'inputs':[{'symbol':name,'path':str(Path(path).resolve()),'sha256':file_hash(path)} for name,path in args.symbol],
                'missing':missing,'outputs':{'close':str(Path(args.output).resolve()),
                    'open':str(Path(args.opens).resolve()) if args.opens else None,
                    'volume':str(Path(args.volumes).resolve()) if args.volumes else None}}
        encoded=json.dumps(report,indent=2,allow_nan=False)
        for field,path in [('close',args.output),('open',args.opens),('volume',args.volumes)]:
            if path:
                with open(path,'w',newline='',encoding='utf-8') as f:
                    writer=csv.writer(f); writer.writerow(['date',*names])
                    writer.writerows([day,*('' if value is None else value for value in values)] for day,values in results[field])
        with open(args.manifest,'w',encoding='utf-8') as f: f.write(encoded+'\n')
    except (OSError,ValueError,TypeError) as exc:
        p.error(str(exc))
    print(encoded)


if __name__=='__main__': main()
