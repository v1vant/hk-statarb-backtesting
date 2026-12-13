"""Formation-only ADF and KPSS diagnostics for individual pair price series."""
from __future__ import annotations

import argparse
import json
import math
import warnings
from pathlib import Path
from .bootstrap import file_hash
from .core import adjusted_prices, validate
from .data import read_csv


def _test(values, name, regression, maxlag):
    """Run one optional statsmodels test; preserve warnings and failures."""
    from statsmodels.tsa.stattools import adfuller, kpss
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        try:
            if name=='adf':
                statistic,pvalue,lags,observations,critical,icbest=adfuller(
                    values,maxlag=maxlag,regression=regression,autolag='AIC')
                result={'status':'ok','statistic':float(statistic),'p_value':float(pvalue),
                        'lags':int(lags),'observations':int(observations),'critical_values':{str(k):float(v) for k,v in critical.items()},
                        'information_criterion':float(icbest)}
            else:
                statistic,pvalue,lags,critical=kpss(values,regression=regression,nlags='auto')
                result={'status':'ok','statistic':float(statistic),'p_value':float(pvalue),
                        'lags':int(lags),'observations':len(values),'critical_values':{str(k):float(v) for k,v in critical.items()}}
            numbers=[result['statistic'],result['p_value'],*result['critical_values'].values()]
            if name=='adf': numbers.append(result['information_criterion'])
            if not all(math.isfinite(v) for v in numbers): raise ValueError('non-finite statistic')
        except (ValueError, ArithmeticError, ZeroDivisionError) as exc:
            result={'status':'failed','error':str(exc)}
        result['warnings']=[str(item.message) for item in caught]
    return result


def diagnose(bars, *, regression='c', adf_maxlag=None):
    """Test log split-adjusted levels and their first differences independently."""
    validate(bars)
    if len(bars)<30: raise ValueError('at least 30 formation observations required')
    if regression not in ('c','ct'): raise ValueError('regression must be c or ct')
    if adf_maxlag is not None and (type(adf_maxlag) is not int or adf_maxlag<0):
        raise ValueError('adf_maxlag must be a nonnegative integer or None')
    try:
        import statsmodels
    except ImportError:
        raise RuntimeError('install optional screening dependencies: pip install -r requirements-research.txt') from None
    adjusted=list(adjusted_prices(bars))
    if any(not math.isfinite(x) or not math.isfinite(y) or x<=0 or y<=0 for x,y in adjusted):
        raise ValueError('split-adjusted prices must be positive and finite')
    reports={}
    for i,leg in enumerate(('x','y')):
        levels=[math.log(pair[i]) for pair in adjusted]
        differences=[b-a for a,b in zip(levels,levels[1:])]
        reports[leg]={}
        for label,series in (('log_level',levels),('log_difference',differences)):
            reports[leg][label]={'adf':_test(series,'adf',regression,adf_maxlag),
                                 'kpss':_test(series,'kpss',regression,adf_maxlag)}
    return {'formation_start':bars[0].date,'formation_end':bars[-1].date,'observations':len(bars),
            'regression':regression,'adf_maxlag':adf_maxlag,'adf_autolag':'AIC','kpss_nlags':'auto',
            'statsmodels_version':statsmodels.__version__,'series':reports}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--csv',required=True,help='pair CSV with date,x,y and optional splits')
    parser.add_argument('--formation-end',required=True,help='inclusive date; later prices ignored')
    parser.add_argument('--regression',choices=['c','ct'],default='c',help='constant only or constant and trend')
    parser.add_argument('--adf-maxlag',type=int,help='maximum ADF lag; default determined by statsmodels')
    parser.add_argument('--output',required=True,help='JSON diagnostic report')
    args=parser.parse_args()
    try:
        if Path(args.output).resolve()==Path(args.csv).resolve(): raise ValueError('output must differ from input')
        bars=read_csv(args.csv,end_date=args.formation_end)
        result=diagnose(bars,regression=args.regression,adf_maxlag=args.adf_maxlag)
        result.update(formation_cutoff=args.formation_end,input_sha256=file_hash(args.csv))
        encoded=json.dumps(result,indent=2,allow_nan=False)
        with open(args.output,'w',encoding='utf-8') as f: f.write(encoded+'\n')
    except (OSError,ValueError,TypeError,RuntimeError) as exc:
        parser.error(str(exc))
    print(encoded)


if __name__=='__main__': main()
