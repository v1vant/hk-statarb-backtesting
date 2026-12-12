"""Descriptive, causal rolling diagnostics for a preselected pair."""
from __future__ import annotations
import argparse
import csv
import json
from pathlib import Path
from statistics import stdev
from .core import Bar, adjusted_prices, fit_ols, validate
from .data import read_csv


def rolling_diagnostics(bars, window):
    """Fit rolling OLS through each window's final close, with causal split adjustment.

    Each row describes data through its date, so it must not be used for an
    order filled at that same close. Coefficients share the units established
    at the beginning of the supplied series, including across split events.
    """
    validate(bars)
    if type(window) is not int or window < 3 or window > len(bars):
        raise ValueError('window must be an integer between 3 and the number of bars')
    adjusted = [Bar(b.date, x, y) for b, (x, y) in zip(bars, adjusted_prices(bars))]
    results = []
    for end in range(window, len(bars) + 1):
        sample = adjusted[end-window:end]
        row = {'start': sample[0].date, 'end': sample[-1].date, 'observations': window,
               'alpha': None, 'beta': None, 'residual_std': None,
               'last_residual': None, 'status': 'ok'}
        try:
            alpha, beta = fit_ols(sample)
            residuals = [b.y-alpha-beta*b.x for b in sample]
            row.update(alpha=alpha, beta=beta, residual_std=stdev(residuals),
                       last_residual=residuals[-1])
        except ValueError as exc:
            row['status'] = f'failed: {exc}'
        results.append(row)
    return results


def main():
    parser = argparse.ArgumentParser(description='Rolling pair OLS diagnostics through a declared formation cutoff')
    parser.add_argument('--csv', required=True, help='pair CSV with date,x,y and optional splits')
    parser.add_argument('--formation-end', required=True, help='inclusive ISO date; later prices ignored')
    parser.add_argument('--window', type=int, required=True, help='rolling window in bars, at least 3')
    parser.add_argument('--output', required=True, help='diagnostic CSV')
    args = parser.parse_args()
    try:
        if Path(args.csv).resolve() == Path(args.output).resolve():
            raise ValueError('output must differ from input file')
        bars = read_csv(args.csv, end_date=args.formation_end)
        rows = rolling_diagnostics(bars, args.window)
        with open(args.output, 'w', newline='', encoding='utf-8') as stream:
            writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps({'formation_start': bars[0].date, 'formation_end': bars[-1].date,
                      'window': args.window, 'windows': len(rows),
                      'failed_windows': sum(r['status'] != 'ok' for r in rows),
                      'output': args.output}, indent=2))


if __name__ == '__main__':
    main()
