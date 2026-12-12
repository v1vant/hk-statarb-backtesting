import csv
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
