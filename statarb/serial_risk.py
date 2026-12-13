"""Return autocorrelation and Bartlett long-run-risk diagnostics."""
from __future__ import annotations
import argparse
import csv
from datetime import date
import json
import math
from pathlib import Path
from statistics import mean
from .bootstrap import file_hash, read_equity


def serial_risk(returns, lags, periods_per_year=252, *, risk_free_returns=None):
    """Report arithmetic Sharpe and optionally a matched excess-return diagnostic.

    Autocovariances use the common full-sample mean and divisor n at every lag.
    The long-run estimate is gamma[0] + 2 * sum(w[k] * gamma[k]), with
    w[k] = 1 - k/(lags+1). This is an approximation, not an exact finite-year
    aggregation or a statistical significance test.
    """
    n=len(returns)
    if n<2 or any(not math.isfinite(r) or r<=-1 for r in returns):
        raise ValueError('at least two finite returns greater than -1 required')
    if type(lags) is not int or not 0<=lags<n:
        raise ValueError('lags must be an integer between 0 and observations minus one')
    if type(periods_per_year) is not int or periods_per_year<=0:
        raise ValueError('periods_per_year must be a positive integer')
    result=_statistics(returns,lags,periods_per_year)
    if risk_free_returns is not None:
        if len(risk_free_returns)!=n or any(not math.isfinite(r) or r<=-1 for r in risk_free_returns):
            raise ValueError('risk-free returns must align and be finite and greater than -1')
        excess=[r-rf for r,rf in zip(returns,risk_free_returns)]
        if any(not math.isfinite(value) for value in excess):
            raise ValueError('excess returns overflowed')
        result['risk_free_mean_per_bar']=mean(risk_free_returns)
        result['excess_return_statistics']=_statistics(excess,lags,periods_per_year)
    return result


def _statistics(returns,lags,periods_per_year):
    n=len(returns)
    average=mean(returns)
    centered=[r-average for r in returns]
    gamma=[sum(centered[t]*centered[t-k] for t in range(k,n))/n for k in range(lags+1)]
    long_run=gamma[0]+2*sum((1-k/(lags+1))*gamma[k] for k in range(1,lags+1))
    if not all(math.isfinite(v) for v in [average,*gamma,long_run]):
        raise ValueError('return statistics overflowed')
    # Bartlett covariance is nonnegative in exact arithmetic; clamp roundoff only.
    if long_run<0:
        if long_run < -abs(gamma[0])*1e-12: raise ValueError('long-run variance is negative')
        long_run=0.0
    annual_mean=average*periods_per_year
    naive_vol=math.sqrt(gamma[0]*periods_per_year)
    adjusted_vol=math.sqrt(long_run*periods_per_year)
    naive_sharpe=annual_mean/naive_vol if naive_vol else None
    adjusted_sharpe=annual_mean/adjusted_vol if adjusted_vol else None
    if any(value is not None and not math.isfinite(value) for value in (annual_mean,naive_vol,adjusted_vol,naive_sharpe,adjusted_sharpe)):
        raise ValueError('annualized statistics overflowed')
    return {'observations':n,'lags':lags,'periods_per_year':periods_per_year,
            'mean_return_per_bar':average,'annualized_arithmetic_mean':annual_mean,
            'autocovariances':gamma,'autocorrelations':[value/gamma[0] if gamma[0] else None for value in gamma],
            'long_run_variance_per_bar':long_run,'naive_annualized_volatility':naive_vol,
            'bartlett_annualized_volatility':adjusted_vol,'naive_sharpe':naive_sharpe,
            'bartlett_sharpe':adjusted_sharpe}



def read_risk_free(path, expected_dates):
    """Read already aligned per-bar simple risk-free returns without filling."""
    dates=[]; returns=[]
    with open(path,newline='',encoding='utf-8-sig') as stream:
        reader=csv.DictReader(stream); columns=reader.fieldnames or []
        if not {'date','return'}.issubset(columns) or len(columns)!=len(set(columns)):
            raise ValueError('risk-free CSV requires unique date,return columns')
        for row in reader:
            if None in row: raise ValueError('extra risk-free CSV fields')
            day=row['date']
            try:
                if date.fromisoformat(day).isoformat()!=day: raise ValueError
                value=float(row['return'])
            except (ValueError,TypeError):
                raise ValueError('invalid risk-free date or return') from None
            if dates and day<=dates[-1]: raise ValueError('risk-free dates must be strictly increasing')
            if not math.isfinite(value) or value<=-1: raise ValueError('risk-free returns must be finite and greater than -1')
            dates.append(day); returns.append(value)
    if dates!=expected_dates: raise ValueError('risk-free dates must exactly match daily results')
    return returns

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--csv',required=True,help='daily CSV with date,equity')
    parser.add_argument('--initial-equity',type=float,required=True)
    parser.add_argument('--lags',type=int,required=True,help='predeclared maximum autocovariance lag')
    parser.add_argument('--periods-per-year',type=int,default=252)
    parser.add_argument('--risk-free-csv',help='aligned date,return CSV with per-bar simple risk-free returns')
    parser.add_argument('--output',required=True,help='JSON diagnostic report')
    args=parser.parse_args()
    try:
        if Path(args.output).resolve() in [Path(p).resolve() for p in (args.csv,args.risk_free_csv) if p]:
            raise ValueError('output must differ from inputs')
        dates,returns=read_equity(args.csv,args.initial_equity)
        risk_free=read_risk_free(args.risk_free_csv,dates) if args.risk_free_csv else None
        result=serial_risk(returns,args.lags,args.periods_per_year,risk_free_returns=risk_free)
        result['risk_free_sha256']=file_hash(args.risk_free_csv) if args.risk_free_csv else None
        result.update(start=dates[0],end=dates[-1],initial_equity=args.initial_equity,input_sha256=file_hash(args.csv))
        encoded=json.dumps(result,indent=2,allow_nan=False)
        with open(args.output,'w',encoding='utf-8') as f: f.write(encoded+'\n')
    except (OSError,ValueError) as exc:
        parser.error(str(exc))
    print(encoded)


if __name__=='__main__': main()
