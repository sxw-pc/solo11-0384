import json
from .store import one,many,record
from .catalog import schema as catalog_schema

ALLOWED={'drop','mask','keep','stable_token'}
def authorize(c,p):
    src=one(c,'SELECT * FROM sources WHERE id=?',(p['source_id'],))
    if not src or src['state']!='sealed':return {'status':'rejected','reason':'source_not_sealed'}
    catalog_schema(c)
    def permitted(action):
        if isinstance(action,str):return action in ALLOWED
        return isinstance(action,dict) and set(action)=={'action','catalog'} and action['action']=='catalog_token' and one(c,'SELECT id FROM token_catalogs WHERE id=? AND tenant=?',(action['catalog'],p['tenant'])) is not None
    if not p.get('tenant') or not p.get('fields') or any(not permitted(x) for x in p['fields'].values()):
        return {'status':'rejected','reason':'invalid_contract'}
    labels={x['field']:x['label'] for x in many(c,'SELECT field,label FROM source_labels WHERE source_id=? AND version=?',(p['source_id'],src['version']))}
    if any(p['fields'].get(field)=='keep' and label in ('sensitive','restricted') for field,label in labels.items()):
        return {'status':'rejected','reason':'sensitive_field_kept'}
    old=one(c,'SELECT * FROM contracts WHERE id=?',(p['id'],))
    if old and p['version']<=old['version']:return {'status':'rejected','reason':'stale_contract'}
    c.execute('INSERT INTO contracts VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET tenant=excluded.tenant,source_id=excluded.source_id,version=excluded.version,fields=excluded.fields,state=excluded.state',
              (p['id'],p['tenant'],p['source_id'],p['version'],json.dumps(p['fields'],sort_keys=True),'active'))
    quarantined=0
    if old:
        quarantined=c.execute('UPDATE clones SET state="quarantined" WHERE contract_id=? AND contract_version<? AND state="ready"',(p['id'],p['version'])).rowcount
    record(c,p['id'],'contract','active',{'tenant':p['tenant'],'source':p['source_id'],'version':p['version'],'quarantined':quarantined})
    return {'status':'active','version':p['version'],'quarantined_clones':quarantined}

def revoke(c,p):
    contract=one(c,'SELECT * FROM contracts WHERE id=?',(p['id'],))
    if not contract:return {'status':'rejected','reason':'unknown_contract'}
    if p['version']<=contract['version']:return {'status':'rejected','reason':'stale_revoke'}
    c.execute('UPDATE contracts SET state="revoked",version=? WHERE id=?',(p['version'],p['id']))
    count=c.execute('UPDATE clones SET state="quarantined" WHERE contract_id=? AND state="ready"',(p['id'],)).rowcount
    record(c,p['id'],'revoke','revoked',{'quarantined_clones':count})
    return {'status':'revoked','quarantined_clones':count}
