import hashlib,json
from .store import one,record

def seal(c,p):
    old=one(c,'SELECT * FROM sources WHERE id=?',(p['id'],))
    if old and p['version']<=old['version']:return {'status':'rejected','reason':'stale_source_version'}
    if (not p['rows'] and not p.get('private_statistics')) or len({r['id'] for r in p['rows']})!=len(p['rows']):
        return {'status':'rejected','reason':'empty_or_duplicate_rows'}
    labels=p.get('labels',{})
    if any(label not in ('public','sensitive','restricted') for label in labels.values()):
        return {'status':'rejected','reason':'unknown_label'}
    raw=json.dumps({'rows':p['rows'],'labels':labels},sort_keys=True,separators=(',',':')).encode()
    digest=hashlib.sha256(raw).hexdigest()
    c.execute('INSERT INTO sources VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET version=excluded.version,sealed_hash=excluded.sealed_hash,state=excluded.state',
              (p['id'],p['version'],digest,'sealed'))
    for r in p['rows']:
        c.execute('INSERT INTO source_rows VALUES(?,?,?,?)',(p['id'],p['version'],r['id'],json.dumps(r['data'],sort_keys=True)))
    for field,label in labels.items():
        c.execute('INSERT INTO source_labels VALUES(?,?,?,?)',(p['id'],p['version'],field,label))
    record(c,p['id'],'source','sealed',{'version':p['version'],'digest':digest})
    return {'status':'sealed','digest':digest,'rows':len(p['rows'])}

def retire(c,p):
    source=one(c,'SELECT * FROM sources WHERE id=?',(p['id'],))
    if not source:return {'status':'rejected','reason':'unknown_source'}
    if source['version']!=p['version']:
        return {'status':'rejected','reason':'stale_source_version'}
    blockers=[r['id'] for r in c.execute('SELECT id FROM clones WHERE source_id=? AND state="ready" ORDER BY id',(p['id'],))]
    delivered=[r['id'] for r in c.execute('SELECT r.id FROM receipts r JOIN clones c ON c.id=r.clone_id WHERE c.source_id=? AND r.state="delivered" ORDER BY r.id',(p['id'],))]
    if blockers or delivered:
        result={'status':'blocked','active_clones':blockers,'delivered_receipts':delivered}
    else:
        c.execute('UPDATE sources SET state="retired" WHERE id=?',(p['id'],))
        result={'status':'retired','active_clones':[],'delivered_receipts':[]}
    record(c,p['id'],'retire',result['status'],result)
    return result
