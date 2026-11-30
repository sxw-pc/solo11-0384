"""Offline tenant consumers retain real delivered identifiers across clones."""
import json
from .store import one,many
from .catalog import schema as catalog_schema,canonical

def schema(c):
    catalog_schema(c)
    c.executescript("""
    CREATE TABLE IF NOT EXISTS client_views(id TEXT PRIMARY KEY, tenant TEXT NOT NULL, receipt TEXT NOT NULL, field TEXT NOT NULL, catalog TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS client_values(view_id TEXT NOT NULL, row_id TEXT NOT NULL, token TEXT NOT NULL, PRIMARY KEY(view_id,row_id));
    CREATE TABLE IF NOT EXISTS client_extensions(import_id TEXT PRIMARY KEY, view_id TEXT NOT NULL, new_view TEXT NOT NULL, receipt TEXT NOT NULL, plan_id TEXT NOT NULL, candidate TEXT NOT NULL);
    """)

def consume(c,p):
    schema(c)
    receipt=one(c,'SELECT * FROM receipts WHERE id=?',(p['receipt'],))
    if not receipt or receipt['tenant']!=p['tenant'] or receipt['state']!='delivered':raise ValueError('not a tenant delivery')
    binding=one(c,'SELECT catalog FROM clone_catalogs WHERE clone_id=? AND field=?',(receipt['clone_id'],p['field']))
    if not binding:raise ValueError('not a catalog field')
    old=one(c,'SELECT * FROM client_views WHERE id=?',(p['id'],))
    if old:
        if (old['tenant'],old['receipt'],old['field'])!=(p['tenant'],p['receipt'],p['field']):raise ValueError('view identity changed')
        return {'status':'consumed','id':p['id']}
    rows=many(c,'SELECT * FROM clone_rows WHERE clone_id=? ORDER BY row_id',(receipt['clone_id'],))
    values=[]
    for row in rows:
        data=json.loads(row['data'])
        if p['field'] not in data or not isinstance(data[p['field']],str):raise ValueError('missing text identifier')
        values.append((p['id'],row['row_id'],data[p['field']]))
    c.execute('INSERT INTO client_views VALUES(?,?,?,?,?)',(p['id'],p['tenant'],p['receipt'],p['field'],binding['catalog']))
    c.executemany('INSERT INTO client_values VALUES(?,?,?)',values)
    return {'status':'consumed','id':p['id'],'rows':len(values)}

def join(c,p):
    schema(c)
    views=[one(c,'SELECT * FROM client_views WHERE id=?',(v,)) for v in [p['left'],p['right']]]
    if any(not v or v['tenant']!=p['tenant'] for v in views):raise ValueError('view tenant mismatch')
    if views[0]['catalog']!=views[1]['catalog']:raise ValueError('catalog namespaces differ')
    pairs=many(c,'SELECT a.row_id AS left_row,b.row_id AS right_row FROM client_values a JOIN client_values b ON a.token=b.token WHERE a.view_id=? AND b.view_id=? ORDER BY a.row_id,b.row_id',(p['left'],p['right']))
    return {'pairs':pairs}

def extend(c,p):
    """Activate a continuation view from a real delivered continuation receipt.

    The new volume must still carry every old business row on the exact same
    surrogate token, and its added rows must be precisely the committed
    candidate batch. Nothing in the old view or its references changes until
    every check passes; the new view is activated atomically.
    """
    schema(c)
    dup=one(c,'SELECT * FROM client_extensions WHERE import_id=?',(p['import_id'],))
    if dup:
        # Retries of the same import return the original result; a reused identity
        # pointed at another batch or receipt is rejected.
        if (dup['view_id'],dup['new_view'],dup['receipt'],dup['plan_id'],dup['candidate'])==\
           (p['view'],p['new_view'],p['receipt'],p['plan'],p['candidate']):
            rows=one(c,'SELECT COUNT(*) AS n FROM client_values WHERE view_id=?',(p['new_view'],))['n']
            base_rows=one(c,'SELECT COUNT(*) AS n FROM client_values WHERE view_id=?',(p['view'],))['n']
            return {'status':'extended','view':p['new_view'],'rows':rows,'added':rows-base_rows}
        raise ValueError('import identity reused with another batch or receipt')
    base=one(c,'SELECT * FROM client_views WHERE id=?',(p['view'],))
    if not base or base['tenant']!=p['tenant']:raise ValueError('unknown base view')
    receipt=one(c,'SELECT * FROM receipts WHERE id=?',(p['receipt'],))
    if not receipt or receipt['tenant']!=p['tenant'] or receipt['state']!='delivered':raise ValueError('not a tenant delivery')
    binding=one(c,'SELECT catalog FROM clone_catalogs WHERE clone_id=? AND field=?',(receipt['clone_id'],base['field']))
    if not binding:raise ValueError('not a catalog field')
    if binding['catalog']!=base['catalog']:raise ValueError('catalog namespaces differ')
    commitment=one(c,'SELECT * FROM catalog_commitments WHERE plan_id=? AND catalog=?',(p['plan'],base['catalog']))
    if not commitment or commitment['tenant']!=p['tenant']:raise ValueError('unknown catalog commitment')
    document=json.loads(commitment['document'])
    if p['candidate'] not in document['honors']:raise ValueError('batch not guaranteed by this commitment')
    witness=document['witnesses'][p['candidate']]
    # Witnesses are advisory until the actual delivered volume confirms them.
    live={r['entity']:r['token'] for r in many(c,'SELECT entity,token FROM token_assignments WHERE catalog=?',(base['catalog'],))}
    for entry in witness:
        if live.get(canonical(entry['entity']))!=entry['token']:raise ValueError('planned extension no longer matches immutable assignments')
    old_rows=many(c,'SELECT row_id,token FROM client_values WHERE view_id=? ORDER BY row_id',(p['view'],))
    new_rows=many(c,'SELECT row_id,data FROM clone_rows WHERE clone_id=? ORDER BY row_id',(receipt['clone_id'],))
    new_tokens=[]
    for row in new_rows:
        data=json.loads(row['data'])
        if base['field'] not in data or not isinstance(data[base['field']],str):raise ValueError('missing text identifier')
        new_tokens.append((row['row_id'],data[base['field']]))
    new_map=dict(new_tokens)
    old_ids={r['row_id'] for r in old_rows};new_ids=set(new_map)
    # Every old business row must survive with its surrogate unchanged, row by row.
    for r in old_rows:
        if r['row_id'] not in new_map:raise ValueError('continuation volume missing old business row')
        if new_map[r['row_id']]!=r['token']:raise ValueError('old row surrogate changed; committed mappings are immutable')
    added_ids=new_ids-old_ids
    current_entities={canonical(a['entity']) for a in document['assignment']}
    expected_add={canonical(w['entity']) for w in witness if canonical(w['entity']) not in current_entities}
    # Added rows must be exactly the declared batch: no undeclared rows, no missing ones.
    if len(new_rows)!=len(old_rows)+len(expected_add) or len(added_ids)!=len(expected_add):
        raise ValueError('new row set does not match the selected batch')
    expected_tokens=sorted(w['token'] for w in witness if canonical(w['entity']) in expected_add)
    if sorted(new_map[r] for r in added_ids)!=expected_tokens:raise ValueError('new rows do not match the committed batch witness')
    if one(c,'SELECT * FROM client_views WHERE id=?',(p['new_view'],)):raise ValueError('new view id already exists')
    # All checks passed: activate the new view in one step; old references stay intact.
    c.execute('INSERT INTO client_views VALUES(?,?,?,?,?)',(p['new_view'],p['tenant'],p['receipt'],base['field'],base['catalog']))
    c.executemany('INSERT INTO client_values VALUES(?,?,?)',[(p['new_view'],rid,tok) for rid,tok in new_tokens])
    c.execute('INSERT INTO client_extensions VALUES(?,?,?,?,?,?)',(p['import_id'],p['view'],p['new_view'],p['receipt'],p['plan'],p['candidate']))
    return {'status':'extended','view':p['new_view'],'rows':len(new_tokens),'added':len(added_ids)}
