import sqlite3,json
from contextlib import contextmanager

SCHEMA='''
CREATE TABLE IF NOT EXISTS sources(id TEXT PRIMARY KEY, version INTEGER, sealed_hash TEXT, state TEXT);
CREATE TABLE IF NOT EXISTS source_rows(source_id TEXT, version INTEGER, row_id TEXT, data TEXT, PRIMARY KEY(source_id,version,row_id));
CREATE TABLE IF NOT EXISTS source_labels(source_id TEXT, version INTEGER, field TEXT, label TEXT,
 PRIMARY KEY(source_id,version,field));
CREATE TABLE IF NOT EXISTS contracts(id TEXT PRIMARY KEY, tenant TEXT, source_id TEXT, version INTEGER, fields TEXT, state TEXT);
CREATE TABLE IF NOT EXISTS clones(id TEXT PRIMARY KEY, tenant TEXT, source_id TEXT, source_version INTEGER,
 contract_id TEXT, contract_version INTEGER, state TEXT, digest TEXT);
CREATE TABLE IF NOT EXISTS clone_rows(clone_id TEXT, row_id TEXT, data TEXT, PRIMARY KEY(clone_id,row_id));
CREATE TABLE IF NOT EXISTS receipts(id TEXT PRIMARY KEY, clone_id TEXT, tenant TEXT, digest TEXT, state TEXT);
CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY, kind TEXT, payload TEXT, result TEXT);
CREATE TABLE IF NOT EXISTS decisions(id INTEGER PRIMARY KEY, object_id TEXT, kind TEXT, result TEXT, evidence TEXT);
'''
@contextmanager
def db(path):
    c=sqlite3.connect(path);c.row_factory=sqlite3.Row;c.executescript(SCHEMA)
    try:yield c;c.commit()
    except:c.rollback();raise
    finally:c.close()
def one(c,sql,args=()):
    r=c.execute(sql,args).fetchone();return dict(r) if r else None
def many(c,sql,args=()):return [dict(x) for x in c.execute(sql,args)]
def record(c,obj,kind,result,evidence):
    c.execute('INSERT INTO decisions(object_id,kind,result,evidence) VALUES(?,?,?,?)',(obj,kind,result,json.dumps(evidence,sort_keys=True)))
