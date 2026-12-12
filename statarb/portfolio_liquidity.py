"""Prior-volume diagnostics for all sleeves in a multi-pair portfolio."""
from __future__ import annotations
import argparse
import csv
import json
import math
from collections import defaultdict
from pathlib import Path
from .bootstrap import file_hash
from .liquidity import liquidity_report_rows, read_symbol_volumes
from .portfolio_exposure import portfolio_exposure


def portfolio_liquidity(portfolio_path, pair_path, selection_report, volume_path, threshold=.05, max_age_days=7):
    """Reconcile portfolio records, then evaluate each independent sleeve."""
    if not math.isfinite(threshold) or threshold<0: raise ValueError('threshold must be finite and nonnegative')
    if type(max_age_days) is not int or max_age_days<1: raise ValueError('max_age_days must be a positive integer')
    checked=portfolio_exposure(portfolio_path,pair_path,selection_report)
    dates,volumes=read_symbol_volumes(volume_path)
    sleeves=defaultdict(list)
    with open(pair_path,newline='',encoding='utf-8-sig') as stream:
        reader=csv.DictReader(stream); columns=reader.fieldnames or []
        required={'date','fold','pair_id','x','y','qx','qy','x_split','y_split'}
        if not required.issubset(columns) or len(columns)!=len(set(columns)):
            raise ValueError('pair daily CSV lacks required unique liquidity columns')
        for row in reader: sleeves[row['pair_id']].append(row)
    events=[]; summaries=[]
    for pair_id,rows in sleeves.items():
        rows.sort(key=lambda row:row['date'])
        report=liquidity_report_rows(rows,columns,dates,volumes,threshold,max_age_days,symbol_volumes=True)
        summaries.append({'pair_id':pair_id,'fold':rows[0]['fold'],'x':rows[0]['x'],'y':rows[0]['y'],
                          'order_legs':report['order_legs'],'above_threshold':report['above_threshold'],
                          'unassessed':report['unassessed']})
        events.extend({**event,'pair_id':pair_id,'fold':rows[0]['fold']} for event in report['events'])
    events.sort(key=lambda row:(row['date'],row['pair_id'],row['leg']))
    return {'start':checked['start'],'end':checked['end'],'bars':checked['bars'],
            'threshold':threshold,'max_age_days':max_age_days,'sleeves':summaries,
            'order_legs':len(events),'above_threshold':sum(e['above_threshold'] is True for e in events),
            'unassessed':sum(e['status']!='ok' for e in events),'events':events}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--portfolio',required=True,help='portfolio daily CSV')
    parser.add_argument('--pair-daily',required=True,help='pair sleeve daily CSV')
    parser.add_argument('--selection-report',required=True,help='portfolio fold JSON report')
    parser.add_argument('--symbol-volumes',required=True,help='wide date,symbol volume CSV')
    parser.add_argument('--threshold',type=float,default=.05)
    parser.add_argument('--max-age-days',type=int,default=7)
    parser.add_argument('--output',required=True)
    args=parser.parse_args()
    try:
        inputs=[Path(path).resolve() for path in (args.portfolio,args.pair_daily,args.selection_report,args.symbol_volumes)]
        if Path(args.output).resolve() in inputs: raise ValueError('output must differ from input files')
        with open(args.selection_report,encoding='utf-8') as f: selection=json.load(f)
        result=portfolio_liquidity(args.portfolio,args.pair_daily,selection,args.symbol_volumes,args.threshold,args.max_age_days)
        result.update(portfolio_sha256=file_hash(args.portfolio),pair_daily_sha256=file_hash(args.pair_daily),
                      selection_report_sha256=file_hash(args.selection_report),volume_sha256=file_hash(args.symbol_volumes))
        with open(args.output,'w',encoding='utf-8') as f: json.dump(result,f,indent=2,allow_nan=False); f.write('\n')
    except (OSError,ValueError,TypeError) as exc: parser.error(str(exc))
    print(json.dumps({k:v for k,v in result.items() if k not in ('events','sleeves')},indent=2))


if __name__=='__main__': main()
