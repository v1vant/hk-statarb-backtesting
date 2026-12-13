"""Read-only quality checks for wide price data; never modifies or fills prices."""
from __future__ import annotations
import argparse
import csv
import json
import math
from datetime import date
from pathlib import Path
from .bootstrap import file_hash
from .core import Bar, validate
from .metadata import SymbolDay, read_metadata
from .screen import read_universe


def read_sessions(path):
    """Read a user-supplied list of expected ISO trading dates."""
    days=[]
    with open(path,newline='',encoding='utf-8-sig') as f:
        reader=csv.DictReader(f)
        if 'date' not in (reader.fieldnames or []): raise ValueError('calendar CSV requires date column')
        for row in reader:
            day=row['date']
            try:
                if date.fromisoformat(day).isoformat()!=day: raise ValueError
            except (TypeError,ValueError): raise ValueError('calendar dates must be ISO YYYY-MM-DD') from None
            if days and day<=days[-1]: raise ValueError('calendar dates must be strictly increasing')
            days.append(day)
    if not days: raise ValueError('calendar is empty')
    return days


def audit(names, observations, *, metadata=None, expected_sessions=None, stale_bars=5, return_threshold=.25, pair=None):
    """Report missing and stale prices, zero volumes, price jumps and session mismatches.

    Returns compare consecutive *observed rows*, never bridge a missing cell,
    and use provided split/dividend factors if metadata is present.
    """
    if len(names)<2 or len(set(names))!=len(names) or any(not name for name in names):
        raise ValueError('at least two unique names required')
    if type(stale_bars) is not int or stale_bars<2:
        raise ValueError('stale_bars must be an integer of at least two')
    if not math.isfinite(return_threshold) or return_threshold<=0:
        raise ValueError('return_threshold must be finite and positive')
    if any(len(values)!=len(names) for _,values in observations):
        raise ValueError('each date must have one price per name')
    validate([Bar(day,1,1) for day,_ in observations])
    for day,values in observations:
        for name,value in zip(names,values):
            if value is None: continue
            try: valid=math.isfinite(value) and value>0
            except TypeError: valid=False
            if not valid: raise ValueError(f'invalid price for {name} on {day}')
    if metadata is not None:
        keys={(day,name) for day,_ in observations for name in names}
        if set(metadata)!=keys or any(not isinstance(value,SymbolDay) for value in metadata.values()):
            raise ValueError('metadata must cover every date and symbol exactly once')
    if pair is not None and (len(pair)!=2 or pair[0]==pair[1] or any(name not in names for name in pair)):
        raise ValueError('pair must contain two distinct input symbols')
    dates=[day for day,_ in observations]
    session_index=None
    if expected_sessions is not None:
        previous=''
        for day in expected_sessions:
            try:
                if date.fromisoformat(day).isoformat()!=day or day<=previous: raise ValueError
            except (TypeError,ValueError): raise ValueError('expected sessions must be unique increasing ISO dates') from None
            previous=day
        if not expected_sessions: raise ValueError('expected sessions cannot be empty')
        session_index={day:index for index,day in enumerate(expected_sessions)}
    flags=[]; summary={}
    for idx,name in enumerate(names):
        missing_start=None; missing_len=0; missing_end=None
        stale_start=None; stale_len=0; stale_end=None; previous=None
        valid=0; max_change=None; jumps=0
        zero_start=None; zero_end=None; zero_len=0; zero_count=0; volumes_observed=0
        def flush_missing():
            if missing_len:
                flags.append({'type':'missing_run','symbol':name,'start':missing_start,'end':missing_end,'length':missing_len})
        def flush_stale():
            if stale_len>=stale_bars:
                flags.append({'type':'identical_close_run','symbol':name,'start':stale_start,'end':stale_end,'length':stale_len})
        def flush_zero_volume():
            if zero_len:
                flags.append({'type':'zero_volume_run','symbol':name,'start':zero_start,'end':zero_end,'length':zero_len})
        previous_day=None
        for day,values in observations:
            if previous_day is not None and session_index is not None:
                old=session_index.get(previous_day); new=session_index.get(day)
                if old is None or new is None or new-old != 1:
                    flush_missing(); missing_start=None; missing_len=0; missing_end=None
                    flush_stale(); stale_start=None; stale_len=0; stale_end=None; previous=None
                    flush_zero_volume(); zero_start=None; zero_len=0; zero_end=None
            previous_day=day
            current=values[idx]
            meta=metadata[(day,name)] if metadata is not None else None
            volume=meta.volume if meta is not None else None
            if volume is not None:
                volumes_observed+=1
            if volume == 0:
                zero_count+=1
                if not zero_len: zero_start=day
                zero_len+=1; zero_end=day
                if current is not None and previous is not None and current!=previous:
                    flags.append({'type':'price_change_zero_volume','symbol':name,'date':day,
                                  'previous_close':previous,'close':current,
                                  'split':meta.split,'dividend':meta.dividend})
            else:
                flush_zero_volume(); zero_start=None; zero_len=0; zero_end=None
            if current is None:
                if not missing_len: missing_start=day
                missing_len+=1; missing_end=day
                flush_stale(); stale_start=None; stale_len=0; stale_end=None; previous=None
                continue
            valid+=1
            if missing_len:
                flush_missing(); missing_start=None; missing_len=0; missing_end=None
            if previous is not None:
                meta=metadata[(day,name)] if metadata is not None else None
                split=meta.split if meta else 1.0
                dividend=meta.dividend if meta else 0.0
                change=split*(current+dividend)/previous-1
                if not math.isfinite(change): raise ValueError(f'return overflow for {name} on {day}')
                max_change=abs(change) if max_change is None else max(max_change,abs(change))
                if abs(change)>=return_threshold:
                    flags.append({'type':'large_return','symbol':name,'date':day,'return':change})
                    jumps+=1
            if previous is not None and current==previous:
                stale_len+=1; stale_end=day
            else:
                flush_stale(); stale_start=day; stale_end=day; stale_len=1
            previous=current
        flush_missing(); flush_stale(); flush_zero_volume()
        summary[name]={'observed':valid,'missing':len(observations)-valid,
                       'coverage':valid/len(observations),'large_return_count':jumps,
                       'max_abs_one_bar_return':max_change,
                       'volume_observations':volumes_observed,
                       'zero_volume_bars':zero_count if volumes_observed else None}
    all_missing=[day for day,values in observations if all(value is None for value in values)]
    for day in all_missing: flags.append({'type':'all_prices_missing','date':day})
    missing_sessions=[]; unexpected_sessions=[]
    if expected_sessions is not None:
        expected=set(expected_sessions); actual=set(dates)
        missing_sessions=sorted(expected-actual)
        unexpected_sessions=sorted(actual-expected)
        flags.extend({'type':'missing_session','date':day} for day in missing_sessions)
        flags.extend({'type':'unexpected_session','date':day} for day in unexpected_sessions)
    overlap=None
    if pair:
        x,y=(names.index(name) for name in pair)
        count=sum(values[x] is not None and values[y] is not None for _,values in observations)
        overlap={'symbols':list(pair),'observations':count,'fraction':count/len(observations)}
    flags.sort(key=lambda item:(item.get('date',item.get('start','')),item['type'],item.get('symbol','')))
    return {'start':dates[0],'end':dates[-1],'observations':len(dates),'symbols':summary,
            'pair_overlap':overlap,'expected_session_count':len(expected_sessions) if expected_sessions is not None else None,
            'missing_sessions':missing_sessions,'unexpected_sessions':unexpected_sessions,
            'stale_bars':stale_bars,'return_threshold':return_threshold,
            'uses_action_metadata':metadata is not None,'flag_count':len(flags),'flags':flags}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--csv',required=True,help='wide CSV: date and one close column per symbol')
    parser.add_argument('--metadata',help='optional complete symbol/date metadata')
    parser.add_argument('--expected-sessions',help='optional CSV containing expected date column')
    parser.add_argument('--stale-bars',type=int,default=5)
    parser.add_argument('--return-threshold',type=float,default=.25,help='absolute one-bar return threshold, e.g. 0.25')
    parser.add_argument('--pair',nargs=2,metavar=('X','Y'),help='also report overlap for two symbols')
    parser.add_argument('--output',help='optional JSON report; also printed to stdout')
    args=parser.parse_args()
    try:
        inputs=[args.csv]+([args.metadata] if args.metadata else [])+([args.expected_sessions] if args.expected_sessions else [])
        if args.output and Path(args.output).resolve() in [Path(path).resolve() for path in inputs]:
            raise ValueError('output must differ from input files')
        names,observations=read_universe(args.csv,allow_missing=True)
        metadata=read_metadata(args.metadata,names,observations) if args.metadata else None
        calendar=read_sessions(args.expected_sessions) if args.expected_sessions else None
        report=audit(names,observations,metadata=metadata,expected_sessions=calendar,
                     stale_bars=args.stale_bars,return_threshold=args.return_threshold,pair=args.pair)
        report.update(input_sha256=file_hash(args.csv),metadata_sha256=file_hash(args.metadata) if args.metadata else None,
                      expected_sessions_sha256=file_hash(args.expected_sessions) if args.expected_sessions else None)
        encoded=json.dumps(report,indent=2,allow_nan=False)
        if args.output:
            with open(args.output,'w',encoding='utf-8') as f: f.write(encoded+'\n')
    except (OSError,ValueError) as exc:
        parser.error(str(exc))
    print(encoded)

if __name__=='__main__': main()
