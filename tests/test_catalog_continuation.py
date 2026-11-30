import tempfile,unittest,json
from pathlib import Path
from sanitized_clone.__main__ import run
from sanitized_clone.store import db,one,many

class ContinuationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=str(Path(self.tmp.name)/'book.sqlite')
        self.seq=0
    def call(self,kind,**p):
        self.seq+=1
        return run(self.path,kind,{'event_id':'e'+str(self.seq),**p})
    def catalog(self,ns='n',domains=None):
        if domains is None:
            domains=[{'entity':'A','tokens':['10','20']},{'entity':'B','tokens':['10']},{'entity':'C','tokens':['20']}]
        return self.call('catalog',id=ns,tenant='T',field='account',domains=domains)
    def map(self,*xs,ns='n',tenant='T'):
        return self.call('catalog-map',catalog=ns,tenant=tenant,
                         assignments=[{'entity':e,'token':t} for e,t in xs])
    def source(self,version,entities):
        return self.call('source',id='s',version=version,
                         rows=[{'id':'r'+str(i),'data':{'account':e,'amount':i}} for i,e in enumerate(entities)])
    def policy(self,version=1,ns='n'):
        return self.call('policy',id='p',version=version,tenant='T',source_id='s',
                         fields={'account':{'action':'catalog_token','catalog':ns},'amount':'keep'})
    def clone(self,version,name):
        return self.call('deliver',id=name,tenant='T',source_id='s',source_version=version,
                         contract_id='p',contract_version=1)
    def receive(self,name,result,receipt):
        self.call('receive',id=receipt,clone_id=name,tenant='T',digest=result['digest'])
    def consume(self,receipt,view):
        return self.call('client-consume',id=view,tenant='T',receipt=receipt,field='account')
    def first_volume(self,entities,clone,receipt,view):
        r=self.clone(1,clone);self.receive(clone,r,receipt)
        self.consume(receipt,view)
        return r
    def volume(self,version,entities,clone,receipt):
        self.source(version,entities)
        r=self.clone(version,clone);self.receive(clone,r,receipt)
        return r
    def extend(self,view,receipt,new_view,plan,candidate,import_id):
        return self.call('client-extend',import_id=import_id,tenant='T',view=view,receipt=receipt,
                         new_view=new_view,plan=plan,candidate=candidate)
    def plan(self,plan_id,entities,candidates,ns='n'):
        return self.call('catalog-plan',id=plan_id,catalog=ns,tenant='T',entities=entities,candidates=candidates)
    def commit(self,plan_id,assignment):
        return self.call('catalog-commit',plan=plan_id,catalog='n',tenant='T',assignments=assignment)

    def test_activity_taking_10_guarantees_c_not_b(self):
        self.catalog()
        result=self.plan('plan1',['A'],[{'id':'B-batch','adds':['B']},{'id':'C-batch','adds':['C']}])
        # Neither current choice strictly dominates: both honor exactly one next batch.
        self.assertEqual(len(result['options']),2)
        self.assertEqual({g['members'][0]['assignment'][0]['token']:g['honors'] for g in result['options']},
                         {'10':['C-batch'],'20':['B-batch']})
        # Each witness is a complete extension, old mapping included and left untouched.
        opt10=next(g for g in result['options'] if g['members'][0]['assignment'][0]['token']=='10')
        self.assertEqual({(w['entity'],w['token']) for w in opt10['members'][0]['witnesses']['C-batch']},
                         {('A','10'),('C','20')})
        self.commit('plan1',[{'entity':'A','token':'10'}])
        with db(self.path) as c:
            self.assertEqual(one(c,"SELECT token FROM token_assignments WHERE entity=?",(json.dumps('A'),))['token'],'10')
        self.source(1,('A',));self.policy()
        first=self.clone(1,'c1');self.receive('c1',first,'rc1');self.consume('rc1','v1')
        # Promised C batch: map exactly as the witness said, then deliver the real continuation.
        self.map(('C','20'))
        self.volume(2,('A','C'),'c2','rc2')
        extended=self.extend('v1','rc2','v2','plan1','C-batch','imp-1')
        self.assertEqual((extended['rows'],extended['added']),(2,1))
        pairs=self.call('client-join',tenant='T',left='v1',right='v2')['pairs']
        self.assertEqual(pairs,[{'left_row':'r0','right_row':'r0'}])
        # The B batch was never guaranteed; importing it now fails explicitly.
        with self.assertRaisesRegex(ValueError,'not guaranteed'):
            self.extend('v1','rc2','v-bad','plan1','B-batch','imp-2')
        # Delivered A=10 cannot be rewritten to make room for B.
        with self.assertRaisesRegex(ValueError,'immutable'):self.map(('A','20'))
        # Retrying the original import with the same identity returns the original result.
        self.assertEqual(self.extend('v1','rc2','v2','plan1','C-batch','imp-1')['status'],'extended')
        # The same import identity cannot be replayed against a different batch.
        with self.assertRaisesRegex(ValueError,'import identity reused'):
            self.extend('v1','rc2','v3','plan1','C-batch','imp-1')

    def test_activity_taking_20_guarantees_b_with_stable_old_a(self):
        self.catalog()
        result=self.plan('plan2',['A'],[{'id':'B-batch','adds':['B']},{'id':'C-batch','adds':['C']}])
        self.commit('plan2',[{'entity':'A','token':'20'}])
        self.source(1,('A',));self.policy()
        first=self.clone(1,'c1');self.receive('c1',first,'rc1');self.consume('rc1','v1')
        with db(self.path) as c:
            old_a=json.loads(one(c,"SELECT data FROM clone_rows WHERE clone_id='c1' AND row_id='r0'")['data'])['account']
        self.assertEqual(old_a,'20')
        self.map(('B','10'))
        self.volume(2,('A','B'),'c2','rc2')
        self.assertEqual(self.extend('v1','rc2','v2','plan2','B-batch','imp-1')['status'],'extended')
        with db(self.path) as c:
            new_a=json.loads(one(c,"SELECT data FROM clone_rows WHERE clone_id='c2' AND row_id='r0'")['data'])['account']
        self.assertEqual(new_a,'20')  # A stays 20 in the new volume as well.
        pairs=self.call('client-join',tenant='T',left='v1',right='v2')['pairs']
        self.assertEqual(pairs,[{'left_row':'r0','right_row':'r0'}])  # old A joins only new A, no B pair.
        # C was outside this commitment's guarantees.
        with self.assertRaisesRegex(ValueError,'not guaranteed'):
            self.extend('v1','rc2','v-bad','plan2','C-batch','imp-2')

    def test_strictly_dominated_choice_is_removed(self):
        # A=10 leaves 20 free so both G (20) and H (30) batches extend; A=20 blocks G.
        # The A=20 choice guarantees a strict subset and must not be offered.
        self.catalog(domains=[{'entity':'A','tokens':['10','20']},{'entity':'G','tokens':['20']},
                              {'entity':'H','tokens':['30']}])
        result=self.plan('planDom',['A'],[{'id':'G-batch','adds':['G']},{'id':'H-batch','adds':['H']}])
        offered=[]
        for g in result['options']:
            for m in g['members']:offered.append((m['assignment'][0]['token'],tuple(g['honors'])))
        self.assertIn(('10',('G-batch','H-batch')),offered)
        self.assertFalse(any(tok=='20' for tok,_ in offered))
        # The surviving choice cannot itself be enlarged by anything else returned.
        honor_sets=[set(g['honors']) for g in result['options']]
        for h in honor_sets:
            self.assertFalse(any(h!=o and h < o for o in honor_sets))

    def test_shared_unique_value_conflict_is_batchwise_not_per_entity(self):
        # D and E both can only take 30: per-entity values exist, but no whole-batch extension.
        self.catalog(domains=[{'entity':'A','tokens':['10','20']},{'entity':'D','tokens':['30']},
                              {'entity':'E','tokens':['30']}])
        result=self.plan('plan3',['A'],[
            {'id':'DE-batch','adds':['D','E']},
            {'id':'solo-batch','adds':['D']}])
        # Both current choices can extend to solo-batch but never the conflicted batch.
        for g in result['options']:
            self.assertEqual(g['honors'],['solo-batch'])
            self.assertNotIn('DE-batch',g['members'][0]['witnesses'])

    def test_equal_honor_sets_merge_and_commitment_accepts_listed_member(self):
        # Whatever A takes, only the F batch is extendable; the two token choices merge into one option.
        self.catalog(domains=[{'entity':'A','tokens':['10','20']},{'entity':'F','tokens':['30']}])
        result=self.plan('plan4',['A'],[{'id':'F-batch','adds':['F']}])
        self.assertEqual(len(result['options']),1)
        option=result['options'][0]
        self.assertEqual(option['honors'],['F-batch'])
        self.assertEqual(len(option['members']),2)
        # Either listed member can be selected when the requestor commits.
        self.commit('plan4',[{'entity':'A','token':'20'}])
        self.assertEqual(self.call('catalog-inspect',catalog='n',tenant='T')['assignments'],
                         [{'entity':'A','token':'20'}])

    def test_state_change_after_plan_blocks_commit(self):
        self.catalog()
        self.plan('plan5',['A'],[{'id':'B-batch','adds':['B']},{'id':'C-batch','adds':['C']}])
        # Another mapping lands before the commitment is activated; the frozen basis no longer matches.
        self.map(('B','10'))
        with self.assertRaisesRegex(ValueError,'basis stale'):
            self.commit('plan5',[{'entity':'A','token':'20'}])
        with db(self.path) as c:self.assertIsNone(one(c,'SELECT * FROM catalog_commitments WHERE plan_id="plan5"'))
        # Catalog declaration changes are likewise frozen; re-declaration with another domain is rejected upstream.
        with self.assertRaisesRegex(ValueError,'identity changed'):
            self.catalog(domains=[{'entity':'A','tokens':['10','20','30']}])

    def test_no_feasible_current_assignment_refuses_and_writes_nothing(self):
        # A and Z are both planned now, but only token 10 exists between them.
        self.catalog(domains=[{'entity':'A','tokens':['10']},{'entity':'Z','tokens':['10']},
                              {'entity':'Q','tokens':['30']}])
        with self.assertRaisesRegex(ValueError,'no feasible current assignment'):
            self.call('catalog-plan',id='bad',catalog='n',tenant='T',entities=['A','Z'],
                      candidates=[{'id':'Q-batch','adds':['Q']}])
        with db(self.path) as c:
            self.assertEqual(many(c,'SELECT * FROM token_assignments'),[])
            self.assertIsNone(one(c,'SELECT * FROM catalog_plans WHERE id="bad"'))

    def test_volume_missing_old_row_rejected_and_old_references_intact(self):
        self.catalog()
        self.plan('plan6',['A'],[{'id':'C-batch','adds':['C']}])
        self.commit('plan6',[{'entity':'A','token':'10'}])
        self.source(1,('A',));self.policy()
        first=self.clone(1,'c1');self.receive('c1',first,'rc1');self.consume('rc1','v1')
        self.map(('C','20'))
        self.volume(2,('A','C'),'c2','rc2')
        with db(self.path) as c:
            c.execute("UPDATE clone_rows SET row_id='r9' WHERE clone_id='c2' AND row_id='r0'")
        with self.assertRaisesRegex(ValueError,'missing old business row'):
            self.extend('v1','rc2','v2','plan6','C-batch','imp-1')
        with db(self.path) as c:
            self.assertEqual(many(c,'SELECT * FROM client_views ORDER BY id'),
                             [{'id':'v1','tenant':'T','receipt':'rc1','field':'account','catalog':'n'}])
            self.assertEqual(many(c,'SELECT row_id,token FROM client_values'),
                             [{'row_id':'r0','token':'10'}])
            self.assertIsNone(one(c,'SELECT * FROM client_extensions'))

    def test_swapped_surrogate_and_undeclared_row_rejected(self):
        self.catalog(domains=[{'entity':'A','tokens':['10','20']},{'entity':'C','tokens':['20']},
                              {'entity':'X','tokens':['30']}])
        self.plan('plan7',['A'],[{'id':'C-batch','adds':['C']}])
        self.commit('plan7',[{'entity':'A','token':'10'}])
        self.source(1,('A',));self.policy()
        first=self.clone(1,'c1');self.receive('c1',first,'rc1');self.consume('rc1','v1')
        self.map(('C','20'))
        self.volume(2,('A','C'),'c2','rc2')
        with db(self.path) as c:
            c.execute("UPDATE clone_rows SET data=? WHERE clone_id='c2' AND row_id='r0'",
                      (json.dumps({'account':'20','amount':0},sort_keys=True),))
        with self.assertRaisesRegex(ValueError,'surrogate changed'):
            self.extend('v1','rc2','v2','plan7','C-batch','imp-1')
        with db(self.path) as c:self.assertIsNone(one(c,'SELECT * FROM client_extensions'))
        # An undeclared extra entity must not ride in under the selected batch.
        self.map(('X','30'))
        self.source(3,('A','C','X'))
        rogue=self.clone(3,'c3');self.receive('c3',rogue,'rc3')
        with self.assertRaisesRegex(ValueError,'does not match the selected batch'):
            self.extend('v1','rc3','v3','plan7','C-batch','imp-2')
        with db(self.path) as c:
            self.assertEqual([r['id'] for r in many(c,'SELECT id FROM client_views')],['v1'])

    def test_extend_requires_real_receipt_not_plan_witness(self):
        self.catalog()
        self.plan('plan8',['A'],[{'id':'C-batch','adds':['C']}])
        self.commit('plan8',[{'entity':'A','token':'10'}])
        self.source(1,('A',));self.policy()
        first=self.clone(1,'c1');self.receive('c1',first,'rc1');self.consume('rc1','v1')
        # Witness exists, but no delivered continuation volume yet.
        with self.assertRaisesRegex(ValueError,'not a tenant delivery'):
            self.extend('v1','ghost-receipt','v2','plan8','C-batch','imp-1')
        with db(self.path) as c:self.assertEqual(many(c,'SELECT * FROM client_extensions'),[])

if __name__=='__main__':unittest.main()
