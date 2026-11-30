"""Offline tenant consumers retain real delivered identifiers across clones."""
import json
from .store import one,many
from .catalog import schema as catalog_schema

def schema(c):
    catalog_schema(c)
    c.executescript("""
    CREATE TABLE IF NOT EXISTS client_views(id TEXT PRIMARY KEY, tenant TEXT NOT NULL, receipt TEXT NOT NULL, field TEXT NOT NULL, catalog TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS client_values(view_id TEXT NOT NULL, row_id TEXT NOT NULL, token TEXT NOT NULL, PRIMARY KEY(view_id,row_id));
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
