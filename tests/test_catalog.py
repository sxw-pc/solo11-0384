import tempfile,unittest,json
from pathlib import Path
from sanitized_clone.__main__ import run
from sanitized_clone.store import db,many

class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=str(Path(self.tmp.name)/'book.sqlite')
        self.seq=0
        self.call('catalog',id='n',tenant='T',field='account',domains=[{'entity':'A','tokens':['10','20']},{'entity':'B','tokens':['10']},{'entity':'C','tokens':['20']}])
    def call(self,kind,**p):
        self.seq+=1
        return run(self.path,kind,{'event_id':'e'+str(self.seq),**p})
    def map(self,*xs,ns='n',tenant='T'):
        return self.call('catalog-map',catalog=ns,tenant=tenant,assignments=[{'entity':e,'token':t} for e,t in xs])
    def setup_source(self,version=1,entities=('A',)):
        return self.call('source',id='s',version=version,rows=[{'id':'r'+str(i),'data':{'account':e,'amount':i}} for i,e in enumerate(entities)])
    def policy(self,ns='n',version=1):
        return self.call('policy',id='p',version=version,tenant='T',source_id='s',fields={'account':{'action':'catalog_token','catalog':ns},'amount':'keep'})
    def clone(self,version=1,name='c'):
        return self.call('deliver',id=name,tenant='T',source_id='s',source_version=version,contract_id='p',contract_version=1)
    def receive(self,name,result,receipt):
        self.call('receive',id=receipt,clone_id=name,tenant='T',digest=result['digest'])
        return self.call('client-consume',id='view-'+receipt,tenant='T',receipt=receipt,field='account')
    def test_explicit_assignment_and_actual_delivery(self):
        self.map(('A','20'));self.setup_source();self.assertEqual(self.policy()['status'],'active')
        result=self.clone();self.assertEqual(result['status'],'ready')
        with db(self.path) as c:self.assertEqual(json.loads(many(c,'SELECT data FROM clone_rows')[0]['data'])['account'],'20')
        self.assertEqual(self.receive('c',result,'r')['rows'],1)
    def test_mapping_is_immutable(self):
        self.map(('A','20'))
        with self.assertRaisesRegex(ValueError,'immutable'):self.map(('A','10'))
        self.assertEqual(self.map(('A','20'))['status'],'assigned')
    def test_collision_and_atomic_batch(self):
        with self.assertRaisesRegex(ValueError,'collision'):self.map(('A','10'),('B','10'))
        self.assertEqual(self.call('catalog-inspect',catalog='n',tenant='T')['assignments'],[])
    def test_existing_collision(self):
        self.map(('A','10'))
        with self.assertRaisesRegex(ValueError,'collision'):self.map(('B','10'))
    def test_domain_must_match(self):
        with self.assertRaisesRegex(ValueError,'outside domain'):self.map(('B','20'))
    def test_unknown_entity_rejected(self):
        with self.assertRaisesRegex(ValueError,'outside domain'):self.map(('D','10'))
    def test_catalog_identity_immutable(self):
        with self.assertRaisesRegex(ValueError,'identity changed'):self.call('catalog',id='n',tenant='T',field='account',domains=[{'entity':'A','tokens':['30']}])
    def test_catalog_owner(self):
        with self.assertRaisesRegex(ValueError,'owner mismatch'):self.map(('A','20'),tenant='U')
    def test_unassigned_entity_no_clone(self):
        self.setup_source();self.policy();self.assertEqual(self.clone()['reason'],'unclassified_fields')
        with db(self.path) as c:self.assertEqual(many(c,'SELECT * FROM clones'),[])
    def test_same_entity_old_new_client_join(self):
        self.map(('A','20'));self.setup_source();self.policy();r=self.clone();self.receive('c',r,'r1')
        self.map(('B','10'));self.setup_source(2,('A','B'));r=self.clone(2,'c2');self.receive('c2',r,'r2')
        result=self.call('client-join',tenant='T',left='view-r1',right='view-r2')
        self.assertEqual(result['pairs'],[{'left_row':'r0','right_row':'r0'}])
    def test_wrong_receipt_owner(self):
        self.map(('A','20'));self.setup_source();self.policy();r=self.clone();self.receive('c',r,'r')
        with self.assertRaisesRegex(ValueError,'tenant delivery'):self.call('client-consume',id='foreign',tenant='U',receipt='r',field='account')
    def test_changed_event_replay(self):
        payload={'event_id':'fixed','catalog':'n','tenant':'T','assignments':[{'entity':'A','token':'20'}]}
        run(self.path,'catalog-map',payload)
        with self.assertRaisesRegex(ValueError,'changed replay'):run(self.path,'catalog-map',{**payload,'assignments':[{'entity':'A','token':'10'}]})
    def test_policy_catalog_scope(self):
        self.setup_source();self.call('catalog',id='foreign',tenant='U',field='account',domains=[{'entity':'A','tokens':['10']}])
        self.assertEqual(self.policy('foreign')['reason'],'invalid_contract')
    def test_client_cannot_consume_non_catalog_field(self):
        self.map(('A','20'));self.setup_source();self.policy();r=self.clone();self.receive('c',r,'r')
        with self.assertRaisesRegex(ValueError,'not a catalog field'):self.call('client-consume',id='bad',tenant='T',receipt='r',field='amount')

if __name__=='__main__':unittest.main()
