import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from unittest.mock import patch
from statarb import Config, Costs
from statarb.data import synthetic
from statarb.metadata import SymbolDay, read_metadata
from statarb.screen import screen
from statarb.universe import walk_forward_universe


class GroupScreeningTests(unittest.TestCase):
    def setUp(self):
        a,b=synthetic(105,42),synthetic(105,8)
        self.names=['X','Y','Z','W']
        self.rows=[(first.date,[first.x,first.y,second.x,second.y]) for first,second in zip(a,b)]
        self.groups={'X':'bank','Y':'bank','Z':'transport','W':'transport'}
        self.metadata={(day,name):SymbolDay(True,True,1,0,1,group=self.groups[name])
                       for day,_ in self.rows for name in self.names}
        self.cfg=Config(lookback=10,entry=1.2,exit=.3,initial_cash=10000)

    def test_only_stable_formation_groups_are_screened(self):
        _,folds,_=walk_forward_universe(self.names,self.rows,80,25,self.cfg,Costs(),metadata=self.metadata,
                                         same_group=True,screen_method='distance',max_distance=1)
        pairs={(r['x'],r['y']) for r in folds[0]['candidates']}
        self.assertEqual(pairs,{('X','Y'),('Z','W')})
        self.assertTrue(folds[0]['same_group'])
        changed=dict(self.metadata); day=self.rows[10][0]
        changed[(day,'X')]=replace(changed[(day,'X')],group='other')
        _,other,_=walk_forward_universe(self.names,self.rows,80,25,self.cfg,Costs(),metadata=changed,
                                         same_group=True,screen_method='distance',max_distance=1)
        self.assertIn('group_changed_in_formation',other[0]['excluded_symbols']['X'])
        self.assertEqual([(r['x'],r['y']) for r in other[0]['candidates']],[('Z','W')])
        later=dict(self.metadata); day=self.rows[80][0]
        later[(day,'Y')]=replace(later[(day,'Y')],group='transport')
        _,later_folds,_=walk_forward_universe(self.names,self.rows,80,25,self.cfg,Costs(),metadata=later,
                                              same_group=True,screen_method='distance',max_distance=1)
        self.assertEqual(folds[0]['candidates'],later_folds[0]['candidates'])
        with self.assertRaisesRegex(ValueError,'complete per-symbol group'):
            walk_forward_universe(self.names,self.rows,80,25,self.cfg,Costs(),same_group=True,screen_method='distance')

    def test_cache_key_includes_group_pair_family(self):
        cache={}
        _,first,_=walk_forward_universe(self.names,self.rows,80,25,self.cfg,Costs(),metadata=self.metadata,
                                        same_group=True,screen_method='distance',max_distance=1,_screen_cache=cache)
        revised={(day,name):replace(value,group='a' if name in ('X','Z') else 'b')
                 for (day,name),value in self.metadata.items()}
        _,second,_=walk_forward_universe(self.names,self.rows,80,25,self.cfg,Costs(),metadata=revised,
                                         same_group=True,screen_method='distance',max_distance=1,_screen_cache=cache)
        self.assertEqual({(x['x'],x['y']) for x in first[0]['candidates']},{('X','Y'),('Z','W')})
        self.assertEqual({(x['x'],x['y']) for x in second[0]['candidates']},{('X','Z'),('Y','W')})
        self.assertEqual(len(cache),2)

    def test_correction_only_contains_allowed_pairs(self):
        try: import statsmodels
        except ImportError: self.skipTest('optional statsmodels not installed')
        with patch('statsmodels.tsa.stattools.coint',side_effect=[(-3,.01,None),(-3,.04,None)]) as test:
            results=screen(self.names,self.rows[:80],allowed_pairs=[('X','Y'),('Z','W')])
        self.assertEqual(test.call_count,2)
        self.assertEqual([r['p_adjusted_bh'] for r in results],[.02,.04])
        with patch('statsmodels.tsa.stattools.coint',side_effect=[(-3,.01,None),(-3,.04,None)]) as test:
            _,folds,_=walk_forward_universe(self.names,self.rows,80,25,self.cfg,Costs(),metadata=self.metadata,
                                            same_group=True,screen_method='cointegration',max_q=1)
        self.assertEqual(test.call_count,2)
        self.assertEqual([r['p_adjusted_bh'] for r in folds[0]['candidates']],[.02,.04])
        self.assertEqual(screen(self.names,self.rows[:80],allowed_pairs=[]),[])
        with self.assertRaises(ValueError): screen(self.names,self.rows[:80],allowed_pairs=[('Y','X')])

    def test_group_metadata_ingest_and_all_universe_commands(self):
        with tempfile.TemporaryDirectory() as d:
            long=os.path.join(d,'long.csv'); wide=os.path.join(d,'wide.csv'); meta=os.path.join(d,'meta.csv')
            candidates=os.path.join(d,'candidates.json')
            with open(long,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['date','symbol','close','eligible','shortable','lot','dividend','split','group','volume'])
                for day,values in self.rows:
                    for name,value in zip(self.names,values): w.writerow([day,name,value,1,1,1,0,1,self.groups[name],1000])
            subprocess.run([sys.executable,'-m','statarb.ingest','--csv',long,'--output',wide,'--metadata-output',meta,
                            '--source','synthetic','--price-basis','raw'],check=True,capture_output=True,text=True)
            # Import sorts symbols; preserve the resulting order for metadata validation.
            sorted_names=sorted(self.names)
            self.assertEqual(read_metadata(meta,sorted_names,[(d,[1]*4) for d,_ in self.rows])[(self.rows[0][0],'X')].group,'bank')
            with open(candidates,'w') as f:
                json.dump([{'id':'s','strategy':'spread','signal_mode':'reversion','lookback':10,'entry':1.2,'exit':.3}],f)
            def run(module,extra):
                proc=subprocess.run([sys.executable,'-m',module,'--csv',wide,'--metadata',meta,'--same-group',
                                     '--formation','80','--test-size','25','--screen-method','distance','--max-distance','1',
                                     '--min-avg-turnover','1',*extra],capture_output=True,text=True)
                self.assertEqual(proc.returncode,0,proc.stderr)
            for module in ('statarb.universe','statarb.portfolio','statarb.nested_universe','statarb.universe_sensitivity'):
                out=os.path.join(d,module+'.csv'); report=os.path.join(d,module+'.json')
                if module=='statarb.universe': extra=['--lookback','10','--output',out,'--report',report]
                elif module=='statarb.portfolio': extra=['--lookback','10','--output',out,'--pair-daily',os.path.join(d,'pairs.csv'),'--report',report]
                elif module=='statarb.nested_universe': extra=['--validation','20','--candidates',candidates,'--objective','total_return','--min-trades','0','--output',out,'--report',report]
                else: extra=['--lookback','10','--capital-scales','1','--fee-scales','1','--borrow-scales','1','--output',report]
                run(module,extra)
                with open(report) as f: data=json.load(f)
                self.assertTrue(data['same_group'],module)
                self.assertEqual(data['min_avg_turnover'],1,module)
            with open(meta,'r',newline='') as f: records=list(csv.reader(f))
            records[1][-1]=''
            with open(meta,'w',newline='') as f: csv.writer(f).writerows(records)
            with self.assertRaises(ValueError): read_metadata(meta,sorted_names,[(d,[1]*4) for d,_ in self.rows])


if __name__=='__main__': unittest.main()
