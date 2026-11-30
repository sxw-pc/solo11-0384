import hashlib,json
from .store import one,record

def seal(c,p):
    old=one(c,'SELECT * FROM sources WHERE id=?',(p['id'],))
    if old and p['version']<=old['version']:return {'status':'rejected','reason':'stale_source_version'}
    if not p['rows'] or len({r['id'] for r in p['rows']})!=len(p['rows']):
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
