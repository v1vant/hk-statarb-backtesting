"""Expand effective-dated reference records onto an explicit daily action grid."""
from __future__ import annotations
import argparse
import csv
import json
from bisect import bisect_right
from datetime import date
from pathlib import Path
from .bootstrap import file_hash
from .metadata import SymbolDay
from .screen import read_universe

REFERENCE_OPTIONAL=('borrow_limit','borrow_bps','group','tradable','dividend_withholding')
ACTION_OPTIONAL=('recall',)


def _flag(value, name):
    value=(value or '').strip().lower()
    if value not in ('true','false','1','0'): raise ValueError(f'invalid {name} flag')
    return value in ('true','1')


def _date(value):
    try:
        if date.fromisoformat(value).isoformat()!=value: raise ValueError
    except (TypeError,ValueError): raise ValueError('dates must be ISO YYYY-MM-DD') from None
    return value


def _reader(path, required, optional):
    stream=open(path,newline='',encoding='utf-8-sig')
    reader=csv.DictReader(stream); columns=reader.fieldnames or []
    if (not required.issubset(columns) or len(columns)!=len(set(columns)) or
            set(columns)-required-set(optional)):
        stream.close(); raise ValueError('input has missing, duplicate or unsupported columns')
    return stream,reader,columns


def _reference(path, names):
    required={'symbol','effective_date','eligible','shortable','lot'}
    stream,reader,columns=_reader(path,required,(*REFERENCE_OPTIONAL,'known_date'))
    histories={name:[] for name in names}
    try:
        for row in reader:
            if None in row or any(v is None for v in row.values()): raise ValueError('reference row has wrong field count')
            name=row['symbol']; day=_date(row['effective_date'])
            if name not in histories: raise ValueError(f'unknown reference symbol {name}')
            known=_date(row['known_date']) if 'known_date' in columns else None
            if known is not None and known>day:
                raise ValueError(f'reference known_date is after effective_date for {name} on {day}')
            if histories[name] and day<=histories[name][-1][0]:
                raise ValueError(f'reference dates must increase for {name}')
            try:
                item=SymbolDay(_flag(row['eligible'],'eligible'),_flag(row['shortable'],'shortable'),int(row['lot']),0,1,
                    borrow_limit=float(row['borrow_limit']) if 'borrow_limit' in columns else None,
                    borrow_bps=float(row['borrow_bps']) if 'borrow_bps' in columns else None,
                    group=row['group'] if 'group' in columns else None,
                    tradable=_flag(row['tradable'],'tradable') if 'tradable' in columns else None,
                    dividend_withholding=float(row['dividend_withholding']) if 'dividend_withholding' in columns else None)
            except (TypeError,ValueError) as exc: raise ValueError(f'invalid reference for {name} on {day}: {exc}') from exc
            histories[name].append((day,item,known))
    finally: stream.close()
    if any(not history for history in histories.values()): raise ValueError('reference must cover every price symbol')
    return histories,[name for name in REFERENCE_OPTIONAL if name in columns], 'known_date' in columns


def _actions(path, names, dates):
    required={'date','symbol','dividend','split'}
    stream,reader,columns=_reader(path,required,ACTION_OPTIONAL)
    valid_names=set(names); valid_dates=set(dates); actions={}
    try:
        for row in reader:
            if None in row or any(v is None for v in row.values()): raise ValueError('action row has wrong field count')
            day=_date(row['date']); name=row['symbol']; key=(day,name)
            if day not in valid_dates or name not in valid_names: raise ValueError(f'unknown action date or symbol: {day}, {name}')
            if key in actions: raise ValueError(f'duplicate action row: {day}, {name}')
            try:
                item=SymbolDay(True,True,1,float(row['dividend']),float(row['split']),
                               recall=_flag(row['recall'],'recall') if 'recall' in columns else None)
            except (TypeError,ValueError) as exc: raise ValueError(f'invalid action for {name} on {day}: {exc}') from exc
            actions[key]=item
    finally: stream.close()
    if len(actions)!=len(names)*len(dates):
        for day in dates:
            for name in names:
                if (day,name) not in actions: raise ValueError(f'missing action row: {day}, {name}')
    return actions,[name for name in ACTION_OPTIONAL if name in columns]


def expand(prices_path, reference_path, actions_path):
    """Use the latest effective reference per date; never fill action events."""
    names,observations=read_universe(prices_path,allow_missing=True)
    dates=[day for day,_ in observations]
    histories,ref_fields,has_known_dates=_reference(reference_path,names)
    actions,action_fields=_actions(actions_path,names,dates)
    reference_dates={name:[day for day,_,_ in histories[name]] for name in names}
    columns=['date','symbol','eligible','shortable','lot','dividend','split',*ref_fields,*action_fields,'reference_effective_date']
    if has_known_dates: columns.append('reference_known_date')
    rows=[]
    for day in dates:
        for name in names:
            index=bisect_right(reference_dates[name],day)-1
            if index<0: raise ValueError(f'no reference record for {name} on {day}')
            effective,ref,known=histories[name][index]; action=actions[(day,name)]
            row={'date':day,'symbol':name,'eligible':int(ref.eligible),'shortable':int(ref.shortable),
                 'lot':ref.lot,'dividend':action.dividend,'split':action.split,'reference_effective_date':effective}
            if has_known_dates: row['reference_known_date']=known
            for field in ref_fields:
                value=getattr(ref,field); row[field]=int(value) if field=='tradable' else value
            for field in action_fields: row[field]=int(getattr(action,field))
            rows.append(row)
    return names,observations,columns,rows


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--prices',required=True,help='wide close CSV')
    p.add_argument('--reference',required=True,help='effective-dated per-symbol reference CSV')
    p.add_argument('--actions',required=True,help='complete date,symbol,dividend,split CSV')
    p.add_argument('--output',required=True,help='complete daily metadata CSV')
    p.add_argument('--report',help='optional provenance JSON')
    args=p.parse_args()
    try:
        inputs=[Path(path).resolve() for path in (args.prices,args.reference,args.actions)]
        outputs=[Path(path).resolve() for path in (args.output,args.report) if path]
        if len(outputs)!=len(set(outputs)) or any(path in inputs for path in outputs):
            raise ValueError('outputs must be distinct from one another and all inputs')
        names,observations,columns,rows=expand(args.prices,args.reference,args.actions)
        report={'symbols':names,'start':observations[0][0],'end':observations[-1][0],
                'dates':len(observations),'metadata_rows':len(rows),'columns':columns,
                'prices_sha256':file_hash(args.prices),'reference_sha256':file_hash(args.reference),
                'actions_sha256':file_hash(args.actions),'output':str(Path(args.output).resolve())}
        with open(args.output,'w',newline='',encoding='utf-8') as f:
            writer=csv.DictWriter(f,fieldnames=columns); writer.writeheader(); writer.writerows(rows)
        report['output_sha256']=file_hash(args.output)
        encoded=json.dumps(report,indent=2,allow_nan=False)
        if args.report:
            with open(args.report,'w',encoding='utf-8') as f: f.write(encoded+'\n')
    except (OSError,ValueError,TypeError,KeyError) as exc: p.error(str(exc))
    print(encoded)


if __name__=='__main__': main()
