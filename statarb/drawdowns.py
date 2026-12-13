"""Describe peak-to-recovery drawdown episodes in a daily equity curve."""
from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
from datetime import date

from .bootstrap import file_hash


def drawdown_episodes(dates, equities, initial_equity):
    """Report drawdowns using the initial equity as the undated starting peak.

    Underwater bars count observations strictly below the preceding peak. The
    recovery date is the first observation at or above that peak. An unfinished
    episode has no recovery date and its underwater count runs through the end.
    """
    if not dates or len(dates) != len(equities):
        raise ValueError('dates and equities must be nonempty and aligned')
    if (isinstance(initial_equity, bool) or not isinstance(initial_equity, (int, float)) or
            not math.isfinite(initial_equity) or initial_equity <= 0):
        raise ValueError('initial equity must be finite and positive')
    if any(isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or value <= 0 for value in equities):
        raise ValueError('equities must be finite and positive')
    if any(a >= b for a, b in zip(dates, dates[1:])):
        raise ValueError('dates must be strictly increasing')
    equity = peak = initial_equity
    peak_date = None
    current = None
    episodes = []
    for day, equity in zip(dates, equities):
        if equity >= peak:
            if current is not None:
                current['recovery_date'] = day
                current['recovered'] = True
                episodes.append(current)
                current = None
            peak, peak_date = equity, day
        else:
            drawdown = equity / peak - 1
            if current is None:
                current = {'peak_date': peak_date, 'peak_equity': peak,
                           'start_date': day, 'trough_date': day, 'trough_equity': equity,
                           'max_drawdown': drawdown, 'underwater_bars': 0,
                           'recovery_date': None, 'recovered': False}
            current['underwater_bars'] += 1
            if drawdown < current['max_drawdown']:
                current.update(trough_date=day, trough_equity=equity, max_drawdown=drawdown)
    if current is not None:
        episodes.append(current)
    worst = min(episodes, key=lambda episode: episode['max_drawdown']) if episodes else None
    return {'observations': len(dates), 'initial_equity': initial_equity,
            'final_equity': equity, 'episode_count': len(episodes),
            'max_drawdown': worst['max_drawdown'] if worst else 0.0,
            'longest_underwater_bars': max((e['underwater_bars'] for e in episodes), default=0),
            'open_episode': current is not None, 'episodes': episodes}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--csv', required=True, help='daily CSV with date,equity')
    parser.add_argument('--initial-equity', type=float, required=True)
    parser.add_argument('--output', required=True, help='JSON diagnostic report')
    args = parser.parse_args()
    try:
        if Path(args.output).resolve() == Path(args.csv).resolve():
            raise ValueError('output must differ from input')
        dates, equities = [], []
        with open(args.csv, newline='', encoding='utf-8-sig') as stream:
            reader = csv.DictReader(stream)
            if not {'date', 'equity'}.issubset(reader.fieldnames or []):
                raise ValueError('daily CSV requires date and equity columns')
            for row in reader:
                day = row['date']
                try:
                    if date.fromisoformat(day).isoformat() != day: raise ValueError
                    value = float(row['equity'])
                except (TypeError, ValueError):
                    raise ValueError('invalid date or equity in daily CSV') from None
                dates.append(day); equities.append(value)
        result = drawdown_episodes(dates, equities, args.initial_equity)
        result.update(start=dates[0], end=dates[-1], input_sha256=file_hash(args.csv))
        encoded = json.dumps(result, indent=2, allow_nan=False)
        with open(args.output, 'w', encoding='utf-8') as stream:
            stream.write(encoded + '\n')
    except (OSError, ValueError, TypeError) as exc:
        parser.error(str(exc))
    print(encoded)


if __name__ == '__main__':
    main()
