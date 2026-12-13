import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from statarb.expand_metadata import expand
from statarb.metadata import read_metadata
from statarb.screen import read_universe


class ExpandMetadataTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.path=lambda name:os.path.join(self.tmp.name,name)
        self.prices=self.path('prices.csv'); self.ref=self.path('reference.csv'); self.actions=self.path('actions.csv')
        self.dates=['2024-01-02','2024-01-03','2024-01-04','2024-01-05']
        with open(self.prices,'w',newline='') as f:
            w=csv.writer(f); w.writerow(['date','0005.HK','0011.HK'])
            w.writerows([[day,10+i,20+i if i!=2 else ''] for i,day in enumerate(self.dates)])
        self.ref_header=['symbol','effective_date','eligible','shortable','lot','group','tradable','dividend_withholding']
        self.ref_rows=[['0005.HK','2024-01-01',1,1,100,'banks',1,.1],
                       ['0005.HK','2024-01-04',1,0,200,'banks',1,.2],
                       ['0005.HK','2024-02-01',0,0,200,'banks',0,.3],
                       ['0011.HK','2024-01-01',1,1,500,'banks',1,0]]
        self.action_header=['date','symbol','dividend','split','recall']
        self.action_rows=[[day,name,.5 if day=='2024-01-04' and name=='0005.HK' else 0,
                           2 if day=='2024-01-04' and name=='0005.HK' else 1,
                           1 if day=='2024-01-05' and name=='0005.HK' else 0]
                          for day in self.dates for name in ('0005.HK','0011.HK')]
        self.write(self.ref,self.ref_header,self.ref_rows); self.write(self.actions,self.action_header,self.action_rows)

    def write(self,path,header,rows):
        with open(path,'w',newline='') as f:
            w=csv.writer(f); w.writerow(header); w.writerows(rows)

    def test_effective_dates_and_daily_actions_are_kept_separate(self):
        names,observations,columns,rows=expand(self.prices,self.ref,self.actions)
        indexed={(r['date'],r['symbol']):r for r in rows}
        self.assertEqual(names,['0005.HK','0011.HK'])
        before=indexed[('2024-01-03','0005.HK')]; after=indexed[('2024-01-04','0005.HK')]
        self.assertEqual((before['lot'],before['shortable'],before['reference_effective_date']),(100,1,'2024-01-01'))
        self.assertEqual((after['lot'],after['shortable'],after['reference_effective_date']),(200,0,'2024-01-04'))
        self.assertEqual((after['dividend'],after['split'],after['dividend_withholding']),(.5,2,.2))
        self.assertEqual(indexed[('2024-01-05','0005.HK')]['dividend'],0)
        self.assertEqual(indexed[('2024-01-05','0005.HK')]['recall'],1)
        self.assertEqual(indexed[('2024-01-04','0011.HK')]['split'],1)
        self.assertIsNone(observations[2][1][1])  # a missing close is not filled
        path=self.path('out.csv')
        with open(path,'w',newline='') as f:
            w=csv.DictWriter(f,fieldnames=columns); w.writeheader(); w.writerows(rows)
        metadata=read_metadata(path,names,observations)
        self.assertEqual(metadata[('2024-01-04','0005.HK')].dividend_withholding,.2)
        self.assertFalse(metadata[('2024-01-04','0005.HK')].shortable)

    def test_rejects_missing_and_duplicate_actions_or_reference(self):
        self.write(self.actions,self.action_header,self.action_rows[:-1])
        with self.assertRaisesRegex(ValueError,'missing action row'): expand(self.prices,self.ref,self.actions)
        self.write(self.actions,self.action_header,self.action_rows+[self.action_rows[0]])
        with self.assertRaisesRegex(ValueError,'duplicate action row'): expand(self.prices,self.ref,self.actions)
        self.write(self.actions,self.action_header,self.action_rows)
        bad=[list(row) for row in self.ref_rows]; bad[0][1]='2024-01-03'
        self.write(self.ref,self.ref_header,bad)
        with self.assertRaisesRegex(ValueError,'no reference record'): expand(self.prices,self.ref,self.actions)
        self.write(self.ref,self.ref_header,self.ref_rows+[self.ref_rows[1]])
        with self.assertRaisesRegex(ValueError,'reference dates must increase'): expand(self.prices,self.ref,self.actions)
        bad=[list(row) for row in self.ref_rows]; bad[1][-1]=1.1
        self.write(self.ref,self.ref_header,bad)
        with self.assertRaisesRegex(ValueError,'invalid reference'): expand(self.prices,self.ref,self.actions)

    def test_known_dates_prevent_backdating_and_preserve_trace(self):
        header=self.ref_header+['known_date']
        rows=[row+[known] for row,known in zip(self.ref_rows,
            ['2023-12-30','2024-01-03','2024-01-31','2024-01-01'])]
        self.write(self.ref,header,rows)
        names,observations,columns,expanded=expand(self.prices,self.ref,self.actions)
        self.assertIn('reference_known_date',columns)
        indexed={(r['date'],r['symbol']):r for r in expanded}
        self.assertEqual(indexed[('2024-01-03','0005.HK')]['reference_known_date'],'2023-12-30')
        self.assertEqual(indexed[('2024-01-04','0005.HK')]['reference_known_date'],'2024-01-03')
        output=self.path('dated-metadata.csv')
        with open(output,'w',newline='') as f:
            writer=csv.DictWriter(f,fieldnames=columns); writer.writeheader(); writer.writerows(expanded)
        self.assertEqual(len(read_metadata(output,names,observations)),8)
        future=[list(row) for row in rows]; future[2][2]=1  # effective after the entire price grid
        self.write(self.ref,header,future)
        self.assertEqual(expand(self.prices,self.ref,self.actions)[3],expanded)
        late=[list(row) for row in rows]; late[1][-1]='2024-01-05'
        self.write(self.ref,header,late)
        with self.assertRaisesRegex(ValueError,'known_date is after effective_date'):
            expand(self.prices,self.ref,self.actions)
        missing=[list(row) for row in rows]; missing[0][-1]=''
        self.write(self.ref,header,missing)
        with self.assertRaisesRegex(ValueError,'ISO'):
            expand(self.prices,self.ref,self.actions)

    def test_cli_provenance_and_output_guard(self):
        output=self.path('metadata.csv'); report=self.path('report.json')
        dated=[row+['2023-12-01'] for row in self.ref_rows]
        self.write(self.ref,self.ref_header+['known_date'],dated)
        cmd=[sys.executable,'-m','statarb.expand_metadata','--prices',self.prices,'--reference',self.ref,
             '--actions',self.actions,'--output',output,'--report',report]
        result=subprocess.run(cmd,capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        with open(report) as f: info=json.load(f)
        self.assertEqual(info['metadata_rows'],8); self.assertEqual(len(info['output_sha256']),64)
        self.assertIn('reference_known_date',info['columns'])
        names,observations=read_universe(self.prices,allow_missing=True)
        self.assertEqual(len(read_metadata(output,names,observations)),8)
        bad=cmd[:]; bad[bad.index(output)]=self.ref
        self.assertNotEqual(subprocess.run(bad,capture_output=True).returncode,0)


if __name__=='__main__': unittest.main()
