import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from statarb.attach_volume import attach
from statarb.data import synthetic
from statarb.metadata import read_metadata
from statarb.screen import read_universe


class AttachVolumeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.path=lambda name:os.path.join(self.tmp.name,name)
        self.a=self.path('x.csv'); self.b=self.path('y.csv')
        self.prices=self.path('prices.csv'); self.volumes=self.path('volumes.csv')
        self.metadata=self.path('metadata.csv'); self.output=self.path('enriched.csv')
        bars=synthetic(105)
        for symbol,target in [('X',self.a),('Y',self.b)]:
            with open(target,'w',newline='') as f:
                writer=csv.writer(f); writer.writerow(['date','close','volume'])
                writer.writerows([bar.date,bar.x if symbol=='X' else bar.y,100000] for bar in bars)
        merge=[sys.executable,'-m','statarb.merge_csv','--symbol','X',self.a,'--symbol','Y',self.b,
               '--source','synthetic','--price-basis','raw','--output',self.prices,'--volumes',self.volumes,
               '--manifest',self.path('merge.json')]
        subprocess.run(merge,check=True,capture_output=True,text=True)
        reference=self.path('reference.csv'); actions=self.path('actions.csv')
        with open(reference,'w',newline='') as f:
            w=csv.writer(f); w.writerow(['symbol','effective_date','eligible','shortable','lot','group'])
            w.writerows([[symbol,'2019-01-01',1,1,1,'test'] for symbol in ('X','Y')])
        with open(actions,'w',newline='') as f:
            w=csv.writer(f); w.writerow(['date','symbol','dividend','split'])
            for bar in bars:
                for symbol in ('X','Y'): w.writerow([bar.date,symbol,0,1])
        subprocess.run([sys.executable,'-m','statarb.expand_metadata','--prices',self.prices,'--reference',reference,
                        '--actions',actions,'--output',self.metadata],check=True,capture_output=True,text=True)

    def test_join_and_run_volume_constrained_universe(self):
        cmd=[sys.executable,'-m','statarb.attach_volume','--prices',self.prices,'--metadata',self.metadata,
             '--volumes',self.volumes,'--output',self.output,'--report',self.path('join.json')]
        result=subprocess.run(cmd,capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        with open(self.path('join.json')) as f: report=json.load(f)
        self.assertEqual((report['dates'],report['metadata_rows']),(105,210))
        self.assertEqual(len(report['output_sha256']),64)
        names,observations=read_universe(self.prices)
        metadata=read_metadata(self.output,names,observations)
        self.assertEqual(metadata[(observations[0][0],'X')].volume,100000)
        self.assertEqual(metadata[(observations[0][0],'X')].group,'test')
        daily=self.path('daily.csv'); backtest_report=self.path('backtest.json')
        backtest=[sys.executable,'-m','statarb.universe','--csv',self.prices,'--metadata',self.output,
                  '--formation','80','--test-size','25','--lookback','10','--entry','1.2',
                  '--screen-method','distance','--max-distance','1','--max-volume-fraction','.1',
                  '--impact-bps','100','--output',daily,'--report',backtest_report]
        result=subprocess.run(backtest,capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        with open(backtest_report) as f: info=json.load(f)
        self.assertGreater(info['metrics']['impact_cost'],0)
        self.assertNotEqual(subprocess.run(cmd[:cmd.index(self.output)]+[self.metadata]+cmd[cmd.index(self.output)+1:],
                                           capture_output=True).returncode,0)

    def test_fails_on_missing_volume_and_misaligned_grids(self):
        with open(self.volumes,newline='') as f: data=list(csv.reader(f))
        data[1][1]=''
        with open(self.volumes,'w',newline='') as f: csv.writer(f).writerows(data)
        with self.assertRaisesRegex(ValueError,'missing volume for X'):
            attach(self.prices,self.metadata,self.volumes)
        data[1][1]='0'
        with open(self.volumes,'w',newline='') as f: csv.writer(f).writerows(data)
        _,_,_,rows=attach(self.prices,self.metadata,self.volumes)
        self.assertEqual(rows[0]['volume'],0)
        with open(self.volumes,'w',newline='') as f: csv.writer(f).writerows(data[:-1])
        with self.assertRaisesRegex(ValueError,'dates must exactly match'):
            attach(self.prices,self.metadata,self.volumes)
        data[0][2]='Z'
        with open(self.volumes,'w',newline='') as f: csv.writer(f).writerows(data)
        with self.assertRaisesRegex(ValueError,'symbols must exactly match'):
            attach(self.prices,self.metadata,self.volumes)

    def test_existing_volume_is_not_silently_replaced(self):
        _,_,fields,rows=attach(self.prices,self.metadata,self.volumes)
        with open(self.output,'w',newline='') as f:
            writer=csv.DictWriter(f,fieldnames=fields); writer.writeheader(); writer.writerows(rows)
        with self.assertRaisesRegex(ValueError,'already contains volume'):
            attach(self.prices,self.output,self.volumes)


if __name__=='__main__': unittest.main()
