"""Cross-check the project's split-adjusted OLS against statsmodels."""
import unittest
from statarb.core import Bar, adjusted_prices, fit_ols
from statarb.data import synthetic
from statarb.diagnostics import rolling_diagnostics

try:
    import numpy as np
    import statsmodels.api as sm
except ImportError:
    np = sm = None


@unittest.skipUnless(sm is not None, 'optional statsmodels dependency required')
class ReferenceOlsTests(unittest.TestCase):
    def test_fitted_coefficients_against_statsmodels(self):
        original = synthetic(100, seed=130)
        bars = [Bar(b.date, b.x if i < 40 else b.x/2,
                    b.y if i < 70 else b.y/4,
                    x_split=2 if i == 40 else 1, y_split=4 if i == 70 else 1)
                for i,b in enumerate(original)]
        adjusted = list(adjusted_prices(bars))
        actual_alpha, actual_beta = fit_ols(bars)
        expected = sm.OLS([y for _,y in adjusted], sm.add_constant([x for x,_ in adjusted])).fit()
        self.assertAlmostEqual(actual_alpha, expected.params[0], places=9)
        self.assertAlmostEqual(actual_beta, expected.params[1], places=11)
        rows = rolling_diagnostics(bars, 25)
        for start in (0, 25, 45, 70):
            window = adjusted[start:start+25]
            reference = sm.OLS([y for _,y in window],sm.add_constant([x for x,_ in window])).fit()
            self.assertEqual(rows[start]['status'], 'ok')
            self.assertAlmostEqual(rows[start]['alpha'], reference.params[0], places=8)
            self.assertAlmostEqual(rows[start]['beta'], reference.params[1], places=10)
            self.assertAlmostEqual(rows[start]['residual_std'], np.std(reference.resid,ddof=1), places=10)
            ar1 = sm.OLS(reference.resid[1:], sm.add_constant(reference.resid[:-1])).fit()
            self.assertAlmostEqual(rows[start]['ar1_phi'], ar1.params[1], places=9)


if __name__ == '__main__': unittest.main()
