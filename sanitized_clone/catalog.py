"""Finite legacy identifier domains and explicit, immutable tenant mappings."""
import hashlib,json
from .store import one,many,record

MAX_ENTITIES=6
MAX_TOKENS=6
MAX_CANDIDATES=4

def schema(c):
    c.executescript("""
    CREATE TABLE IF NOT EXISTS clone_catalogs(clone_id TEXT NOT NULL, field TEXT NOT NULL, catalog TEXT NOT NULL, PRIMARY KEY(clone_id,field));
    CREATE TABLE IF NOT EXISTS token_catalogs(id TEXT PRIMARY KEY, tenant TEXT NOT NULL, field TEXT NOT NULL, declaration TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS token_domains(catalog TEXT NOT NULL, entity TEXT NOT NULL, options TEXT NOT NULL, PRIMARY KEY(catalog,entity));
    CREATE TABLE IF NOT EXISTS token_assignments(catalog TEXT NOT NULL, entity TEXT NOT NULL, token TEXT NOT NULL, PRIMARY KEY(catalog,entity), UNIQUE(catalog,token));
    CREATE TABLE IF NOT EXISTS catalog_plans(id TEXT PRIMARY KEY, catalog TEXT NOT NULL, tenant TEXT NOT NULL, basis TEXT NOT NULL, document TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS catalog_commitments(plan_id TEXT PRIMARY KEY, catalog TEXT NOT NULL, tenant TEXT NOT NULL, basis TEXT NOT NULL, document TEXT NOT NULL);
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

def _load_state(c,p):
    schema(c)
    cat=one(c,'SELECT * FROM token_catalogs WHERE id=?',(p['catalog'],))
    if not cat or cat['tenant']!=p['tenant']:raise ValueError('catalog owner mismatch')
    domains={r['entity']:json.loads(r['options']) for r in many(c,'SELECT entity,options FROM token_domains WHERE catalog=?',(p['catalog'],))}
    prior={r['entity']:r['token'] for r in many(c,'SELECT entity,token FROM token_assignments WHERE catalog=?',(p['catalog'],))}
    return cat,domains,prior

def _basis(cat,domains,prior):
    material={'tenant':cat['tenant'],'field':cat['field'],'declaration':cat['declaration'],
              'domains':{e:domains[e] for e in sorted(domains)},
              'assignments':{e:prior[e] for e in sorted(prior)}}
    return hashlib.sha256(canonical(material).encode()).hexdigest()

def _enum_matching(entity_keys,domains,fixed):
    """All injective token choices for entity_keys consistent with fixed mapping."""
    results=[]
    def recurse(i,used,chosen):
        if i==len(entity_keys):
            results.append(dict(chosen));return
        key=entity_keys[i]
        for token in domains[key]:
            if token in used:continue
            if key in fixed:
                if fixed[key]!=token:continue
            elif token in fixed.values():continue
            chosen[key]=token;used.add(token)
            recurse(i+1,used,chosen)
            used.remove(token);del chosen[key]
    recurse(0,set(),{})
    return results

def plan(c,p):
    """Read-only first-allocation planner.

    For each feasible injective assignment of the currently unmapped entities it
    determines which mutually exclusive next batches still admit a complete
    extension that never moves an existing mapping, and returns only the
    maximal (Pareto-undominated) choices together with extension witnesses.
    """
    schema(c)
    cat,domains,prior=_load_state(c,p)
    if not p.get('entities') or not p.get('candidates'):raise ValueError('plan requires entities and candidates')
    if len(p['entities'])>MAX_ENTITIES or len(p['candidates'])>MAX_CANDIDATES:raise ValueError('plan size limit exceeded')
    current=[canonical(e) for e in p['entities']]
    if len(set(current))!=len(current):raise ValueError('duplicate current entity')
    if any(k not in domains for k in current):raise ValueError('token outside domain')
    if any(k in prior for k in current):raise ValueError('entity already mapped; replanning cannot move commitments')
    cand=[]
    universe=set()
    all_keys=set(current)|set(prior)
    for item in p['candidates']:
        cid=item.get('id');adds=item.get('adds',[])
        if not cid or not adds:raise ValueError('invalid candidate batch')
        add_keys=[]
        for e in adds:
            key=canonical(e)
            if key not in domains:raise ValueError('token outside domain')
            if key in prior or key in current:raise ValueError('candidate entity must be newly added in its batch')
            add_keys.append(key)
        if len(set(add_keys))!=len(add_keys):raise ValueError('duplicate candidate entity')
        cand.append((cid,add_keys))
        all_keys.update(add_keys)
        for key in add_keys:universe.update(domains[key])
    if len({cid for cid,_ in cand})!=len(cand):raise ValueError('duplicate candidate id')
    if len(all_keys)>MAX_ENTITIES:raise ValueError('plan size limit exceeded')
    for key in current:universe.update(domains[key])
    universe.update(prior.values())
    if len(universe)>MAX_TOKENS:raise ValueError('plan size limit exceeded')
    # Every feasible current assignment; existing immutable mappings stay fixed.
    feasible=_enum_matching(sorted(current),domains,prior)
    if not feasible:raise ValueError('no feasible current assignment')
    options=[]
    for chosen in feasible:
        base=dict(prior);base.update(chosen)
        honors=[];witnesses={}
        for cid,add_keys in cand:
            extensions=_enum_matching(sorted(add_keys),domains,base)
            if extensions:
                full=dict(base);full.update(extensions[0])
                honors.append(cid)
                witnesses[cid]=[{'entity':json.loads(k),'token':full[k]} for k in sorted(full)]
        options.append({'assignment':[{'entity':json.loads(k),'token':chosen[k]} for k in sorted(chosen)],
                        'honors':honors,'witnesses':witnesses})
    # Keep choices whose honor set no other choice strictly enlarges.
    maximal=[]
    for opt in options:
        h=set(opt['honors'])
        if not any(h!=set(other['honors']) and h < set(other['honors']) for other in options):
            maximal.append(opt)
    # Merge choices with identical honor sets (same guaranteed batches, different tokens).
    groups=[]
    for opt in maximal:
        for g in groups:
            if g['honors']==opt['honors']:
                g['members'].append({'assignment':opt['assignment'],'witnesses':opt['witnesses']});break
        else:
            groups.append({'honors':opt['honors'],'members':[{'assignment':opt['assignment'],'witnesses':opt['witnesses']}]})
    groups.sort(key=lambda g:(g['honors'],canonical(g['members'][0]['assignment'])))
    document={'catalog':p['catalog'],'tenant':p['tenant'],
              'current':[json.loads(k) for k in sorted(current)],
              'candidates':[{'id':cid,'adds':[json.loads(k) for k in add_keys]} for cid,add_keys in cand],
              'options':groups}
    basis=_basis(cat,domains,prior)
    old=one(c,'SELECT * FROM catalog_plans WHERE id=?',(p['id'],))
    if old:raise ValueError('plan id reused')
    c.execute('INSERT INTO catalog_plans VALUES(?,?,?,?,?)',(p['id'],p['catalog'],p['tenant'],basis,canonical(document)))
    record(c,p['id'],'catalog-plan','planned',{'catalog':p['catalog'],'options':len(groups),'basis':basis})
    return {'status':'planned','plan':p['id'],'basis':basis,'options':groups}

def commit(c,p):
    """Activate one planned current assignment as the activity commitment.

    Refuses if the catalog declaration or any existing mapping changed after
    planning, and writes nothing on failure.
    """
    schema(c)
    cat,domains,prior=_load_state(c,p)
    stored=one(c,'SELECT * FROM catalog_plans WHERE id=?',(p['plan'],))
    if not stored or stored['catalog']!=p['catalog'] or stored['tenant']!=p['tenant']:raise ValueError('unknown plan')
    document=json.loads(stored['document'])
    wanted={(canonical(a['entity']),a['token']) for a in p['assignments']}
    member=None;member_honors=None
    for opt in document['options']:
        for m in opt['members']:
            if {(canonical(a['entity']),a['token']) for a in m['assignment']}==wanted:
                member=m;member_honors=opt['honors'];break
        if member:break
    if not member:raise ValueError('selection is not a planned maximal assignment')
    if stored['basis']!=_basis(cat,domains,prior):raise ValueError('catalog state changed after planning; plan basis stale')
    existing=one(c,'SELECT * FROM catalog_commitments WHERE plan_id=?',(p['plan'],))
    if existing:
        if existing['document']==canonical(document) and existing['basis']==stored['basis']:
            return {'status':'committed','plan':p['plan'],'count':len(wanted)}
        raise ValueError('commitment conflict')
    chosen={canonical(a['entity']):a['token'] for a in p['assignments']}
    for key,token in chosen.items():
        if token not in domains.get(key,()):raise ValueError('token outside domain')
        if key in prior and prior[key]!=token:raise ValueError('immutable token assignment')
        other=one(c,'SELECT entity FROM token_assignments WHERE catalog=? AND token=?',(p['catalog'],token))
        if other and other['entity']!=key:raise ValueError('token collision')
    if len(set(chosen.values()))!=len(chosen):raise ValueError('token collision in batch')
    for key,token in chosen.items():
        c.execute('INSERT OR IGNORE INTO token_assignments VALUES(?,?,?)',(p['catalog'],key,token))
    commitment={'catalog':p['catalog'],'tenant':p['tenant'],'assignment':member['assignment'],
                'honors':member_honors,'witnesses':member['witnesses']}
    c.execute('INSERT INTO catalog_commitments VALUES(?,?,?,?,?)',(p['plan'],p['catalog'],p['tenant'],stored['basis'],canonical(commitment)))
    record(c,p['plan'],'catalog-commit','committed',{'catalog':p['catalog'],'count':len(chosen)})
    return {'status':'committed','plan':p['plan'],'count':len(chosen)}
