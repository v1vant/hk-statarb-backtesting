"""Build a trade ledger from this framework's daily pair backtest output."""
from __future__ import annotations
import argparse
import csv
import json
import math
from datetime import date
from pathlib import Path

FIELDS=('entry_date','end_date','status','direction','fold','x','y',
        'entry_x_price','entry_y_price','end_x_price','end_y_price',
        'entry_qx','entry_qy','holding_bars','entry_equity','end_equity',
        'turnover','fees','tax','execution_cost','impact_cost','borrow','dividends','dividend_withholding','dividend_withholding_x','dividend_withholding_y','price_pnl','net_pnl','return_on_equity','exit_reason')
REQUIRED={'date','x_price','y_price','x_fill','y_fill','equity_before_trade','equity','qx','qy','state','turnover','fees','borrow','dividend','exit_reason'}


def _number(row,field,allow_blank=False):
    value=row.get(field)
    if allow_blank and (value is None or value==''): return None
    try: result=float(value)
    except (TypeError,ValueError): raise ValueError(f'invalid {field} on {row.get("date")}') from None
    if not math.isfinite(result): raise ValueError(f'non-finite {field} on {row.get("date")}')
    return result


def trade_ledger(rows):
    """Return independent round trips and any marked-open trade.

    Entry equity is recorded before entry fees; net P&L includes fees,
    borrow and dividends. No same-bar reversal, external cash flows, or
    overlapping trades are supported by the underlying engine.
    """
    if not rows: raise ValueError('daily result is empty')
    ledger=[]
    current=None
    previous_date=''
    for index,row in enumerate(rows):
        if not REQUIRED.issubset(row):
            raise ValueError('daily result missing required fields; rerun the backtest with the current version')
        day=row['date']
        try:
            if date.fromisoformat(day).isoformat()!=day: raise ValueError
        except (TypeError,ValueError):
            raise ValueError('daily result dates must be ISO YYYY-MM-DD') from None
        if day <= previous_date: raise ValueError('daily result dates must be strictly increasing')
        previous_date=day
        state=_number(row,'state'); qx=_number(row,'qx'); qy=_number(row,'qy')
        if state not in (-1,0,1): raise ValueError(f'invalid state on {day}')
        equity=_number(row,'equity')
        turnover=_number(row,'turnover'); fees=_number(row,'fees'); borrow=_number(row,'borrow'); dividend=_number(row,'dividend')
        components={name:_number(row,name,allow_blank=True) for name in ('tax','execution_cost','impact_cost','dividend_withholding','dividend_withholding_x','dividend_withholding_y')}
        if any(value is not None and value<0 for value in components.values()):
            raise ValueError(f'invalid cost component on {day}')
        if equity <= 0 or min(turnover,fees,borrow) < 0:
            raise ValueError(f'invalid equity or costs on {day}')
        if (state==0 and (qx != 0 or qy != 0)) or (state!=0 and qx==0 and qy==0):
            raise ValueError(f'positions inconsistent with state on {day}')
        fold=str(row.get('fold') or '')
        x=str(row.get('x') or ''); y=str(row.get('y') or '')
        if current and (fold,x,y)!=(current['fold'],current['x'],current['y']):
            raise ValueError(f'pair or fold changed with a position open on {day}')
        if current and state and state!=current['direction']:
            raise ValueError(f'direct position reversal on {day}')
        if current is None and state==0 and (turnover or fees or borrow or dividend):
            raise ValueError(f'nonzero activity while flat on {day}')
        if current is None and state:
            if turnover <= 0: raise ValueError(f'entry missing turnover on {day}')
            xp=_number(row,'x_fill'); yp=_number(row,'y_fill')
            if xp<=0 or yp<=0: raise ValueError(f'invalid entry prices on {day}')
            entry_equity=_number(row,'equity_before_trade')
            if entry_equity<=0: raise ValueError(f'invalid entry equity on {day}')
            current={'entry_date':day,'entry_index':index,'direction':int(state),'fold':fold,'x':x,'y':y,
                     'entry_x_price':xp,'entry_y_price':yp,'entry_qx':qx,'entry_qy':qy,
                     'entry_equity':entry_equity,'turnover':0.0,'fees':0.0,'tax':0.0,'execution_cost':0.0,
                     'impact_cost':0.0,'borrow':0.0,'dividends':0.0,'dividend_withholding':0.0,'dividend_withholding_x':0.0,'dividend_withholding_y':0.0}
        if current is not None:
            current['turnover']+=turnover
            current['fees']+=fees
            for name,value in components.items():
                current[name]=current[name]+value if current[name] is not None and value is not None else None
            current['borrow']+=borrow
            current['dividends']+=dividend
            if state==0 or index==len(rows)-1:
                if state==0 and turnover <= 0: raise ValueError(f'exit missing turnover on {day}')
                xp=_number(row,'x_fill' if state==0 else 'x_price')
                yp=_number(row,'y_fill' if state==0 else 'y_price')
                if xp<=0 or yp<=0: raise ValueError(f'invalid end prices on {day}')
                net=equity-current['entry_equity']
                ledger.append({'entry_date':current['entry_date'],'end_date':day,
                    'status':'closed' if state==0 else 'open', 'direction':current['direction'],
                    'fold':fold,'x':x,'y':y,'entry_x_price':current['entry_x_price'],
                    'entry_y_price':current['entry_y_price'],'end_x_price':xp,'end_y_price':yp,
                    'entry_qx':current['entry_qx'],'entry_qy':current['entry_qy'],
                    'holding_bars':index-current['entry_index'],'entry_equity':current['entry_equity'],
                    'end_equity':equity,'turnover':current['turnover'],'fees':current['fees'],
                    'tax':current['tax'],'execution_cost':current['execution_cost'],'impact_cost':current['impact_cost'],
                    'borrow':current['borrow'],'dividends':current['dividends'],'dividend_withholding':current['dividend_withholding'],
                    'dividend_withholding_x':current['dividend_withholding_x'],'dividend_withholding_y':current['dividend_withholding_y'],
                    'price_pnl':net+current['fees']+current['borrow']-current['dividends'],
                    'net_pnl':net,'return_on_equity':net/current['entry_equity'],
                    'exit_reason':row.get('exit_reason','') if state==0 else ''})
                current=None
    return ledger


def summarize(ledger):
    closed=[trade for trade in ledger if trade['status']=='closed']
    pnl=[trade['net_pnl'] for trade in closed]
    gains=sum(value for value in pnl if value>0)
    losses=-sum(value for value in pnl if value<0)
    def total_component(name):
        values=[trade.get(name) for trade in closed]
        return sum(values) if all(value is not None for value in values) else None
    return {'closed_trades':len(closed),'open_trades':sum(t['status']=='open' for t in ledger),
            'win_rate':sum(value>0 for value in pnl)/len(pnl) if pnl else None,
            'average_closed_pnl':sum(pnl)/len(pnl) if pnl else None,
            'profit_factor':gains/losses if losses else None,
            'closed_tax':total_component('tax'),'closed_execution_cost':total_component('execution_cost'),
            'closed_impact_cost':total_component('impact_cost'),'closed_dividend_withholding':total_component('dividend_withholding'),
            'closed_dividend_withholding_x':total_component('dividend_withholding_x'),
            'closed_dividend_withholding_y':total_component('dividend_withholding_y'),
            'closed_net_pnl':sum(pnl),'open_marked_pnl':sum(t['net_pnl'] for t in ledger if t['status']=='open')}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--csv',required=True,help='daily output from pair or universe backtest')
    parser.add_argument('--output',default='trades.csv')
    args=parser.parse_args()
    try:
        if Path(args.csv).resolve()==Path(args.output).resolve():
            raise ValueError('output must differ from input file')
        with open(args.csv,newline='',encoding='utf-8-sig') as f:
            rows=list(csv.DictReader(f))
        ledger=trade_ledger(rows)
        with open(args.output,'w',newline='',encoding='utf-8') as f:
            writer=csv.DictWriter(f,fieldnames=FIELDS)
            writer.writeheader(); writer.writerows(ledger)
    except (OSError,ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps({'summary':summarize(ledger),'output':args.output},indent=2,allow_nan=False))

if __name__=='__main__': main()
