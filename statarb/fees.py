"""Explicit effective-date, side-specific proportional fee schedules."""
from __future__ import annotations
import csv
from bisect import bisect_right
from dataclasses import dataclass
from datetime import date
from math import isfinite


@dataclass(frozen=True)
class TaxRate:
    effective_date: str
    buy_bps: float
    sell_bps: float

    def __post_init__(self):
        try:
            if date.fromisoformat(self.effective_date).isoformat() != self.effective_date:
                raise ValueError
        except (ValueError, TypeError):
            raise ValueError('effective_date must be ISO YYYY-MM-DD') from None
        if not all(isfinite(x) and x >= 0 for x in (self.buy_bps,self.sell_bps)):
            raise ValueError('schedule rates must be finite and non-negative')


@dataclass(frozen=True)
class TaxSchedule:
    rates: tuple[TaxRate, ...]

    def __post_init__(self):
        # Coerce to an immutable tuple so a validated schedule cannot change underneath a run.
        object.__setattr__(self,'rates',tuple(self.rates))
        if not self.rates or any(not isinstance(rate,TaxRate) for rate in self.rates):
            raise ValueError('schedule must contain at least one tax rate')
        if any(a.effective_date >= b.effective_date for a,b in zip(self.rates,self.rates[1:])):
            raise ValueError('schedule dates must be strictly increasing')

    def at(self, day):
        index=bisect_right([rate.effective_date for rate in self.rates],day)-1
        if index < 0:
            raise ValueError(f'fee schedule does not cover {day}')
        return self.rates[index]


def read_schedule(path):
    """CSV columns effective_date,buy_bps,sell_bps. Dates are inclusive."""
    with open(path,newline='',encoding='utf-8-sig') as stream:
        reader=csv.DictReader(stream)
        if not {'effective_date','buy_bps','sell_bps'}.issubset(reader.fieldnames or []):
            raise ValueError('fee schedule requires effective_date,buy_bps,sell_bps')
        try:
            rates=[TaxRate(r['effective_date'],float(r['buy_bps']),float(r['sell_bps'])) for r in reader]
        except (TypeError,ValueError) as exc:
            raise ValueError(f'invalid fee schedule: {exc}') from exc
    return TaxSchedule(tuple(rates))


def read_symbol_schedules(path):
    """Read symbol,effective_date,buy_bps,sell_bps; dates increase per symbol."""
    grouped={}
    with open(path,newline='',encoding='utf-8-sig') as stream:
        reader=csv.DictReader(stream)
        fields=reader.fieldnames or []
        if not {'symbol','effective_date','buy_bps','sell_bps'}.issubset(fields) or len(fields)!=len(set(fields)):
            raise ValueError('symbol fee schedule requires unique symbol,effective_date,buy_bps,sell_bps columns')
        for row in reader:
            if None in row: raise ValueError('extra values in symbol fee schedule')
            symbol=row['symbol']
            if not symbol or symbol!=symbol.strip(): raise ValueError('invalid fee schedule symbol')
            try:
                rate=TaxRate(row['effective_date'],float(row['buy_bps']),float(row['sell_bps']))
            except (TypeError,ValueError) as exc:
                raise ValueError(f'invalid fee schedule for {symbol}: {exc}') from exc
            grouped.setdefault(symbol,[]).append(rate)
    if not grouped: raise ValueError('symbol fee schedule is empty')
    return {symbol:TaxSchedule(tuple(rates)) for symbol,rates in grouped.items()}
