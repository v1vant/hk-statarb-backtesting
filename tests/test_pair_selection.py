import itertools
import random
import unittest
from unittest.mock import patch
from statarb import Config, Costs
from statarb.data import synthetic
from statarb.portfolio import select_disjoint_pairs, walk_forward_portfolio
from statarb.nested_portfolio import nested_portfolio
from statarb.universe_sensitivity import universe_sensitivity


class PairSelectionTests(unittest.TestCase):
    def test_global_solution_fills_more_sleeves_than_greedy(self):
        candidates=[dict(x='A',y='B'),dict(x='A',y='C'),dict(x='B',y='D')]
        self.assertEqual(select_disjoint_pairs(candidates,2),candidates[:1])
        self.assertEqual(select_disjoint_pairs(candidates,2,'max_cardinality'),candidates[1:])
        self.assertEqual(select_disjoint_pairs(candidates,1,'max_cardinality'),candidates[:1])

    def test_exact_result_matches_exhaustive_search(self):
        rng=random.Random(7654)
        for count in range(4,8):
            for _ in range(15):
                edges=list(itertools.combinations(range(count),2)); rng.shuffle(edges)
                candidates=[dict(x=x,y=y) for x,y in edges if rng.random()<.7]
                for limit in (1,2,3):
                    valid=[]
                    for length in range(min(limit,len(candidates))+1):
                        for ranks in itertools.combinations(range(len(candidates)),length):
                            legs=[n for rank in ranks for n in (candidates[rank]['x'],candidates[rank]['y'])]
                            if len(legs)==len(set(legs)): valid.append(ranks)
                    expected=min(valid,key=lambda ranks:(-len(ranks),sum(ranks),ranks))
                    self.assertEqual(select_disjoint_pairs(candidates,limit,'max_cardinality'),
                                     [candidates[i] for i in expected])

    def test_size_bound_and_invalid_mode(self):
        edges=[dict(x=i,y=i+1) for i in range(19)]
        with self.assertRaisesRegex(ValueError,'at most 18'):
            select_disjoint_pairs(edges,2,'max_cardinality')
        self.assertEqual(select_disjoint_pairs(edges,1,'max_cardinality'),edges[:1])
        with self.assertRaises(ValueError): select_disjoint_pairs(edges,2,'bad')

    def test_workflows_use_same_selection_rule(self):
        a,b=synthetic(130,42),synthetic(130,8)
        names=['A','B','C','D']
        data=[(u.date,[u.x,u.y,v.x,v.y]) for u,v in zip(a,b)]
        config=Config(lookback=10,entry=1.2,exit=.3,initial_cash=10000)
        costs=Costs(3,10,5,300)
        screen=[dict(x=x,y=y,alpha=0,beta=1,distance=.001*(i+1),status='ok')
                for i,(x,y) in enumerate([('A','B'),('A','C'),('B','D')])]
        specs=[dict(id='ratio',strategy='ratio',signal_mode='reversion',lookback=10,entry=1.2,exit=.3)]
        kwargs=dict(screen_method='distance',max_distance=1,pair_selection='max_cardinality')
        with patch('statarb.universe.distance_screen',return_value=screen):
            _,_,folds,_=walk_forward_portfolio(names,data,80,25,config,costs,max_pairs=2,**kwargs)
            _,_,nested,_=nested_portfolio(names,data,80,20,25,config,costs,specs,
                                           objective='total_return',min_trades=0,max_pairs=2,**kwargs)
            sensitivity=universe_sensitivity(names,data,80,25,config,costs,[1],[1],[1],
                                              portfolio_pairs=2,**kwargs)
        expected=[('A','C'),('B','D')]
        for fold in (folds[0],nested[0],sensitivity['scenarios'][0]['folds'][0]):
            self.assertEqual([(p['selected']['x'],p['selected']['y']) for p in fold['selected_pairs']],expected)
        self.assertEqual(sensitivity['pair_selection'],'max_cardinality')
        excluded=next(c for c in folds[0]['screen_candidates'] if (c['x'],c['y'])==('A','B'))
        self.assertEqual(excluded['selection_reason'],'matching_conflict')
        self.assertEqual([(c['x'],c['y']) for c in excluded['selection_conflicts']],[('A','C'),('B','D')])


if __name__=='__main__': unittest.main()
