# Research guide and development roadmap

This document is a practical starting point for a research process, not a claim of trading profitability. The framework is a daily-bar simulator with idealized next-close or next-open fills; it cannot establish live execution feasibility.

## Repeatable research process

1. Record a hypothesis, universe, point-in-time membership, data source, timestamp conventions, adjustment policy, parameter range and planned evaluation before testing. Include delisted securities and retain a genuinely untouched final holdout.
2. Obtain synchronized histories without filling missing prices across suspensions. Check data rights, currencies, calendar, duplicates, symbol changes, stale closes, corporate actions, extreme returns and constituent changes. The long-form importer can create a wide file and input provenance manifest, but cannot verify a provider’s price basis or data rights. The audit command flags gaps, exact repeated closes, large action-aware returns and supplied-calendar mismatches without changing data. The standalone screener rejects missing values. With the universe command’s optional sparse mode, symbols missing any formation price are excluded and selected-pair test gaps stop the run; no prices are silently imputed.
3. Restrict screening to the formation sample. Investigate whether series plausibly satisfy the I(1) assumptions of the Engle–Granger procedure, use economic relationships and liquidity filters, and record all tested hypotheses. Choose a direction before screening. The optional screener tests one direction per pair and applies a Benjamini–Hochberg correction; correlated pairs can complicate its statistical interpretation.
4. Evaluate the preselected pair and predeclared parameters in out-of-sample folds. Use the preselected-pair walk-forward mode for repeated model fitting, the nested fixed-pair workflow to select among predeclared candidates on an inner validation window, or the universe workflow to re-screen each fold using only its formation window. Any selection of the pair, parameters or cost assumptions based on those folds converts them into development data. Reserve a final holdout or use properly nested evaluation.
5. Examine fold-level behavior, turnover and drawdown, concentration, spread behavior, breaks, and sensitivity to plausible execution costs and borrow. Compare against simple benchmarks and test across market regimes. Avoid treating an annualized Sharpe from a short or autocorrelated sample as proof.
6. Separately assess whether a short can actually be located and executed, whether lot sizes permit the hedge, and how distributions and corporate actions affect each leg. Record decisions and assumptions so another researcher can reproduce the result.

## Hong Kong sources and practical constraints

- [HKEX securities transaction fees](https://www.hkex.com.hk/Services/Rules-and-Forms-and-Fees/Fees/Securities-%28Hong-Kong%29/Trading/Transaction?sc_lang=en) describes exchange and levy schedules; confirm historical effective dates, stamp duty, broker and clearing charges for each security. The flat built-in default and the dated 2023 example are illustrative; fee schedules can be provided for changing and side-specific rates.
- [HKEX regulated short selling](https://www.hkex.com.hk/services/trading/securities/overview/regulated-short-selling?sc_lang=en) explains designated securities and the tick rule. Eligibility changes over time; the current list cannot be substituted for historical eligibility. Borrow locates, recall risk and financing are separate concerns.
- [HKEX short-selling designated list example](https://www.hkex.com.hk/eng/market/sec_tradinfo/ds20261211.htm) is a dated snapshot, not a point-in-time history or a recommendation. Check the relevant dated list for each observation.
- [statsmodels Engle–Granger documentation](https://www.statsmodels.org/stable/generated/statsmodels.tsa.stattools.coint.html) describes the test, assumptions and implementation options.

Consult the original sources and broker documentation for the relevant period; regulations, charges and data availability change. Daily closing prices do not provide order-book depth, queue position, intraday tick-rule compliance or reliable capacity estimates.

## What is and is not implemented

Implemented: next-close and optional next-open fills for pairs and selected universes, with entry quantities sized from prior closes; spread and ratio models with mean-reversion or relative-breakout signal modes, fixed-share holdings, daily cash/equity accounting, proportional costs, simplified borrow with optional supplied rates, limits and recalls, optional z-stop/holding-limit/cooldown controls, optional board-lot and supplied shortability constraints, supplied cash-dividend and split accounting for preselected pairs, isolated walk-forward folds, nested fixed-pair candidate selection, and optional formation-only cointegration screening with per-fold universe selection, supplied dated symbol metadata and symbol-keyed fee schedules, a trade ledger reconciled to daily equity, fixed-block bootstrap summaries for one or two aligned equity curves, and full-rerun fee and borrow sensitivity grids for preselected pairs. All examples are synthetic. See the README for exact timing and liquidation assumptions.

Priority extensions:

- Vendor-specific point-in-time adapters and deeper quality reports, with explicit calendars and corporate-action conventions; support richer point-in-time signal data separately from raw execution prices; expand action handling to payment dates, rights, withholding, spin-offs and delistings.
- Statutory fee rounding, board lots, borrow availability and recalls, short-sale eligibility, trading halts and cash/margin constraints.
- Robust point-in-time handling of delistings, suspensions and missing selected-pair marks, per-symbol fee schedules and realistic locate and recall execution; nested universe-and-parameter selection and a separate locked final holdout.
- More robust cointegration diagnostics and multiple-testing controls under dependent tests; selection-aware uncertainty, structural-break checks, capacity and market-impact modeling.
- Additional strategies and benchmarks, configuration files, richer experiment metadata and broker-level execution audit trails.

Avoid copying third-party code without reviewing the specific license and retaining required notices. Existing implementation was written for this project; the external links are references rather than incorporated source code.
