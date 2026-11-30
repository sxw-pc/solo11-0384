import json,tempfile,unittest
from pathlib import Path
from sanitized_clone.__main__ import run
from sanitized_clone.store import db,one,many
from sanitized_clone import delivery

# --- helpers ---------------------------------------------------------------

def _interpret_manual(text,steps):
    '''Independent, test-side reading of the closed interpretation grammar.

    Deliberately re-implemented here instead of calling delivery.interpret so
    the assertions are not circular.
    '''
    for step in steps:
        if step=='fold':
            text=''.join(ch for ch in text if ch not in ' \t\r\n-*')
        elif step=='percent':
            out=[];i=0
            while i<len(text):
                if text[i]=='%' and i+2<len(text) and all(c in '0123456789abcdefABCDEF' for c in text[i+1:i+3]) \
                        and int(text[i+1:i+3],16)<=0x7f:
                    out.append(chr(int(text[i+1:i+3],16)));i+=3
                else:out.append(text[i]);i+=1
            text=''.join(out)
        elif step=='entity':
            out=[];i=0
            while i<len(text):
                if text[i]=='&' and text[i+1:i+2]=='#':
                    j=i+2;base=10
                    if text[j:j+1] in ('x','X'):base=16;j+=1
                    k=j
                    while k<len(text) and (text[k] in '0123456789' if base==10 else text[k] in '0123456789abcdefABCDEF'):k+=1
                    if k>j and text[k:k+1]==';':
                        value=int(text[j:k],base)
                        if value<=0x7f:
                            out.append(chr(value));i=k+1;continue
                out.append(text[i]);i+=1
            text=''.join(out)
        else:
            raise AssertionError(f'unknown step {step}')
    return text

def _digit_runs(text):
    runs=[];current=''
    for ch in text:
        if '0'<=ch<='9':current+=ch
        else:
            if current:runs.append(current);current=''
    if current:runs.append(current)
    return runs

def _has_forbidden(text,words):
    return any(run in words for run in _digit_runs(text))

def _clone_rows(path,clone_id):
    with db(path) as c:
        return {r['row_id']:json.loads(r['data']) for r in many(c,'SELECT * FROM clone_rows WHERE clone_id=? ORDER BY row_id',(clone_id,))}

def _receiver_text(path,clone_id,field):
    rows=_clone_rows(path,clone_id)
    return '\n'.join(rows[row_id][field] for row_id in sorted(rows))

# --- tests -----------------------------------------------------------------

class TextReleaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=str(Path(self.tmp.name)/'db.sqlite')
        self._policy_calls=0

    def seal(self,rows,labels=None):
        payload=dict(event_id='src',id='source',version=1,rows=rows)
        if labels is not None:payload['labels']=labels
        self.assertEqual(run(self.path,'source',payload)['status'],'sealed')

    def policy(self,text,fields=None,**over):
        self._policy_calls+=1
        payload=dict(event_id=over.pop('event_id',f'pol{self._policy_calls}'),
                     id='contract',version=over.pop('version',1),
                     tenant='dev',source_id='source',fields=fields or {'note':'keep'},text=text)
        payload.update(over)
        return run(self.path,'policy',payload)

    def deliver(self,event='build',version=1,**over):
        payload=dict(event_id=event,id=event,tenant='dev',source_id='source',
                     source_version=1,contract_id='contract',contract_version=version)
        payload.update(over)
        return run(self.path,'deliver',payload)

    # 1. the two rows whose account only appears after cross-row interpretation
    def _split_account_setup(self,anchors):
        self.seal([{'id':'r1','data':{'note':'12'}},{'id':'r2','data':{'note':'%33%34'}}])
        text={'field':'note','source_version':1,
              'allowed_positions':[{'row_id':'r1','index':0},{'row_id':'r1','index':1},
                                   {'row_id':'r2','index':5}],
              'forbidden':['1234','123'],
              'profiles':['identity','percent','percent_fold'],
              'anchors':anchors}
        self.assertEqual(self.policy(text)['status'],'active')

    def test_cross_row_account_and_two_real_alternatives(self):
        anchors=[{'id':'tail','profile':'percent_fold','kind':'ends-with','literal':'234'},
                 {'id':'route','profile':'percent_fold','kind':'starts-with','literal':'1'}]
        self._split_account_setup(anchors)
        result=self.deliver()
        self.assertEqual(result['status'],'ready')
        self.assertEqual(len(result['candidates']),2)
        self.assertEqual({tuple(sorted(c['anchors'])) for c in result['candidates']},
                         {('route',),('tail',)})
        # The r2-last-character replacement would produce 123 after percent+fold
        # and must not survive as a candidate.
        for cand in result['candidates']:
            for row_id,indexes in cand['replacements'].items():
                self.assertFalse(row_id=='r2' and 5 in indexes)
        # Both alternatives carry genuinely different real rows.
        self.assertNotEqual(result['candidates'][0]['rows'],result['candidates'][1]['rows'])

    def test_delivered_text_rebuilt_from_clone_rows(self):
        anchors=[{'id':'tail','profile':'percent_fold','kind':'ends-with','literal':'234'},
                 {'id':'route','profile':'percent_fold','kind':'starts-with','literal':'1'}]
        self._split_account_setup(anchors)
        ready=self.deliver()
        receipt=run(self.path,'receive',dict(event_id='recv',id='receipt',clone_id='build',
                                             tenant='dev',digest=ready['digest']))
        self.assertEqual(receipt['status'],'delivered')
        # Rebuild the receiver's view from the actual stored clone rows.
        rows=_clone_rows(self.path,'build')
        joined='\n'.join(rows[k]['note'] for k in sorted(rows))
        self.assertEqual(joined,receipt['text'])
        self.assertEqual(receipt['profiles']['percent_fold'],
                         _interpret_manual(joined,['percent','fold']))
        self.assertFalse(_has_forbidden(receipt['profiles']['percent_fold'],{'1234','123'}))
        self.assertFalse(_has_forbidden(receipt['profiles']['percent'],{'1234','123'}))
        # The tenant only gets the selected output, never the candidate pool or
        # the forbidden-word list.
        self.assertNotIn('candidates',receipt)
        self.assertNotIn('forbidden',json.dumps(receipt))
        # Exactly one approved position was rewritten.
        self.assertEqual(sum(len(v) for v in receipt['replacements'].values()),1)

    def test_minimal_replacement_preferred_over_two(self):
        anchors=[{'id':'tail','profile':'percent_fold','kind':'ends-with','literal':'234'},
                 {'id':'route','profile':'percent_fold','kind':'starts-with','literal':'1'}]
        self._split_account_setup(anchors)
        ready=self.deliver()
        for cand in ready['candidates']:
            self.assertEqual(sum(len(v) for v in cand['replacements'].values()),1)

    # 2. percent / entity order and single decoding
    def test_percent_and_entity_order_is_respected(self):
        text='%26%2349%3B'  # percent -> "&#49;", entity -> "1"
        self.assertEqual(delivery.interpret(text,['percent','entity']),'1')
        self.assertEqual(delivery.interpret(text,['entity','percent']),'&#49;')
        self.assertNotEqual(delivery.interpret(text,['percent','entity']),
                            delivery.interpret(text,['entity','percent']))
        # Each step decodes once; the freshly written '%' is not decoded again.
        self.assertEqual(delivery.interpret('%25%33%34',['percent']),'%34')

    def test_entity_then_fold_cross_row_needs_mask(self):
        self.seal([{'id':'r1','data':{'note':'&#49;'}},{'id':'r2','data':{'note':'234'}}])
        text={'field':'note','source_version':1,
              'allowed_positions':[{'row_id':'r2','index':0}],
              'forbidden':['1234'],
              'profiles':['identity','percent','entity_fold'],
              'anchors':[]}
        self.assertEqual(self.policy(text)['status'],'active')
        ready=self.deliver()
        self.assertEqual(ready['status'],'ready')
        joined=_receiver_text(self.path,'build','note')
        # entity_fold of the raw rows would be 1234, so a mask is required.
        self.assertEqual(_interpret_manual(joined,['entity','fold']),'134')
        self.assertFalse(_has_forbidden(_interpret_manual(joined,['entity','fold']),{'1234'}))

    # 3. a replacement must not carve out a new complete digit word
    def test_replacement_that_creates_forbidden_word_is_rejected(self):
        # Two masks are needed to break the only two occurrences of 1234 in
        # '1234 1234'.  A conventional idea would be to mask the 3 in both
        # words, but that leaves '12*4' and masks '1''*''34''*' into a fresh
        # 134 - a complete new digit word.  The safe pair lifts the split
        # characters instead.
        self.seal([{'id':'r1','data':{'note':'1234 1234'}}])
        text={'field':'note','source_version':1,
              'allowed_positions':[{'row_id':'r1','index':i} for i in range(9)],
              'forbidden':['1234','134'],
              'profiles':['identity','fold'],
              'anchors':[]}
        self.assertEqual(self.policy(text)['status'],'active')
        ready=self.deliver()
        self.assertEqual(ready['status'],'ready')
        self.assertEqual(sum(len(v) for v in ready['selected']['replacements'].values()),2)
        # The usual "mask the shared digit" choice would have created 134.
        paras={'r1':[2,7]}
        self.assertNotEqual(ready['selected']['replacements'],paras)
        for profile,view in ready['selected']['views'].items():
            self.assertFalse(_has_forbidden(view,{'1234','134'}),profile)

    def test_prefix_is_not_a_separate_word_but_must_be_considered(self):
        # A mask on the '3' of 1234 produces 123, which is itself forbidden.
        # The single-replacement candidates are therefore narrowed to those
        # that do not leave the prefix word.
        self.seal([{'id':'r1','data':{'note':'1234'}}])
        text={'field':'note','source_version':1,
              'allowed_positions':[{'row_id':'r1','index':i} for i in range(4)],
              'forbidden':['1234','123'],'profiles':['identity'],'anchors':[]}
        self.assertEqual(self.policy(text)['status'],'active')
        ready=self.deliver()
        self.assertEqual(ready['status'],'ready')
        self.assertEqual(ready['selected']['replacements'],{'r1':[0]})
        self.assertEqual(ready['selected']['views']['identity'],'*234')

    def test_identity_view_always_checked_even_if_omitted(self):
        self.seal([{'id':'r1','data':{'note':'abc1234'}}])
        text={'field':'note','source_version':1,
              'allowed_positions':[{'row_id':'r1','index':3}],
              'forbidden':['1234'],
              'profiles':['percent','fold'],
              'anchors':[]}
        self.assertEqual(self.policy(text)['status'],'active')
        ready=self.deliver()
        self.assertEqual(ready['status'],'ready')
        self.assertIn('identity',ready['selected']['views'])
        self.assertFalse(_has_forbidden(ready['selected']['views']['identity'],{'1234'}))

    # 4. rule upgrade: isolate unreleased clones, keep delivered disclosure
    def _account_rows(self):
        self.seal([{'id':'r1','data':{'note':'12'}},{'id':'r2','data':{'note':'%33%34'}}])

    def _v1(self):
        # Version 1 only recognises the public tail code.
        return {'field':'note','source_version':1,
                'allowed_positions':[{'row_id':'r1','index':0},{'row_id':'r1','index':1},
                                     {'row_id':'r2','index':5}],
                'forbidden':['1234','123'],
                'profiles':['identity','percent','percent_fold'],
                'anchors':[{'id':'tail','profile':'percent_fold','kind':'ends-with','literal':'234'}]}

    def _v2(self):
        # The responsible party later bans 234 as well and allows the route
        # search; 134 remains available as a real release under the new rules.
        rules=self._v1()
        rules['forbidden']=['1234','123','234']
        rules['anchors']=[{'id':'tail','profile':'percent_fold','kind':'ends-with','literal':'234'},
                          {'id':'route','profile':'percent_fold','kind':'starts-with','literal':'1'}]
        return rules

    def test_rule_upgrade_quarantines_unreleased_not_delivered(self):
        self._account_rows()
        self.assertEqual(self.policy(self._v1())['status'],'active')
        first=self.deliver('clone-a')  # delivered below; carries tail 234
        self.assertEqual(first['selected']['anchors'],['tail'])
        receipt=run(self.path,'receive',dict(event_id='recv',id='receipt-a',clone_id='clone-a',
                                             tenant='dev',digest=first['digest']))
        self.assertEqual(receipt['profiles']['percent_fold'],'234')
        second=self.deliver('clone-b')  # ready but never received
        self.assertEqual(second['selected']['anchors'],['tail'])

        upgrade=self.policy(self._v2(),event_id='pol2',version=2)
        self.assertEqual(upgrade['status'],'active')
        self.assertEqual(upgrade['quarantined_clones'],1)
        with db(self.path) as c:
            self.assertEqual(one(c,'SELECT state FROM clones WHERE id="clone-b"')['state'],'quarantined')
            # The delivered clone and its receipt survive; past disclosure is
            # not rewritten by the new rule.
            self.assertEqual(one(c,'SELECT state FROM clones WHERE id="clone-a"')['state'],'ready')
            self.assertEqual(one(c,'SELECT state FROM receipts WHERE id="receipt-a"')['state'],'delivered')
            view=one(c,'SELECT text FROM receipt_views WHERE receipt_id="receipt-a" AND profile="percent_fold"')
            self.assertEqual(view['text'],'234')
            # Real data from the already-released clone is retained.
            self.assertTrue(many(c,'SELECT * FROM clone_rows WHERE clone_id="clone-a"'))
        # A quarantined, unreleased clone cannot be handed out.  Quarantine is
        # not a retraction: the earlier delivered view and receipt persist.
        denied=run(self.path,'receive',dict(event_id='recv-b',id='receipt-b',clone_id='clone-b',
                                            tenant='dev',digest=second['digest']))
        self.assertEqual(denied['reason'],'clone_or_digest_mismatch')
        with db(self.path) as c:
            self.assertEqual(one(c,'SELECT state FROM receipts WHERE id="receipt-a"')['state'],'delivered')

    def test_new_rules_release_again_with_route_search(self):
        self._account_rows()
        self.policy(self._v1())
        self.deliver('clone-a')
        self.policy(self._v2(),event_id='pol2',version=2)
        newer=self.deliver('clone-c',version=2)
        self.assertEqual(newer['status'],'ready')
        self.assertEqual(newer['selected']['anchors'],['route'])
        # 234 must not be reused and the fresh release keeps the route anchor.
        for cand in newer['candidates']:
            self.assertFalse(_has_forbidden(cand['views']['percent_fold'],{'1234','234'}))
            self.assertIn('route',cand['anchors'])
        joined=_receiver_text(self.path,'clone-c','note')
        view=_interpret_manual(joined,['percent','fold'])
        self.assertEqual(view,'134')
        self.assertTrue(view.startswith('1'))
        # A failed candidate does not make the whole source unsafe.
        self.assertNotEqual(newer['status'],'no_safe_release')

    def test_version_or_seal_mismatch_yields_no_ready_clone(self):
        self._account_rows()
        self.policy(self._v1())
        bad=run(self.path,'deliver',dict(event_id='bad',id='bad',tenant='dev',source_id='source',
                                         source_version=9,contract_id='contract',contract_version=1))
        self.assertEqual(bad['reason'],'version_drift')
        with db(self.path) as c:
            self.assertIsNone(one(c,'SELECT * FROM clones WHERE id="bad"'))
        with db(self.path) as c:
            c.execute('UPDATE source_rows SET data=? WHERE row_id=?',('{"note":"99"}','r1'))
        tampered=self.deliver('tampered')
        self.assertEqual(tampered['reason'],'source_seal_mismatch')
        with db(self.path) as c:
            self.assertIsNone(one(c,'SELECT * FROM clones WHERE id="tampered"'))

    def test_requester_can_choose_either_real_candidate(self):
        anchors=[{'id':'tail','profile':'percent_fold','kind':'ends-with','literal':'234'},
                 {'id':'route','profile':'percent_fold','kind':'starts-with','literal':'1'}]
        self._split_account_setup(anchors)
        pool=self.deliver('pool')
        self.assertEqual(pool['status'],'ready')
        by_anchor={a:c for c in pool['candidates'] for a in c['anchors']}
        self.assertEqual(set(by_anchor),{'tail','route'})
        chosen=self.deliver('choose',select_candidate={'replacements':by_anchor['route']['replacements'],
                                                       'anchors':['route']})
        self.assertEqual(chosen['status'],'ready')
        self.assertEqual(chosen['selected']['anchors'],['route'])
        self.assertEqual(chosen['selected']['replacements'],by_anchor['route']['replacements'])
        # The delivered rows are exactly the chosen alternative, not a default.
        delivered=_clone_rows(self.path,'choose')
        self.assertEqual({k:v['note'] for k,v in delivered.items()},by_anchor['route']['rows'])
        self.assertEqual(_clone_rows(self.path,'choose')['r1']['note'],'1*')
        self.assertEqual(chosen['selected']['views']['percent_fold'],'134')

    def test_unknown_candidate_choice_is_rejected(self):
        anchors=[{'id':'tail','profile':'percent_fold','kind':'ends-with','literal':'234'}]
        self._split_account_setup(anchors)
        bad=self.deliver('bad',select_candidate={'replacements':{'r2':[5]},'anchors':[]})
        self.assertEqual(bad['reason'],'unknown_candidate')
        with db(self.path) as c:self.assertIsNone(one(c,'SELECT * FROM clones WHERE id="bad"'))

    def test_tampered_clone_rows_block_receipt(self):
        anchors=[{'id':'tail','profile':'percent_fold','kind':'ends-with','literal':'234'}]
        self._split_account_setup(anchors)
        ready=self.deliver('tamper-rows')
        self.assertEqual(ready['status'],'ready')
        with db(self.path) as c:
            c.execute('UPDATE clone_rows SET data=? WHERE clone_id=? AND row_id=?',('{"note":"234"}','tamper-rows','r1'))
        denied=run(self.path,'receive',dict(event_id='recv-t',id='receipt-t',clone_id='tamper-rows',
                                            tenant='dev',digest=ready['digest']))
        self.assertEqual(denied['reason'],'clone_or_digest_mismatch')

    # 5. policy rejects contracts it cannot freeze safely
    def test_contract_validation(self):
        self.seal([{'id':'r1','data':{'note':'1234'}}])
        base={'field':'note','source_version':1,'allowed_positions':[{'row_id':'r1','index':0}],
              'forbidden':['1234'],'profiles':['identity'],'anchors':[]}
        self.assertEqual(self.policy(dict(base,allowed_positions=[{'row_id':'r1','index':9}]))['reason'],
                         'invalid_text_contract')
        self.assertEqual(self.policy(dict(base,forbidden=['12a4']))['reason'],'invalid_text_contract')
        self.assertEqual(self.policy(dict(base,profiles=[['fold','percent','entity','fold']]))['reason'],
                         'invalid_text_contract')
        self.assertEqual(self.policy(dict(base,source_version=2))['reason'],'invalid_text_contract')
        dup=self.policy(dict(base,profiles=[['fold'],['fold']]))
        self.assertEqual((dup['reason'],dup['detail']),('invalid_text_contract','duplicate_profile'))
        reserved=self.policy(dict(base,profiles=[{'name':'identity','steps':['fold']}]))
        self.assertEqual((reserved['reason'],reserved['detail']),
                         ('invalid_text_contract','reserved_profile_name'))
        self.assertEqual(self.policy(base,fields={'note':'mask'})['reason'],'invalid_text_contract')
        self.assertEqual(self.policy(base)['status'],'active')

    def test_no_safe_release_when_no_position_breaks_word(self):
        self.seal([{'id':'r1','data':{'note':'1234'}}])
        text={'field':'note','source_version':1,'allowed_positions':[],
              'forbidden':['1234'],'profiles':['identity'],'anchors':[]}
        self.assertEqual(self.policy(text)['status'],'active')
        self.assertEqual(self.deliver()['reason'],'no_safe_release')
        with db(self.path) as c:self.assertEqual(many(c,'SELECT * FROM clones'),[])

    def test_anchor_is_literal_judgement_not_script(self):
        self.seal([{'id':'r1','data':{'note':'12'}},{'id':'r2','data':{'note':'%33%34'}}])
        bad={'field':'note','source_version':1,
             'allowed_positions':[{'row_id':'r1','index':0}],
             'forbidden':['1234'],'profiles':['percent_fold'],
             'anchors':[{'id':'x','profile':'percent_fold','kind':'regex','literal':'2.*4'}]}
        self.assertEqual(self.policy(bad)['reason'],'invalid_text_contract')


if __name__=='__main__':
    unittest.main()
