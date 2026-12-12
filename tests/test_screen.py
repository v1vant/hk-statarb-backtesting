import csv
import os
import tempfile
import unittest
from statarb.data import synthetic
from statarb.screen import adjust_bh, read_formation, screen

class ScreenTests(unittest.TestCase):
    def test_bh_known_example_and_invalid(self):
        self.assertEqual(adjust_bh([.01,.04,.03,.002]), [.02,.04,.04,.008])
        self.assertEqual(adjust_bh([]), [])
        with self.assertRaises(ValueError): adjust_bh([float('nan')])

    def test_cutoff_excludes_future_prices(self):
        bars=synthetic(100)
        with tempfile.TemporaryDirectory() as directory:
            path=os.path.join(directory,'prices.csv')
            with open(path,'w',newline='') as file:
                writer=csv.writer(file); writer.writerow(['date','X','Y'])
                for i,b in enumerate(bars): writer.writerow([b.date,b.x,b.y if i<80 else 'invalid-future-price'])
            names,rows=read_formation(path,bars[79].date)
            self.assertEqual(names,['X','Y']); self.assertEqual(len(rows),80)
            with self.assertRaises(ValueError): read_formation(path,bars[-1].date)

    def test_real_cointegration_screen(self):
        try: import statsmodels
        except ImportError: self.skipTest('optional statsmodels not installed')
        bars=synthetic(200)
        rows=[(b.date,[b.x,b.y,100+(i%5)]) for i,b in enumerate(bars)]
        results=screen(['X','Y','Z'],rows)
        self.assertEqual(len(results),3)
        self.assertTrue(all(0<=r['p_adjusted_bh']<=1 for r in results))
        self.assertEqual(next(r for r in results if r['x']=='X' and r['y']=='Y')['status'],'ok')

if __name__=='__main__': unittest.main()
