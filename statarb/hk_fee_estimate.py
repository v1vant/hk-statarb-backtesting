"""Illustrative HKD transaction-fee estimate with separate component rounding."""
from __future__ import annotations

import argparse
import csv
import json
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_HALF_UP, localcontext
from pathlib import Path
from .bootstrap import file_hash

# Published general rates reviewed against HKEX on this date; do not extrapolate.
REVIEWED_THROUGH = '2026-12-13'
FIRST_DATE = '2023-01-01'
CENTS = Decimal('.01')
SFC = Decimal('.000027')
AFRC = Decimal('.0000015')
TRADING = Decimal('.0000565')


def estimate(day, consideration, stamp_eligible):
    """Estimate ordinary per-side components in HKD; no brokerage or clearing."""
    try:
        if date.fromisoformat(day).isoformat()!=day or not FIRST_DATE<=day<=REVIEWED_THROUGH:
            raise ValueError
    except (ValueError, TypeError):
        raise ValueError(f'date must be ISO and between {FIRST_DATE} and {REVIEWED_THROUGH}') from None
    if type(stamp_eligible) is not bool:
        raise ValueError('stamp_eligible must be boolean')
    try:
        amount=Decimal(str(consideration))
    except (InvalidOperation, ValueError):
        raise ValueError('consideration must be a positive finite decimal') from None
    if not amount.is_finite() or amount<=0 or amount>Decimal('1000000000000') or amount.as_tuple().exponent < -8:
        raise ValueError('consideration must be positive, at most HKD 1e12, with at most eight decimal places')
    with localcontext() as context:
        context.prec=50
        stamp_rate=Decimal('.0013') if day<'2023-11-17' else Decimal('.001')
        stamp=(amount*stamp_rate).quantize(Decimal('1'),rounding=ROUND_CEILING) if stamp_eligible else Decimal(0)
        sfc=(amount*SFC).quantize(CENTS,rounding=ROUND_HALF_UP)
        afrc=(amount*AFRC).quantize(CENTS,rounding=ROUND_HALF_UP)
        trading=(amount*TRADING).quantize(CENTS,rounding=ROUND_HALF_UP)
        total=stamp+sfc+afrc+trading
        proportional=amount*((stamp_rate if stamp_eligible else 0)+SFC+AFRC+TRADING)
    return {'consideration_hkd':str(amount), 'stamp_eligible':stamp_eligible,
            'stamp_duty_hkd':str(stamp.quantize(CENTS)), 'sfc_levy_hkd':str(sfc),
            'afrc_levy_hkd':str(afrc), 'trading_fee_hkd':str(trading),
            'total_hkd':str(total.quantize(CENTS)), 'unrounded_proportional_hkd':str(proportional),
            'rounding_difference_hkd':str(total-proportional)}


def estimate_orders(rows):
    """Estimate each supplied chargeable transaction separately."""
    events=[]
    for row in rows:
        if None in row: raise ValueError('extra CSV fields')
        day=row.get('date'); symbol=row.get('symbol'); side=row.get('side')
        if not symbol or symbol!=symbol.strip(): raise ValueError('symbol must be nonempty without surrounding whitespace')
        if side not in ('buy','sell'): raise ValueError('side must be buy or sell')
        flag=(row.get('stamp_eligible') or '').strip().lower()
        if flag not in ('true','false','1','0'): raise ValueError('stamp_eligible must be true, false, 1, or 0')
        result=estimate(day,row.get('consideration_hkd'),flag in ('true','1'))
        events.append({'date':day,'symbol':symbol,'side':side,**result})
    if not events: raise ValueError('no transactions supplied')
    with localcontext() as context:
        context.prec=50
        total=sum((Decimal(e['total_hkd']) for e in events),Decimal(0))
        unrounded=sum((Decimal(e['unrounded_proportional_hkd']) for e in events),Decimal(0))
    return {'transactions':len(events),'total_hkd':str(total.quantize(CENTS)),
            'unrounded_proportional_hkd':str(unrounded),'rounding_difference_hkd':str(total-unrounded),
            'reviewed_through':REVIEWED_THROUGH,'rounding':'nearest cent, ties half up; stamp duty ceiling to whole HKD',
            'events':events}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--csv',required=True,help='date,symbol,side,consideration_hkd,stamp_eligible')
    parser.add_argument('--output',required=True,help='JSON estimate')
    args=parser.parse_args()
    try:
        if Path(args.output).resolve()==Path(args.csv).resolve(): raise ValueError('output must differ from input')
        with open(args.csv,newline='',encoding='utf-8-sig') as stream:
            reader=csv.DictReader(stream); columns=reader.fieldnames or []
            required={'date','symbol','side','consideration_hkd','stamp_eligible'}
            if not required.issubset(columns) or len(columns)!=len(set(columns)):
                raise ValueError('CSV requires unique date,symbol,side,consideration_hkd,stamp_eligible columns')
            report=estimate_orders(reader)
        report['input_sha256']=file_hash(args.csv)
        encoded=json.dumps(report,indent=2,allow_nan=False)
        with open(args.output,'w',encoding='utf-8') as f: f.write(encoded+'\n')
    except (OSError,ValueError,InvalidOperation) as exc:
        parser.error(str(exc))
    print(encoded)


if __name__=='__main__': main()
