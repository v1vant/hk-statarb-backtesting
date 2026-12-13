import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal
from statarb.hk_fee_estimate import estimate, estimate_orders


class HKFeeEstimateTests(unittest.TestCase):
    def test_components_round_individually_and_change_date(self):
        old=estimate('2023-11-16','1000',True)
        new=estimate('2023-11-17','1000',True)
        self.assertEqual(old['stamp_duty_hkd'],'2.00')
        self.assertEqual(new['stamp_duty_hkd'],'1.00')
        self.assertEqual((new['sfc_levy_hkd'],new['afrc_levy_hkd'],new['trading_fee_hkd']),('0.03','0.00','0.06'))
        self.assertEqual(new['total_hkd'],'1.09')
        self.assertEqual(Decimal(new['rounding_difference_hkd']),Decimal('.005'))
        self.assertEqual(estimate('2024-01-01','1000',False)['total_hkd'],'0.09')
        self.assertEqual(estimate('2024-01-01','10000',True)['stamp_duty_hkd'],'10.00')
        self.assertEqual(estimate('2024-01-01','10000.01',True)['stamp_duty_hkd'],'11.00')

    def test_decimal_half_up_and_rejects_unsafe_inputs(self):
        self.assertEqual(estimate('2024-01-01','10000',True)['afrc_levy_hkd'],'0.02')
        for day,amount,flag in [('2022-12-31','100',True),('2026-12-14','100',True),
                                ('2024-01-01','nan',True),('2024-01-01','0',True),
                                ('2024-01-01','1.000000001',True),('2024-01-01','1',1)]:
            with self.assertRaises(ValueError): estimate(day,amount,flag)
        with self.assertRaises(ValueError): estimate_orders([])

    def test_cli_multiple_transactions_and_path_guard(self):
        with tempfile.TemporaryDirectory() as d:
            source=os.path.join(d,'orders.csv'); report=os.path.join(d,'fees.json')
            with open(source,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['date','symbol','side','consideration_hkd','stamp_eligible'])
                w.writerows([['2024-01-01','0005.HK','buy','1000','1'],['2024-01-01','2800.HK','sell','1000','0']])
            cmd=[sys.executable,'-m','statarb.hk_fee_estimate','--csv',source,'--output',report]
            result=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            with open(report) as f: data=json.load(f)
            self.assertEqual(data['transactions'],2); self.assertEqual(data['total_hkd'],'1.18')
            self.assertEqual(len(data['input_sha256']),64)
            self.assertNotEqual(subprocess.run(cmd[:-1]+[source],capture_output=True).returncode,0)


if __name__=='__main__': unittest.main()
