"""Finite legacy identifier domains and explicit, immutable tenant mappings."""
import json
from .store import one,many

def schema(c):
    c.executescript("""
    CREATE TABLE IF NOT EXISTS clone_catalogs(clone_id TEXT NOT NULL, field TEXT NOT NULL, catalog TEXT NOT NULL, PRIMARY KEY(clone_id,field));
    CREATE TABLE IF NOT EXISTS token_catalogs(id TEXT PRIMARY KEY, tenant TEXT NOT NULL, field TEXT NOT NULL, declaration TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS token_domains(catalog TEXT NOT NULL, entity TEXT NOT NULL, options TEXT NOT NULL, PRIMARY KEY(catalog,entity));
    CREATE TABLE IF NOT EXISTS token_assignments(catalog TEXT NOT NULL, entity TEXT NOT NULL, token TEXT NOT NULL, PRIMARY KEY(catalog,entity), UNIQUE(catalog,token));
    """)

def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False)

def declare(c,p):
    schema(c)
    if not p.get('tenant') or not p.get('field') or not p.get('domains'):raise ValueError('empty catalog')
    seen=set()
    for d in p['domains']:
        key=canonical(d['entity'])
        if key in seen or not d.get('tokens') or len(set(d['tokens']))!=len(d['tokens']):raise ValueError('invalid entity domain')
        if any(not isinstance(t,str) or not t for t in d['tokens']):raise ValueError('tokens must be nonempty strings')
        seen.add(key)
    spec=canonical({k:p[k] for k in ['tenant','field','domains']})
    old=one(c,'SELECT * FROM token_catalogs WHERE id=?',(p['id'],))
    if old:
        if old['declaration']!=spec:raise ValueError('catalog identity changed')
        return {'status':'declared','catalog':p['id']}
    c.execute('INSERT INTO token_catalogs VALUES(?,?,?,?)',(p['id'],p['tenant'],p['field'],spec))
    for d in p['domains']:c.execute('INSERT INTO token_domains VALUES(?,?,?)',(p['id'],canonical(d['entity']),canonical(d['tokens'])))
    return {'status':'declared','catalog':p['id']}

def assign(c,p):
    schema(c)
    cat=one(c,'SELECT * FROM token_catalogs WHERE id=?',(p['catalog'],))
    if not cat or cat['tenant']!=p['tenant']:raise ValueError('catalog owner mismatch')
    # Callers choose concrete assignments; this operation does not plan them.
    pending={}
    for a in p['assignments']:
        entity=canonical(a['entity']);token=a['token']
        domain=one(c,'SELECT options FROM token_domains WHERE catalog=? AND entity=?',(p['catalog'],entity))
        if not domain or token not in json.loads(domain['options']):raise ValueError('token outside domain')
        if entity in pending and pending[entity]!=token:raise ValueError('duplicate conflicting assignment')
        old=one(c,'SELECT token FROM token_assignments WHERE catalog=? AND entity=?',(p['catalog'],entity))
        if old and old['token']!=token:raise ValueError('immutable token assignment')
        other=one(c,'SELECT entity FROM token_assignments WHERE catalog=? AND token=?',(p['catalog'],token))
        if other and other['entity']!=entity:raise ValueError('token collision')
        pending[entity]=token
    if len(set(pending.values()))!=len(pending):raise ValueError('token collision in batch')
    for entity,token in pending.items():c.execute('INSERT OR IGNORE INTO token_assignments VALUES(?,?,?)',(p['catalog'],entity,token))
    return {'status':'assigned','count':len(pending)}

def encode(c,catalog,tenant,field,value):
    schema(c)
    cat=one(c,'SELECT * FROM token_catalogs WHERE id=?',(catalog,))
    if not cat or (cat['tenant'],cat['field'])!=(tenant,field):raise ValueError('catalog scope mismatch')
    row=one(c,'SELECT token FROM token_assignments WHERE catalog=? AND entity=?',(catalog,canonical(value)))
    if not row:raise ValueError('unassigned catalog entity')
    return row['token']

def inspect(c,p):
    schema(c)
    cat=one(c,'SELECT * FROM token_catalogs WHERE id=?',(p['catalog'],))
    if not cat or cat['tenant']!=p['tenant']:raise ValueError('catalog owner mismatch')
    return {'catalog':p['catalog'],'assignments':[{'entity':json.loads(x['entity']),'token':x['token']} for x in many(c,'SELECT entity,token FROM token_assignments WHERE catalog=? ORDER BY entity',(p['catalog'],))]}
