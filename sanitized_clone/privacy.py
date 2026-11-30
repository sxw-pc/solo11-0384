"""Integer privacy units and exact two-sided geometric sampling."""
import json,secrets
from .store import one

def schema(c):
    c.executescript("""
    CREATE TABLE IF NOT EXISTS private_pools(id TEXT PRIMARY KEY, tenant TEXT NOT NULL, source_id TEXT NOT NULL, person_field TEXT NOT NULL, units INTEGER NOT NULL, used INTEGER NOT NULL, specification TEXT NOT NULL, UNIQUE(tenant,source_id));
    CREATE TABLE IF NOT EXISTS private_answers(id TEXT PRIMARY KEY, pool TEXT NOT NULL, binding TEXT NOT NULL, result TEXT NOT NULL);
    """)

def canonical(value):return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False)

def declare(c,p):
    schema(c)
    if type(p['units']) is not int or p['units']<1 or not p['predicates']:raise ValueError('invalid privacy specification')
    if len({x['id'] for x in p['predicates']})!=len(p['predicates']) or any(x['id']=='total' for x in p['predicates']):raise ValueError('query IDs must be distinct')
    spec=canonical({k:p[k] for k in ['tenant','source_id','person_field','units','predicates']})
    old=one(c,'SELECT * FROM private_pools WHERE id=?',(p['id'],))
    if old:
        if old['specification']!=spec:raise ValueError('privacy pool identity changed')
        return {'status':'declared','pool':p['id']}
    if one(c,'SELECT id FROM private_pools WHERE tenant=? AND source_id=?',(p['tenant'],p['source_id'])):raise ValueError('privacy population already has a pool')
    c.execute('INSERT INTO private_pools VALUES(?,?,?,?,?,?,?)',(p['id'],p['tenant'],p['source_id'],p['person_field'],p['units'],0,spec))
    return {'status':'declared','pool':p['id']}

def geometric(bit=None):
    # Difference of two independent Geom(1/2) variables: P(z)=2**(-abs(z))/3.
    bit=bit or (lambda:secrets.randbits(1))
    values=[]
    for _ in range(2):
        n=0
        while bit():n+=1
        values.append(n)
    return values[0]-values[1]

def spend(c,pool):
    changed=c.execute('UPDATE private_pools SET used=used+1 WHERE id=? AND used<units',(pool,)).rowcount
    if changed!=1:raise ValueError('privacy budget exhausted')
    return one(c,'SELECT used FROM private_pools WHERE id=?',(pool,))['used']
