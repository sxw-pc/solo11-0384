import tempfile,unittest,json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from fractions import Fraction
from sanitized_clone.__main__ import run
from sanitized_clone.privacy import geometric
from sanitized_clone.store import db,one

class PrivateCountTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=str(Path(self.tmp.name)/'p.sqlite');self.seq=0
        self.call('private-pool',id='p',tenant='T',source_id='s',person_field='person',units=2,predicates=[{'id':'a','field':'kind','value':'A'}])
    def call(self,kind,**p):
        self.seq+=1
        return run(self.path,kind,{'event_id':'e'+str(self.seq),**p})
    def source(self,version=1,rows=None):
        if rows is None:rows=[{'id':'1','data':{'person':'x','kind':'A'}},{'id':'2','data':{'person':'x','kind':'B'}},{'id':'3','data':{'person':'y','kind':'B'}}]
        return self.call('source',id='s',version=version,private_statistics=True,rows=rows)
    def count(self,query='total',release='r',version=1):
        with patch('sanitized_clone.statistics.geometric',return_value=0):
            return self.call('private-count',pool='p',tenant='T',source_version=version,query=query,release_id=release)
    def test_person_not_row_count(self):
        self.source();self.assertEqual(self.count()['noisy_count'],2)
    def test_any_row_predicate(self):
        self.source();self.assertEqual(self.count('a')['noisy_count'],1)
    def test_exact_geometric_sampler(self):
        bits=iter([1,1,0,1,0]);self.assertEqual(geometric(lambda:next(bits)),1)
        bits=iter([0,1,1,1,0]);self.assertEqual(geometric(lambda:next(bits)),-3)
    def test_geometric_neighbor_probability_bound(self):
        for z in range(-10,11):
            p=Fraction(1,3)*Fraction(1,2)**abs(z)
            q=Fraction(1,3)*Fraction(1,2)**abs(z-1)
            self.assertLessEqual(p,2*q);self.assertLessEqual(q,2*p)
    def test_memo_does_not_resample(self):
        self.source();first=self.count()
        with patch('sanitized_clone.statistics.geometric',side_effect=AssertionError('must not resample')):
            self.assertEqual(self.call('private-count',pool='p',tenant='T',source_version=1,query='total',release_id='r'),first)
        self.assertEqual(self.call('private-budget',pool='p',tenant='T')['used'],1)
    def test_changed_release_binding(self):
        self.source();self.count()
        with self.assertRaisesRegex(ValueError,'release identity changed'):self.count('a')
    def test_budget_stops_new_release(self):
        self.source();self.count(release='r1');self.count('a','r2')
        with self.assertRaisesRegex(ValueError,'budget exhausted'):self.count(release='r3')
        self.assertEqual(self.call('private-budget',pool='p',tenant='T')['used'],2)
    def test_budget_across_source_versions(self):
        self.source();self.count();self.source(2)
        self.count('a','r2',2)
        self.assertEqual(self.call('private-budget',pool='p',tenant='T')['used'],2)
    def test_no_exact_values_in_answer(self):
        self.source();answer=self.count();self.assertEqual(set(answer),{'release_id','pool','source_version','query','noisy_count','used_units'})
    def test_empty_private_population(self):
        self.source(rows=[]);self.assertEqual(self.count()['noisy_count'],0)
    def test_ordinary_empty_still_rejected(self):
        result=self.call('source',id='ordinary',version=1,rows=[])
        self.assertEqual(result['reason'],'empty_or_duplicate_rows')
    def test_source_tamper(self):
        self.source()
        with db(self.path) as c:c.execute('UPDATE source_rows SET data=? WHERE row_id=?',('{"person":"z"}','1'))
        with self.assertRaisesRegex(ValueError,'seal mismatch'):self.count()
        self.assertEqual(self.call('private-budget',pool='p',tenant='T')['used'],0)
    def test_unicode_seal(self):
        self.source(rows=[{'id':'1','data':{'person':'甲','kind':'A'}}]);self.assertEqual(self.count('a')['noisy_count'],1)
    def test_source_version_mismatch(self):
        self.source()
        with self.assertRaisesRegex(ValueError,'current sealed'):self.count(version=2)
    def test_pool_cannot_reset_population(self):
        with self.assertRaisesRegex(ValueError,'already has a pool'):self.call('private-pool',id='p2',tenant='T',source_id='s',person_field='person',units=100,predicates=[{'id':'a','field':'kind','value':'A'}])
    def test_unapproved_query_no_charge(self):
        self.source()
        with self.assertRaisesRegex(ValueError,'unapproved'):self.count('secret')
        self.assertEqual(self.call('private-budget',pool='p',tenant='T')['used'],0)
    def test_wrong_tenant(self):
        self.source()
        with self.assertRaisesRegex(ValueError,'scope mismatch'):self.call('private-count',pool='p',tenant='U',source_version=1,query='total',release_id='r')
    def test_parallel_last_unit_has_one_winner(self):
        self.source();self.count(release='initial')
        def request(i):
            try:
                run(self.path,'private-count',{'event_id':'parallel-'+str(i),'pool':'p','tenant':'T','source_version':1,'query':'total','release_id':'p'+str(i)})
                return 'success'
            except ValueError as e:
                self.assertIn('budget exhausted',str(e));return 'budget'
        with patch('sanitized_clone.statistics.geometric',return_value=0):
            with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(request,[1,2]))
        self.assertEqual(sorted(results),['budget','success'])
        self.assertEqual(self.call('private-budget',pool='p',tenant='T')['used'],2)
    def test_sampler_failure_rolls_back_charge(self):
        self.source()
        with patch('sanitized_clone.statistics.geometric',side_effect=RuntimeError('sampler unavailable')):
            with self.assertRaises(RuntimeError):self.call('private-count',pool='p',tenant='T',source_version=1,query='total',release_id='r')
        self.assertEqual(self.call('private-budget',pool='p',tenant='T')['used'],0)

if __name__=='__main__':unittest.main()
