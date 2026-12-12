import csv
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest

class CliTests(unittest.TestCase):
    def test_walkforward_command_writes_readable_output(self):
        with tempfile.TemporaryDirectory() as directory:
            path=os.path.join(directory,'out.csv')
            proc=subprocess.run([sys.executable,'-m','statarb','--strategy','ratio',
                                 '--walk-forward-bars','63','--output',path],
                                check=True,capture_output=True,text=True)
            report=json.loads(proc.stdout)
            self.assertEqual(len(report['folds']),5)
            with open(path,newline='') as stream: rows=list(csv.DictReader(stream))
            self.assertEqual(len(rows),300)
            self.assertEqual(rows[-1]['state'],'0')
            self.assertIn('fold',rows[0])

    def test_pair_report_has_reproducible_configuration_and_hash(self):
        with tempfile.TemporaryDirectory() as directory:
            output=os.path.join(directory,'daily.csv'); report=os.path.join(directory,'report.json')
            cmd=[sys.executable,'-m','statarb','--strategy','ratio','--walk-forward-bars','63',
                 '--borrow-day-count','calendar','--output',output,'--report',report]
            subprocess.run(cmd,check=True,capture_output=True,text=True)
            with open(report) as stream: result=json.load(stream)
            with open(output,'rb') as stream: expected=hashlib.sha256(stream.read()).hexdigest()
            self.assertEqual(result['output_sha256'],expected)
            self.assertEqual(result['config']['borrow_day_count'],'calendar')
            self.assertEqual(result['config']['strategy'],'ratio')
            self.assertEqual(result['walk_forward_bars'],63)
            self.assertEqual(result['synthetic_parameters'],{'n':500,'seed':42})
            self.assertIsNone(result['input_sha256']['prices'])
            self.assertEqual(len(result['folds']),5)
            subprocess.run(cmd,check=True,capture_output=True,text=True)
            with open(report) as stream: self.assertEqual(json.load(stream)['output_sha256'],expected)
            bad=cmd[:]; bad[bad.index(report)]=output
            self.assertNotEqual(subprocess.run(bad,capture_output=True).returncode,0)

    def test_pair_report_hashes_actual_inputs(self):
        from statarb.data import synthetic
        with tempfile.TemporaryDirectory() as directory:
            prices=os.path.join(directory,'prices.csv'); fees=os.path.join(directory,'fees.csv')
            output=os.path.join(directory,'daily.csv'); report=os.path.join(directory,'report.json')
            with open(prices,'w',newline='') as stream:
                writer=csv.writer(stream); writer.writerow(['date','x','y'])
                for b in synthetic(35): writer.writerow([b.date,b.x,b.y])
            with open(fees,'w') as stream: stream.write('effective_date,buy_bps,sell_bps\n2019-01-01,2,3\n')
            cmd=[sys.executable,'-m','statarb','--csv',prices,'--formation','20',
                 '--fee-schedule',fees,'--output',output,'--report',report]
            subprocess.run(cmd,check=True,capture_output=True,text=True)
            with open(report) as stream: result=json.load(stream)
            for field,path in [('prices',prices),('fee_schedule',fees)]:
                with open(path,'rb') as stream: digest=hashlib.sha256(stream.read()).hexdigest()
                self.assertEqual(result['input_sha256'][field],digest)
            bad=cmd[:]; bad[bad.index(report)]=fees
            self.assertNotEqual(subprocess.run(bad,capture_output=True).returncode,0)

    def test_screen_command_end_to_end(self):
        try: import statsmodels
        except ImportError: self.skipTest('optional statsmodels not installed')
        with tempfile.TemporaryDirectory() as directory:
            source=os.path.join(directory,'universe.csv')
            target=os.path.join(directory,'screen.csv')
            subprocess.run([sys.executable,'-m','examples.make_synthetic_universe','--output',source],check=True,capture_output=True,text=True)
            proc=subprocess.run([sys.executable,'-m','statarb.screen','--csv',source,'--formation-end','2020-10-06','--output',target],check=True,capture_output=True,text=True)
            self.assertEqual(json.loads(proc.stdout)['pairs_tested'],3)
            with open(target,newline='') as file: rows=list(csv.DictReader(file))
            self.assertEqual(len(rows),3)
            self.assertTrue(all(int(row['observations'])==200 for row in rows))

if __name__=='__main__': unittest.main()
