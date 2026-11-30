import hashlib,json
from .store import one,many,record
from .catalog import encode

def transformed(data,fields,tenant,connection=None):
    if set(data)-set(fields):raise ValueError('unclassified_fields')
    out={}
    for field,value in data.items():
        action=fields[field]
        if isinstance(action,dict):
            if connection is None:raise ValueError('catalog requires database')
            out[field]=encode(connection,action['catalog'],tenant,field,value)
            continue
        if action=='drop':continue
        if action=='mask':out[field]='***'
        elif action=='stable_token':out[field]=hashlib.sha256(f'{tenant}|{field}|{value}'.encode()).hexdigest()[:16]
        else:out[field]=value
    return out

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
    try:outputs=[(r['row_id'],transformed(json.loads(r['data']),fields,p['tenant'],c)) for r in rows]
    except ValueError:return {'status':'rejected','reason':'unclassified_fields'}
    digest=hashlib.sha256(json.dumps(outputs,sort_keys=True).encode()).hexdigest()
    c.execute('INSERT INTO clones VALUES(?,?,?,?,?,?,?,?)',
              (p['id'],p['tenant'],p['source_id'],src['version'],contract['id'],contract['version'],'ready',digest))
    for field,action in fields.items():
        if isinstance(action,dict):c.execute('INSERT INTO clone_catalogs VALUES(?,?,?)',(p['id'],field,action['catalog']))
    for row_id,data in outputs:
        c.execute('INSERT INTO clone_rows VALUES(?,?,?)',(p['id'],row_id,json.dumps(data,sort_keys=True)))
        if p.get('simulate_interrupt_after_row')==row_id:
            raise RuntimeError('interrupted clone before commit')
    record(c,p['id'],'clone','ready',{'digest':digest,'source_version':src['version'],'contract_version':contract['version']})
    return {'status':'ready','digest':digest,'rows':len(outputs)}

def receive(c,p):
    clone=one(c,'SELECT * FROM clones WHERE id=?',(p['clone_id'],))
    if not clone or clone['state']!='ready' or clone['tenant']!=p['tenant'] or clone['digest']!=p['digest']:
        return {'status':'rejected','reason':'clone_or_digest_mismatch'}
    c.execute('INSERT INTO receipts VALUES(?,?,?,?,?)',(p['id'],p['clone_id'],p['tenant'],p['digest'],'delivered'))
    return {'status':'delivered','clone_id':p['clone_id']}
