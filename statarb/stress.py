"""Apply declared instantaneous price shocks to marked portfolio exposures."""
from __future__ import annotations
import argparse
import csv
import json
import math
from datetime import date
from pathlib import Path
from .bootstrap import file_hash


def read_scenarios(path, *, shock_unit='symbol'):
    """Read scenario,symbol-or-group,shock; no implicit zero shocks."""
    if shock_unit not in ('symbol','group'): raise ValueError('shock_unit must be symbol or group')
    scenarios={}
    with open(path,newline='',encoding='utf-8-sig') as f:
        reader=csv.DictReader(f); columns=reader.fieldnames or []
        if not {'scenario',shock_unit,'shock'}.issubset(columns) or len(columns)!=len(set(columns)):
            raise ValueError(f'scenario CSV requires unique scenario,{shock_unit},shock columns')
        for row in reader:
            if None in row: raise ValueError('extra scenario CSV fields')
            scenario=row['scenario']; symbol=row[shock_unit]
            if not scenario or scenario!=scenario.strip() or not symbol or symbol!=symbol.strip():
                raise ValueError(f'scenario and {shock_unit} names must be nonempty without surrounding whitespace')
            try: shock=float(row['shock'])
            except (TypeError,ValueError): raise ValueError(f'invalid shock for {symbol}') from None
            if not math.isfinite(shock) or shock < -1:
                raise ValueError('shocks must be finite and at least -1')
            entries=scenarios.setdefault(scenario,{})
            if symbol in entries: raise ValueError(f'duplicate shock for {symbol} in {scenario}')
            entries[symbol]=shock
    if not scenarios or len(scenarios)>100: raise ValueError('provide between 1 and 100 scenarios')
    return scenarios


def stress(exposure, scenarios, *, shock_unit='symbol'):
    """Return independent instantaneous shocks to each marked close snapshot."""
    if shock_unit not in ('symbol','group'): raise ValueError('shock_unit must be symbol or group')
    if not isinstance(exposure,dict) or not isinstance(exposure.get('daily'),list) or not exposure['daily']:
        raise ValueError('exposure report requires nonempty daily rows')
    if not isinstance(scenarios,dict) or not 1<=len(scenarios)<=100:
        raise ValueError('provide between 1 and 100 scenarios')
    checked=[]; entities=set(); previous=''
    for row in exposure['daily']:
        if not isinstance(row,dict): raise ValueError('invalid exposure row')
        day=row.get('date')
        try:
            if date.fromisoformat(day).isoformat()!=day or day<=previous: raise ValueError
        except (TypeError,ValueError): raise ValueError('exposure dates must be strictly increasing ISO dates') from None
        previous=day; equity=row.get('equity'); notionals=row.get('symbol_notionals')
        if isinstance(equity,bool) or not isinstance(equity,(int,float)) or not math.isfinite(equity) or equity<=0:
            raise ValueError(f'invalid equity on {day}')
        if not isinstance(notionals,dict) or any(not isinstance(name,str) or not name or name!=name.strip() or
                isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value)
                for name,value in notionals.items()):
            raise ValueError(f'invalid symbol notionals on {day}')
        try:
            gross=math.fsum(abs(value) for value in notionals.values())/equity
            net=math.fsum(notionals.values())/equity
        except OverflowError: raise ValueError(f'notional overflow on {day}') from None
        for field,value in (('gross_exposure',gross),('net_exposure',net)):
            reported=row.get(field)
            if isinstance(reported,bool) or not isinstance(reported,(int,float)) or not math.isfinite(reported) or not math.isclose(reported,value,rel_tol=1e-9,abs_tol=1e-9):
                raise ValueError(f'{field} does not reconcile on {day}')
        if shock_unit=='group':
            breakdown=row.get('group_exposures')
            if not isinstance(breakdown,dict): raise ValueError(f'group exposures required on {day}')
            group_notionals={}; gross_parts=[]; net_parts=[]
            for group,item in breakdown.items():
                if not isinstance(group,str) or not group or group!=group.strip() or not isinstance(item,dict):
                    raise ValueError(f'invalid group exposure on {day}')
                values=[item.get(field) for field in ('long','short','gross','net')]
                if any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) for v in values):
                    raise ValueError(f'invalid group exposure on {day}')
                long,short,group_gross,group_net=values
                if min(long,short,group_gross)<0 or not math.isclose(group_gross,long+short,rel_tol=1e-9,abs_tol=1e-9) or not math.isclose(group_net,long-short,rel_tol=1e-9,abs_tol=1e-9):
                    raise ValueError(f'group exposure components do not reconcile on {day}')
                group_notionals[group]=group_net*equity
                gross_parts.append(group_gross); net_parts.append(group_net)
            try:
                group_gross=math.fsum(gross_parts); group_net=math.fsum(net_parts)
            except OverflowError: raise ValueError(f'group exposure overflow on {day}') from None
            if (not math.isclose(group_gross,gross,rel_tol=1e-9,abs_tol=1e-9) or
                    not math.isclose(group_net,net,rel_tol=1e-9,abs_tol=1e-9) or
                    any(not math.isfinite(value) for value in group_notionals.values())):
                raise ValueError(f'group exposures do not reconcile on {day}')
            notionals=group_notionals
        entities.update(notionals); checked.append((day,equity,notionals))
    result=[]; daily=[]
    for scenario,shocks in scenarios.items():
        if not isinstance(scenario,str) or not scenario or scenario!=scenario.strip() or not isinstance(shocks,dict) or not shocks:
            raise ValueError('scenarios must map names to nonempty shocks')
        if any(not isinstance(name,str) or not name or name!=name.strip() or isinstance(value,bool) or
               not isinstance(value,(int,float)) or not math.isfinite(value) or value < -1 for name,value in shocks.items()):
            raise ValueError(f'invalid shocks in {scenario}')
        missing=entities-set(shocks)
        if missing: raise ValueError(f'missing shocks in {scenario}: {", ".join(sorted(missing))}')
        entries=[]
        for day,equity,notionals in checked:
            try: pnl=math.fsum(value*shocks[name] for name,value in notionals.items())
            except (OverflowError,ValueError): raise ValueError(f'shock P&L overflow in {scenario} on {day}') from None
            shocked=equity+pnl; fraction=pnl/equity
            if not all(math.isfinite(value) for value in (pnl,shocked,fraction)):
                raise ValueError(f'shock P&L overflow in {scenario} on {day}')
            entry={'scenario':scenario,'date':day,'equity':equity,'shock_pnl':pnl,
                   'shock_return':fraction,'stressed_equity':shocked,'nonpositive_equity':shocked<=0}
            entries.append(entry); daily.append(entry)
        worst=min(entries,key=lambda entry:entry['shock_return'])
        result.append({'scenario':scenario,'worst_date':worst['date'],'worst_shock_return':worst['shock_return'],
                       'worst_shock_pnl':worst['shock_pnl'],'nonpositive_equity_bars':sum(e['nonpositive_equity'] for e in entries),
                       ('unused_groups' if shock_unit=='group' else 'unused_symbols'):sorted(set(shocks)-entities),'shocks':shocks})
    return {'start':checked[0][0],'end':checked[-1][0],'bars':len(checked),'shock_unit':shock_unit,'scenarios':result},daily


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--exposure',required=True,help='JSON output from statarb.portfolio_exposure')
    group=p.add_mutually_exclusive_group(required=True)
    group.add_argument('--scenarios',help='scenario,symbol,shock CSV')
    group.add_argument('--group-scenarios',help='scenario,group,shock CSV; requires group exposures')
    p.add_argument('--output',required=True,help='summary JSON')
    p.add_argument('--daily',help='optional scenario/date CSV')
    args=p.parse_args()
    try:
        scenario_path=args.scenarios or args.group_scenarios
        shock_unit='group' if args.group_scenarios else 'symbol'
        inputs=[Path(path).resolve() for path in (args.exposure,scenario_path)]
        outputs=[Path(path).resolve() for path in (args.output,args.daily) if path]
        if len(outputs)!=len(set(outputs)) or any(path in inputs for path in outputs):
            raise ValueError('outputs must be distinct from one another and inputs')
        with open(args.exposure,encoding='utf-8') as f: exposure=json.load(f)
        scenarios=read_scenarios(scenario_path,shock_unit=shock_unit)
        report,rows=stress(exposure,scenarios,shock_unit=shock_unit)
        report.update(exposure_sha256=file_hash(args.exposure),scenarios_sha256=file_hash(scenario_path))
        encoded=json.dumps(report,indent=2,allow_nan=False)
        if args.daily:
            with open(args.daily,'w',newline='',encoding='utf-8') as f:
                writer=csv.DictWriter(f,fieldnames=rows[0]); writer.writeheader(); writer.writerows(rows)
        with open(args.output,'w',encoding='utf-8') as f: f.write(encoded+'\n')
    except (OSError,ValueError,TypeError,ArithmeticError) as exc: p.error(str(exc))
    print(encoded)


if __name__=='__main__': main()
