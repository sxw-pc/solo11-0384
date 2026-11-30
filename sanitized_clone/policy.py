import json
from .store import one,many,record

ALLOWED={'drop','mask','keep','stable_token'}

# --- frozen text-release contract -------------------------------------------
#
# A text contract protects what the tenant can eventually read, not what a
# per-field regex happens to see.  The rules are deliberately small and
# closed: only the three interpretation steps below, composed at most three
# times, are understood.
TEXT_STEPS=('percent','entity','fold')
MAX_TEXT_STEPS=3
MAX_TEXT_ROWS=3
MAX_TEXT_CHARS=80
MAX_TEXT_POSITIONS=10
MAX_TEXT_FORBIDDEN=4
MAX_TEXT_PROFILES=6
MAX_TEXT_ANCHORS=3
ANCHOR_KINDS={'starts-with','ends-with','contains'}

PROFILE_ALIASES={
    'identity':[],
    'percent':['percent'],
    'entity':['entity'],
    'fold':['fold'],
    'percent_fold':['percent','fold'],
    'fold_percent':['fold','percent'],
    'entity_fold':['entity','fold'],
    'fold_entity':['fold','entity'],
    'percent_entity':['percent','entity'],
    'entity_percent':['entity','percent'],
    'percent_entity_fold':['percent','entity','fold'],
    'entity_percent_fold':['entity','percent','fold'],
    'percent_fold_entity':['percent','fold','entity'],
    'entity_fold_percent':['entity','fold','percent'],
    'fold_percent_entity':['fold','percent','entity'],
    'fold_entity_percent':['fold','entity','percent'],
}

class TextContractError(ValueError):
    pass

def _is_digits(value):
    return isinstance(value,str) and bool(value) and all('0'<=ch<='9' for ch in value)

def normalize_profile(item):
    '''Normalise one receiver interpretation profile.

    A profile is an ordered list of at most three steps.  Steps are executed
    left-to-right and may repeat; they are never reordered or commuted.
    '''
    if isinstance(item,str):
        if item not in PROFILE_ALIASES:
            raise TextContractError('unknown_profile')
        steps=list(PROFILE_ALIASES[item]);name=item
    elif isinstance(item,(list,tuple)):
        steps=list(item);name=None
    elif isinstance(item,dict):
        steps=item.get('steps');name=item.get('name')
        if not isinstance(steps,(list,tuple)):
            raise TextContractError('profile_steps_missing')
        steps=list(steps)
        if name is not None and (not isinstance(name,str) or not name):
            raise TextContractError('invalid_profile_name')
    else:
        raise TextContractError('invalid_profile')
    if len(steps)>MAX_TEXT_STEPS:
        raise TextContractError('too_many_steps')
    for step in steps:
        if step not in TEXT_STEPS:
            raise TextContractError('unknown_step')
    if name is None:
        name='identity' if not steps else '_'.join(steps)
    # 'identity' is reserved for the untouched concatenation, which is always
    # checked; it may never be repurposed to hide that view.
    if name=='identity' and steps:
        raise TextContractError('reserved_profile_name')
    return {'name':name,'steps':steps}

def freeze_text_contract(raw,src,rows,fields):
    '''Validate and canonicalise the text portion of a tenant contract.

    Returns a JSON-safe frozen rule set.  Everything that affects a release
    is included here so the release can later be bound to the exact rules.
    '''
    if not isinstance(raw,dict):
        raise TextContractError('text_contract_missing')
    field=raw.get('field')
    if not isinstance(field,str) or not field:
        raise TextContractError('invalid_text_field')
    if fields.get(field)!='keep':
        raise TextContractError('text_field_must_be_kept')
    source_version=raw.get('source_version')
    if not isinstance(source_version,int) or isinstance(source_version,bool) or source_version!=src['version']:
        raise TextContractError('text_source_version_mismatch')
    if len(rows)>MAX_TEXT_ROWS:
        raise TextContractError('too_many_text_rows')
    texts={};total=0
    for row in rows:
        data=json.loads(row['data'])
        value=data.get(field)
        if not isinstance(value,str):
            raise TextContractError('text_field_not_text')
        if not value.isascii():
            raise TextContractError('text_field_not_ascii')
        texts[row['row_id']]=value;total+=len(value)
    if total>MAX_TEXT_CHARS:
        raise TextContractError('text_too_long')

    forbidden=raw.get('forbidden')
    if not isinstance(forbidden,list) or not forbidden or len(forbidden)>MAX_TEXT_FORBIDDEN:
        raise TextContractError('invalid_forbidden_words')
    seen=set()
    for word in forbidden:
        if not _is_digits(word) or word in seen:
            raise TextContractError('invalid_forbidden_words')
        seen.add(word)

    positions=raw.get('allowed_positions')
    if not isinstance(positions,list) or len(positions)>MAX_TEXT_POSITIONS:
        raise TextContractError('invalid_allowed_positions')
    normalised_positions=[];seen_positions=set()
    for pos in positions:
        if not isinstance(pos,dict):
            raise TextContractError('invalid_allowed_positions')
        row_id=pos.get('row_id');index=pos.get('index')
        if not isinstance(row_id,str) or row_id not in texts:
            raise TextContractError('unknown_position_row')
        if not isinstance(index,int) or isinstance(index,bool) or index<0 or index>=len(texts[row_id]):
            raise TextContractError('position_out_of_range')
        if (row_id,index) in seen_positions:
            raise TextContractError('duplicate_position')
        seen_positions.add((row_id,index))
        normalised_positions.append({'row_id':row_id,'index':index})
    normalised_positions.sort(key=lambda x:(x['row_id'],x['index']))

    raw_profiles=raw.get('profiles',[])
    if not isinstance(raw_profiles,list):
        raise TextContractError('invalid_profiles')
    profiles=[];names=set()
    for item in raw_profiles:
        profile=normalize_profile(item)
        if profile['name'] in names:
            raise TextContractError('duplicate_profile')
        names.add(profile['name']);profiles.append(profile)
    # The untouched concatenation is always a receiver view, even when the
    # contract does not list it explicitly.
    if 'identity' not in names:
        profiles.insert(0,{'name':'identity','steps':[]});names.add('identity')
    if len(profiles)>MAX_TEXT_PROFILES:
        raise TextContractError('too_many_profiles')

    raw_anchors=raw.get('anchors',[])
    if not isinstance(raw_anchors,list) or len(raw_anchors)>MAX_TEXT_ANCHORS:
        raise TextContractError('invalid_anchors')
    anchors=[];anchor_ids=set()
    for anchor in raw_anchors:
        if not isinstance(anchor,dict):
            raise TextContractError('invalid_anchors')
        anchor_id=anchor.get('id');profile=anchor.get('profile')
        kind=anchor.get('kind');literal=anchor.get('literal')
        if not isinstance(anchor_id,str) or not anchor_id or anchor_id in anchor_ids:
            raise TextContractError('invalid_anchor_id')
        if profile not in names:
            raise TextContractError('unknown_anchor_profile')
        if kind not in ANCHOR_KINDS:
            raise TextContractError('invalid_anchor_kind')
        if not isinstance(literal,str) or not literal or not literal.isascii():
            raise TextContractError('invalid_anchor_literal')
        anchor_ids.add(anchor_id)
        anchors.append({'id':anchor_id,'profile':profile,'kind':kind,'literal':literal})

    return {'field':field,'source_version':source_version,
            'allowed_positions':normalised_positions,'forbidden':list(forbidden),
            'profiles':profiles,'anchors':anchors}

def authorize(c,p):
    src=one(c,'SELECT * FROM sources WHERE id=?',(p['source_id'],))
    if not src or src['state']!='sealed':return {'status':'rejected','reason':'source_not_sealed'}
    if not p.get('tenant') or not p.get('fields') or any(x not in ALLOWED for x in p['fields'].values()):
        return {'status':'rejected','reason':'invalid_contract'}
    labels={x['field']:x['label'] for x in many(c,'SELECT field,label FROM source_labels WHERE source_id=? AND version=?',(p['source_id'],src['version']))}
    if any(p['fields'].get(field)=='keep' and label in ('sensitive','restricted') for field,label in labels.items()):
        return {'status':'rejected','reason':'sensitive_field_kept'}
    frozen_text=None
    if p.get('text') is not None:
        rows=many(c,'SELECT * FROM source_rows WHERE source_id=? AND version=? ORDER BY row_id',(p['source_id'],src['version']))
        try:
            frozen_text=freeze_text_contract(p['text'],src,rows,p['fields'])
        except TextContractError as exc:
            return {'status':'rejected','reason':'invalid_text_contract','detail':str(exc)}
    old=one(c,'SELECT * FROM contracts WHERE id=?',(p['id'],))
    if old and p['version']<=old['version']:return {'status':'rejected','reason':'stale_contract'}
    c.execute('INSERT INTO contracts(id,tenant,source_id,version,fields,state,text) VALUES(?,?,?,?,?,?,?) '
              'ON CONFLICT(id) DO UPDATE SET tenant=excluded.tenant,source_id=excluded.source_id,version=excluded.version,fields=excluded.fields,state=excluded.state,text=excluded.text',
              (p['id'],p['tenant'],p['source_id'],p['version'],json.dumps(p['fields'],sort_keys=True),'active',
               json.dumps(frozen_text,sort_keys=True) if frozen_text is not None else None))
    quarantined=0
    if old:
        # Only unreleased clones are isolated.  Text a tenant already received
        # stays received: a new rule cannot pretend an earlier disclosure was
        # never made, and its receipt and data must survive.
        quarantined=c.execute('UPDATE clones SET state="quarantined" WHERE contract_id=? AND contract_version<? AND state="ready" '
                              'AND id NOT IN (SELECT clone_id FROM receipts WHERE state="delivered")',
                              (p['id'],p['version'])).rowcount
    record(c,p['id'],'contract','active',{'tenant':p['tenant'],'source':p['source_id'],'version':p['version'],
                                          'quarantined':quarantined,'text':frozen_text is not None})
    return {'status':'active','version':p['version'],'quarantined_clones':quarantined}

def revoke(c,p):
    contract=one(c,'SELECT * FROM contracts WHERE id=?',(p['id'],))
    if not contract:return {'status':'rejected','reason':'unknown_contract'}
    if p['version']<=contract['version']:return {'status':'rejected','reason':'stale_revoke'}
    c.execute('UPDATE contracts SET state="revoked",version=? WHERE id=?',(p['version'],p['id']))
    count=c.execute('UPDATE clones SET state="quarantined" WHERE contract_id=? AND state="ready"',(p['id'],)).rowcount
    record(c,p['id'],'revoke','revoked',{'quarantined_clones':count})
    return {'status':'revoked','quarantined_clones':count}
