"""Single approved person-count queries over a sealed source version."""
import json,hashlib
from .store import one,many
from .privacy import schema,canonical,geometric,spend

def population(c,pool,version):
    src=one(c,'SELECT * FROM sources WHERE id=?',(pool['source_id'],))
    if not src or src['state']!='sealed' or src['version']!=version:raise ValueError('not current sealed population')
    rows=many(c,'SELECT * FROM source_rows WHERE source_id=? AND version=? ORDER BY row_id',(pool['source_id'],version))
    labels={x['field']:x['label'] for x in many(c,'SELECT field,label FROM source_labels WHERE source_id=? AND version=?',(pool['source_id'],version))}
    raw=[{'id':x['row_id'],'data':json.loads(x['data'])} for x in rows]
    digest=hashlib.sha256(json.dumps({'rows':raw,'labels':labels},sort_keys=True,separators=(',',':')).encode()).hexdigest()
    if digest!=src['sealed_hash']:raise ValueError('source seal mismatch')
    people={}
    for row in raw:
        data=row['data']
        if pool['person_field'] not in data:raise ValueError('person identifier missing')
        people.setdefault(canonical(data[pool['person_field']]),[]).append(data)
    return src,people

def release(c,p):
    schema(c)
    pool=one(c,'SELECT * FROM private_pools WHERE id=?',(p['pool'],))
    if not pool or pool['tenant']!=p['tenant']:raise ValueError('privacy scope mismatch')
    spec=json.loads(pool['specification']);predicate=None
    if p['query']!='total':
        predicate=next((x for x in spec['predicates'] if x['id']==p['query']),None)
        if predicate is None:raise ValueError('unapproved private query')
    binding=canonical({k:p[k] for k in ['pool','tenant','source_version','query']})
    old=one(c,'SELECT * FROM private_answers WHERE id=?',(p['release_id'],))
    if old:
        if old['binding']!=binding:raise ValueError('release identity changed')
        return json.loads(old['result'])
    src,people=population(c,pool,p['source_version'])
    count=len(people) if predicate is None else sum(any(predicate['field'] in row and canonical(row[predicate['field']])==canonical(predicate['value']) for row in rows) for rows in people.values())
    used=spend(c,p['pool']);noisy=count+geometric()
    result={'release_id':p['release_id'],'pool':p['pool'],'source_version':p['source_version'],'query':p['query'],'noisy_count':noisy,'used_units':used}
    c.execute('INSERT INTO private_answers VALUES(?,?,?,?)',(p['release_id'],p['pool'],binding,canonical(result)))
    return result

def inspect(c,p):
    schema(c)
    pool=one(c,'SELECT * FROM private_pools WHERE id=?',(p['pool'],))
    if not pool or pool['tenant']!=p['tenant']:raise ValueError('privacy scope mismatch')
    return {'pool':p['pool'],'units':pool['units'],'used':pool['used']}
