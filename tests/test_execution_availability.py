import csv
import os
import tempfile
import unittest
from dataclasses import replace
from unittest.mock import patch
from statarb import Config, Costs, backtest, fit_ols
from statarb.data import read_csv, synthetic
from statarb.ingest import convert, read_long
from statarb.metadata import read_metadata
from statarb.universe import walk_forward_universe


class ExecutionAvailabilityTests(unittest.TestCase):
    def setUp(self):
        self.bars = synthetic(130)
        self.cfg = Config(lookback=10, entry=1.2, exit=.3, initial_cash=10000)
        self.costs = Costs(3, 10, 5, 300)
        self.train, self.test = self.bars[:80], self.bars[80:105]
        self.alpha, self.beta = fit_ols(self.train)

    def run_pair(self, bars):
        return backtest(bars, self.alpha, self.beta, self.cfg, self.costs, self.train, liquidate=True)

    def test_entry_rejected_and_required_exit_fails_closed(self):
        baseline = self.run_pair(self.test)
        entry = next(i for i, row in enumerate(baseline) if row['state'] and (i == 0 or not baseline[i-1]['state']))
        exit_index = next(i for i in range(entry+1, len(baseline)) if not baseline[i]['state'])
        blocked = list(self.test); blocked[entry] = replace(blocked[entry], x_tradable=False)
        result = self.run_pair(blocked)
        self.assertEqual(result[entry]['reject_reason'], 'execution_unavailable')
        self.assertEqual(result[entry]['state'], 0)
        self.assertEqual(result[entry]['turnover'], 0)
        blocked = list(self.test); blocked[exit_index] = replace(blocked[exit_index], y_tradable=False)
        with self.assertRaisesRegex(ValueError, 'execution unavailable .* required exit'):
            self.run_pair(blocked)
        # An unavailable leg can still be marked while held if no order is due.
        holding = next((i for i in range(entry+1, exit_index) if baseline[i]['state']), None)
        if holding is not None:
            held = list(self.test); held[holding] = replace(held[holding], x_tradable=False)
            self.assertEqual(self.run_pair(held)[holding]['state'], baseline[holding]['state'])

    def test_pair_csv_flags_require_complete_booleans(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'pair.csv')
            with open(path, 'w', newline='') as f:
                writer=csv.writer(f); writer.writerow(['date','x','y','x_tradable','y_tradable'])
                for i, b in enumerate(self.bars[:3]): writer.writerow([b.date,b.x,b.y,0 if i==1 else 1,1])
            rows=read_csv(path)
            self.assertFalse(rows[1].x_tradable)
            with open(path, 'a') as f: f.write('2021-01-01,1,1,,1\n')
            with self.assertRaises(ValueError): read_csv(path)

    def test_ingest_metadata_and_universe_use_flag(self):
        with tempfile.TemporaryDirectory() as d:
            long=os.path.join(d,'long.csv'); metadata_path=os.path.join(d,'metadata.csv')
            with open(long,'w',newline='') as f:
                writer=csv.writer(f)
                writer.writerow(['date','symbol','close','eligible','shortable','lot','dividend','split','tradable'])
                for i,b in enumerate(self.bars[:105]):
                    for name,price in [('X',b.x),('Y',b.y)]:
                        writer.writerow([b.date,name,price,1,1,1,0,1,0 if name=='X' and i>=80 else 1])
            days,names,records=read_long(long,require_metadata=True)
            wide,meta,_=convert(days,names,records,require_metadata=True)
            with open(metadata_path,'w',newline='') as f:
                writer=csv.DictWriter(f,fieldnames=list(meta[0])); writer.writeheader(); writer.writerows(meta)
            observations=[(r['date'],[r[n] for n in names]) for r in wide]
            metadata=read_metadata(metadata_path,names,observations)
            self.assertFalse(metadata[(days[80],'X')].tradable)
            screen=[{'x':'X','y':'Y','alpha':self.alpha,'beta':self.beta,'distance':0,'status':'ok'}]
            with patch('statarb.universe.distance_screen',return_value=screen):
                rows, folds, _ = walk_forward_universe(names,observations,80,25,self.cfg,self.costs,
                    metadata=metadata,screen_method='distance',max_distance=1)
            self.assertIsNotNone(folds[0]['selected'])
            self.assertTrue(any(r['reject_reason']=='execution_unavailable' for r in rows))
            self.assertTrue(all(r['state']==0 for r in rows))


if __name__ == '__main__': unittest.main()
