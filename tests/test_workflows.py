import json,tempfile,unittest
from pathlib import Path
from sanitized_clone.__main__ import run
from sanitized_clone.store import db,one,many

class CloneTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=str(Path(self.tmp.name)/'db.sqlite')
        self.source=dict(event_id='src',id='source',version=1,rows=[{'id':'r1','data':{'name':'Ada','account':'A1','amount':30}}])
        self.policy=dict(event_id='pol',id='contract',version=1,tenant='dev',source_id='source',fields={'name':'mask','account':'stable_token','amount':'keep'})
    def prepare(self):run(self.path,'source',self.source);run(self.path,'policy',self.policy)
    def build(self,event='build'):
        return run(self.path,'deliver',dict(event_id=event,id='clone',tenant='dev',source_id='source',source_version=1,contract_id='contract',contract_version=1))
    def test_mask_token_and_receipt(self):
        self.prepare();result=self.build();self.assertEqual(result['status'],'ready')
        with db(self.path) as c:
            row=json.loads(one(c,'SELECT data FROM clone_rows WHERE clone_id="clone"')['data'])
            self.assertEqual(row['name'],'***');self.assertNotEqual(row['account'],'A1');self.assertEqual(row['amount'],30)
        receipt=run(self.path,'receive',dict(event_id='recv',id='receipt',clone_id='clone',tenant='dev',digest=result['digest']))
        self.assertEqual(receipt['status'],'delivered')
    def test_wrong_tenant_or_version(self):
        self.prepare()
        bad=dict(event_id='bad',id='bad',tenant='other',source_id='source',source_version=1,contract_id='contract',contract_version=1)
        self.assertEqual(run(self.path,'deliver',bad)['reason'],'unauthorized_or_missing')
        bad.update(event_id='drift',tenant='dev',source_version=2)
        self.assertEqual(run(self.path,'deliver',bad)['reason'],'version_drift')
    def test_unclassified_field_and_revoke(self):
        self.source['rows'][0]['data']['secret']='private';self.prepare()
        self.assertEqual(self.build()['reason'],'unclassified_fields')
        self.assertEqual(run(self.path,'revoke',dict(event_id='revoke',id='contract',version=2))['status'],'revoked')
        self.assertEqual(self.build('again')['reason'],'unauthorized_or_missing')
    def test_changed_event_replay(self):
        self.prepare();self.assertEqual(run(self.path,'source',self.source)['status'],'sealed')
        with self.assertRaises(ValueError):run(self.path,'source',{**self.source,'version':2})
    def test_contract_revoke_quarantines_existing_clone(self):
        self.prepare();ready=self.build()
        result=run(self.path,'revoke',dict(event_id='rev',id='contract',version=2))
        self.assertEqual(result['quarantined_clones'],1)
        with db(self.path) as c:self.assertEqual(one(c,'SELECT state FROM clones WHERE id="clone"')['state'],'quarantined')
        receipt=run(self.path,'receive',dict(event_id='recv',id='receipt',clone_id='clone',tenant='dev',digest=ready['digest']))
        self.assertEqual(receipt['reason'],'clone_or_digest_mismatch')
    def test_source_version_drift_after_contract(self):
        self.prepare()
        run(self.path,'source',dict(event_id='src2',id='source',version=2,rows=self.source['rows']))
        self.assertEqual(self.build()['reason'],'version_drift')
    def test_receipt_digest_rejects_tamper(self):
        self.prepare();self.build()
        result=run(self.path,'receive',dict(event_id='recv',id='receipt',clone_id='clone',tenant='dev',digest='wrong'))
        self.assertEqual(result['reason'],'clone_or_digest_mismatch')
    def test_sensitive_label_blocks_keep_and_tampered_source(self):
        self.source['labels']={'name':'sensitive','account':'restricted','amount':'public'}
        run(self.path,'source',self.source)
        unsafe={**self.policy,'fields':{'name':'keep','account':'stable_token','amount':'keep'}}
        self.assertEqual(run(self.path,'policy',unsafe)['reason'],'sensitive_field_kept')
        run(self.path,'policy',{**self.policy,'event_id':'safe-policy'})
        with db(self.path) as c:c.execute('UPDATE source_rows SET data=? WHERE row_id=?',('{"name":"changed"}','r1'))
        self.assertEqual(self.build()['reason'],'source_seal_mismatch')
    def test_contract_upgrade_quarantines_old_clone(self):
        self.prepare();self.build()
        newer={**self.policy,'event_id':'policy-v2','version':2,'fields':{'name':'drop','account':'stable_token','amount':'keep'}}
        self.assertEqual(run(self.path,'policy',newer)['quarantined_clones'],1)
        with db(self.path) as c:self.assertEqual(one(c,'SELECT state FROM clones WHERE id="clone"')['state'],'quarantined')
    def test_interrupted_clone_has_no_partial_rows(self):
        self.prepare()
        p=dict(event_id='interrupt',id='clone',tenant='dev',source_id='source',source_version=1,contract_id='contract',contract_version=1,simulate_interrupt_after_row='r1')
        with self.assertRaises(RuntimeError):run(self.path,'deliver',p)
        with db(self.path) as c:
            self.assertIsNone(one(c,'SELECT * FROM clones WHERE id="clone"'))
            self.assertEqual(many(c,'SELECT * FROM clone_rows'),[])
    def test_delivery_changes_source_retirement_decision(self):
        self.prepare();ready=self.build()
        self.assertEqual(run(self.path,'retire',dict(event_id='retire1',id='source',version=1))['active_clones'],['clone'])
        run(self.path,'receive',dict(event_id='receive',id='receipt',clone_id='clone',tenant='dev',digest=ready['digest']))
        run(self.path,'revoke',dict(event_id='revoke',id='contract',version=2))
        retry=run(self.path,'retire',dict(event_id='retire2',id='source',version=1))
        self.assertEqual(retry['delivered_receipts'],['receipt'])
    def test_retired_source_cannot_be_cloned(self):
        self.prepare()
        self.assertEqual(run(self.path,'retire',dict(event_id='retire',id='source',version=1))['status'],'retired')
        self.assertEqual(self.build()['reason'],'unauthorized_or_missing')
