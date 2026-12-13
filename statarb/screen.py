"""Optional formation-only Engle-Granger pair screening; no automatic trading."""
from __future__ import annotations
import argparse
import csv
import itertools
import json
import math
from datetime import date
from pathlib import Path
from .core import Bar, fit_ols
from .diagnostics import residual_persistence


def adjust_bh(pvalues):
    """Benjamini-Hochberg adjusted p-values, preserving input order."""
    if any(not math.isfinite(p) or not 0 <= p <= 1 for p in pvalues):
        raise ValueError('p-values must be finite and in [0, 1]')
    order = sorted(range(len(pvalues)), key=pvalues.__getitem__)
    adjusted = [1.0] * len(pvalues)
    running = 1.0
    for rank in range(len(order), 0, -1):
        index = order[rank-1]
        running = min(running, pvalues[index] * len(order) / rank)
        adjusted[index] = running
    return adjusted


def adjust_by(pvalues):
    """Benjamini-Yekutieli adjusted p-values for arbitrary dependence."""
    adjusted=adjust_bh(pvalues)
    harmonic=sum(1/i for i in range(1,len(pvalues)+1))
    return [min(1.0,value*harmonic) for value in adjusted]


def read_universe(path, end=None, allow_missing=False):
    """Read a synchronized universe; optionally retain blank prices as None."""
    if end is not None:
        try:
            if date.fromisoformat(end).isoformat() != end: raise ValueError
        except (TypeError, ValueError):
            raise ValueError('end must be ISO YYYY-MM-DD') from None
    with open(path, newline='', encoding='utf-8-sig') as stream:
        reader = csv.DictReader(stream)
        columns = reader.fieldnames or []
        if len(columns) < 3 or columns[0] != 'date' or len(set(columns)) != len(columns) or any(not c for c in columns):
            raise ValueError('CSV needs date first and at least two uniquely named price columns')
        names, rows, last = columns[1:], [], ''
        for row in reader:
            day = row['date']
            try:
                if date.fromisoformat(day).isoformat() != day: raise ValueError
            except (ValueError, TypeError):
                raise ValueError('dates must be ISO YYYY-MM-DD') from None
            if day <= last: raise ValueError('dates must be strictly increasing')
            last = day
            if end is not None and day > end: break
            if None in row: raise ValueError('extra values in price CSV row')
            values=[]
            for name in names:
                raw=row[name]
                if allow_missing and raw is not None and not raw.strip():
                    values.append(None)
                    continue
                try: value=float(raw)
                except (ValueError, TypeError): raise ValueError(f'missing or invalid price for {name} on {day}') from None
                values.append(value)
            if any(v is not None and (not math.isfinite(v) or v <= 0) for v in values):
                raise ValueError(f'prices must be positive and finite on {day}')
            rows.append((day, values))
    if len(rows) < 3: raise ValueError('at least three observations required')
    return names, rows


def read_formation(path, end):
    names, rows = read_universe(path, end)
    if len(rows) < 20: raise ValueError('at least 20 formation observations required')
    return names, rows


def _pair_indices(names, allowed_pairs):
    pairs=list(itertools.combinations(range(len(names)),2))
    if allowed_pairs is None: return pairs
    allowed=set(allowed_pairs)
    valid={(names[ix],names[iy]) for ix,iy in pairs}
    if not allowed.issubset(valid): raise ValueError('allowed pairs must follow unique input column order')
    return [(ix,iy) for ix,iy in pairs if (names[ix],names[iy]) in allowed]



def _persistence_fields(bars, alpha, beta):
    """Descriptive AR(1) fit on formation-only OLS residuals."""
    try:
        phi, half_life, status=residual_persistence([b.y-alpha-beta*b.x for b in bars])
    except (ValueError, ArithmeticError):
        phi, half_life, status=None, None, 'non_finite'
    return {'ar1_phi':phi,'half_life_bars':half_life,'persistence_status':status}

def screen(names, rows, *, sort_by='bh', allowed_pairs=None):
    """Test y on x in column order; errors count as p=1 for both corrections."""
    if sort_by not in ('bh','by'): raise ValueError('sort_by must be bh or by')
    indices=_pair_indices(names,allowed_pairs)
    if not indices: return []
    try:
        from statsmodels.tsa.stattools import coint
    except ImportError:
        raise RuntimeError('install optional screening dependencies: pip install -r requirements-research.txt') from None
    results = []
    for ix, iy in indices:
        bars = [Bar(day, values[ix], values[iy]) for day, values in rows]
        result = {'x': names[ix], 'y': names[iy], 'observations': len(bars),
                  'alpha': None, 'beta': None, 'p_value': 1.0, 'status': 'ok',
                  'ar1_phi':None,'half_life_bars':None,'persistence_status':'not_calculated'}
        try:
            alpha, beta = fit_ols(bars)
            statistic, pvalue, _ = coint([b.y for b in bars], [b.x for b in bars], trend='c', autolag='aic')
            if not math.isfinite(float(statistic)) or not math.isfinite(float(pvalue)):
                raise ValueError('non-finite test statistic or p-value')
            result.update(alpha=alpha, beta=beta, p_value=float(pvalue))
            result.update(_persistence_fields(bars,alpha,beta))
        except (ValueError, ArithmeticError) as exc:
            result['status'] = f'failed: {exc}'
        results.append(result)
    pvalues=[r['p_value'] for r in results]
    for result, bh, by in zip(results,adjust_bh(pvalues),adjust_by(pvalues)):
        result['p_adjusted_bh'] = bh
        result['p_adjusted_by'] = by
    return sorted(results, key=lambda r: r['p_adjusted_'+sort_by])


def distance_screen(names, rows, *, allowed_pairs=None):
    """Rank formation pairs by mean squared difference of normalized prices.

    A positive OLS hedge is checked separately by the caller. No p-values or
    significance claims are produced by this descriptive distance.
    """
    results=[]
    for ix,iy in _pair_indices(names,allowed_pairs):
        bars=[Bar(day,values[ix],values[iy]) for day,values in rows]
        result={'x':names[ix],'y':names[iy],'observations':len(bars),
                'alpha':None,'beta':None,'distance':None,'status':'ok',
                'ar1_phi':None,'half_life_bars':None,'persistence_status':'not_calculated'}
        try:
            alpha,beta=fit_ols(bars)
            x0,y0=bars[0].x,bars[0].y
            distance=sum((b.x/x0-b.y/y0)**2 for b in bars)/len(bars)
            if not all(math.isfinite(v) for v in (alpha,beta,distance)):
                raise ValueError('non-finite fit or distance')
            result.update(alpha=alpha,beta=beta,distance=distance)
            result.update(_persistence_fields(bars,alpha,beta))
        except (ValueError,ArithmeticError) as exc:
            result['status']=f'failed: {exc}'
        results.append(result)
    return sorted(results,key=lambda r:r['distance'] if r['distance'] is not None else math.inf)


def main():
    parser = argparse.ArgumentParser(description='Screen wide CSV using formation-only Engle-Granger tests')
    parser.add_argument('--csv', required=True, help='date followed by synchronized price columns')
    parser.add_argument('--formation-end', required=True, help='inclusive ISO date; later prices ignored')
    parser.add_argument('--sort-by',choices=['bh','by'],default='bh',help='adjustment used for ordering')
    parser.add_argument('--output', default='screen.csv')
    args = parser.parse_args()
    try:
        if Path(args.csv).resolve() == Path(args.output).resolve():
            raise ValueError('output must differ from input file')
        names, rows = read_formation(args.csv, args.formation_end)
        results = screen(names, rows, sort_by=args.sort_by)
    except (OSError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))
    with open(args.output, 'w', newline='', encoding='utf-8') as stream:
        writer = csv.DictWriter(stream, fieldnames=results[0].keys())
        writer.writeheader()
        writer.writerows(results)
    print(json.dumps({'formation_start': rows[0][0], 'formation_end': rows[-1][0],
                      'pairs_tested': len(results), 'sort_by':args.sort_by,'output': args.output}, indent=2))

if __name__ == '__main__':
    main()
