import hashlib,json,re
from itertools import combinations
from .store import one,many,record
from .policy import freeze_text_contract,TextContractError

def transformed(data,fields,tenant):
    if set(data)-set(fields):raise ValueError('unclassified_fields')
    out={}
    for field,value in data.items():
        action=fields[field]
        if action=='drop':continue
        if action=='mask':out[field]='***'
        elif action=='stable_token':out[field]=hashlib.sha256(f'{tenant}|{field}|{value}'.encode()).hexdigest()[:16]
        else:out[field]=value
    return out

# --- receiver interpretation ------------------------------------------------
#
# The three steps are a closed, deliberately small grammar.  Nothing here
# implements URL or HTML standards beyond the single-pass entity decoding
# described by the contract.

_HEX='0123456789abcdefABCDEF'

def _entity_at(text,index):
    '''Decode one valid numeric entity beginning at text[index] ('&').

    Returns (character, next_index) or None.  Only decimal and hexadecimal
    numeric entities that resolve to ASCII are decoded; named entities and
    non-ASCII results are not part of this contract and are left untouched.
    '''
    if index>=len(text) or text[index]!='&':return None
    j=index+1
    if j>=len(text) or text[j]!='#':return None
    j+=1;base=10
    if j<len(text) and text[j] in 'xX':
        base=16;j+=1
    start=j
    while j<len(text) and text[j] in ('0123456789' if base==10 else _HEX):j+=1
    if j==start or j>=len(text) or text[j]!=';':return None
    value=int(text[start:j],base)
    if value>0x7f:return None
    return chr(value),j+1

def apply_entity(text):
    out=[];i=0
    while i<len(text):
        if text[i]=='&':
            found=_entity_at(text,i)
            if found:
                out.append(found[0]);i=found[1];continue
        out.append(text[i]);i+=1
    return ''.join(out)

def apply_percent(text):
    '''Decode each '%'+two hex digits once, left to right.

    A pair that would resolve to a non-ASCII code point is not decoded: the
    literal fragment is kept as written.
    '''
    out=[];i=0
    while i<len(text):
        if text[i]=='%' and i+2<len(text):
            pair=text[i+1:i+3]
            if all(ch in _HEX for ch in pair) and int(pair,16)<=0x7f:
                out.append(chr(int(pair,16)));i+=3;continue
        out.append(text[i]);i+=1
    return ''.join(out)

def apply_fold(text):
    '''Remove the six separators named by the contract.'''
    return ''.join(ch for ch in text if ch not in ' \t\r\n-*')

def apply_step(text,step):
    if step=='percent':return apply_percent(text)
    if step=='entity':return apply_entity(text)
    if step=='fold':return apply_fold(text)
    raise ValueError(f'unknown step {step}')

def interpret(text,steps):
    result=text
    for step in steps:
        result=apply_step(result,step)
    return result

# --- forbidden digit words --------------------------------------------------

_RUN=re.compile(r'[0-9]+')

def _forbidden_present(view,words):
    '''A forbidden word must equal a whole maximal ASCII digit run.

    A prefix such as 123 inside 1234 is not a separate digit word, so it does
    not match on its own.
    '''
    return any(run in words for run in _RUN.findall(view))

# --- candidate layout -------------------------------------------------------

class _Layout:
    '''Row order, permitted replacement positions and receiver views.

    Rows arrive ordered by row_id.  Every original row is kept; a permitted
    position becomes a single '*' and nothing else changes.  The receiver is
    handed all row texts joined by exactly one newline, then applies one
    interpretation profile.
    '''

    def __init__(self,rows,field,allowed):
        self.rows=[]
        for row in rows:
            value=json.loads(row['data'])[field]
            self.rows.append((row['row_id'],value))
        self.allowed={(p['row_id'],p['index']) for p in allowed}

    def masked_rows(self,positions):
        chosen=set(positions);out={}
        for row_id,text in self.rows:
            chars=list(text)
            for index in range(len(chars)):
                if (row_id,index) in chosen:chars[index]='*'
            out[row_id]=''.join(chars)
        return out

    def joined(self,positions):
        rows=self.masked_rows(positions)
        return '\n'.join(rows[row_id] for row_id,_ in self.rows)

    def views(self,positions,profiles):
        joined=self.joined(positions)
        return {profile['name']:interpret(joined,profile['steps']) for profile in profiles}

    def replacements(self,positions):
        by_row={}
        for row_id,index in positions:by_row.setdefault(row_id,[]).append(index)
        return {row_id:sorted(indexes) for row_id,indexes in sorted(by_row.items())}

    def view_rows(self,positions):
        return self.masked_rows(positions)

def _anchor_holds(view,anchor):
    kind=anchor['kind'];literal=anchor['literal']
    if kind=='starts-with':return view.startswith(literal)
    if kind=='ends-with':return view.endswith(literal)
    if kind=='contains':return literal in view
    return False

def _prune(candidates):
    '''Keep minimal, mutually incomparable anchor sets.

    Candidates here already share the smallest number of replacements.  A
    candidate whose anchor set is a strict subset of another's is dropped;
    an identical anchor set keeps a single real output.
    '''
    kept=[]
    for cand in candidates:
        anchors=cand['anchor_set']
        if any(anchors < other['anchor_set'] for other in candidates):continue
        if any(anchors==other['anchor_set'] for other in kept):continue
        kept.append(cand)
    return kept

def _enumerate(layout,rules):
    words=set(rules['forbidden']);profiles=rules['profiles'];anchors=rules['anchors']
    allowed=sorted(layout.allowed)
    # Zero replacements is a real candidate and is checked like any other; it
    # is unsafe whenever a forbidden word survives in any profile.
    for size in range(0,len(allowed)+1):
        found=[];seen=set()
        for chosen in combinations(allowed,size):
            positions=tuple(chosen)
            views=layout.views(positions,profiles)
            if any(_forbidden_present(view,words) for view in views.values()):continue
            rows=layout.view_rows(positions)
            token=json.dumps(rows,sort_keys=True)
            if token in seen:continue
            seen.add(token)
            anchor_set=frozenset(anchor['id'] for anchor in anchors
                                 if _anchor_holds(views[anchor['profile']],anchor))
            found.append({'positions':positions,'views':views,'rows':rows,'anchor_set':anchor_set})
        if found:return _prune(found)
    return []

def _candidate_public(layout,rules,cand,rank):
    return {'rank':rank,'selected':rank==0,
            'replacements':layout.replacements(cand['positions']),
            'rows':cand['rows'],
            'anchors':sorted(cand['anchor_set']),
            'views':{profile['name']:cand['views'][profile['name']] for profile in rules['profiles']}}

def _store_text_clone(c,cid,tenant,src,contract,layout,rules,candidates,outputs,digest):
    '''Persist the selected text release and every viable alternative.

    The selection is bound to the source version, the exact frozen rules and
    the real rewritten rows.  A later deliver never re-picks a candidate.
    '''
    rules_hash=hashlib.sha256(json.dumps(rules,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    # `candidates` arrives with the requester's selection first; preserve that
    # order rather than re-deriving a default here.
    c.execute('INSERT INTO clones VALUES(?,?,?,?,?,?,?,?)',
              (cid,tenant,src['id'],src['version'],contract['id'],contract['version'],'ready',digest))
    for row_id,data in outputs:
        c.execute('INSERT INTO clone_rows VALUES(?,?,?)',(cid,row_id,json.dumps(data,sort_keys=True)))
    anchor_profile={anchor['id']:anchor['profile'] for anchor in rules['anchors']}
    for rank,cand in enumerate(candidates):
        cur=c.execute('INSERT INTO clone_candidates(clone_id,rank,selected,rules_hash,profiles,rows,replacements) VALUES(?,?,?,?,?,?,?)',
                      (cid,rank,1 if rank==0 else 0,rules_hash,
                       json.dumps({profile['name']:cand['views'][profile['name']] for profile in rules['profiles']},sort_keys=True),
                       json.dumps(cand['rows'],sort_keys=True),
                       json.dumps(layout.replacements(cand['positions']),sort_keys=True)))
        candidate_id=cur.lastrowid
        for anchor_id in sorted(cand['anchor_set']):
            c.execute('INSERT INTO candidate_anchors VALUES(?,?,?)',(candidate_id,anchor_profile[anchor_id],anchor_id))
    return rules_hash,candidates

def _text_delivery(c,p,src,contract,fields,rows,rules):
    if not p.get('id') or not p.get('tenant'):
        return {'status':'rejected','reason':'unauthorized_or_missing'}
    # Re-freeze the contract rules against the rows actually released and the
    # source version being cloned; a contract that no longer matches is drift.
    try:
        canonical=freeze_text_contract(rules,src,rows,fields)
    except TextContractError:
        return {'status':'rejected','reason':'version_drift'}
    if canonical!=rules:
        return {'status':'rejected','reason':'version_drift'}
    layout=_Layout(rows,rules['field'],rules['allowed_positions'])
    candidates=_enumerate(layout,rules)
    if not candidates:
        return {'status':'rejected','reason':'no_safe_release'}
    # Every surviving candidate is a real output; the requester may name which
    # one to hand out.  Without a choice the deterministic order stands.
    ordered=sorted(candidates,key=lambda cand:(sorted(cand['anchor_set']),cand['positions']))
    selected=ordered[0]
    choice=p.get('select_candidate')
    if choice is not None:
        matches=[cand for cand in ordered
                 if layout.replacements(cand['positions'])==choice.get('replacements')
                 and sorted(cand['anchor_set'])==sorted(choice.get('anchors',[]))]
        if not matches:
            return {'status':'rejected','reason':'unknown_candidate'}
        selected=matches[0]
        ordered=[selected]+[cand for cand in ordered if cand is not selected]
    text_field=rules['field']
    try:
        outputs=[]
        selected_rows=layout.masked_rows(selected['positions'])
        for row in rows:
            data=json.loads(row['data']);data[text_field]=selected_rows[row['row_id']]
            outputs.append((row['row_id'],transformed(data,fields,p['tenant'])))
    except ValueError:
        return {'status':'rejected','reason':'unclassified_fields'}
    if p.get('simulate_interrupt_after_row') in {row_id for row_id,_ in outputs}:
        raise RuntimeError('interrupted clone before commit')
    digest=hashlib.sha256(json.dumps(outputs,sort_keys=True).encode()).hexdigest()
    rules_hash,ordered=_store_text_clone(c,p['id'],p['tenant'],src,contract,layout,rules,ordered,outputs,digest)
    record(c,p['id'],'clone','ready',{'digest':digest,'source_version':src['version'],
                                      'contract_version':contract['version'],'rules_hash':rules_hash,
                                      'selected_rank':0,'candidates':len(ordered)})
    return {'status':'ready','digest':digest,'rows':len(outputs),
            'source_version':src['version'],'contract_version':contract['version'],
            'rules_hash':rules_hash,
            'selected':_candidate_public(layout,rules,ordered[0],0),
            'candidates':[_candidate_public(layout,rules,cand,rank) for rank,cand in enumerate(ordered)]}

def build(c,p):
    src=one(c,'SELECT * FROM sources WHERE id=?',(p['source_id'],))
    contract=one(c,'SELECT * FROM contracts WHERE id=?',(p['contract_id'],))
    if not src or src['state']!='sealed' or not contract or contract['state']!='active' or contract['source_id']!=p['source_id'] or contract['tenant']!=p['tenant']:
        return {'status':'rejected','reason':'unauthorized_or_missing'}
    if src['version']!=p['source_version'] or contract['version']!=p['contract_version']:
        return {'status':'rejected','reason':'version_drift'}
    fields=json.loads(contract['fields'])
    rows=many(c,'SELECT * FROM source_rows WHERE source_id=? AND version=? ORDER BY row_id',(p['source_id'],src['version']))
    labels={x['field']:x['label'] for x in many(c,'SELECT field,label FROM source_labels WHERE source_id=? AND version=?',(p['source_id'],src['version']))}
    raw=[{'id':r['row_id'],'data':json.loads(r['data'])} for r in rows]
    seal=hashlib.sha256(json.dumps({'rows':raw,'labels':labels},sort_keys=True,separators=(',',':')).encode()).hexdigest()
    if seal!=src['sealed_hash']:
        return {'status':'rejected','reason':'source_seal_mismatch'}
    if contract.get('text') is not None:
        return _text_delivery(c,p,src,contract,fields,rows,json.loads(contract['text']))
    try:outputs=[(r['row_id'],transformed(json.loads(r['data']),fields,p['tenant'])) for r in rows]
    except ValueError:return {'status':'rejected','reason':'unclassified_fields'}
    digest=hashlib.sha256(json.dumps(outputs,sort_keys=True).encode()).hexdigest()
    c.execute('INSERT INTO clones VALUES(?,?,?,?,?,?,?,?)',
              (p['id'],p['tenant'],p['source_id'],src['version'],contract['id'],contract['version'],'ready',digest))
    for row_id,data in outputs:
        c.execute('INSERT INTO clone_rows VALUES(?,?,?)',(p['id'],row_id,json.dumps(data,sort_keys=True)))
        if p.get('simulate_interrupt_after_row')==row_id:
            raise RuntimeError('interrupted clone before commit')
    record(c,p['id'],'clone','ready',{'digest':digest,'source_version':src['version'],'contract_version':contract['version']})
    return {'status':'ready','digest':digest,'rows':len(outputs)}

def _selected_replacements(c,clone_id):
    chosen=one(c,'SELECT replacements FROM clone_candidates WHERE clone_id=? AND selected=1 ORDER BY rank LIMIT 1',(clone_id,))
    return json.loads(chosen['replacements']) if chosen else None

def receive(c,p):
    clone=one(c,'SELECT * FROM clones WHERE id=?',(p['clone_id'],))
    if not clone or clone['state']!='ready' or clone['tenant']!=p['tenant'] or clone['digest']!=p['digest']:
        return {'status':'rejected','reason':'clone_or_digest_mismatch'}
    contract=one(c,'SELECT * FROM contracts WHERE id=?',(clone['contract_id'],))
    if not contract or contract['version']!=clone['contract_version']:
        return {'status':'rejected','reason':'clone_or_digest_mismatch'}
    if contract.get('text') is not None:
        # The selection is bound to the source version, the frozen rules and
        # the real stored rows; rebuild and verify before handing anything out.
        rows=many(c,'SELECT * FROM clone_rows WHERE clone_id=? ORDER BY row_id',(p['clone_id'],))
        rules=json.loads(contract['text']);field=rules['field']
        stored=[(row['row_id'],json.loads(row['data'])) for row in rows]
        digest=hashlib.sha256(json.dumps(stored,sort_keys=True).encode()).hexdigest()
        if digest!=clone['digest'] or clone['source_version']!=rules['source_version']:
            return {'status':'rejected','reason':'clone_or_digest_mismatch'}
    c.execute('INSERT INTO receipts VALUES(?,?,?,?,?)',(p['id'],p['clone_id'],p['tenant'],p['digest'],'delivered'))
    if contract.get('text') is not None:
        # The tenant receives only the selected real output, rebuilt from the
        # persisted clone rows and the frozen contract.  The candidate pool and
        # the forbidden-word list are never handed out.
        joined='\n'.join(data[field] for _,data in stored)
        profiles={profile['name']:interpret(joined,profile['steps']) for profile in rules['profiles']}
        for name,text in profiles.items():
            c.execute('INSERT INTO receipt_views VALUES(?,?,?)',(p['id'],name,text))
        return {'status':'delivered','clone_id':p['clone_id'],'text':joined,
                'profiles':profiles,'source_version':clone['source_version'],
                'contract_version':clone['contract_version'],
                'replacements':_selected_replacements(c,p['clone_id'])}
    return {'status':'delivered','clone_id':p['clone_id']}
