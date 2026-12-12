import csv
import os
import subprocess
import sys
import tempfile
import unittest
from statarb.exposure import exposure_report


class ExposureTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=os.path.join(self.temp.name,'daily.csv')

    def write(self,rows):
        with open(self.path,'w',newline='') as stream:
            writer=csv.writer(stream); writer.writerow(['date','equity','qx','qy','x_price','y_price'])
            writer.writerows(rows)

    def test_notional_leverage_drawdown_and_flat(self):
        self.write([['2024-01-01',100,0,0,'',''],['2024-01-02',90,2,-1,40,30],
                    ['2024-01-03',110,1,-1,60,40]])
        report=exposure_report(self.path,100,1)
        self.assertEqual(report['invested_bars'],2)
        self.assertEqual(report['bars_above_gross_limit'],1)
        self.assertAlmostEqual(report['maximum_gross_exposure'],110/90)
        self.assertAlmostEqual(report['daily'][1]['net_exposure'],50/90)
        self.assertAlmostEqual(report['maximum_drawdown'],-.1)
        self.assertEqual(report['maximum_drawdown_date'],'2024-01-02')
        self.assertEqual(report['daily'][0]['gross_exposure'],0)

    def test_rejects_bad_data(self):
        for row in ([['2024-01-01',100,1,0,'','']], [['2024-01-01',0,0,0,'','']],
                    [['2024-01-01',100,0,0,'nan','']],
                    [['2024-01-02',100,0,0,'',''],['2024-01-01',100,0,0,'','']]):
            self.write(row)
            with self.assertRaises(ValueError): exposure_report(self.path,100)
        self.write([['2024-01-01',100,0,0,'','']])
        for init,limit in ((0,1),(100,-1),(100,float('nan'))):
            with self.assertRaises(ValueError): exposure_report(self.path,init,limit)

    def test_cli_and_input_protection(self):
        self.write([['2024-01-01',100,1,-1,100,50]])
        out=os.path.join(self.temp.name,'report.json')
        cmd=[sys.executable,'-m','statarb.exposure','--csv',self.path,
             '--initial-equity','100','--output',out]
        result=subprocess.run(cmd,capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertTrue(os.path.exists(out))
        self.assertNotEqual(subprocess.run(cmd[:-1]+[self.path],capture_output=True).returncode,0)


if __name__=='__main__': unittest.main()
