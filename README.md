# Hong Kong statistical-arbitrage research

A small, dependency-free Python 3.10+ daily backtesting framework for researching pairs trading. It defaults to approximate Hong Kong equity costs, but accepts data and cost assumptions for other markets. It is a research prototype, not an automated order router or a production trading system.

## Quick start

```bash
python3 -m unittest discover -s tests -v
python3 -m statarb --strategy spread --output results.csv
python3 -m statarb --strategy ratio --output ratio-results.csv
python3 -m statarb --walk-forward-bars 63 --output walk-forward.csv
```

The default dataset is **synthetic**, generated locally with a fixed seed. The program prints formation and test dates, fitted parameters and performance statistics; the output CSV contains daily equity, cash, positions, signals, turnover and costs. No external packages or data downloads are needed.

For real data, supply a CSV containing synchronized daily close observations in ascending ISO date order:

```csv
date,x,y
2024-01-02,100.0,101.5
2024-01-03,101.0,102.0
```

```bash
python3 -m statarb --csv prices.csv --formation 252 --strategy spread --output results.csv
python3 -m statarb --csv prices.csv --formation 252 --strategy ratio --tax-bps 0 --commission-bps 1 --slippage-bps 2 --borrow-bps 100
```

Use a consistent currency and synchronized trading calendar for both legs. Provide point-in-time, appropriately adjusted data; don't forward-fill suspensions or use future-adjusted data without understanding the implications. No real Hong Kong market data is bundled. Parameters can be inspected with `python3 -m statarb --help`.

## Strategies and timing

- `spread`: ordinary least squares fits `y = alpha + beta*x` on the formation sample, then trades the fixed-share spread `y - alpha - beta*x` using rolling z-score entry and exit thresholds.
- `ratio`: trades the rolling z-score of `log(y/x)`, with equal-dollar long and short legs at entry. It does not fit or use OLS; reported alpha=0 and beta=1 are placeholders.

The first `--formation` observations are training/warm-up only; all remaining observations are out of sample. On each test bar, the signal uses the preceding close and rolling observations through that close; the next close is the assumed fill. The fill bar's close-to-close move before the fill is not earned by the new position. Holdings remain fixed shares until an exit, and open holdings are marked at the final close rather than forcibly liquidated. The latter means terminal liquidation costs are excluded. Orders execute in full with fractional shares; cash, short proceeds, fixed-share P&L, costs and short borrow are tracked. There is no margin or interest model. Costs may reduce exposure slightly below the stated gross fraction.

Metrics include total return, annualized sample volatility, zero-risk-free Sharpe, maximum drawdown including initial capital, turnover, fees and borrow. Annualization assumes 252 bars. They are descriptive, not evidence of profitability. Formation and parameter selection must remain separate from evaluation; a single split alone is not sufficient. Optional screening and walk-forward evaluation are described below; they do not prove significance or profitability.

## Walk-forward evaluation

Pass `--walk-forward-bars 63` to refit the spread model every 63 test bars using the immediately preceding formation window. Folds start flat, liquidate at the scheduled final close (with costs), carry net capital forward, and do not overlap. An ending fragment of one or two bars is omitted and reported as `untested_tail_bars`. Formation may include earlier test periods, but never the current or future test period. For `ratio`, the same folds are used without OLS. JSON output reports every training/test date range, fit, and fold metrics. The last partial fold can be shorter than requested, provided it has at least three bars. Parameters and pair selection must themselves be chosen without inspecting these evaluation folds; the engine does not yet automate nested selection.

## Pair screening (optional)

The base engine uses the standard library. For optional Engle–Granger screening, install the research dependency in a virtual environment:

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements-research.txt
python -m examples.make_synthetic_universe --output /tmp/universe.csv
python -m statarb.screen --csv /tmp/universe.csv --formation-end 2020-10-06 --output /tmp/screen.csv
```

The wide input has `date` as its first column followed by one positive close-price column per symbol. Dates must be strictly increasing and each formation row complete; later prices are ignored. Each unique column pair is tested with the second column as dependent variable, a constant and AIC lag selection. Output includes the fixed OLS coefficients, raw p-value, Benjamini–Hochberg adjusted p-value and errors; failed tests count as p=1 in the correction. Direction matters: changing column order can change results. Use a point-in-time universe and repeat screening inside each formation window if implementing automated selection. The screener is deliberately separate from the backtester and does not automatically select pairs or refit them at each walk-forward fold. The usual cointegration assumptions, dependence among tests, finite samples and selection bias still matter; a low adjusted p-value is not a trading signal or a guarantee of stability.

For a practical process, source links, data requirements, and the outstanding development roadmap, see [the research guide](docs/RESEARCH.md).

## Costs and Hong Kong caveats

The command-line defaults are illustrative: 3 bps commission, 10.84 bps combined tax/exchange charges, 5 bps slippage per traded notional, and 300 bps annualized short borrow on prior-close short notional per trading bar. The combined charge roughly represents 10 bps stamp duty plus SFC levy, AFRC levy and exchange trading fee; it is a flat approximation applied to **both** legs and sides. Actual schedules vary by date, instrument, broker, venue and exemptions; rounding, clearing, minimum brokerage, lot sizes and historical rate changes are not modeled. In particular, synthetic history beginning in 2020 does not use historically correct fee schedules. Check the [HKEX transaction fee schedule](https://www.hkex.com.hk/Services/Rules-and-Forms-and-Fees/Fees/Securities-%28Hong-Kong%29/Trading/Transaction?sc_lang=en) and broker terms before use.

The simulator does not enforce Hong Kong short-selling eligibility, locate/borrow availability, recalls, the tick rule, corporate actions, dividends owed on shorts, stock suspensions, settlement, board lots, liquidity, market impact or exchange holidays. Adjusted closes alone cannot faithfully represent cash dividends and executable fills. A strategy can look profitable here and be impossible or unprofitable to trade. No live trading is included.

## Code and references

`statarb/core.py` implements signal generation and accounting; `data.py` validates CSV data and supplies a deterministic synthetic example; `walkforward.py` runs sequential folds; `screen.py` supplies optional pair research; `__main__.py` is the backtest CLI. Tests exercise causality, accounting, sizing and validation. The implementation is original; no code was copied. For further research, [PairMatrix](https://github.com/abheeshah/pairmatrix) is an open-source pairs research project and [statsmodels' cointegration documentation](https://www.statsmodels.org/stable/generated/statsmodels.tsa.stattools.coint.html) describes an appropriate statistical test. Review a project's license and methodology before incorporating code.
