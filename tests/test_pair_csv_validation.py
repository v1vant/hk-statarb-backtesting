import os
import subprocess
import sys
import tempfile
import unittest
from statarb.data import read_csv


class PairCsvValidationTests(unittest.TestCase):
    def setUp(self):
        self.directory=tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path=os.path.join(self.directory.name,'prices.csv')

    def write(self, content):
        with open(self.path,'w') as stream: stream.write(content)

    def test_duplicate_or_empty_headers_rejected(self):
        for header in ('date,x,y,x', 'date,x,y,'):
            self.write(header+'\n2024-01-01,1,2,3\n')
            with self.assertRaisesRegex(ValueError,'nonempty and unique'): read_csv(self.path)

    def test_extra_and_missing_fields_rejected(self):
        for bad in ('2024-01-03,1,2,3', '2024-01-03,1'):
            self.write('date,x,y\n2024-01-01,1,2\n2024-01-02,1,2\n'+bad+'\n')
            with self.assertRaisesRegex(ValueError,'wrong number of values'): read_csv(self.path)

    def test_blank_optional_open_is_allowed_but_ragged_row_is_not(self):
        self.write('date,x,y,x_open\n2024-01-01,1,2,\n2024-01-02,1,2,\n2024-01-03,1,2,\n')
        self.assertIsNone(read_csv(self.path)[0].x_open)
        self.write('date,x,y,x_open\n2024-01-01,1,2,\n2024-01-02,1,2,\n2024-01-03,1,2\n')
        with self.assertRaisesRegex(ValueError,'wrong number'): read_csv(self.path)

    def test_cutoff_ignores_later_values_and_cli_fails_cleanly(self):
        self.write('date,x,y\n2024-01-01,1,2\n2024-01-02,2,3\n2024-01-03,3,4\n2024-01-04,bad\n')
        self.assertEqual(len(read_csv(self.path,end_date='2024-01-03')),3)
        cmd=[sys.executable,'-m','statarb','--csv',self.path,'--formation','3',
             '--output',os.path.join(self.directory.name,'result.csv')]
        result=subprocess.run(cmd,capture_output=True,text=True)
        self.assertNotEqual(result.returncode,0)
        self.assertNotIn('Traceback',result.stderr)
        self.assertIn('wrong number',result.stderr)


if __name__=='__main__': unittest.main()
