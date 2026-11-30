import argparse,json
from .store import db,one
from . import source,policy,delivery,catalog,clientbook
HANDLERS={'source':source.seal,'retire':source.retire,'policy':policy.authorize,'revoke':policy.revoke,
          'deliver':delivery.build,'receive':delivery.receive,
          'catalog':catalog.declare,'catalog-map':catalog.assign,'catalog-inspect':catalog.inspect,
          'catalog-plan':catalog.plan,'catalog-commit':catalog.commit,
          'client-consume':clientbook.consume,'client-join':clientbook.join,'client-extend':clientbook.extend}
def run(path,kind,p):
    with db(path) as c:
        prev=one(c,'SELECT * FROM events WHERE id=?',(p['event_id'],))
        if prev:
            if json.loads(prev['payload'])!=p:raise ValueError('changed replay')
            return json.loads(prev['result'])
        result=HANDLERS[kind](c,p)
        c.execute('INSERT INTO events VALUES(?,?,?,?)',(p['event_id'],kind,json.dumps(p,sort_keys=True),json.dumps(result,sort_keys=True)))
        return result
def main():
    ap=argparse.ArgumentParser();ap.add_argument('command',choices=HANDLERS);ap.add_argument('--fixture',required=True);ap.add_argument('--db',default='sanitized-clone.sqlite')
    a=ap.parse_args()
    with open(a.fixture,encoding='utf8') as f:p=json.load(f)
    print(json.dumps(run(a.db,a.command,p),ensure_ascii=False,sort_keys=True))
if __name__=='__main__':main()
