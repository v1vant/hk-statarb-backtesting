import csv
import json
import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from unittest.mock import patch

from statarb import Config, Costs, metrics
from statarb.data import synthetic
from statarb.nested import prepare_candidates
from statarb.nested_portfolio import nested_portfolio
from statarb.portfolio import walk_forward_portfolio
from statarb.trades import trade_ledger


class NestedPortfolioTests(unittest.TestCase):
    def setUp(self):
        a, b = synthetic(130, 42), synthetic(130, 8)
        self.names = ['X', 'Y', 'Z', 'W']
        self.data = [(u.date, [u.x, u.y, v.x, v.y]) for u, v in zip(a, b)]
        self.base = Config(lookback=10, initial_cash=10000)
        self.costs = Costs(3, 10, 5, 300)
        self.specs = [dict(id='spread', strategy='spread', signal_mode='reversion', lookback=10, entry=1.2, exit=.3),
                      dict(id='ratio', strategy='ratio', signal_mode='reversion', lookback=10, entry=1.2, exit=.3)]
        self.screen = [dict(x='X', y='Y', alpha=10, beta=1.2, distance=.001, status='ok'),
                       dict(x='Z', y='W', alpha=10, beta=1.2, distance=.002, status='ok')]
        self.options = dict(objective='total_return', min_trades=0, screen_method='distance',
                            max_distance=1, max_pairs=2, max_sleeve_fraction=.3)

    def run_nested(self, data=None, specs=None):
        return nested_portfolio(self.names, self.data if data is None else data, 80, 20, 25,
                                self.base, self.costs, self.specs if specs is None else specs, **self.options)

    def test_independent_validation_and_accounting(self):
        with patch('statarb.universe.distance_screen', return_value=self.screen) as screen:
            rows, details, folds, tail = self.run_nested()
            self.assertEqual(screen.call_count, 4)  # shared across candidates, inner and outer per fold
            independent = []
            for ident, config in prepare_candidates(self.specs, self.base):
                inner, _, _, _ = walk_forward_portfolio(self.names, self.data[:80], 60, 20,
                    replace(config, initial_cash=10000), self.costs, max_pairs=2, screen_method='distance',
                    max_distance=1, max_sleeve_fraction=.3)
                independent.append((ident, metrics(inner, 10000)['total_return']))
        self.assertEqual(tail, 0)
        self.assertEqual(folds[0]['selected_strategy'], max(independent, key=lambda x: x[1])[0])
        for candidate, (_, score) in zip(folds[0]['candidates'], independent):
            self.assertAlmostEqual(candidate['score'], score)
        self.assertEqual([[p['pair_id'] for p in f['selected_pairs']] for f in folds],
                         [['1:1', '1:2'], ['2:1', '2:2']])
        for fold in folds:
            self.assertAlmostEqual(fold['reserve_cash'], .4 * fold['initial_cash'])
            self.assertEqual(next(r for r in rows if r['date'] == fold['test_end'])['open_pairs'], 0)
        total = sum(t['net_pnl'] for f in folds for p in f['selected_pairs']
                    for t in trade_ledger([r for r in details if r['pair_id'] == p['pair_id']]))
        self.assertAlmostEqual(total, rows[-1]['equity'] - self.base.initial_cash)

    def test_future_changes_do_not_affect_first_selection(self):
        changed = [(date, list(values)) for date, values in self.data]
        changed[80][1][1] *= 1.01
        with patch('statarb.universe.distance_screen', return_value=self.screen):
            _, details, folds, _ = self.run_nested()
            _, new_details, new_folds, _ = self.run_nested(changed)
        self.assertEqual(folds[0]['candidates'], new_folds[0]['candidates'])
        self.assertEqual([p['selected'] for p in folds[0]['selected_pairs']],
                         [p['selected'] for p in new_folds[0]['selected_pairs']])
        for key in ('state', 'z', 'qx', 'qy', 'sizing_x', 'sizing_y'):
            self.assertEqual(details[0][key], new_details[0][key])

    def test_validation_drawdown_filter_uses_only_inner_results(self):
        with patch('statarb.universe.distance_screen', return_value=self.screen):
            _, _, baseline, _ = self.run_nested()
            losses = [-candidate['validation_metrics']['max_drawdown']
                      for candidate in baseline[0]['candidates']]
            self.assertGreater(max(losses), 0)
            threshold = min(losses)
            rows, _, folds, _ = nested_portfolio(self.names, self.data, 80, 20, 25,
                self.base, self.costs, self.specs, max_validation_drawdown=threshold, **self.options)
            for candidate, loss in zip(folds[0]['candidates'], losses):
                self.assertEqual(candidate['status'], 'excess_drawdown' if loss > threshold else 'ok')
            eligible = [c for c in folds[0]['candidates'] if c['status'] == 'ok']
            self.assertEqual(folds[0]['selected_strategy'], max(eligible, key=lambda c: c['score'])['id'])
            cash_rows, _, cash_folds, _ = nested_portfolio(self.names, self.data[:105], 80, 20, 25,
                self.base, self.costs, self.specs, max_validation_drawdown=0, **self.options)
            self.assertTrue(all(c['status'] == 'excess_drawdown' for c in cash_folds[0]['candidates']))
            self.assertIsNone(cash_folds[0]['selected_strategy'])
            self.assertTrue(all(r['equity'] == 10000 for r in cash_rows))
            for invalid in (-.1, 1.1, float('nan'), True):
                with self.assertRaises(ValueError):
                    nested_portfolio(self.names, self.data, 80, 20, 25, self.base, self.costs,
                                     self.specs, max_validation_drawdown=invalid, **self.options)

    def test_no_qualified_candidate_and_short_tail(self):
        specs = [dict(self.specs[0], entry=20)]
        with patch('statarb.universe.distance_screen', return_value=self.screen):
            rows, details, folds, tail = nested_portfolio(self.names, self.data[:107], 80, 20, 25,
                self.base, self.costs, specs, **dict(self.options, min_trades=1))
        self.assertEqual(tail, 2)
        self.assertEqual(details, [])
        self.assertIsNone(folds[0]['selected_strategy'])
        self.assertTrue(all(r['equity'] == 10000 and r['reserve_cash'] == 10000 for r in rows))

    @unittest.skipUnless(importlib.util.find_spec('statsmodels'), 'statsmodels optional')
    def test_real_cointegration_screen_runs(self):
        rows, details, folds, tail = nested_portfolio(self.names, self.data[:105], 80, 20, 25,
            self.base, self.costs, self.specs, objective='total_return', min_trades=0,
            screen_method='cointegration', max_q=1, max_pairs=2)
        self.assertEqual((len(rows), len(folds), tail), (25, 1, 0))
        self.assertTrue(folds[0]['candidates'][0]['screen_candidates'])
        self.assertEqual(folds[0]['candidates'][0]['status'], 'ok')

    def test_cli_outputs_and_collision_guard(self):
        with tempfile.TemporaryDirectory() as d:
            source, candidates, output, pairs, report, trades = [os.path.join(d, name) for name in
                ('wide.csv', 'candidates.json', 'daily.csv', 'pairs.csv', 'report.json', 'trades.csv')]
            with open(source, 'w', newline='') as f:
                writer = csv.writer(f); writer.writerow(['date', *self.names])
                writer.writerows([day, *values] for day, values in self.data)
            with open(candidates, 'w') as f: json.dump(self.specs, f)
            cmd = [sys.executable, '-m', 'statarb.nested_portfolio', '--csv', source, '--candidates', candidates,
                   '--formation', '80', '--validation', '20', '--test-size', '25', '--objective', 'total_return',
                   '--min-trades', '0', '--screen-method', 'distance', '--max-distance', '1', '--max-pairs', '2',
                   '--allocation', 'inverse_volatility', '--max-sleeve-fraction', '.3', '--pair-selection', 'max_cardinality',
                   '--max-validation-drawdown', '1', '--output', output,
                   '--pair-daily', pairs, '--report', report, '--trades', trades]
            result = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            with open(report) as f: info = json.load(f)
            with open(output, newline='') as f: daily = list(csv.DictReader(f))
            with open(trades, newline='') as f: ledger = list(csv.DictReader(f))
            self.assertEqual(len(info['folds']), 2)
            self.assertEqual(info['max_validation_drawdown'], 1)
            self.assertEqual(info['pair_selection'], 'max_cardinality')
            self.assertTrue(all(len(f['selected_pairs']) == 2 for f in info['folds']))
            self.assertAlmostEqual(sum(float(t['net_pnl']) for t in ledger), float(daily[-1]['equity']) - 1_000_000, places=6)
            volumes = os.path.join(d, 'volumes.csv')
            with open(volumes, 'w', newline='') as f:
                writer = csv.writer(f); writer.writerow(['date', *self.names])
                writer.writerows([day, *([1000000] * len(self.names))] for day, _ in self.data)
            for module, extra in [('statarb.portfolio_exposure', []),
                                  ('statarb.portfolio_liquidity', ['--symbol-volumes', volumes])]:
                diagnostic = subprocess.run([sys.executable, '-m', module, '--portfolio', output,
                    '--pair-daily', pairs, '--selection-report', report, *extra,
                    '--output', os.path.join(d, module + '.json')], capture_output=True, text=True)
                self.assertEqual(diagnostic.returncode, 0, diagnostic.stderr)
            bad = cmd[:]; bad[bad.index(output)] = source
            self.assertNotEqual(subprocess.run(bad, capture_output=True).returncode, 0)


if __name__ == '__main__': unittest.main()
