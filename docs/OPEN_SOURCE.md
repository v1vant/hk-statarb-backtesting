# Open-source research tools

This is a shortlist of potential complements, reviewed against the linked project pages on 12 December 2026. It is not a recommendation to deploy a strategy or a claim that another engine reproduces this repository's execution model. Confirm the exact release, dependencies, licenses, market-data terms and execution assumptions before use. External project source code has not been copied into this repository.

| Project | Relevant use | License listed by project | Evaluation for this repository |
|---|---|---|---|
| [statsmodels](https://github.com/statsmodels/statsmodels) | Statistical modeling and econometrics | BSD-3-Clause | Already an optional dependency for Engle–Granger tests and multiple-testing verification. Its OLS implementation also independently checks our formation and rolling fits in the optional test suite. |
| [bt](https://github.com/pmorissette/bt) | Python portfolio backtesting | MIT | Useful for portfolio and allocation baselines. Compare exact rebalance timing, cash, corporate actions and fees before comparing a portfolio curve with this fixed-share pair engine. |
| [LEAN](https://github.com/QuantConnect/Lean) | Event-driven multi-asset research and execution engine | Apache-2.0 | Candidate for a separate, more detailed execution-model comparison. It requires its own environment, data and market configuration; Hong Kong data and broker behavior must be verified independently. |
| [backtrader](https://github.com/mementum/backtrader) | Python strategy backtesting | GPL-3.0 | Candidate for separate execution experiments; review the license and the implications for any proposed integration or copied code. |

The license labels describe the linked repositories as reviewed, not every dependency, dataset, example or later release. Review the applicable license texts and required notices for the precise version and intended use; a project being publicly available does not make its code unrestricted. No external engine besides the optional statsmodels dependency is installed or integrated here.

## Comparing another engine fairly

1. Freeze the input bars, historical membership, corporate actions, borrow data and a simple predeclared strategy. Record hashes, versions, time zones and the final-holdout boundary.
2. Start with a deterministic, no-cost case. Match signal timestamps, lag, position sizing, fill prices, rounding, cash/short proceeds, mark timing and liquidation; reconcile trades and daily equity, not just final return.
3. Introduce fees, splits, dividends and borrow one at a time. Check side-specific rules and whether each engine interprets prices as raw or adjusted. Record unsupported behavior rather than silently assuming equivalence.
4. Compare on the same dated out-of-sample observations and capital, including flat periods. Investigate the first divergence and its accounting source. Passing synthetic checks does not validate historical market data, short locates, liquidity or trading feasibility.

For the tests that use statsmodels, install `requirements-research.txt` and run `python -m unittest discover -s tests -v`. The base suite skips those checks when the optional package is absent.
