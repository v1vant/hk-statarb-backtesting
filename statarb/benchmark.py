"""Long-only buy-and-hold benchmark for a fixed pair of raw price series."""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
import math
from datetime import date
from pathlib import Path
from .core import Costs, validate
from .data import read_csv
from .fees import read_schedule


def buy_and_hold(bars, initial_equity, x_weight, costs, *, liquidate=False, dividend_withholding=0.0):
    """Buy at first close, optionally sell at final close, and account for actions."""
    validate(bars)
    if not math.isfinite(initial_equity) or initial_equity<=0:
        raise ValueError('initial equity must be finite and positive')
    if not math.isfinite(x_weight) or not 0<=x_weight<=1:
        raise ValueError('x weight must be between 0 and 1')
    if type(liquidate) is not bool: raise ValueError('liquidate must be a boolean')
    if isinstance(dividend_withholding,bool) or not isinstance(dividend_withholding,(int,float)) or not math.isfinite(dividend_withholding) or not 0<=dividend_withholding<=1:
        raise ValueError('dividend_withholding must be finite and in [0, 1]')
    if costs.impact_bps_at_full_volume:
        raise ValueError('buy-and-hold benchmark does not support volume-dependent impact')
    first=bars[0]
    if (x_weight>0 and not first.x_tradable) or (x_weight<1 and not first.y_tradable):
        raise ValueError(f'benchmark entry execution unavailable on {first.date}')
    costs.validate_date(first.date)
    # Reserve each allocation's proportional entry costs inside its cash budget.
    x_cost=sum(costs.trade_costs(first.date,1,0)[2:])
    y_cost=sum(costs.trade_costs(first.date,0,1)[2:])
    x_notional=initial_equity*x_weight/(1+x_cost)
    y_notional=initial_equity*(1-x_weight)/(1+y_cost)
    qx=x_notional/first.x; qy=y_notional/first.y
    _,_,tax,execution=costs.trade_costs(first.date,x_notional,y_notional)
    fees=tax+execution
    cash=initial_equity-x_notional-y_notional-fees
    rows=[]
    for index,bar in enumerate(bars):
        dividend=withholding=withholding_x=withholding_y=0.0
        rate_x=dividend_withholding if bar.x_dividend_withholding is None else bar.x_dividend_withholding
        rate_y=dividend_withholding if bar.y_dividend_withholding is None else bar.y_dividend_withholding
        if index:
            qx*=bar.x_split; qy*=bar.y_split
            gross=qx*bar.x_dividend+qy*bar.y_dividend
            withholding_x=qx*bar.x_dividend*rate_x; withholding_y=qy*bar.y_dividend*rate_y
            withholding=withholding_x+withholding_y
            dividend=gross-withholding
            cash+=dividend
        daily_fees=fees if index==0 else 0.0
        if liquidate and index==len(bars)-1:
            if (qx and not bar.x_tradable) or (qy and not bar.y_tradable):
                raise ValueError(f'benchmark exit execution unavailable on {bar.date}')
            _,_,exit_tax,exit_execution=costs.trade_costs(bar.date,-qx*bar.x,-qy*bar.y)
            daily_fees=exit_tax+exit_execution
            cash+=qx*bar.x+qy*bar.y-daily_fees
            qx=qy=0.0
        equity=cash+qx*bar.x+qy*bar.y
        if not all(math.isfinite(v) for v in (qx,qy,cash,equity,dividend)) or equity<=0:
            raise ValueError(f'invalid benchmark account value on {bar.date}')
        rows.append({'date':bar.date,'equity':equity,'cash':cash,'qx':qx,'qy':qy,
                     'x_price':bar.x,'y_price':bar.y,'fees':daily_fees,
                     'dividend':dividend,'dividend_withholding':withholding,'dividend_withholding_x':withholding_x,
                     'dividend_withholding_y':withholding_y,'withholding_rate_x':rate_x,'withholding_rate_y':rate_y})
    return rows


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--csv',required=True,help='pair CSV with date,x,y and optional corporate actions')
    parser.add_argument('--start-date',required=True,help='first benchmark close, ISO date present in input')
    parser.add_argument('--end-date',help='inclusive ISO date; later price values ignored')
    parser.add_argument('--initial-equity',type=float,default=1_000_000.)
    parser.add_argument('--x-weight',type=float,default=.5,help='fraction of initial capital allocated to x, including entry costs')
    parser.add_argument('--commission-bps',type=float,default=3.)
    parser.add_argument('--slippage-bps',type=float,default=5.)
    parser.add_argument('--tax-bps',type=float,default=10.85)
    parser.add_argument('--dividend-withholding',type=float,default=0.,help='fraction withheld from long dividend credits')
    parser.add_argument('--liquidate',action='store_true',help='sell holdings at the final close and charge exit costs')
    parser.add_argument('--fee-schedule'); parser.add_argument('--fee-schedule-x'); parser.add_argument('--fee-schedule-y')
    parser.add_argument('--output',required=True,help='daily equity CSV')
    args=parser.parse_args()
    try:
        inputs=[Path(p).resolve() for p in (args.csv,args.fee_schedule,args.fee_schedule_x,args.fee_schedule_y) if p]
        if Path(args.output).resolve() in inputs: raise ValueError('output must differ from input files')
        try:
            if date.fromisoformat(args.start_date).isoformat()!=args.start_date: raise ValueError
        except ValueError: raise ValueError('start date must be ISO YYYY-MM-DD') from None
        bars=read_csv(args.csv,end_date=args.end_date)
        bars=[bar for bar in bars if bar.date>=args.start_date]
        if not bars or bars[0].date!=args.start_date: raise ValueError('start date must occur in the input')
        costs=Costs(args.commission_bps,args.tax_bps,args.slippage_bps,
                    tax_schedule=read_schedule(args.fee_schedule) if args.fee_schedule else None,
                    x_tax_schedule=read_schedule(args.fee_schedule_x) if args.fee_schedule_x else None,
                    y_tax_schedule=read_schedule(args.fee_schedule_y) if args.fee_schedule_y else None)
        rows=buy_and_hold(bars,args.initial_equity,args.x_weight,costs,liquidate=args.liquidate,dividend_withholding=args.dividend_withholding)
        with open(args.csv,'rb') as stream:
            digest=hashlib.sha256()
            for chunk in iter(lambda:stream.read(1024*1024),b''): digest.update(chunk)
        with open(args.output,'w',newline='',encoding='utf-8') as stream:
            writer=csv.DictWriter(stream,fieldnames=rows[0].keys()); writer.writeheader(); writer.writerows(rows)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps({'start':rows[0]['date'],'end':rows[-1]['date'],'bars':len(rows),
                      'initial_equity':args.initial_equity,'x_weight':args.x_weight,
                      'final_equity':rows[-1]['equity'],'entry_fees':rows[0]['fees'],
                      'liquidate':args.liquidate,'dividend_withholding':args.dividend_withholding,'exit_fees':rows[-1]['fees'] if args.liquidate else 0.0,
                      'input_sha256':digest.hexdigest(),'output':args.output},indent=2))


if __name__=='__main__': main()
