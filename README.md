# Hong Kong statistical-arbitrage research

A small, dependency-free Python 3.10+ daily backtesting framework for researching pairs trading. It defaults to approximate Hong Kong equity costs, but accepts data and cost assumptions for other markets. It is a research prototype, not an automated order router or a production trading system.

## Installation

From the repository root, create a virtual environment and install the local package:

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
# Optional cointegration and statistical research tools:
python -m pip install '.[research]'
```

After installation, `statarb --output results.csv` and `python -m statarb.screen --help` work outside the checkout as well. Use `python -m pip install -e '.[research]'` for an editable development installation. The examples, tests and research notes remain in the checkout; packaged execution does not bundle market data. On Windows, activate the environment using its platform-specific activation script.

## Quick start

```bash
python3 -m unittest discover -s tests -v
python3 -m statarb --strategy spread --output results.csv
python3 -m statarb --strategy ratio --output ratio-results.csv
python3 -m statarb --walk-forward-bars 63 --output walk-forward.csv
python3 -m statarb --fill-at open --output open-results.csv
```

Add `--report /tmp/pair-report.json` to save the full pair configuration, formation and result dates, fit and fold details, Python version, and SHA-256 hashes of the supplied price and fee files and generated daily output. The synthetic run records its generator parameters instead of an input hash. Retain the exact code revision and input files separately; the report does not verify data provenance or detect changes made while a run is in progress.

To record the current research state alongside specific input and result files, create and later verify a manifest:

```bash
python3 -m statarb.manifest create --repo . --file prices /tmp/universe.csv \
  --file report /tmp/portfolio-report.json --note "predeclared run" --output /tmp/run-manifest.json
python3 -m statarb.manifest verify --manifest /tmp/run-manifest.json
```

The snapshot records the Git commit, Python version, and hashes of tracked and non-ignored untracked project files, including uncommitted contents. It also hashes each explicitly labelled file; verification reports changed, missing or added project files and changed or missing labelled files, and exits nonzero on a mismatch. An in-repository manifest excludes itself, and existing output files are not overwritten. Ignored files are **not** captured unless explicitly labelled. Project symlinks are recorded by link target text rather than following their targets; submodules and other non-file entries are unsupported. The manifest is a local integrity aid, not proof of data provenance, an immutable holdout, or a complete environment lock: installed dependencies, ignored files, external symlink targets and changes made while hashing need separate controls. Recorded labelled file paths are absolute and may need the original filesystem layout for verification.

A dependency-free integration check exercises import, split handling, symbol-specific fees, open fills, distance-based universe selection, volume constraints, and the ledger and risk reports together:

```bash
python3 -m unittest discover -s tests -p test_research_pipeline.py -v
```

The test uses synthetic data and checks accounting and date alignment; it does not validate a real venue, broker or data source. After a non-editable installation (`python -m pip install .`), run `python tests/installed_smoke.py` to exercise the installed command modules and a synthetic nested-portfolio, exposure, liquidity and fee-analysis pipeline from an isolated temporary directory. This catches missing package modules and reliance on the checkout; it is not a live-market execution test.

The default dataset is **synthetic**, generated locally with a fixed seed. Its opens equal the preceding close, so it does not model opening gaps. The program prints formation and test dates, fitted parameters and performance statistics; the output CSV contains daily raw prices, equity, cash, positions, signals, turnover and costs. No external packages or data downloads are needed.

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

Pair CSV column names must be unique and nonempty, and each row must contain exactly the declared number of fields. Optional open-price fields may be blank where they are not needed. Use a consistent currency and synchronized trading calendar for both legs. Use raw executable closes when supplying corporate actions; do not also provide adjusted closes or the actions will be double-counted. Don't forward-fill suspensions or use future-adjusted data without understanding the implications. No real Hong Kong market data is bundled. Parameters can be inspected with `python3 -m statarb --help`.

## Importing long-form prices

`statarb.ingest` converts a vendor-neutral long CSV into the wide format used by the universe runner. Supply one row per date and symbol with `date,symbol,close`; keep identifiers as text so Hong Kong leading zeroes are preserved. The importer sorts dates and symbols, rejects duplicate keys and invalid prices, and does not fill gaps. Symbol sort order determines the direction of the later Engle–Granger test, so record it as part of the research design.

```csv
date,symbol,close
2024-01-02,0005.HK,100
2024-01-02,0011.HK,90
```

```bash
python3 -m statarb.ingest --csv vendor-long.csv --output /tmp/wide.csv \
  --source 'provider and dataset name' --price-basis raw --manifest /tmp/source.json
```

The source name and price basis are user declarations, not verified facts. The JSON manifest records the declaration, input SHA-256 hash, dates, symbol ordering and missing-cell count. Use `--allow-missing` to preserve blanks, and also pass it to `statarb.universe`; absent date/symbol rows become blanks, never forward-filled prices. The dates are the union present in the source; days missing for *every* symbol are invisible, so check the exchange calendar separately.

To export the universe metadata file too, the same long input must contain explicit `eligible,shortable,lot,dividend,split` values on every date/symbol row, including rows with blank closes. Add `--metadata-output /tmp/metadata.csv` and declare `--price-basis raw`. Missing metadata are rejected; the importer does not infer borrow availability, board lots, corporate actions or membership. Vendor-adjusted prices cannot be combined with exported action metadata through this command because that risks double counting. The declaration cannot detect mislabeled data, and the importer does not verify currency, revisions, licensing or corporate-action completeness.

Yahoo Finance labels its historical “Close” as [split-adjusted](https://finance.yahoo.com/quote/0005.HK/history/). Such data should be declared `vendor-adjusted`, not raw; they are useful for exploratory signal checks but cannot by themselves reproduce historical executable prices and action cash flows. Use a suitable licensed source of raw, point-in-time data for serious execution research. [HKEX historical data services](https://www.hkex.com.hk/Global/Exchange/FAQ/Market-Data/Getting-Market-Data/Historical-Data?sc_lang=en) are one possible source; product terms and coverage should be checked.

## Audit input data

Use the read-only audit before running a strategy:

```bash
python3 -m statarb.audit --csv /tmp/wide.csv --pair 0005.HK 0011.HK \
  --stale-bars 5 --return-threshold 0.25 --output /tmp/data-audit.json
```

The report includes per-symbol coverage, runs of blank prices, runs of exactly identical closes, unusually large absolute one-observation returns, dates where every symbol is missing, and overlap for an optional pair. The return threshold is a fraction, so `0.25` means 25%. A repeated close is a review flag, not proof of stale data; large returns can reflect real events. Missing observations are never filled or bridged. Without a calendar, “one observation” may span more than one actual market session.

Add `--metadata /tmp/metadata.csv` to account for supplied splits and cash dividends in the jump check: the simple ex-date return is `split * (close + dividend) / previous_close - 1`, with dividend per post-split share. Without metadata, jumps use the raw close ratio and can flag legitimate actions. Stale runs always compare raw closes. When metadata include `volume`, the audit also reports zero-volume runs and flags raw close changes on zero-volume bars; each change flag includes any supplied split and dividend so the event can be reviewed. Volume counts include bars with missing closes, and an unavailable volume is not treated as zero. Zero volume or a changed close alone does not prove an error or a trading halt; vendor conventions and corporate actions can explain them. These checks are diagnostics, not a total-return index or a check of action completeness.

Add `--expected-sessions sessions.csv` to flag expected dates absent from the entire price file and observed dates not in the list. The CSV needs one strictly increasing ISO `date` column; include precisely the period to audit. Returns, identical-price runs and zero-volume runs break across missing or unexpected sessions. The tool does not create a market calendar or distinguish half-days, holidays, typhoons and suspensions; build and verify the session list for the relevant venue and period using sources such as the [HKEX calendar](https://www.hkex.com.hk/News/HKEX-Calendar?sc_lang=en). The audit cannot detect every bad price, prove a quote executable or eliminate survivorship bias. Its JSON includes input hashes and flags, and no source file is changed.

## Merging per-symbol daily files

If each security is supplied as a separate CSV with lowercase `date,close` columns, use the offline adapter to produce aligned universe files:

```bash
python3 -m statarb.merge_csv --symbol 0005.HK /data/0005.csv --symbol 0011.HK /data/0011.csv \
  --source "provider and dataset" --price-basis raw --expected-sessions /data/hk-sessions.csv \
  --output /tmp/universe.csv --opens /tmp/opens.csv --volumes /tmp/volumes.csv \
  --manifest /tmp/merge-manifest.json
```

The input order determines symbol order. Column names default to lowercase `date`, `close`, `open` and `volume`; for another vendor schema, pass for example `--date-column Date --close-column Close --open-column Open --volume-column Volume`. The same explicit mapping applies to every symbol file and is recorded in the manifest. Requesting `--opens` or `--volumes` requires the mapped column in every source file. A mapped adjusted-close column does not make raw opens or volumes adjusted: ensure all fields and any corporate-action inputs use compatible conventions. Blank cells and absent symbol dates remain blank; zero volume remains zero. With `--expected-sessions`, supply the complete intended period as a sorted `date` CSV, and source rows outside that calendar cause an error. Without it, the union of dates in the files is used, so a day missing from every source cannot be detected. The report records source-file hashes, the declared price basis and missing counts; the declaration does not verify the provider's actual adjustment policy, currency, time zone or rights.

Wide opens can be passed to a universe runner, and wide volumes can be used with liquidity diagnostics. They do not constitute the complete point-in-time metadata required for eligibility, borrow or actions; supply those separately. To expand a supplied point-in-time reference history into that metadata grid, provide `symbol,effective_date,eligible,shortable,lot` records (optional `borrow_limit`, `borrow_bps`, `group`, `tradable` and `dividend_withholding`) and a **complete** daily `date,symbol,dividend,split` action grid. The action file can also contain a complete daily `recall` column:

```bash
python3 -m statarb.expand_metadata --prices /tmp/universe.csv --reference /data/reference.csv \
  --actions /data/daily-actions.csv --output /tmp/metadata.csv --report /tmp/metadata-build.json
```

For each symbol and date, the builder uses the most recent reference record effective on or before that date and records its date in `reference_effective_date`. Reference dates must increase within each symbol and cover its first price-grid date; later records are not used early. An optional `known_date` column must be complete and no later than the record's `effective_date`; a later knowledge date is rejected instead of backdating that information. When supplied, the selected date is preserved as `reference_known_date`. These are dates rather than timestamps, so a same-day record must still have been available before the simulated decision or fill. Every date/symbol needs an explicit action row, including zero dividends and split factor 1 when the source establishes no event. Missing, duplicate or unknown action records stop the build. Reference fields are assumed to remain valid until changed, so provide every relevant change, including the end of a halt, and ensure each value was applicable and available for the simulated decision. This expansion does not create historical membership, locates or actions from current data.

To add complete wide volumes to an existing metadata file that does not yet contain `volume`, run:

```bash
python3 -m statarb.attach_volume --prices /tmp/universe.csv --metadata /data/metadata.csv \
  --volumes /tmp/volumes.csv --output /tmp/metadata-with-volume.csv --report /tmp/volume-join.json
```

The join requires exactly matching dates and symbols, validates the original metadata grid, and rejects missing volumes rather than filling them. Zero is preserved as a reported zero. Existing metadata fields are retained and an existing `volume` column is not overwritten. The report hashes the inputs and output. The join does not verify the provider, trading-session convention or whether volume is in historical share units; check these before using volume limits or market impact. Use raw prices with matching actions, review exchange sessions and missing values, and do not forward-fill suspensions. HKEX provides [historical data product information](https://www.hkex.com.hk/Global/Exchange/FAQ/Market-Data/Getting-Market-Data/Historical-Data?sc_lang=en); access and usage terms depend on the dataset. No vendor data is bundled or downloaded by this adapter.

## Strategies and timing

- `spread`: ordinary least squares fits `y = alpha + beta*x` on the formation sample, then trades the fixed-share spread `y - alpha - beta*x` using rolling z-score entry and exit thresholds.
- `ratio`: trades the rolling z-score of `log(y/x)`, with equal-dollar long and short targets at the prior-close sizing prices. It does not fit or use OLS; reported alpha=0 and beta=1 are placeholders.

Each model can use `--signal-mode reversion` (the default) or `--signal-mode momentum`. For a high positive z-score, reversion shorts the spread while momentum goes long; for a low negative z-score their directions reverse. Reversion exits as z returns toward zero. Momentum exits its long when z falls to `exit` or below, and exits its short when z rises to `-exit` or above. This is a **relative z-score breakout baseline**, not a conventional return-based time-series or cross-sectional momentum strategy. It uses the same position sizing, formation window, execution, costs and optional controls as reversion:

```bash
python3 -m statarb --strategy spread --signal-mode momentum --walk-forward-bars 63 --output /tmp/momentum.csv
python3 -m statarb --strategy ratio --signal-mode reversion --walk-forward-bars 63 --output /tmp/reversion.csv
```

Pass `--signal-scale mad` to use `(last spread - median) / (1.482602218505602 × MAD)` instead of the default mean and sample standard deviation. The median and median absolute deviation (MAD) are computed over the same trailing window through the previous close. This option applies to both spread and log-ratio models, with either reversion or momentum signals. Pair, universe, and cost-sensitivity commands accept it; nested selection can set the default or specify `signal_scale` per candidate. If the scale is effectively zero, the z-score is undefined and no z-score-based entry, exit, or z-stop occurs on that bar; a holding limit or recall can still close a position. MAD thresholds are not interchangeable with standard-score thresholds, and robust scaling does not make the fitted OLS hedge or future returns robust to outliers. Predeclare choices and evaluate them out of sample.

The universe command also accepts `--signal-mode`; it still uses the same cointegration-based pair screen even for momentum. No result establishes profitability, and comparing variants on a final holdout would consume that holdout.

The first `--formation` observations are training/warm-up only; all remaining observations are out of sample. On each test bar, the signal uses the preceding close and rolling observations through that close. The default assumes a fill at the next close; the optional next-open mode is described below. In both modes, entry quantities are set using the prior close, adjusted for any split assumed known before the order, not the future fill price. A new position does not earn price movement before its fill. Holdings remain fixed shares until an exit except for supplied splits, and open holdings are marked at the final close rather than forcibly liquidated. The latter means terminal liquidation costs are excluded. Orders execute as atomic full pairs, with fractional shares by default; cash, short proceeds, fixed-share P&L, costs and short borrow are tracked. There is no margin or interest model. Actual gross exposure at the fill may be above or below the target because prices can move after sizing; the engine does not enforce margin limits.

Metrics include total return, annualized sample volatility, zero-risk-free Sharpe, maximum drawdown including initial capital, turnover, fees and borrow. Annualization assumes 252 bars. They are descriptive, not evidence of profitability. Formation and parameter selection must remain separate from evaluation; a single split alone is not sufficient. Optional screening and walk-forward evaluation are described below; they do not prove significance or profitability.

Use `--signal-lag 2` to delay a generated close-based signal by one additional bar; the default `1` is the usual next-bar fill. Signals are computed with the model fixed at the start of each backtest or fold, then queued. A new fold starts with an empty queue, so its first `signal_lag - 1` bars cannot act on a queued signal. The daily output records the close used for each defined score as `signal_date`; it is blank when no score is available. Entry, signal exits and z-stops use the delayed score; scheduled fold-end exits, borrow recalls and holding limits still act immediately at the modeled fill. Entry sizing and volume/eligibility checks use the most recent information available to the engine at the fill, not the old signal's sizing inputs. The queue models delayed decisions with full atomic fills; it does not model a submitted order resting in the market, cancellation, partial fills or intraday latency. Pair, universe and sensitivity commands accept this option; nested candidates may also set `signal_lag` individually.

Entry sizing for **both** fill modes uses the prior-close reference prices. The output fields `sizing_date`, `sizing_x` and `sizing_y` capture that reference on entry attempts; prices are adjusted into the current share units for a split. This changed the earlier next-close implementation, which sized using the future fill close. Rerun previously saved backtests when comparing results across versions.

### Next-open execution

Add `--fill-at open` to the pair command to use the following bar's open rather than its close. A real pair CSV must include `x_open` and `y_open` alongside `date,x,y`; all test rows need positive opens for both legs. Formation-only rows may leave opens blank. Prices are raw and in the same units as the closes:

```csv
date,x,y,x_open,y_open
2024-01-02,100,90,99,91
2024-01-03,101,89,100,90
```

As with close fills, an entry's quantities are determined using the previous close, adjusted for any supplied split effective before the open. This avoids sizing from the future opening price. The order then fills at the supplied open, with transaction costs, and the remaining position is marked at the day's close. Existing positions receive the overnight move before an open exit; new positions receive only the subsequent intraday move. The actual gross exposure at the open can differ from the configured target after an overnight gap. Borrow is still approximated using prior-close short value per bar, with no separate intraday financing model. Daily output records raw closing marks, reference fill prices, pre-trade equity, and the entry sizing date and split-adjusted reference prices separately.

These are idealized full fills at the published open: auction eligibility, spread, depth, partial fills, price limits and order timing are not modeled. An exit at a scheduled fold boundary occurs at the final bar's selected fill (open in this mode). For universe selection, pass `--fill-at open --opens opens.csv` alongside the wide close CSV. The open file must have exactly the same dates and symbol columns in the same order, using the same raw price basis and currency as the closes. Blank opens are allowed for formation rows and unselected symbols, but a missing open for either selected leg anywhere in a test fold stops the run without substituting a different pair. The usual `--allow-missing` flag controls blanks in the **close** file; it is not required for blank opens. The report records a hash of the open file.

```bash
python3 -m examples.make_synthetic_universe --output /tmp/close.csv --opens-output /tmp/open.csv
python3 -m statarb.universe --csv /tmp/close.csv --opens /tmp/open.csv --fill-at open \
  --formation 200 --test-size 63 --output /tmp/universe-open.csv --report /tmp/universe-open.json
```

These example opens equal the previous close and contain no realistic gaps. Compare modes only on suitable point-in-time open and close data; a historical opening price does not guarantee a fill.

### Optional risk controls

Pair, universe, portfolio and sensitivity commands accept `--stop-z`, `--max-trade-loss`, `--take-profit`, `--max-holding-bars` and `--cooldown-bars`. They default to disabled except cooldown, which defaults to zero. Nested runners accept these controls in candidate specifications and accept `--max-trade-loss` and `--take-profit` as shared defaults:

```bash
python3 -m statarb --entry 1.5 --stop-z 3 --max-holding-bars 20 --cooldown-bars 3 --output /tmp/risk-example.csv
```

`stop-z` must exceed the entry threshold. It closes a long spread when the prior-close z-score is at or below `-stop-z`, or a short spread when it is at or above `stop-z`. Like the ordinary signal, the stop executes at the next selected fill (open or close); it is not an intraday stop, price limit or guaranteed maximum loss. `max-holding-bars` is the maximum number of fill-to-fill bar intervals held: with a limit of one, an entry at one bar’s selected fill closes at the next bar’s selected fill, even if the z-score cannot be computed. `cooldown-bars` blocks new entries for that many full bars immediately after any exit; its countdown advances even when no entry signal appears. Signals blocked by cooldown are recorded in `reject_reason`.

`--max-trade-loss 0.05` requests an exit when the previous close's marked equity has fallen at least 5% below equity immediately before that trade's entry costs. This fraction uses the entire account's entry equity as denominator, not the position's gross notional. It includes entry costs, accumulated borrow, distributions and marked price P&L; the daily `prior_trade_return` field records the value checked while the stop is enabled. The decision uses the previous close and is independent of `--signal-lag`, then executes at the current bar's selected fill. Price gaps, fees, short exposure or insolvency may produce a larger loss. This is not an intraday stop order or a guaranteed loss limit.

`--take-profit 0.05` requests an exit when the prior-close marked gain reaches 5% of equity immediately before that trade's entry costs. It uses the same net account-equity measure as the loss stop, including entry fees, borrow and distributions, and executes at the next selected fill. The daily `prior_trade_return` is recorded when either control is enabled. An adverse gap or exit costs can erase the marked gain; it is not a guaranteed profit or an intraday limit order.

`exit_reason` records `signal`, `z_stop`, `trade_loss_stop`, `take_profit`, `max_holding`, `borrow_recall` or `fold_end`. If several conditions occur together, scheduled fold-end liquidation takes priority, followed by a supplied borrow recall, the trade-loss stop, the profit target, the z-stop, holding limit and signal exit. For momentum, an adverse gap may trigger both the z-stop and the normal exit; the z-stop takes priority. Risk controls act only on open positions and do not prevent a fresh entry merely because the entry z-score already exceeds the stop threshold; a stop can be triggered only from a later prior close. Every fold begins flat with a fresh cooldown, and fold-end liquidation costs are charged. The controls do not model missing prices, guaranteed loss limits, margin calls or delayed execution after exchange halts.

### Cost-sensitivity grid

For a **preselected pair**, rerun the same walk-forward strategy across a predeclared grid of proportional transaction costs and short-borrow assumptions:

```bash
python3 -m statarb.sensitivity --fee-scales 0 1 2 --borrow-scales 0 1 2 \
  --formation 200 --test-size 63 --output /tmp/cost-grid.json
```

By default this uses synthetic data; supply `--csv pair.csv` and, if appropriate, `--fee-schedule fees.csv` for your own research. A fee scale multiplies commission, slippage and both sides of all flat, common and leg-specific dated fee schedules. A borrow scale separately multiplies both the flat annual short-borrow bps and any supplied per-symbol rates. `1` means the configured base assumptions and `0` removes that category. The output records the complete configuration, scaled costs, input hashes, fold metrics and trade summaries for every combination. It permits up to 100 unique combinations. Use `--help` for strategy, execution and risk-control options.

Each scenario is a **full rerun**, including position sizing, lot rounding, fees, borrow, fold-end liquidation and any rejected orders. Signals may lead to different executed positions when costs affect available equity or lot sizes, so results need not vary monotonically. Scenarios where equity becomes nonpositive are reported as `insolvent` with the simulated date and stage; they have no completed performance statistics. The model stops at insolvency before a fill, immediately after fill costs, or at the closing mark; with open fills, a subsequent intraday price recovery cannot erase insolvency immediately after the open. It does not simulate margin calls, liquidation mechanics or losses beyond that point.

The fixed-pair grid is descriptive and covers only a preselected pair, not automated universe selection. It does not estimate real market impact, borrow availability, changing spreads or strategy-selection bias. Choose the grid before evaluating a separate holdout; using the holdout to tune assumptions consumes it.

For universe selection, `statarb.universe_sensitivity` also varies initial capital:

```bash
python3 -m statarb.universe_sensitivity --csv /tmp/wide.csv --screen-method distance \
  --max-distance 0.01 --capital-scales 0.1 1 10 --fee-scales 1 2 --borrow-scales 1 2 \
  --output /tmp/universe-sensitivity.json
```

Each scenario is a full universe backtest, with its own position sizing, capital, fees, borrow, volume checks and fold results. Capital scales multiply the configured initial cash; fee scales multiply commission, slippage, impact and common or symbol-specific fee schedules; borrow scales multiply flat and supplied symbol borrow rates. Identical formation screens are reused across scenarios, but trading is rerun. The report records each configuration, fold, trade summary and insolvency; up to 100 distinct combinations are allowed. Metadata, opens, cutoff and the usual universe execution constraints are supported. Positive impact requires complete volume metadata and fails when an executed leg has zero prior volume.

Add `--portfolio-pairs 2 --allocation inverse_volatility` to the same command to rerun the disjoint-pair portfolio instead of the single-pair universe strategy. Each capital/cost scenario reruns sleeve sizing, allocations and trading; the report includes per-fold sleeve results and a combined trade summary. An insolvent sleeve stops that scenario and is identified by fold and pair. `--volatility-floor` controls the inverse-volatility floor. Without `--portfolio-pairs`, the command retains its single-pair behavior.

This is a sensitivity analysis, not an estimate of market capacity or live execution. Larger capital can change trades through lot rounding, volume limits and costs. Results need not vary monotonically; select assumptions and grid before examining the holdout. It does not perform nested strategy selection.

### Bootstrap a backtest or paired comparison

The optional bootstrap command resamples fixed-length circular blocks of daily **net equity returns**. It runs with the standard library and reads the daily CSV output from either backtester:

```bash
python3 -m statarb.bootstrap --csv /tmp/daily.csv --initial-equity 1000000 \
  --block-size 5 --samples 1000 --seed 42 --output /tmp/bootstrap.json
```

Use the actual starting equity, including when the first test day incurs entry fees. For a paired comparison, add `--compare /tmp/other.csv --compare-initial-equity 1000000`. Dates must match exactly; the same sampled blocks are used for both series and the report shows A minus B. Results contain the observed arithmetic annualized mean return, sample volatility and zero-risk-free Sharpe, plus percentile bounds from the resampled statistics. The report records the seed, block size, confidence level, dates and input hashes. `--periods-per-year` defaults to 252; annualized mean here is arithmetic, not compounded CAGR.

A zero-volatility sample has an undefined Sharpe. Such resamples are excluded only from Sharpe quantiles, and `defined_samples` shows how many remain; bounds are null if none are defined. A small defined count makes those bounds especially unreliable. Blocks preserve local ordering but their joins are artificial; this resamples realized returns, **not** the trading, pair-selection or fitting process. The bounds are conditional on the sample, configuration and block size, and assume sufficiently stable dependence; they do not correct for strategy selection, multiple trials, regime changes, survivorship bias, bad data or transaction-cost errors. They are not forecasts or proof of an edge. Check several predeclared block sizes and keep a final holdout separate. The [arch circular block bootstrap documentation](https://arch.readthedocs.io/en/latest/bootstrap/generated/arch.bootstrap.CircularBlockBootstrap.html) describes the family of methods; this implementation is independent.

### Trade ledger

After a pair or universe backtest, convert its daily output into a trade-by-trade ledger:

```bash
python3 -m statarb --entry 1.2 --max-holding-bars 20 --output /tmp/daily.csv
python3 -m statarb.trades --csv /tmp/daily.csv --output /tmp/trades.csv
```

The ledger groups each flat-to-position entry through its exit, recording direction, pair, fold, raw entry and end prices, initial shares, holding intervals, turnover, fees, tax, execution cost, impact cost, borrow, dividends, price P&L and net P&L. Impact is included within execution cost, which is included with tax in total fees; do not add impact a second time. When older daily outputs lack a component, the corresponding ledger and closed-trade summary component is blank or null rather than assumed zero. Entry equity is measured at the entry fill, immediately before entry costs; `return_on_equity` divides net P&L by that equity, not by gross exposure. Open positions are included as `open`, marked at the final close without hypothetical exit costs; closed-trade statistics exclude them. The command prints counts, win rate, average closed P&L and profit factor; win rate is null when there are no closed trades, and profit factor is null when there are no losing trades. The decomposition `price_pnl = net_pnl + fees + borrow - dividends` follows this engine's accounting and assumes no external cash flows.

Daily results must come from the current framework version and contain raw closing marks, fill prices and pre-trade equity; rerun older backtests before exporting a ledger. The tool checks position transitions and dates but is not a substitute for broker-level execution records. Quantities are entry quantities; splits may change later holdings, which remain visible in the daily CSV. Open trades are not forcibly closed for reporting.

## Walk-forward evaluation

Pass `--walk-forward-bars 63` to refit the spread model every 63 test bars using the immediately preceding formation window. Folds start flat, liquidate at the scheduled final bar’s selected fill (with costs), carry net capital forward, and do not overlap. An ending fragment of one or two bars is omitted and reported as `untested_tail_bars`. Formation may include earlier test periods, but never the current or future test period. For `ratio`, the same folds are used without OLS. JSON output reports every training/test date range, fit, and fold metrics. The last partial fold can be shorter than requested, provided it has at least three bars. Parameters and pair selection must themselves be chosen without inspecting these evaluation folds; for automatic per-fold pair screening, use the universe workflow below.

### Nested walk-forward candidate selection

For a **preselected pair**, `statarb.nested` chooses among a predeclared JSON list inside each outer fold:

```bash
python3 -m statarb.nested --candidates examples/nested_candidates.json --objective sharpe \
  --formation 200 --validation 63 --test-size 63 \
  --output /tmp/nested-daily.csv --report /tmp/nested-report.json
```

Supply `--csv pair.csv` for your own data; the example defaults to synthetic data. Each candidate explicitly specifies an `id`, `strategy`, `signal_mode`, `lookback`, `entry` and `exit`. Optional `stop_z`, `max_holding_bars`, `cooldown_bars`, `signal_scale`, `signal_lag`, `max_entry_imbalance`, `max_trade_loss` and `take_profit` are candidate-specific. The three nested commands also accept `--signal-scale`, `--signal-lag`, `--max-entry-imbalance`, `--max-trade-loss` and `--take-profit` as shared defaults; a candidate field overrides the corresponding default, including an explicit `null` to disable an optional control. Reports include `effective_candidate_configs` showing the resolved settings before fold-specific capital is applied. Other execution, capital and fee assumptions are common; up to 32 candidates are allowed. See the example file and `--help`.

For each outer fold, the preceding formation window is divided into an earlier inner training sample and a later validation sample. Each candidate is fitted on inner training, traded and liquidated on validation, and scored by the explicitly selected `sharpe` or `total_return` objective. It must meet `--min-trades` (default 1 closed validation trade); undefined scores, insufficient trades, failed fits and simulated insolvencies are recorded rather than selected. The highest score wins; ties follow candidate-file order. If none qualifies, the outer fold stays in cash. The selected model is refitted on the **full** preceding formation window and traded on the next outer test fold, then liquidated. Net capital carries into the next fold; that known capital is also used for the next inner comparisons, so board-lot effects are reflected. Each fold starts flat and cooldowns reset.

The report records every candidate's validation result, selection, dates, fit, costs and input hashes. The daily output includes the selected candidate and works with `statarb.trades`. An ending one- or two-bar fragment is reported as untested. To limit development to a date, pass `--end-date YYYY-MM-DD`; later price values are not parsed or used, although the entire date column is checked for ordering and the entire input file is hashed for provenance. This is not a security lock: keep a final holdout physically separate when practical.

The fixed-pair nested workflow does not automatically select a pair, correct overfitting, or prove an edge. Candidate definitions, objective, validation length and minimum trade count must be chosen in advance. Repeatedly changing them after examining outer folds makes those folds development data; reserve a separate final holdout. Short validation windows, multiple comparisons, costs, lot effects and regime shifts can make the chosen candidate unstable. No selection-adjusted p-value is calculated.

## Serial-correlation risk diagnostic

The standard Sharpe in the backtest annualizes daily volatility by the square root of 252. To inspect sensitivity to serial correlation, predeclare a lag count and run:

```bash
python3 -m statarb.serial_risk --csv results.csv --initial-equity 1000000 \
  --lags 10 --output /tmp/serial-risk.json
```

The report includes per-lag return autocovariances and autocorrelations, plus naive and Bartlett-weighted long-run variance estimates with corresponding annualized arithmetic volatility and zero-risk-free Sharpe estimates. It uses the full-sample mean and divides every autocovariance by the number of returns; therefore the naive value differs slightly from the main engine's sample-standard-deviation Sharpe. The first return includes the change from the stated initial equity. As with the other daily reports, periods are treated as equally spaced observations.

For a nonzero or time-varying benchmark, add `--risk-free-csv /tmp/risk-free.csv`. The CSV must contain `date,return` with exactly the same dates as the daily result; each value is the **simple return for the period ending on that date**, including the first interval from initial equity. The report retains its original zero-risk-free statistics and adds `excess_return_statistics` computed from strategy return minus the supplied risk-free return for each bar, plus the benchmark input hash. The excess series has its own autocovariances and volatility. Supply returns in the same currency and period convention, accounting for non-trading-day accrual as appropriate; the command does not fetch rates, convert annual yields, or credit interest to the simulated cash balance.

The Bartlett estimate is a long-run approximation, **not** an exact finite-year compounded-return volatility, confidence interval, significance test, or correction for strategy selection. Results depend heavily on the chosen lag, sample size and return stationarity; zero variance gives an undefined Sharpe. Do not select lags after inspecting a final holdout. See [Lo, The Statistics of Sharpe Ratios](https://alo.mit.edu/research-page/the-statistics-of-sharpe-ratios/) for why serial correlation affects Sharpe scaling.

## Formation stationarity diagnostics

With the optional research dependencies installed, inspect the individual legs before interpreting cointegration results:

```bash
python3 -m statarb.stationarity --csv pair.csv --formation-end 2024-12-31 \
  --regression c --adf-maxlag 5 --output /tmp/stationarity.json
```

The command runs [ADF](https://www.statsmodels.org/v0.14.6/generated/statsmodels.tsa.stattools.adfuller.html) and [KPSS](https://www.statsmodels.org/v0.14.6/generated/statsmodels.tsa.stattools.kpss.html) tests on each leg's log split-adjusted level and first log difference through the inclusive cutoff. It uses AIC lag selection for ADF and automatic lags for KPSS; `--regression c` uses a constant and `ct` includes a trend. The report records statistics, p-values, critical values, lags, library version, test failures and warnings. KPSS p-values can be bounded by the implementation's lookup table; inspect its warnings. Dividend adjustments are not applied to these series.

ADF tests a unit-root null, while KPSS tests a level- or trend-stationarity null. Results depend on model specification, lag choice, sample size and structural changes; failure to reject is not proof, and checking these tests does not establish I(1), cointegration or profitability. These individual-series diagnostics do not use ordinary ADF p-values as a cointegration test for an estimated spread. They do not select pairs or alter strategy runs, and repeated searches across symbols, settings and windows introduce additional selection effects. Predeclare the formation window and preserve a separate holdout.

## Passive benchmark

To compare a fixed pair's backtest against a long-only buy-and-hold allocation, use the same price file and start on the strategy result's first date:

```bash
python3 -m statarb.benchmark --csv prices.csv --start-date 2024-01-02 \
  --end-date 2024-12-31 --x-weight 0.5 --output /tmp/benchmark.csv
python3 -m statarb.bootstrap --csv results.csv --initial-equity 1000000 \
  --compare /tmp/benchmark.csv --compare-initial-equity 1000000 --output /tmp/comparison.json
```

The benchmark buys x and y at the first close using the stated fractions of initial capital, with proportional entry fees reserved inside each allocation. It holds fractional shares, applies supplied subsequent splits and cash dividends, and retains dividends as cash without reinvestment. It does not receive the first bar's dividend. By default it marks holdings at the final close without selling; add `--liquidate` to sell at that close and charge the applicable exit fees. Common or leg-specific fee schedules and commission/slippage assumptions can be supplied as in the pair command. Its output works with the bootstrap and exposure reports; the bootstrap requires exactly matching dates. Match the date range, initial equity, data and assumptions deliberately. This long-only benchmark has different market exposure from a long-short strategy; it is a reference, not a market-neutral control or a risk-matched comparison. First-close benchmark entries can also differ in timing from strategy open fills. Supplied execution-availability flags must allow each required entry and, when liquidation is requested, final sale; otherwise the run stops. The benchmark does not model volume-dependent impact. No interest, payment-date timing, rights or other complex actions are modeled.

For a multi-pair portfolio, a fixed, predeclared universe basket is also available:

```bash
python3 -m statarb.universe_benchmark --csv /tmp/universe.csv --start-date 2024-01-02 \
  --end-date 2024-12-31 --symbols 0005.HK 0011.HK --metadata /tmp/metadata.csv \
  --liquidate --output /tmp/universe-benchmark.csv --holdings /tmp/basket-holdings.csv \
  --report /tmp/basket-report.json
```

By default, the basket buys the selected symbols at the first close with equal portions of initial equity including entry fees. Alternatively, replace `--symbols ...` with `--weights /data/basket-weights.csv`; that CSV must contain unique `symbol,weight` rows with strictly positive fractions summing to one (within 1e-12). The report records the normalized weights and input hash. The basket holds fractional shares without rebalancing, applies supplied splits and net cash dividends, and retains dividends as cash. `--liquidate` optionally sells at the final close and charges exit fees. Without `--symbols` it uses every input symbol; predeclare the basket rather than choosing it after seeing results. Common or symbol-specific fee schedules and a default dividend-withholding fraction are supported; dated metadata can override withholding and mark execution unavailable. Selected symbols require valid prices on every benchmark date; missing prices and unavailable required fills stop the run. Metadata, when supplied, must cover the complete input price grid through the cutoff, including dates before the benchmark start.

This static long-only basket is not a risk-matched or market-neutral benchmark, and the tool does not infer index membership, delistings, transaction impact or data adjustments. Use comparable currency, timing, costs and corporate-action conventions when comparing it with the strategy.

## Relative performance

To compare the aligned equity curves directly, run:

```bash
python3 -m statarb.relative_performance --csv results.csv --initial-equity 1000000 \
  --benchmark /tmp/benchmark.csv --benchmark-initial-equity 1000000 \
  --output /tmp/relative.json --daily /tmp/relative-daily.csv
```

The report uses each period's strategy return minus benchmark return for arithmetic active return, sample tracking error and information ratio. It also compounds the ratio of the two gross returns into relative wealth, starting at 1, and reports its maximum drawdown from an earlier relative peak. The first return includes each curve's change from its stated initial equity. Both curves must have exactly matching dates; no prices or dates are filled. Zero active-return volatility gives an undefined information ratio.

These statistics are descriptive: annualization assumes equally spaced bars and does not correct for serial correlation, strategy selection or an inappropriate benchmark. A long-only benchmark can carry substantial market exposure that a long-short pair does not. Compare compatible currencies, timestamps, costs and liquidation assumptions, and use independent data for final evaluation.

## Rolling market exposure

To inspect a strategy's historical sensitivity to a market benchmark, provide a second `date,equity` CSV with exactly matching dates:

```bash
python3 -m statarb.market_exposure --csv results.csv --initial-equity 1000000 \
  --benchmark market.csv --benchmark-initial-equity 100 \
  --window 63 --output /tmp/market-exposure.json
```

For each date after the warmup, the report regresses strategy arithmetic returns on benchmark returns with an intercept, using the preceding 63 observations through the previous date. It reports the fitted beta, per-bar intercept, correlation and training dates; a constant benchmark window is marked undefined. The first return in each file is measured from its specified initial equity. Both series must cover the same dates and use compatible currency, market-close timing and return conventions; no calendar matching or currency conversion is inferred.

This is an in-sample rolling descriptive regression, not a forecast, factor-neutrality guarantee, significance test or causal attribution. A market index alone cannot capture sector, style, currency or other exposures. The intercept is not a risk-free-adjusted alpha. Stale prices, asynchronous closes, short samples and changing relationships can materially distort the estimate.

## Entry hedge balance

Use `--max-entry-imbalance 0.1` on the pair, universe, nested or sensitivity command to reject an entry when its absolute net notional exceeds 10% of gross notional at the prior-close sizing prices. The check uses the proposed quantities **after** board-lot rounding and rejects both legs with `entry_imbalance`; it does not resize them. The daily `entry_imbalance` field records the measured fraction when the check is reached. Nested candidates may specify their own `max_entry_imbalance`.

This is a dollar-balance constraint, not beta, sector or currency neutrality. A zero threshold permits only numerically equal opposite notionals, subject to a small floating-point tolerance. Fill-price gaps and later price movements can change the actual imbalance, and exits are never blocked by this check. It is disabled by default; without it, a fixed spread with a negative hedge ratio can put both legs on the same side.

## Prior-volume liquidity diagnostic

For a fixed-pair backtest, provide a separate CSV with `date,x_volume,y_volume`, where volumes are shares traded in the corresponding historical share units and dates are strictly increasing:

```bash
python3 -m statarb.liquidity --csv results.csv --volumes pair-volumes.csv \
  --threshold 0.05 --max-age-days 7 --output /tmp/liquidity.json
```

The report reconstructs each leg's signed share order from the change in position after applying that day's supplied split. It divides the absolute order size by volume from the immediately preceding result bar, converting that volume into current share units for a same-day split. For the first result bar, it uses the latest earlier volume date within `--max-age-days`; it cannot verify whether that date was the previous market session. Later missing previous-bar volume is not filled from older observations. Missing, stale, or zero volume is marked unassessed. The report includes source dates and input hashes, and assumes the result starts flat. For universe results, use `--symbol-volumes` instead of `--volumes` and provide a wide CSV with `date` followed by symbol-named columns matching the universe output, for example `date,0005.HK,0011.HK`. Blank cells or absent symbol columns are reported as unassessed. The report follows selected symbols across flat fold boundaries and rejects a pair change while a position remains open.

For fixed-pair, nested-selection and cost-sensitivity runs, `--max-volume-fraction 0.05` also applies an optional entry constraint. Supply `x_volume,y_volume` columns containing finite nonnegative share volumes on every pair CSV row, including formation bars. At entry, after lot rounding, each proposed leg must be no larger than the fraction of its **previous bar's** volume, adjusted into current share units for a current-day split. If either exceeds the limit, both legs are rejected with `volume_limit`; direct API calls with missing prior volume reject with `volume_unavailable`. This check does not resize orders, applies to entries only, and assumes exits execute in full even when volume is inadequate. The universe command also accepts `--max-volume-fraction`: supply a complete per-date, per-symbol `volume` field in its metadata file. The long-form importer preserves a complete `volume` column when writing metadata. Each selected leg uses its own preceding-bar volume; unselected symbols do not gate that entry. The constraint is disabled by default, and synthetic data have no volumes.

For a separate cost stress, `--impact-bps 100` adds a hypothetical volume-dependent charge on **both entries and exits** in pair, universe, nested and sensitivity runs. For each traded leg the charge is `abs(shares × fill_price) × (100 / 10000) × sqrt(abs(shares) / prior_volume)`, with the stated bps parameter in place of `100`. Prior-bar volume is converted for a same-day split. The parameter is the assumed bps at an order size equal to the previous bar's volume; it is not estimated or calibrated by this project. Pair CSVs require complete `x_volume,y_volume` columns; universe runs require complete symbol `volume` metadata. A missing or zero prior volume on a traded leg aborts the run rather than inventing an impact cost. `impact_cost` is included in `execution_cost` and total `fees`, and is separately reported in daily rows and metrics. Fee sensitivity scales this parameter along with other transaction costs.

This is a stylized stress assumption using the previous bar's volume, not actual execution participation, realized slippage or an HKEX-calibrated model. It does not model intraday timing, permanent price changes, fill probability or partial orders, and adding it to other slippage assumptions can double-count costs. Empirical impact varies with order size and market conditions; see [Crossover from Linear to Square-Root Market Impact](https://pubmed.ncbi.nlm.nih.gov/30932667/). Select and justify cost assumptions before evaluating a holdout.

This is an ex-ante order-size indicator, not actual participation or a capacity model. Previous-day volume can differ substantially from volume available at the modeled fill; price impact, intraday liquidity, order-book depth, limits, partial fills and cancellations remain unmodeled. The report does not alter positions or reject trades. Verify volume units, corporate-action conventions, exchange calendars and data availability before drawing conclusions.

## Exposure and drawdown report

Inspect marked positions in a completed pair, walk-forward, or universe daily result:

```bash
python3 -m statarb.exposure --csv results.csv --initial-equity 1000000 \
  --gross-limit 1 --output /tmp/exposure.json
```

For each end-of-bar mark, the JSON records each leg's signed notional, gross exposure `(abs(x) + abs(y)) / equity`, net exposure `(x + y) / equity`, and drawdown from the running equity peak including initial equity. It summarizes the largest gross and absolute net exposures, the worst drawdown, invested bars and the number of bars above the specified gross multiple. A cash-only row may omit prices when its quantities are zero. Input must have strictly increasing dates and positive equity, and the report includes an input hash.

This is a diagnostic of marked end-of-day positions, not an exposure or margin limit enforced by the simulator. Intraday peaks, financing, liquidity and broker margin requirements are not modeled; price gaps and fees can make actual exposure exceed the sizing target. Use the actual initial equity of the tested run and compare only results with compatible data and timing.

## Rolling relationship diagnostics

For a preselected pair, inspect rolling formation-window OLS fits before fixing a model:

```bash
python3 -m statarb.diagnostics --csv prices.csv --formation-end 2023-12-29 \
  --window 63 --output /tmp/rolling-diagnostics.csv
```

Each row fits `y = alpha + beta*x` through its ending close and reports the coefficients, sample residual standard deviation, last in-sample residual, and an AR(1) persistence estimate for those fitted residuals. The AR(1) regression includes an intercept; when its slope `phi` lies strictly between zero and one, the reported half-life is `-log(2)/log(phi)` in bars. Otherwise half-life is blank with a status explaining why. Zero-variance price windows are marked failed. Supplied split factors are forward-adjusted from the beginning of the input, so coefficients stay in consistent split-adjusted units across windows; dividends are not adjusted. The command stops at the inclusive formation cutoff and ignores later prices. A row includes its ending close, so it cannot support an order filled at that same close without lookahead.

These are descriptive diagnostics, not a formal structural-break or cointegration test. Half-life is an in-sample estimate, sensitive to sampling error, window choice, nonstationarity and fitting the spread on the same observations; it is neither an expected holding period nor a guarantee of reversion. Negative AR(1) slopes can describe oscillation but do not receive this monotonic half-life calculation. Rolling windows overlap, coefficients can vary because of sampling noise, and a stable-looking fit does not establish future stability. Predeclare the window and interpret the chart or table without repeatedly tuning it on the final holdout.

## Pair screening (optional)

The base engine uses the standard library. For optional Engle–Granger screening, install the research dependency in a virtual environment:

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements-research.txt
python -m examples.make_synthetic_universe --output /tmp/universe.csv
python -m statarb.screen --csv /tmp/universe.csv --formation-end 2020-10-06 --output /tmp/screen.csv
```

The wide input has `date` as its first column followed by one positive close-price column per symbol. Dates must be strictly increasing and each formation row complete; later prices are ignored. Each unique column pair is tested with the second column as dependent variable, a constant and AIC lag selection. Output includes the fixed OLS coefficients, raw p-value, Benjamini–Hochberg (BH) and Benjamini–Yekutieli (BY) adjusted p-values, and errors; failed tests count as p=1 in the correction. Direction matters: changing column order can change results. Use a point-in-time universe and repeat screening inside each formation window if implementing automated selection. The standalone screener is separate from the backtester; the universe workflow below runs the same screening procedure within each fold. Use `--sort-by by` to sort by the more conservative BY adjustment. BY accounts for general dependence among tests when the individual p-values are valid; see the [original paper](https://www.math.tau.ac.il/~ybenja/MyPapers/benjamini_yekutieli_ANNSTAT2001.pdf). Each formation window is a separate testing family. Neither adjustment establishes that the cointegration assumptions hold or corrects repeated searches across windows, universes, strategies, or parameters. Further filtering and selecting one pair do not inherit a simple guarantee for that selected pair. A low adjusted p-value is not a trading signal or a guarantee of stability.

### Re-screen a universe in each fold

```bash
python -m statarb.universe --csv /tmp/universe.csv --formation 200 --test-size 63 \
  --max-q 0.05 --output /tmp/universe-results.csv --report /tmp/universe-report.json
```

Pass `--end-date 2023-12-29` to cap a universe run at that inclusive date and reserve later observations for a separate holdout. The cutoff applies to close and open prices and dated symbol metadata; metadata dates must remain valid ISO dates even for later rows. The report records the cutoff and last included date. Input hashes cover the complete source files, so they change if later rows change even though those rows do not affect the run. Fee schedule files are still fully read and validated; only rates applicable on simulated dates are used. A cutoff helps isolate data but does not enforce an immutable holdout or prevent repeated tuning against it.

As an alternative to cointegration, the universe runner can use a dependency-free normalized-price distance screen:

```bash
python3 -m statarb.universe --csv /tmp/wide.csv --screen-method distance \
  --max-distance 0.01 --output /tmp/distance.csv --report /tmp/distance.json
```

Within each formation window, each leg is divided by its first formation price and the score is the **mean squared difference** of the two normalized price paths. For example, `0.01` corresponds to a root-mean-square difference of `0.1` in normalized-price units. Among successful positive-hedge-ratio OLS fits, the lowest distance at or below the threshold is selected, with input column order breaking exact ties. If supplied, split metadata are applied to formation prices before scoring, as in the cointegration screen. The candidate list and score appear in the report; `--max-q` and `--fdr-method` do not apply to distance screening. It requires no optional statistics package.

Each successful formation screen also reports `ar1_phi`, `half_life_bars` and `persistence_status` for an intercept AR(1) regression of the fitted OLS spread residual on its one-bar lag. A half-life is reported only for `0 < phi < 1`; constant or other residuals have an undefined estimate. Pass `--min-half-life 2 --max-half-life 20` to a universe, portfolio, nested-universe, nested-portfolio or universe-sensitivity run to keep only pairs with a defined formation half-life between 2 and 20 bars, inclusive. Either bound can be used alone. The bounds are disabled by default and apply after cointegration p-value adjustment; the report retains all screening candidates and the chosen threshold. The estimate concerns the OLS residual even when the selected trading strategy uses a ratio signal. It is an in-sample model estimate, not a forecast, a cointegration test, or a guarantee that a spread will revert or trade profitably; short samples and regime changes can make it unreliable. Selecting after multiple-testing adjustment does not guarantee error control for the selected pairs.

Universe and portfolio fold reports annotate every screened candidate with `eligible`, `eligible_rank`, `eligibility_reasons` and `selection_status`. Reasons distinguish failed screens, invalid or nonpositive hedge ratios, invalid or above-threshold scores, and undefined or out-of-range half-lives. An eligible pair may still be `not_selected` because another pair ranked ahead of it or because the portfolio matching rule or pair limit excluded it. `selection_reason` distinguishes these cases. For portfolio selections, `selection_conflicts` lists selected pairs sharing a symbol. For greedy selection, a reached pair limit takes precedence over overlap when the algorithm has already stopped. For exact matching, listed conflicts describe incompatibilities with the final selected set; they do not imply a unique causal reason for the global matching choice. Symbols filtered before pair screening appear separately under `excluded_symbols`; no candidate row is fabricated for them. These fields explain the recorded selection, not execution feasibility or expected performance.

To restrict testing to a predeclared point-in-time classification such as industry, add a nonempty `group` field to every date/symbol metadata row and pass `--metadata metadata.csv --same-group` to the universe, nested-universe, portfolio, or universe-sensitivity command. The long-form importer preserves a complete `group` column when writing metadata. Labels are compared exactly; the system does not infer classifications. Each symbol's label must remain unchanged throughout a formation window or that symbol is excluded from that window with `group_changed_in_formation`. A pair is tested only when both retained symbols have the same formation-period label. Test-period group values do not change that fold's selection.

Add `--min-avg-turnover 50000000` to a universe, nested-universe, portfolio or universe-sensitivity run to exclude symbols whose formation-period average of `close × share volume` is below that amount. The threshold is in the input price currency per bar: for HKD prices it is an HKD-per-bar proxy. A complete per-symbol `volume` metadata field is required. The report records each calculated formation average and flags exclusions as `below_min_avg_turnover`; missing formation prices remain missing and exclude the symbol. This filter is applied before pair screening and multiple-testing adjustment, alongside any group filter.

Close multiplied by volume is an approximation, not actual traded value or executable depth. The filter does not replace the separate order-size constraint or impact assumption. Use comparable currency units, point-in-time volume and an appropriate session calendar, and predeclare the threshold before evaluation.

For cointegration, the within-group pairs across all groups form **one** testing family for that formation window; BH or BY adjustment is applied to those tests before pair selection. The classification, grouping rule and testing family must be declared in advance. A common group does not establish economic comparability, neutralize sector exposure or resolve selection bias, and present-day classifications must not be substituted for historical point-in-time data.

Distance is an in-sample similarity measure, not a cointegration test, p-value, multiple-testing adjustment or proof of mean reversion. It is sensitive to the window's first price and can select spurious relationships; choose the universe, threshold and evaluation windows before testing and reserve a separate holdout.

With the default cointegration method, each fold screens only the preceding formation window, selects the lowest adjusted p-value at or below `--max-q` among successful tests with a positive hedge ratio, and stays in cash if no pair qualifies. BH is the default; pass `--fdr-method by` to select using BY instead. Candidates tied on adjusted p-value keep column order. The same input column ordering determines test direction. Each universe fold starts flat and closes at its final bar’s selected fill; net capital carries forward. CSV rows identify the selected pair; the JSON report contains every candidate, fit, dates, parameters, costs and a SHA-256 hash of the source CSV. Reserve a separate final holdout and make all choices about the universe, screening, thresholds and parameters before examining it. The wide CSV has a fixed set of symbol columns. By default it requires a complete positive price grid; the optional sparse-price mode below accepts blank observations. Neither mode eliminates survivorship bias.

### Nested strategy selection with universe screening

Use `statarb.nested_universe` to evaluate predeclared strategies while re-selecting a universe pair within each fold:

```bash
python3 -m examples.make_synthetic_universe --output /tmp/universe.csv
python3 -m statarb.nested_universe --csv /tmp/universe.csv \
  --candidates examples/nested_candidates.json --objective total_return \
  --screen-method distance --max-distance 0.01 \
  --formation 200 --validation 63 --test-size 63 \
  --output /tmp/nested-universe.csv --report /tmp/nested-universe.json
```

Each outer formation window is divided into inner formation and validation. For each candidate, the runner screens a pair using **only** inner formation, trades and liquidates it on validation, then chooses the highest eligible validation score; ties follow candidate-file order. If no candidate meets `--min-trades` and has a defined score, the outer fold stays in cash. The chosen strategy is then applied to a pair re-screened on the entire outer formation window. The outer pair can therefore differ from the validation pair. The next outer test is traded and liquidated independently, and net equity carries forward. A one- or two-bar final fragment is reported as untested.

The report contains each validation pair, screening candidates, score, selected strategy, outer screen, dates and fold metrics. Both distance and optional cointegration screens are supported, along with cutoff, metadata, open-price, symbol-fee, borrow, volume and impact options; see `--help`. The output works with the trade ledger and other daily reports. This is one selected pair and one selected strategy per fold, not a multi-pair portfolio. It does not correct for trying many universes, candidates or research configurations, and repeatedly using outer results for tuning consumes them. Reserve a separate final holdout. Missing selected-pair test prices or unusable required volume abort the run rather than selecting a different pair using future information.

### Drawdown episodes

The aggregate maximum drawdown does not show how long a strategy remained below a previous peak. Inspect each episode from a daily equity CSV with:

```bash
python3 -m statarb.drawdowns --csv /tmp/portfolio.csv --initial-equity 1000000 \
  --output /tmp/drawdowns.json
```

The report identifies the peak, first underwater date, trough, first recovery date and number of observed bars strictly below the peak. An unrecovered final episode has no recovery date. The initial equity is an undated starting peak, so a loss on the first reported day is included. Ties at a peak establish the most recent peak date; ties at a trough retain the first occurrence. These are observations, not calendar-day durations, and describe the supplied equity curve without estimating future recovery.

### Multi-pair portfolio

`statarb.portfolio` selects up to a predeclared number of disjoint pairs in each formation window and allocates equal capital to each selected pair for the following fold:

```bash
python3 -m statarb.portfolio --csv /tmp/universe.csv --screen-method distance \
  --max-distance 0.01 --max-pairs 2 --formation 200 --test-size 63 \
  --output /tmp/portfolio.csv --pair-daily /tmp/pair-sleeves.csv \
  --trades /tmp/portfolio-trades.csv --report /tmp/portfolio-report.json
```

The runner screens the whole eligible formation universe, ranks qualifying pairs by the chosen distance or adjusted cointegration p-value, then greedily accepts pairs whose symbols have not already been selected. Exact score ties follow input column order. This greedy selection is not a globally optimal matching algorithm. By default, each chosen pair receives the same fraction of the fold's starting equity in an isolated sleeve; it trades independently, starts flat, and liquidates on the fold's final fill. Sleeve equity is summed each day and carried to the next fold. A fold with no qualifying pairs stays in cash; a one- or two-bar terminal tail is reported as untested.

For a small candidate universe, `--pair-selection max_cardinality` instead finds the largest set of disjoint qualifying pairs up to `--max-pairs`. Among sets of equal size it minimizes the sum of their zero-based screen ranks; any remaining tie is resolved by the lexicographically earliest ranked set. This can trade a lower-ranked pair instead of the best individual pair to fill more sleeves. It uses only the formation screen and supports at most 18 symbols appearing in qualifying candidate pairs when selecting more than one pair; it fails explicitly above that bound. The default remains `greedy`. The nested portfolio and portfolio sensitivity commands accept the same option and record it in their reports. Neither matching rule establishes diversification or profitability.

The portfolio daily CSV contains aggregate equity, cash, costs and open-pair count and can be used with the bootstrap and market-exposure reports. To reconcile the sleeves and inspect marked gross, net and per-symbol exposures, run:

```bash
python3 -m statarb.portfolio_exposure --portfolio /tmp/portfolio.csv \
  --pair-daily /tmp/pair-sleeves.csv --selection-report /tmp/portfolio-report.json \
  --output /tmp/portfolio-exposure.json
```

For a fold-by-fold P&L breakdown, run:

```bash
python3 -m statarb.attribution --portfolio /tmp/portfolio.csv --pair-daily /tmp/pair-sleeves.csv \
  --selection-report /tmp/portfolio-report.json --output /tmp/attribution.json \
  --sleeves /tmp/attribution-sleeves.csv
```

The report reconciles sleeve allocations and reserve cash, verifies capital carry between folds and compares each closed-trade ledger with the sleeve's ending equity. Each sleeve's contribution to initial portfolio equity is its net dollar P&L divided by the portfolio's initial equity; these contributions add to the total return, including when capital changes between folds. A cash reserve earns no interest in this model and therefore has zero modeled contribution. The report requires the original fold allocation data and flat sleeve boundaries. It attributes results to sleeves, not individual legs, factors or causal sources of profit. The JSON also includes `pair_summary`, grouping repeated appearances of the same ordered `(x,y)` pair across folds; add `--pair-summary /tmp/pair-summary.csv` to export it. The summary counts selections and closed trades and sums P&L and available cost components. Reversing x and y is treated as a different pair. These are observed, selection-dependent results, not evidence that a pair will remain profitable or that its fold outcomes are independent.

To inspect sector or other classification concentration, add `--group-metadata /data/groups.csv` to the exposure command. The file must contain `date,symbol,group` rows with an explicit group for every selected symbol on every relevant portfolio date; the complete dated metadata file can be used if it contains `group`. The report adds per-date long, short, gross and net exposures for each group, expressed as fractions of portfolio equity, plus maximum group gross and absolute net exposures. It rejects missing or duplicate classifications rather than filling them, and records the input hash. Group labels are user-supplied and can change by date; they must be appropriate to the historical observation. These are marked notional exposures, not beta-adjusted exposures, limits, intraday peaks or guarantees of diversification.

To inspect hypothetical gaps against the marked positions, provide a `scenario,symbol,shock` CSV and run:

```bash
python3 -m statarb.stress --exposure /tmp/portfolio-exposure.json \
  --scenarios /data/shocks.csv --output /tmp/stress.json --daily /tmp/stress-daily.csv
```

A shock is a simple price change: `-0.10` means a 10% fall and `0.20` a 20% rise. Each scenario must explicitly cover every symbol appearing in the exposure report, including selected symbols with zero holdings; unneeded extra symbols are recorded. The tool applies each static shock independently to each marked date as `sum(signed notional × shock)`, then reports stressed equity and the worst percentage result. It rechecks the supplied gross and net exposures and identifies nonpositive stressed equity. See `examples/stress_scenarios_synthetic.csv` for the format.

Alternatively, after generating the exposure report with `--group-metadata`, pass `--group-scenarios /data/group-shocks.csv` instead of `--scenarios`. The group file uses `scenario,group,shock` rows; `examples/stress_groups_synthetic.csv` illustrates the format. Every group appearing on any date must have an explicit shock for each scenario. The tool applies the same percentage shock to all positions in that date's group and verifies the group totals against the reported symbol-level gross and net exposures. A later classification change therefore changes the group shock applied at that later snapshot. Under this simplified model, equal long and short notionals within the same group cancel for a common percentage shock; that does not imply those securities will move together in reality.

This is a linear, instantaneous mark-to-market thought experiment, not a backtest, probability estimate, loss limit or margin model. It does not model correlations beyond the shocks supplied, trading, liquidity, fees, position changes, borrow recalls or forced liquidation. A short can lose more than the available equity when the supplied upward shock is large. Predeclare plausible scenarios and use independent, historically appropriate inputs.

To audit prior-volume order sizes across all portfolio sleeves, supply a wide symbol-volume file:

```bash
python3 -m statarb.portfolio_liquidity --portfolio /tmp/portfolio.csv \
  --pair-daily /tmp/pair-sleeves.csv --selection-report /tmp/portfolio-report.json \
  --symbol-volumes /tmp/volumes.csv --output /tmp/portfolio-liquidity.json
```

The command reconciles the portfolio and selection report first, then applies the prior-volume diagnostic independently to each sleeve. Events retain pair and symbol identifiers; missing or zero volume remains unassessed. As with the single-pair report, the first bar uses the latest earlier available volume within the maximum age and later bars require the preceding sleeve bar's volume. These ratios are indicators based on past daily volume, not actual participation, available depth, or a capacity estimate.

The report checks selected pair identities, per-sleeve equity, aggregate cash and equity, and open-pair counts against the fold report and daily files. It also reconciles available additive daily flow columns, including turnover, fees, borrow, dividends and dividend withholding, against the sum of sleeves. Flow columns must occur in both daily files or neither; the report lists `reconciled_flow_fields`, allowing older files that omit the same fields on both sides. It rejects missing or duplicate sleeve rows and overlapping symbols. These checks do not independently verify the input prices, exchange calendar or every possible shared omission across files. Exposure is marked at each close; intraday peaks, beta neutrality and broker margin are not modeled. The pair-daily CSV contains individual sleeve records and repeated dates, so it must not be passed directly to tools expecting one row per date. Use `--trades` for a combined per-sleeve ledger, or split pair-daily by `pair_id` before using pair-specific tools. The JSON report records screening candidates, selected pairs, sleeve allocations and fold metrics. Metadata, open fills, dated symbol fees, volume constraints, borrow and impact options follow the universe runner; missing selected-pair test data abort the run rather than trigger re-selection.

For an alternative allocation, pass `--allocation inverse_volatility --volatility-floor 0.0001`. Each sleeve's weight is proportional to the inverse of its formation-period one-bar relative-volatility estimate, floored at the stated per-bar value. For spread strategies the proxy is the split-adjusted fixed-hedge price change divided by prior gross notional; for ratio strategies it is half the difference of the legs' simple returns. It uses the fitted formation hedge retrospectively within that formation window, excludes dividends and costs, and assumes daily rebalancing for the ratio proxy; it is not the realized volatility of the traded strategy. Estimates and weights are recorded in the fold report. The floor limits, but does not eliminate, concentration caused by very low estimated volatility.

Set `--max-sleeve-fraction 0.3` to allocate at most 30% of each fold's starting equity to any one pair. Weight above the cap is redistributed proportionally among uncapped pairs; if the qualifying pairs cannot absorb all capital under the cap, the remainder stays as non-interest-bearing `reserve_cash`. The daily portfolio output and fold report record the reserve, and the exposure and liquidity reports reconcile it. The cap applies to initial sleeve allocation, not subsequent marked exposure, which can change with prices and costs. The same option is available in portfolio sensitivity runs.

### Nested multi-pair strategy selection

`statarb.nested_portfolio` evaluates each candidate strategy on an inner portfolio validation period, chooses the best eligible candidate, then re-screens pairs using the full outer formation window and trades the next test fold. The pair screen may therefore select different pairs for validation and the outer test. Allocation, pair selection, sleeve caps and screening settings are fixed for the whole run; the candidate file selects strategy parameters, not allocation rules.

```bash
python3 -m statarb.nested_portfolio --csv /tmp/universe.csv \
  --candidates examples/nested_candidates.json --objective total_return \
  --formation 200 --validation 63 --test-size 63 --min-trades 1 \
  --screen-method distance --max-distance 0.01 --max-pairs 2 \
  --allocation inverse_volatility --max-sleeve-fraction 0.4 \
  --output /tmp/nested-portfolio.csv --pair-daily /tmp/nested-sleeves.csv \
  --trades /tmp/nested-trades.csv --report /tmp/nested-portfolio.json
```

The report records each candidate's validation score, trade count and screened pairs, and the selected strategy, screened pairs and results for each outer fold. If no candidate qualifies, that fold remains in cash. Fold capital carries forward, positions are closed at each fold boundary, and one or two trailing bars are left untested. Portfolio exposure and liquidity commands above accept these outputs. Cointegration, point-in-time metadata, open fills and symbol-specific costs are also supported; see `--help`. In all three nested commands, an optional `--max-validation-drawdown 0.10` disqualifies candidates whose inner validation maximum drawdown exceeds 10%; the report records the threshold and an `excess_drawdown` status. Drawdown includes the starting capital and any cash reserve. This is a historical selection filter, not a limit on subsequent losses. Nested selection does not eliminate selection bias from trying multiple configurations or inspecting outer results repeatedly: keep a separate final holdout.

Isolated sleeves are a simplifying assumption: unused capital is not reallocated during a fold, positions are not netted across sleeves, and shared margin, cash financing, portfolio-level risk limits and cross-subsidy are not modeled. Insolvency in any sleeve stops the run even if other sleeves have positive equity. Disjoint symbols do not guarantee independent risk. Select the universe, thresholds, allocation rule and parameters before testing a separate holdout.

### Optional execution constraints

For a preselected pair, `--lot-x 100 --lot-y 500` rounds each entry toward zero to whole board lots. If either constrained leg rounds to zero, the entire entry is rejected. Optional `x_shortable` and `y_shortable` CSV columns accept `true`/`false` or `1`/`0`; missing columns default to true. A false flag prevents a new entry that would short that leg; closing an existing position is still permitted. The output records `short_unavailable` or `below_board_lot` in `reject_reason` when an entry is rejected. Flags must be available before the simulated fill; they model user-supplied availability, not proof of a locate. Changes to `shortable` or a quantity limit alone do not recall an existing position.

Without a metadata file, the universe workflow assumes both legs are shortable and `--lot-x` and `--lot-y` apply to the selected x and y legs across *all* symbols and folds. With a metadata file, its per-symbol, per-date lots and shortability override those leg-wide assumptions. Both workflows can optionally use supplied borrow limits and recall events, described below; neither independently verifies locates or models odd-lot execution, partial fills or tick-rule compliance. Board-lot rounding changes hedge balance.

### Supplied borrow limits, rates and recalls

The pair CSV may optionally contain `x_borrow_limit`, `y_borrow_limit`, `x_borrow_bps`, `y_borrow_bps`, `x_recall` and `y_recall`. The dated universe metadata may optionally contain `borrow_limit`, `borrow_bps` and `recall` for each symbol. If an optional column is present, **every row must contain a value**: limits and annual rates are nonnegative numbers, and recalls use `true`/`false` or `1`/`0`. Omit a column only when you intend the defaults below. The long-form importer preserves these optional metadata columns when producing a metadata file.

- A limit is the number of shares available for a new short at that bar's fill, in post-split units. After board-lot rounding, a short exceeding its supplied limit rejects the entire pair entry with `borrow_limit`; it is not resized. A missing limit column assumes no quantity cap, which is not evidence that borrow exists.
- A per-symbol rate is annualized bps known at the previous close. Borrow for each leg is charged on the previous close's short market value at that previous bar's rate, divided by 252 by default. Pass `--borrow-day-count calendar` to the pair, universe, nested, or sensitivity command to use elapsed calendar days divided by 365 (ACT/365 fixed), including weekends and gaps. The previous rate and notional are assumed constant throughout each gap; verify the convention and historical rates with the lender. `borrow_x`, `borrow_y` and their sum `borrow` appear in daily results. If a rate column is absent, the configured `--borrow-bps` flat rate applies. Both conventions approximate overnight financing; neither models intraday borrow, settlement or actual broker billing.
- A supplied recall on an existing short forces the entire pair to close at the current bar's selected fill and records `borrow_recall`; a new short in the recalled leg is rejected with `borrow_recall_pending`. The event is assumed known before that fill. A recall flag on a long leg does not force an exit. A missing recall column assumes no modeled recalls.

A recall does not guarantee that a buy-in is possible at the modeled price, and the simulator does not model borrow inventory competition, partial locates, recall notices, settlement or emergency buy-in costs. Limits, rates, and recall flags must come from point-in-time records; shortability alone is not a locate. Existing shorts are not automatically resized when a limit falls. The cost-sensitivity runner scales both flat and supplied per-symbol borrow rates with `--borrow-scales`.

### Sparse universe prices

For the universe command only, `--allow-missing` accepts **blank cells** in the wide price CSV. It does not accept `NaN`, zero, negative or malformed prices. Every fold excludes a symbol if any of its formation-window prices are blank, and the JSON report records the reason in `excluded_symbols`. If fewer than two symbols remain, that fold stays in cash. All exclusions and screening use formation data only; the engine never picks a different pair by inspecting future test prices. An unrelated symbol can have missing test prices without affecting the selected pair.

If either selected leg is missing a close, or a required open in open-fill mode, **anywhere in that fold's test period**, the entire run stops with a date and symbol error and writes no result files. This deliberately avoids inventing a mark, fill or liquidation, even if the pair would have been flat that day. Recover reliable observations or use a model specifically designed for unavailable valuations; do not forward-fill a suspension. A run that completes is still conditional on the selected legs having complete test data, so it is not a solution for delistings, suspensions, or survivorship bias. Supply complete dated metadata separately if using `--metadata`, including on missing-price dates. The standalone screener and preselected-pair command remain strict about missing prices.

### Execution availability and halts

Optional pair CSV columns `x_tradable` and `y_tradable`, or the `tradable` column in per-symbol universe metadata, indicate whether the corresponding leg can execute at that bar's selected fill. Values must be `true`/`false` or `1`/`0` and must be known before that fill; if a column is present it must be complete. The long-form importer preserves `tradable` when producing metadata. If omitted, execution is assumed available.

An unavailable leg rejects a new pair entry with `execution_unavailable`. If a strategy, recall or fold-end exit requires trading a leg marked unavailable, the run stops with an error: it does not invent a fill or silently extend the fold. A held position with no scheduled order remains marked using the supplied close, even while execution is unavailable. Supply a defensible mark independently; this flag does not infer halts from volume, make a stale mark reliable, model delayed orders or partial fills, or solve delistings and missing prices. It applies equally to open and close fills and must describe availability at the selected time.

### Dated universe metadata

The optional `--metadata` file adds one row for **every** date and symbol in the wide price CSV. All seven columns are required; no metadata values are forward-filled:

```csv
date,symbol,eligible,shortable,lot,dividend,split
2024-01-02,0005.HK,1,1,400,0,1
2024-01-02,0011.HK,1,0,100,0,1
```

`eligible` and `shortable` accept `1`, `0`, `true`, or `false`; `lot` is a positive integer; `dividend` is nonnegative per post-split share; `split` is positive new shares per old share. The same action conventions described below apply. Files must contain complete, unique date/symbol rows and prices remain raw. Values must be available point-in-time for the simulated decision or fill. Missing, duplicate, unknown, or invalid metadata cause an error instead of being filled silently.

For each fold, only symbols with a complete formation-price history and marked eligible on **every** day of that formation window enter the screen. The screener uses forward split-adjusted prices; selected pair accounting uses raw prices and supplied actions. On a test day, an ineligible leg blocks new entries and produces `entry_ineligible`; a non-shortable leg blocks an entry that would short it. An existing position is not automatically closed when either flag changes, and the simulation assumes it can be exited. Metadata lot sizes override `--lot-x`/`--lot-y`. No dividends or membership flags are inferred from prices. The metadata grid remains complete even when prices are missing. The conservative eligibility filter does not solve survivorship bias, halts, forced buy-ins or actual borrow locates.

To try the workflow with **synthetic** metadata:

```bash
python -m examples.make_synthetic_universe --output /tmp/universe.csv --metadata-output /tmp/metadata.csv
python -m statarb.universe --csv /tmp/universe.csv --metadata /tmp/metadata.csv \
  --formation 200 --test-size 63 --output /tmp/results.csv --report /tmp/report.json
```

The report records the eligible names and all tested pairs per fold, plus a SHA-256 hash of the metadata. The synthetic metadata assume every symbol is eligible and shortable, with single-share lots and no corporate actions; they are not Hong Kong reference data.

### Dividends and splits for a preselected pair

The pair CSV can optionally include `x_dividend`, `y_dividend`, `x_split` and `y_split`. Missing dividend columns default to zero; missing split columns default to one. Values must be provided for every row of an included column. Prices must be **raw**, in one currency, and the dates must correspond to the ex-date:

```csv
date,x,y,x_dividend,y_dividend,x_split,y_split
2024-01-02,100,50,0,0,1,1
2024-01-03,50,49,0,1,2,1
```

A split factor is new shares per old share (2 for a 2-for-1 split). At the start of the ex-date bar, after prior-close borrow is charged, holdings are multiplied by that day's split factors. Cash dividends per **post-split share** are then credited for long shares and debited for short shares held from the previous close; new positions opened at the ex-date close receive no entitlement. Cash is recognized on ex-date, not payment date. Execution uses raw prices; OLS and signals use a causal forward split-adjusted price series, and spread hedge quantities are scaled for the adjustment. Signals are not dividend-adjusted, and a dividend can therefore move the signal. Output includes daily net `dividend` and split factors, and metrics include total net dividends.

Set `--dividend-withholding 0.20` to withhold 20% of each long leg's gross dividend credit; short-leg dividend payments remain at the full supplied amount. The default is zero. That fraction is the fallback for all symbols and dates, including nested candidates and portfolio sleeves. To override it by leg and date, provide complete `x_dividend_withholding` and/or `y_dividend_withholding` columns in a fixed-pair CSV, or a complete `dividend_withholding` column in per-symbol universe metadata. Each value is a fraction from 0 to 1 for that date; no values are filled forward. The long-form importer preserves the metadata column. The rate applies to the ex-date credit, and a present column must have a value on every row. Daily `dividend` and trade-ledger `dividends` are net of withholding, while `dividend_withholding` and the per-leg `dividend_withholding_x`/`dividend_withholding_y` fields record amounts withheld separately and are not additional deductions from net P&L. Pair and sleeve rows also record the applied `withholding_rate_x` and `withholding_rate_y`. Portfolio daily totals, metrics and ledgers report it. The passive benchmark accepts the same option. This is a simplified ex-date approximation: it does not determine tax residency, treaty eligibility, broker treatment, historical tax classifications, tax credits, reclaim procedures or rounding. Choose the rate from applicable account and instrument information; zero is not a claim about any jurisdiction.

The model does not cover payment-date cash timing, fractional-share cash-in-lieu, stock dividends, rights issues, special distributions, spin-offs, delistings, or vendor corrections. For the universe workflow, supply action fields through the separate per-symbol metadata file described below. Ensure action data are complete and point-in-time; neither adjusted prices nor missing events can be detected automatically.

For a practical process, source links, data requirements, and the outstanding development roadmap, see [the research guide](docs/RESEARCH.md).

## Costs and Hong Kong caveats

The command-line defaults are illustrative: 3 bps commission, 10.85 bps combined tax/exchange charges, 5 bps slippage per traded notional, and 300 bps annualized short borrow on prior-close short notional per trading bar. The combined charge roughly represents 10 bps stamp duty plus 0.27 bps SFC levy, 0.015 bps AFRC levy and 0.565 bps exchange trading fee; it is a flat approximation applied to **both** legs and sides. Actual schedules vary by date, instrument, broker, venue and exemptions; statutory fee rounding, clearing and minimum brokerage are not modeled; historical changes require an explicit schedule. In particular, synthetic history beginning in 2020 does not use historically correct fee schedules. Check the [HKEX transaction fee schedule](https://www.hkex.com.hk/Services/Rules-and-Forms-and-Fees/Fees/Securities-%28Hong-Kong%29/Trading/Transaction?sc_lang=en) and broker terms before use.

### Historical and side-specific fee assumptions

For changing rates or seller-only taxes, pass `--fee-schedule fees.csv` to either the pair or universe command. This replaces the flat `--tax-bps` component; commission and slippage remain additional constant rates. The schedule must be sorted by strictly increasing effective date and cover the first test date. A row applies from its date through the day before the next row; the final rate continues indefinitely, so update the file when rates change. Each rate is a combined proportional charge in basis points (1 bp = 0.01%), applied to the corresponding buy or sell notional on both instruments unless a leg-specific override is supplied. The simulator fails if the schedule starts after the test starts.

```csv
effective_date,buy_bps,sell_bps
2020-01-01,0,5
2024-01-01,0,3
```

These sample numbers are hypothetical, not a market fee schedule. Use `--fee-schedule examples/hk_equity_fees_2023_illustrative.csv` for an **illustrative** Hong Kong ordinary-equity approximation beginning 1 January 2023. It combines stamp duty, the SFC and AFRC levies, and exchange trading fee at 13.85 bps per side until 16 November 2023 and 10.85 bps per side from 17 November 2023. The [HKEX circular](https://www.hkex.com.hk/-/media/HKEX-Market/Services/Circulars-and-Notices/Participant-and-Members-Circulars/SEHK/2023/ce_SEHK_CT_158_2023.pdf) confirms the stamp-duty reduction; the [HKEX transaction schedule](https://www.hkex.com.hk/Services/Rules-and-Forms-and-Fees/Fees/Securities-%28Hong-Kong%29/Trading/Transaction?sc_lang=en) describes levies and fees. Verify the instrument, period, exemptions and current rules before use. This example omits clearing, fee rounding, minimums and brokerage, and does not cover dates before 2023. Do not apply it blindly to ETFs or other exempt instruments.

For preselected pairs, `--fee-schedule-x` and `--fee-schedule-y` independently override the common `--fee-schedule` (or flat `--tax-bps`) for their respective legs. Each file uses the same date/buy/sell format and must cover the first test date. The pair command and cost-sensitivity command support these fixed-leg overrides. The universe command instead supports the symbol-keyed schedules described below, because the instruments occupying x and y can change each fold.

For a separate HKD rounding sensitivity check, provide one row per assumed chargeable transaction with an explicit `stamp_eligible` flag:

```bash
python3 -m statarb.hk_fee_estimate --csv examples/hk_fee_transactions_synthetic.csv \
  --output /tmp/hk-fee-estimate.json
```

The estimator separately rounds stamp duty up to a whole HKD and the SFC levy, AFRC levy and exchange trading fee to cents; it assumes half-cent ties round up. It uses the general rates for 1 January 2023 through 13 December 2026, including the [17 November 2023 stamp-duty reduction](https://www.hkex.com.hk/-/media/HKEX-Market/Services/Circulars-and-Notices/Participant-and-Members-Circulars/SEHK/2023/ce_SEHK_CT_158_2023.pdf), and rejects dates outside that reviewed range. The [HKEX transaction schedule](https://www.hkex.com.hk/Services/Rules-and-Forms-and-Fees/Fees/Securities-%28Hong-Kong%29/Trading/Transaction?sc_lang=en) is the source for the component rates and rounding. Inputs are explicit HKD considerations, not share quantities; the user must establish the correct transaction aggregation and stamp eligibility. The estimates exclude broker and clearing charges, account-specific waivers, non-HKD conversion and special arrangements. For non-HKD transactions, the [IRD guidance](https://www.ird.gov.hk/eng/faq/sdu.htm) describes the applicable exchange-rate approach. This standalone report does not change simulated fills, equity or fee schedules; it is not a broker statement or a substitute for rerunning a backtest with suitable costs.

To estimate these components from simulated orders, create a `symbol,stamp_eligible` CSV with an explicit classification for every traded symbol, then export a complete starting-flat daily result:

```bash
python3 -m statarb.order_export --csv /tmp/pair-sleeves.csv \
  --classifications /tmp/stamp-classifications.csv --output /tmp/orders.csv
python3 -m statarb.hk_fee_estimate --csv /tmp/orders.csv --output /tmp/hk-fee-estimate.json
```

The exporter accepts a fixed-pair daily CSV (with `--fixed-symbols X Y`), a sequential universe CSV, or a portfolio pair-sleeve CSV. It uses fill prices and position changes after split adjustments, verifies reconstructed turnover against each row, and emits one simulated transaction per traded leg. It rejects missing classifications, inconsistent positions and mismatched turnover. It assumes input prices and notionals are HKD, and rounds reconstructed floating-point notionals to eight decimal places. To model changing classifications, include an `effective_date` column (ISO date) and provide strictly increasing dates within each symbol; each trade uses the latest classification effective on that date, and a missing prior classification stops the export. Without that column the classification is constant for the full run. Supply historically accurate eligibility that was applicable to each transaction; the tool does not infer it. Its simulated transactions may not correspond to actual broker contract-note aggregation, and rounding close to a duty boundary may differ from actual charges. Provide the complete starting-flat history; an omitted prior position cannot be reconstructed. Zero-transaction output has a header but cannot be estimated until it contains a transaction. Neither the exporter nor estimator checks actual eligibility or adjusts the original backtest.

For example, `examples/hk_etf_fees_2023_illustrative.csv` contains 0.85 bps per side from 1 January 2023 for the exchange fee and SFC/AFRC levies, without stamp duty. The [Inland Revenue Department](https://www.ird.gov.hk/eng/faq/ETFs.htm) describes the stamp-duty waiver for qualifying ETFs, while [HKEX](https://www.hkex.com.hk/products/securities/exchange-traded-products/investors?sc_lang=en) notes that other transaction and settlement charges apply. This is an approximation, not a universal fee schedule: confirm eligibility, historical dates, exemptions, clearing, rounding and broker charges for the specific instrument and account. The last rate in either illustrative file continues indefinitely until replaced.

```bash
python3 -m statarb --csv pair.csv --fee-schedule-x examples/hk_equity_fees_2023_illustrative.csv \
  --fee-schedule-y examples/hk_etf_fees_2023_illustrative.csv --output /tmp/mixed-pair.csv
```

These example schedules require test dates beginning in 2023 or later. They apply only the stated proportional tax and exchange-charge approximations; commission and slippage remain additional common assumptions. Every test date must be covered by its applicable leg schedule.

#### Symbol-keyed fees for universe selection

For a changing universe, pass `--symbol-fees symbol-fees.csv` to `statarb.universe`. The file has the following format; `EQUITY` and `ETF` are placeholders that must exactly match the price-file column names:

```csv
symbol,effective_date,buy_bps,sell_bps
EQUITY,2023-01-01,13.85,13.85
EQUITY,2023-11-17,10.85,10.85
ETF,2023-01-01,0.85,0.85
```

Dates must be strictly increasing **within each symbol**. Every input symbol must have a schedule, with no extra symbols; no missing mapping is filled from a default. Each fold first selects its pair using formation data, then applies each selected symbol's schedule to its own buys and sells. If either selected schedule does not cover the first test day, the run fails rather than selecting a different pair using future fee information. An unused symbol's schedule may begin later, but will fail if that symbol is selected before coverage begins. The last rate continues indefinitely until replaced.

`--symbol-fees` cannot be combined with the common `--fee-schedule`. It overrides `--tax-bps`; commission and slippage remain common additional costs. The report includes the fee policy, all input schedules and a hash of the fee file. Verify each schedule for the instrument, date, exemptions and account; the example rates are approximations and do not include fee rounding, clearing or brokerage.

Results include daily buy and sell notionals, `tax_x`, `tax_y`, their sum `tax`, and `execution_cost` (commission plus slippage). The sum of those cost components is `fees`; borrow remains separate. Backtests keep the rate in effect on the fill date, including scheduled fold-end liquidation.

The simulator does not independently verify Hong Kong short-selling eligibility or locates, nor does it model real-world recall execution, the tick rule, complex corporate actions, stock suspensions, settlement, liquidity, market impact or exchange holidays. Simple supplied splits and cash dividends are described above. Optional board-lot and supplied shortability constraints are described above. Adjusted closes alone cannot faithfully represent cash dividends and executable fills. A strategy can look profitable here and be impossible or unprofitable to trade. No live trading is included.

## Code and references

`statarb/core.py` implements signal generation and accounting; `data.py` validates CSV data and supplies a deterministic synthetic example; `walkforward.py` runs sequential folds; `screen.py` supplies optional pair research; `__main__.py` is the backtest CLI. Tests exercise causality, accounting, sizing and validation. The implementation is original; no code was copied. For further research, [PairMatrix](https://github.com/abheeshah/pairmatrix) is an open-source pairs research project and [statsmodels' cointegration documentation](https://www.statsmodels.org/stable/generated/statsmodels.tsa.stattools.coint.html) describes an appropriate statistical test. Review a project's license and methodology before incorporating code.

For a review of external research engines, their project-listed licenses, and a proposed cross-engine reconciliation process, see [Open-source research tools](docs/OPEN_SOURCE.md).
