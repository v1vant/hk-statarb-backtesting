"""Sequential, isolated out-of-sample folds with scheduled liquidation."""
from dataclasses import replace
from .core import backtest, fit_ols, metrics, validate


def walk_forward(bars, formation, test_size, config, costs):
    """Return (daily rows, fold summaries, untested tail count).

    Every fold refits on the immediately preceding `formation` bars. Test windows
    do not overlap, begin flat, liquidate at the chosen fill on their scheduled final bar, and pass
    their net ending capital to the next fold. A tail shorter than three bars is
    left untested, rather than being fitted or silently credited as a return.
    """
    validate(bars)
    if not isinstance(formation, int) or not isinstance(test_size, int):
        raise ValueError('window lengths must be integers')
    if formation < max(3, config.lookback) or test_size < 3:
        raise ValueError('formation must cover lookback and test_size must be at least three')
    if len(bars) - formation < 3:
        raise ValueError('not enough observations after formation')
    rows, folds = [], []
    start = formation
    cash = config.initial_cash
    while len(bars) - start >= 3:
        end = min(start + test_size, len(bars))
        train, test = bars[start - formation:start], bars[start:end]
        alpha, beta = fit_ols(train) if config.strategy == "spread" else (0.0, 1.0)
        fold_config = replace(config, initial_cash=cash)
        result = backtest(test, alpha, beta, fold_config, costs, train, liquidate=True)
        fold_id = len(folds) + 1
        rows.extend({**row, 'fold': fold_id} for row in result)
        folds.append({'fold': fold_id, 'formation_start': train[0].date,
                      'formation_end': train[-1].date, 'test_start': test[0].date,
                      'test_end': test[-1].date, 'alpha': alpha, 'beta': beta,
                      'metrics': metrics(result, cash, config.periods_per_year)})
        cash = result[-1]['equity']
        start = end
    return rows, folds, len(bars) - start
