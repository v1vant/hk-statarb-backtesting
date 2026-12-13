"""Reconcile pair-sleeve P&L contributions across portfolio folds."""
from __future__ import annotations
import argparse
import csv
import json
import math
from collections import defaultdict
from pathlib import Path
from .bootstrap import file_hash
from .portfolio_exposure import portfolio_exposure
from .trades import trade_ledger


def _amount(value, name, *, positive=False):
    if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or (positive and value<=0):
        raise ValueError(f'invalid {name}')
    return float(value)


def _close(a,b):
    return math.isclose(a,b,rel_tol=1e-9,abs_tol=1e-6)



def summarize_pairs(records, initial_equity):
    """Aggregate the same ordered pair's sleeve outcomes across folds."""
    by_pair=defaultdict(list)
    for record in records: by_pair[(record['x'],record['y'])].append(record)
    summaries=[]
    for (x,y),items in by_pair.items():
        pnl=math.fsum(item['net_pnl'] for item in items)
        def component(field):
            values=[item[field] for item in items]
            return math.fsum(values) if all(value is not None for value in values) else None
        summaries.append({'x':x,'y':y,'selections':len(items),
                          'first_test_date':min(item['start'] for item in items),
                          'last_test_date':max(item['end'] for item in items),
                          'traded_sleeves':sum(item['closed_trades']>0 for item in items),
                          'closed_trades':sum(item['closed_trades'] for item in items),
                          'positive_sleeves':sum(item['net_pnl']>0 for item in items),
                          'negative_sleeves':sum(item['net_pnl']<0 for item in items),
                          'net_pnl':pnl,'contribution_to_initial_equity':pnl/initial_equity,
                          'fees':component('fees'),'borrow':component('borrow'),
                          'dividends':component('dividends'),'dividend_withholding':component('dividend_withholding')})
    return sorted(summaries,key=lambda item:(-item['net_pnl'],item['x'],item['y']))

def portfolio_attribution(portfolio_path, pair_path, selection_report):
    """Attribute dollar P&L to isolated flat-at-boundary sleeves and reconcile."""
    checked=portfolio_exposure(portfolio_path,pair_path,selection_report)
    daily_by_fold=defaultdict(list)
    for row in checked['daily']: daily_by_fold[str(row['fold'])].append(row)
    pair_rows=defaultdict(list)
    with open(pair_path,newline='',encoding='utf-8-sig') as f:
        reader=csv.DictReader(f); columns=reader.fieldnames or []
        for row in reader: pair_rows[row['pair_id']].append(row)
    ordered=sorted(selection_report['folds'],key=lambda item:item['test_start'])
    initial=None; previous_end=None; records=[]; fold_records=[]
    for fold in ordered:
        fold_id=str(fold['fold'])
        try:
            capital=_amount(fold['initial_cash'],f'fold {fold_id} initial cash',positive=True)
            reserve=_amount(fold['reserve_cash'],f'fold {fold_id} reserve cash')
        except KeyError: raise ValueError(f'fold {fold_id} requires initial_cash and reserve_cash') from None
        if reserve<0: raise ValueError(f'invalid fold {fold_id} reserve cash')
        if initial is None: initial=capital
        if previous_end is not None and not _close(capital,previous_end):
            raise ValueError(f'fold {fold_id} capital does not match previous ending equity')
        parts=[]; allocated=[]
        for pair in fold['selected_pairs']:
            pair_id=str(pair['pair_id'])
            try: allocation=_amount(pair['initial_cash'],f'{pair_id} initial cash',positive=True)
            except KeyError: raise ValueError(f'pair {pair_id} requires initial_cash') from None
            allocated.append(allocation)
            rows=sorted(pair_rows[pair_id],key=lambda row:row['date'])
            if not rows: raise ValueError(f'pair {pair_id} has no daily rows')
            ledger=trade_ledger(rows)
            if float(rows[-1]['state'])!=0 or any(t['status']!='closed' for t in ledger):
                raise ValueError(f'pair {pair_id} must be flat at fold end')
            end=float(rows[-1]['equity']); pnl=end-allocation
            if not _close(math.fsum(t['net_pnl'] for t in ledger),pnl):
                raise ValueError(f'pair {pair_id} ledger P&L does not reconcile')
            def total(field):
                if field not in columns: return None
                values=[float(row[field]) for row in rows]
                if not all(math.isfinite(value) for value in values): raise ValueError(f'invalid {field} for {pair_id}')
                return math.fsum(values)
            part={'fold':fold_id,'pair_id':pair_id,'x':pair['selected']['x'],'y':pair['selected']['y'],
                  'start':fold['test_start'],'end':fold['test_end'],'initial_cash':allocation,
                  'ending_equity':end,'net_pnl':pnl,'return_on_allocated':pnl/allocation,
                  'contribution_to_initial_equity':pnl/initial,'contribution_to_fold_equity':pnl/capital,
                  'closed_trades':len(ledger),'fees':total('fees'),'borrow':total('borrow'),
                  'dividends':total('dividend'),'dividend_withholding':total('dividend_withholding')}
            parts.append(part); records.append(part)
        if not _close(math.fsum(allocated)+reserve,capital):
            raise ValueError(f'fold {fold_id} sleeve allocations and reserve do not reconcile')
        end=daily_by_fold[fold_id][-1]['equity']; fold_pnl=end-capital
        if not _close(math.fsum(part['net_pnl'] for part in parts),fold_pnl):
            raise ValueError(f'fold {fold_id} sleeve P&L does not reconcile')
        fold_records.append({'fold':fold_id,'start':fold['test_start'],'end':fold['test_end'],
                             'initial_cash':capital,'reserve_cash':reserve,'ending_equity':end,
                             'net_pnl':fold_pnl,'contribution_to_initial_equity':fold_pnl/initial,
                             'sleeves':len(parts)})
        previous_end=end
    total=previous_end-initial
    if not _close(math.fsum(part['net_pnl'] for part in records),total):
        raise ValueError('sleeve P&L does not reconcile across folds')
    return {'start':checked['start'],'end':checked['end'],'initial_equity':initial,'ending_equity':previous_end,
            'net_pnl':total,'total_return':total/initial,'folds':fold_records,'sleeves':records,
            'pair_summary':summarize_pairs(records,initial)}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--portfolio',required=True,help='portfolio daily CSV')
    p.add_argument('--pair-daily',required=True,help='pair-sleeve daily CSV')
    p.add_argument('--selection-report',required=True,help='portfolio fold JSON report')
    p.add_argument('--output',required=True,help='JSON attribution report')
    p.add_argument('--sleeves',help='optional per-sleeve CSV')
    p.add_argument('--pair-summary',help='optional aggregate ordered-pair CSV')
    args=p.parse_args()
    try:
        inputs=[Path(path).resolve() for path in (args.portfolio,args.pair_daily,args.selection_report)]
        outputs=[Path(path).resolve() for path in (args.output,args.sleeves,args.pair_summary) if path]
        if len(outputs)!=len(set(outputs)) or any(path in inputs for path in outputs):
            raise ValueError('outputs must be distinct from one another and inputs')
        with open(args.selection_report,encoding='utf-8') as f: selection=json.load(f)
        report=portfolio_attribution(args.portfolio,args.pair_daily,selection)
        report.update(portfolio_sha256=file_hash(args.portfolio),pair_daily_sha256=file_hash(args.pair_daily),
                      selection_report_sha256=file_hash(args.selection_report))
        encoded=json.dumps(report,indent=2,allow_nan=False)
        if args.sleeves:
            fields=['fold','pair_id','x','y','start','end','initial_cash','ending_equity','net_pnl',
                    'return_on_allocated','contribution_to_initial_equity','contribution_to_fold_equity',
                    'closed_trades','fees','borrow','dividends','dividend_withholding']
            with open(args.sleeves,'w',newline='',encoding='utf-8') as f:
                writer=csv.DictWriter(f,fieldnames=fields); writer.writeheader(); writer.writerows(report['sleeves'])
        if args.pair_summary:
            fields=['x','y','selections','first_test_date','last_test_date','traded_sleeves','closed_trades',
                    'positive_sleeves','negative_sleeves','net_pnl','contribution_to_initial_equity',
                    'fees','borrow','dividends','dividend_withholding']
            with open(args.pair_summary,'w',newline='',encoding='utf-8') as f:
                writer=csv.DictWriter(f,fieldnames=fields); writer.writeheader(); writer.writerows(report['pair_summary'])
        with open(args.output,'w',encoding='utf-8') as f: f.write(encoded+'\n')
    except (OSError,ValueError,TypeError,KeyError,ArithmeticError) as exc: p.error(str(exc))
    print(json.dumps({key:value for key,value in report.items() if key not in ('folds','sleeves','pair_summary')},indent=2))


if __name__=='__main__': main()
