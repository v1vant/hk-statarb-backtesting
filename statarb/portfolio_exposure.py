"""Reconcile portfolio sleeves and report marked symbol-level exposure."""
from __future__ import annotations
import argparse
import csv
import json
import math
from collections import defaultdict
from datetime import date
from pathlib import Path
from .bootstrap import file_hash
from .portfolio import SUM_FIELDS


def _number(row,field,positive=False):
    try: value=float(row[field])
    except (KeyError,TypeError,ValueError): raise ValueError(f'invalid {field} on {row.get("date")}') from None
    if not math.isfinite(value) or (positive and value<=0):
        raise ValueError(f'invalid {field} on {row.get("date")}')
    return value


def _date(value):
    try:
        if date.fromisoformat(value).isoformat()!=value: raise ValueError
    except (TypeError,ValueError): raise ValueError('dates must be ISO YYYY-MM-DD') from None
    return value


def _close(a,b):
    return math.isclose(a,b,rel_tol=1e-9,abs_tol=1e-6)



def _flows(row, fields):
    values={field:_number(row,field) for field in fields}
    for field,value in values.items():
        if field!='dividend' and value<0:
            raise ValueError(f'invalid negative {field} on {row.get("date")}')
    return values


def read_groups(path):
    """Read explicit daily group classifications; do not forward-fill."""
    groups={}
    with open(path,newline='',encoding='utf-8-sig') as f:
        reader=csv.DictReader(f); columns=reader.fieldnames or []
        if not {'date','symbol','group'}.issubset(columns) or len(columns)!=len(set(columns)):
            raise ValueError('group metadata requires unique date,symbol,group columns')
        for row in reader:
            if None in row: raise ValueError('extra group metadata fields')
            day=_date(row['date']); symbol=row['symbol']; group=row['group']
            if not symbol or symbol!=symbol.strip() or not group or group!=group.strip():
                raise ValueError(f'invalid group metadata on {day}')
            key=(day,symbol)
            if key in groups: raise ValueError(f'duplicate group metadata for {symbol} on {day}')
            groups[key]=group
    if not groups: raise ValueError('group metadata is empty')
    return groups

def portfolio_exposure(portfolio_path, pair_path, selection_report, gross_limit=1.0, *, groups=None):
    """Reconcile a portfolio CSV, its sleeve rows and the original fold report."""
    if not math.isfinite(gross_limit) or gross_limit<0: raise ValueError('gross_limit must be finite and nonnegative')
    if groups is not None and (not isinstance(groups,dict) or any(not isinstance(key,tuple) or len(key)!=2 or not isinstance(key[0],str) or not isinstance(key[1],str) or not key[1] or key[1]!=key[1].strip() or not isinstance(value,str) or not value or value!=value.strip() for key,value in groups.items())):
        raise ValueError('groups must map date,symbol keys to nonempty group names')
    if groups is not None:
        for day,_ in groups: _date(day)
    folds={}
    if not isinstance(selection_report,dict) or not isinstance(selection_report.get('folds'),list):
        raise ValueError('selection report must contain folds')
    for fold in selection_report['folds']:
        try:
            ident=str(fold['fold']); start=_date(fold['test_start']); end=_date(fold['test_end'])
            pairs=[(str(pair['pair_id']),pair['selected']['x'],pair['selected']['y']) for pair in fold['selected_pairs']]
        except (KeyError,TypeError): raise ValueError('invalid fold selection report') from None
        ids=[pair[0] for pair in pairs]
        if (not ident or ident in folds or start>end or any(not i for i in ids) or len(set(ids))!=len(ids)
                or any(not isinstance(x,str) or not isinstance(y,str) or not x or not y or x==y for _,x,y in pairs)):
            raise ValueError('invalid or duplicate fold selection')
        reserve=fold.get('reserve_cash')
        if reserve is not None and (isinstance(reserve,bool) or not isinstance(reserve,(int,float)) or not math.isfinite(reserve) or reserve<0):
            raise ValueError('invalid fold reserve cash')
        folds[ident]={'start':start,'end':end,'ids':set(ids),'pairs':{i:(x,y) for i,x,y in pairs},'reserve_cash':reserve}
    if not folds: raise ValueError('selection report has no folds')
    portfolios=[]; seen_dates=set(); seen_folds=defaultdict(list)
    flow_fields=[field for field in SUM_FIELDS if field not in ('equity','cash')]
    with open(portfolio_path,newline='',encoding='utf-8-sig') as f:
        reader=csv.DictReader(f); columns=reader.fieldnames or []
        if not {'date','fold','equity','cash','open_pairs'}.issubset(columns) or len(columns)!=len(set(columns)):
            raise ValueError('portfolio CSV requires unique date,fold,equity,cash,open_pairs columns')
        portfolio_flows={field for field in flow_fields if field in columns}
        for row in reader:
            if None in row: raise ValueError('extra portfolio CSV fields')
            day=_date(row['date']); fold=row['fold']
            if portfolios and day<=portfolios[-1]['date']: raise ValueError('portfolio dates must be strictly increasing')
            if fold not in folds or not folds[fold]['start']<=day<=folds[fold]['end']:
                raise ValueError(f'portfolio date or fold does not match selection report: {day}')
            equity=_number(row,'equity',True); cash=_number(row,'cash'); open_pairs=_number(row,'open_pairs')
            if open_pairs<0 or not open_pairs.is_integer(): raise ValueError(f'invalid open_pairs on {day}')
            reserve=_number(row,'reserve_cash') if 'reserve_cash' in columns else None
            expected_reserve=folds[fold]['reserve_cash']
            if (reserve is None)!=(expected_reserve is None) or (reserve is not None and (reserve<0 or not _close(reserve,expected_reserve))):
                raise ValueError(f'reserve cash does not match selection report on {day}')
            portfolios.append({'date':day,'fold':fold,'equity':equity,'cash':cash,'reserve_cash':reserve,'open_pairs':int(open_pairs),
                               'flows':_flows(row,portfolio_flows)})
            seen_dates.add(day); seen_folds[fold].append(day)
    if not portfolios: raise ValueError('portfolio CSV is empty')
    if set(seen_folds)!=set(folds) or any((days[0],days[-1])!=(folds[key]['start'],folds[key]['end']) for key,days in seen_folds.items()):
        raise ValueError('portfolio fold dates do not match selection report')
    by_date=defaultdict(dict); pair_identity={}
    with open(pair_path,newline='',encoding='utf-8-sig') as f:
        reader=csv.DictReader(f); columns=reader.fieldnames or []
        required={'date','fold','pair_id','x','y','qx','qy','x_price','y_price','cash','equity','state'}
        if not required.issubset(columns) or len(columns)!=len(set(columns)):
            raise ValueError('pair daily CSV is missing required unique columns')
        pair_flows={field for field in flow_fields if field in columns}
        if pair_flows!=portfolio_flows:
            raise ValueError('portfolio and sleeve flow columns must match')
        for row in reader:
            if None in row: raise ValueError('extra pair daily CSV fields')
            day=_date(row['date']); fold=row['fold']; ident=row['pair_id']; x=row['x']; y=row['y']
            if day not in seen_dates or fold not in folds or ident not in folds[fold]['ids'] or folds[fold]['pairs'][ident]!=(x,y):
                raise ValueError(f'invalid pair identity on {day}')
            identity=(fold,x,y)
            if ident in pair_identity and pair_identity[ident]!=identity:
                raise ValueError(f'pair identity changed for {ident}')
            pair_identity[ident]=identity
            if ident in by_date[day]: raise ValueError(f'duplicate pair row on {day}')
            qx=_number(row,'qx'); qy=_number(row,'qy'); xp=_number(row,'x_price',True); yp=_number(row,'y_price',True)
            cash=_number(row,'cash'); equity=_number(row,'equity',True); state=_number(row,'state')
            if state not in (-1,0,1) or (state==0 and (qx or qy)) or (state!=0 and qx==0 and qy==0):
                raise ValueError(f'position inconsistent with state on {day}')
            nx=qx*xp; ny=qy*yp
            if not all(math.isfinite(v) for v in (nx,ny)) or not _close(equity,cash+nx+ny):
                raise ValueError(f'sleeve equity does not reconcile on {day}')
            by_date[day][ident]={'fold':fold,'x':x,'y':y,'nx':nx,'ny':ny,'cash':cash,'equity':equity,'state':state,
                                 'flows':_flows(row,pair_flows)}
    daily=[]
    for portfolio in portfolios:
        day=portfolio['date']; fold=portfolio['fold']; parts=by_date[day]
        if set(parts)!=folds[fold]['ids'] or any(part['fold']!=fold for part in parts.values()):
            raise ValueError(f'missing or mismatched sleeve rows on {day}')
        reserve=portfolio['reserve_cash'] if portfolio['reserve_cash'] is not None else 0.0
        if parts:
            if not _close(sum(part['equity'] for part in parts.values())+reserve,portfolio['equity']) or not _close(sum(part['cash'] for part in parts.values())+reserve,portfolio['cash']):
                raise ValueError(f'portfolio and sleeve values do not reconcile on {day}')
        elif not _close(portfolio['equity'],portfolio['cash']) or (portfolio['reserve_cash'] is not None and not _close(portfolio['cash'],reserve)):
            raise ValueError(f'cash-only portfolio does not reconcile on {day}')
        for field in portfolio_flows:
            try: total=math.fsum(part['flows'][field] for part in parts.values())
            except OverflowError: raise ValueError(f'portfolio {field} overflow on {day}') from None
            if not _close(total,portfolio['flows'][field]):
                raise ValueError(f'portfolio and sleeve {field} do not reconcile on {day}')
        if sum(part['state']!=0 for part in parts.values())!=portfolio['open_pairs']:
            raise ValueError(f'open pair count does not reconcile on {day}')
        notionals={}; used=set()
        for part in parts.values():
            symbols={part['x'],part['y']}
            if not used.isdisjoint(symbols): raise ValueError(f'overlapping sleeve symbols on {day}')
            used.update(symbols)
            for symbol,notional in ((part['x'],part['nx']),(part['y'],part['ny'])):
                notionals[symbol]=notional
        gross=sum(abs(value) for value in notionals.values())/portfolio['equity']
        net=sum(notionals.values())/portfolio['equity']
        largest=max((abs(value) for value in notionals.values()),default=0.0)/portfolio['equity']
        if not all(math.isfinite(v) for v in (gross,net,largest)):
            raise ValueError(f'exposure overflow on {day}')
        entry={'date':day,'fold':fold,'equity':portfolio['equity'],'reserve_cash':portfolio['reserve_cash'],'open_pairs':portfolio['open_pairs'],
               'gross_exposure':gross,'net_exposure':net,'largest_symbol_exposure':largest,
               'gross_limit_exceeded':gross>gross_limit,'symbol_notionals':notionals}
        if groups is not None:
            grouped=defaultdict(list)
            for symbol,value in notionals.items():
                if (day,symbol) not in groups: raise ValueError(f'missing group for {symbol} on {day}')
                grouped[groups[(day,symbol)]].append(value)
            breakdown={}
            for group,values in sorted(grouped.items()):
                try:
                    long_value=math.fsum(max(value,0) for value in values)
                    short_value=math.fsum(max(-value,0) for value in values)
                except OverflowError:
                    raise ValueError(f'group exposure overflow on {day}') from None
                breakdown[group]={'long':long_value/portfolio['equity'],'short':short_value/portfolio['equity'],
                                  'gross':(long_value+short_value)/portfolio['equity'],
                                  'net':(long_value-short_value)/portfolio['equity']}
                if not all(math.isfinite(v) for v in breakdown[group].values()):
                    raise ValueError(f'group exposure overflow on {day}')
            entry['group_exposures']=breakdown
        daily.append(entry)
    result={'start':daily[0]['date'],'end':daily[-1]['date'],'bars':len(daily),'gross_limit':gross_limit,
            'reconciled_flow_fields':[field for field in flow_fields if field in portfolio_flows],
            'maximum_gross_exposure':max(row['gross_exposure'] for row in daily),
            'maximum_absolute_net_exposure':max(abs(row['net_exposure']) for row in daily),
            'maximum_symbol_exposure':max(row['largest_symbol_exposure'] for row in daily),
            'bars_above_gross_limit':sum(row['gross_limit_exceeded'] for row in daily),'daily':daily}
    if groups is not None:
        result['maximum_group_gross_exposure']=max((item['gross'] for row in daily for item in row['group_exposures'].values()),default=0.0)
        result['maximum_absolute_group_net_exposure']=max((abs(item['net']) for row in daily for item in row['group_exposures'].values()),default=0.0)
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--portfolio',required=True,help='portfolio daily CSV')
    parser.add_argument('--pair-daily',required=True,help='portfolio pair sleeve daily CSV')
    parser.add_argument('--selection-report',required=True,help='portfolio fold JSON report')
    parser.add_argument('--gross-limit',type=float,default=1.)
    parser.add_argument('--group-metadata',help='daily date,symbol,group CSV, without forward filling')
    parser.add_argument('--output',required=True)
    args=parser.parse_args()
    try:
        inputs=[Path(path).resolve() for path in (args.portfolio,args.pair_daily,args.selection_report,args.group_metadata) if path]
        if Path(args.output).resolve() in inputs: raise ValueError('output must differ from input files')
        with open(args.selection_report,encoding='utf-8') as f: selection=json.load(f)
        groups=read_groups(args.group_metadata) if args.group_metadata else None
        result=portfolio_exposure(args.portfolio,args.pair_daily,selection,args.gross_limit,groups=groups)
        result.update(portfolio_sha256=file_hash(args.portfolio),pair_daily_sha256=file_hash(args.pair_daily),
                      selection_report_sha256=file_hash(args.selection_report),
                      group_metadata_sha256=file_hash(args.group_metadata) if args.group_metadata else None)
        with open(args.output,'w',encoding='utf-8') as f: json.dump(result,f,indent=2,allow_nan=False); f.write('\n')
    except (OSError,ValueError,TypeError) as exc: parser.error(str(exc))
    print(json.dumps({k:v for k,v in result.items() if k!='daily'},indent=2))


if __name__=='__main__': main()
