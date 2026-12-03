"""Single-host qualification EvidenceStore. NOT an Architecture D Production Store.

SQLite transactions, immutable payload triggers and mode/root pinning implement
the accepted provider-neutral protocol. Use one protected DB, never a copied or
rolled-back database, for the duration of a single-host qualification campaign.
"""
from contextlib import contextmanager, closing
from datetime import datetime, timedelta
import json
from pathlib import Path
import sqlite3
import uuid

from src.four_source_csv import SOURCES, _private_root, require, timestamp
from src.four_source_delivery import occurrence_binding
from src.four_source_runtime import encoded, sha


class LocalSQLiteEvidenceStore:
    scope='SINGLE_HOST_QUALIFICATION_ONLY'
    production_store=False

    def __init__(self, path, *, mode, raw_root):
        require(mode in ('OFFLINE_TEST','LIVE_SINGLE_USE'),'STORE_MODE_INVALID')
        given=Path(path)
        require(not given.is_symlink(),'STORE_SYMLINK_FORBIDDEN')
        parent=_private_root(given.parent)
        self.path=parent/given.name
        self.raw_root=_private_root(raw_root)
        require(parent!=self.raw_root,'METADATA_ROOT_MUST_DIFFER_FROM_RAW')
        self.mode=mode;self.test_only=mode=='OFFLINE_TEST'
        with closing(self._open()) as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript('''
                CREATE TABLE IF NOT EXISTS configuration (id INTEGER PRIMARY KEY CHECK(id=1), value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS attempts (
                    permit TEXT NOT NULL, source TEXT NOT NULL, target TEXT NOT NULL,
                    PRIMARY KEY(permit,source,target));
                CREATE TABLE IF NOT EXISTS batch_permits (permit TEXT PRIMARY KEY, occurrence_key TEXT NOT NULL);
                CREATE TRIGGER IF NOT EXISTS immutable_batch_permit BEFORE UPDATE ON batch_permits BEGIN
                    SELECT RAISE(ABORT,'IMMUTABLE_BATCH_PERMIT'); END;
                CREATE TRIGGER IF NOT EXISTS no_batch_permit_delete BEFORE DELETE ON batch_permits BEGIN
                    SELECT RAISE(ABORT,'IMMUTABLE_BATCH_PERMIT'); END;
                CREATE TABLE IF NOT EXISTS receipts (
                    id TEXT PRIMARY KEY, permit TEXT NOT NULL, source TEXT NOT NULL, target TEXT NOT NULL,
                    receipt TEXT NOT NULL, digest TEXT NOT NULL, state TEXT NOT NULL,
                    UNIQUE(permit,source,target), CHECK(state IN ('WRITING','READY','PURGED')));
                CREATE TABLE IF NOT EXISTS executions (
                    key TEXT PRIMARY KEY, binding TEXT NOT NULL, owner TEXT NOT NULL,
                    claimed_at TEXT NOT NULL, status TEXT NOT NULL, finished_at TEXT,
                    CHECK(status IN ('CLAIMED','RECEIVER_ACKNOWLEDGED','FAILED_OR_OUTCOME_UNKNOWN','OUTBOX_WRITTEN')));
                CREATE TABLE IF NOT EXISTS stages (
                    key TEXT NOT NULL REFERENCES executions(key), field TEXT NOT NULL,
                    value TEXT NOT NULL, recorded_at TEXT NOT NULL, PRIMARY KEY(key,field));
                CREATE TRIGGER IF NOT EXISTS immutable_configuration BEFORE UPDATE ON configuration BEGIN
                    SELECT RAISE(ABORT,'IMMUTABLE_CONFIGURATION'); END;
                CREATE TRIGGER IF NOT EXISTS no_configuration_delete BEFORE DELETE ON configuration BEGIN
                    SELECT RAISE(ABORT,'IMMUTABLE_CONFIGURATION'); END;
                CREATE TRIGGER IF NOT EXISTS immutable_receipt BEFORE UPDATE OF id,permit,source,target,receipt,digest ON receipts BEGIN
                    SELECT RAISE(ABORT,'IMMUTABLE_RECEIPT'); END;
                CREATE TRIGGER IF NOT EXISTS no_receipt_delete BEFORE DELETE ON receipts BEGIN
                    SELECT RAISE(ABORT,'IMMUTABLE_RECEIPT'); END;
                CREATE TRIGGER IF NOT EXISTS receipt_transition BEFORE UPDATE OF state ON receipts
                    WHEN NOT (NEW.state=OLD.state OR (OLD.state='WRITING' AND NEW.state IN ('READY','PURGED')) OR
                              (OLD.state='READY' AND NEW.state='PURGED')) BEGIN
                    SELECT RAISE(ABORT,'RECEIPT_STATE_TRANSITION'); END;
                CREATE TRIGGER IF NOT EXISTS immutable_attempt BEFORE UPDATE ON attempts BEGIN
                    SELECT RAISE(ABORT,'IMMUTABLE_ATTEMPT'); END;
                CREATE TRIGGER IF NOT EXISTS no_attempt_delete BEFORE DELETE ON attempts BEGIN
                    SELECT RAISE(ABORT,'IMMUTABLE_ATTEMPT'); END;
                CREATE TRIGGER IF NOT EXISTS immutable_stage BEFORE UPDATE ON stages BEGIN
                    SELECT RAISE(ABORT,'IMMUTABLE_STAGE'); END;
                CREATE TRIGGER IF NOT EXISTS no_stage_delete BEFORE DELETE ON stages BEGIN
                    SELECT RAISE(ABORT,'IMMUTABLE_STAGE'); END;
                CREATE TRIGGER IF NOT EXISTS immutable_claim BEFORE UPDATE OF key,binding,owner,claimed_at ON executions BEGIN
                    SELECT RAISE(ABORT,'IMMUTABLE_CLAIM'); END;
                CREATE TRIGGER IF NOT EXISTS no_claim_delete BEFORE DELETE ON executions BEGIN
                    SELECT RAISE(ABORT,'IMMUTABLE_CLAIM'); END;
                CREATE TRIGGER IF NOT EXISTS terminal_claim BEFORE UPDATE ON executions
                    WHEN OLD.status!='CLAIMED' BEGIN SELECT RAISE(ABORT,'TERMINAL_CLAIM'); END;
            ''')
        config=encoded({'schema':1,'mode':mode,'raw_root':str(self.raw_root),'scope':self.scope}).decode()
        with self._transaction() as db:
            db.execute('INSERT OR IGNORE INTO configuration VALUES(1,?)',(config,))
            require(db.execute('SELECT value FROM configuration WHERE id=1').fetchone()[0]==config,
                    'STORE_MODE_OR_ROOT_MISMATCH')

    def _open(self):
        require(not self.path.is_symlink(),'STORE_SYMLINK_FORBIDDEN')
        db=sqlite3.connect(self.path,timeout=30,isolation_level=None)
        db.row_factory=sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON');db.execute('PRAGMA synchronous=FULL')
        return db

    @contextmanager
    def _transaction(self):
        with closing(self._open()) as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise

    def consume(self,permit,source,target):
        require(isinstance(permit,str) and permit.strip() and source in SOURCES,'PERMIT_SOURCE_INVALID')
        datetime.strptime(target,'%Y-%m-%d')
        with self._transaction() as db:
            require(not db.execute('SELECT 1 FROM attempts WHERE permit=? AND source=? AND target=?',
                                   (permit,source,target)).fetchone(),'SINGLE_USE_ALREADY_CONSUMED')
            db.execute('INSERT INTO attempts VALUES(?,?,?)',(permit,source,target))

    def attempt_count(self,permit,target):
        with closing(self._open()) as db:
            return db.execute('SELECT COUNT(*) FROM attempts WHERE permit=? AND target=?',(permit,target)).fetchone()[0]

    def insert_receipt(self,receipt):
        r=json.loads(encoded(receipt));rid=r['receipt_id']
        require(r['mode']==self.mode and r['dataset_id'] in SOURCES,'RECEIPT_MODE_OR_SOURCE_MISMATCH')
        require(len(rid)==32 and all(c in '0123456789abcdef' for c in rid),'RECEIPT_ID_INVALID')
        require(isinstance(r['sha256'],str) and len(r['sha256'])==64
                and all(c in '0123456789abcdef' for c in r['sha256']),'RECEIPT_HASH_INVALID')
        require(type(r['bytes']) is int and r['bytes']>0,'RECEIPT_SIZE_INVALID')
        require(timestamp(r['acquired_at'])<timestamp(r['expires_at'])<=timestamp(r['acquired_at'])+timedelta(days=90),
                'RETENTION_BOUNDARY')
        text=encoded(r).decode()
        with self._transaction() as db:
            require(db.execute('SELECT 1 FROM attempts WHERE permit=? AND source=? AND target=?',
                (r['permit_id'],r['dataset_id'],r['target_date'])).fetchone() is not None,'RECEIPT_WITHOUT_CONSUMPTION')
            try:
                db.execute('INSERT INTO receipts VALUES(?,?,?,?,?,?,?)',
                    (rid,r['permit_id'],r['dataset_id'],r['target_date'],text,sha(text.encode()),'WRITING'))
            except sqlite3.IntegrityError as exc:
                raise ValueError('RECEIPT_ALREADY_EXISTS') from exc

    def mark_receipt(self,rid,state):
        with self._transaction() as db:
            row=db.execute('SELECT state FROM receipts WHERE id=?',(rid,)).fetchone()
            require(row is not None,'RECEIPT_NOT_FOUND')
            old=row['state']
            require(old==state or (old=='WRITING' and state in ('READY','PURGED'))
                    or (old=='READY' and state=='PURGED'),'RECEIPT_STATE_TRANSITION')
            db.execute('UPDATE receipts SET state=? WHERE id=?',(state,rid))

    def find_receipt(self,permit,source,target):
        with closing(self._open()) as db:
            row=db.execute('SELECT id FROM receipts WHERE permit=? AND source=? AND target=?',(permit,source,target)).fetchone()
            return row['id'] if row else None

    @staticmethod
    def _receipt(row):
        require(sha(row['receipt'].encode())==row['digest'],'RECEIPT_METADATA_TAMPERED')
        return {'receipt':json.loads(row['receipt']),'state':row['state']}

    def get_receipt(self,rid):
        with closing(self._open()) as db:
            row=db.execute('SELECT * FROM receipts WHERE id=?',(rid,)).fetchone()
            return self._receipt(row) if row else None

    def retention_records(self):
        with closing(self._open()) as db:
            return [self._receipt(row) for row in db.execute("SELECT * FROM receipts WHERE state!='PURGED'")]

    @staticmethod
    def _record(db,key):
        row=db.execute('SELECT * FROM executions WHERE key=?',(key,)).fetchone()
        if row is None:return None
        record=dict(row);record['binding']=json.loads(record['binding'])
        for field in ('payload','accepted','generated','delivered','outbox'):record[field]=None
        for stage in db.execute('SELECT field,value FROM stages WHERE key=?',(key,)):
            record[stage['field']]=json.loads(stage['value'])
        return record

    def claim(self,key,binding,now,*,permit_id=None):
        canonical,expected,_=occurrence_binding(binding,expected_schedule_job_id=binding['schedule_job_id'])
        require(key==expected and binding==canonical,'OCCURRENCE_BINDING_MISMATCH')
        with self._transaction() as db:
            row=self._record(db,key)
            if row:
                require(row['binding']==binding,'OCCURRENCE_BINDING_CONFLICT')
                return None,row
            if permit_id is not None:
                require(isinstance(permit_id,str) and permit_id.strip(),'PERMIT_ID_REQUIRED')
                require(not db.execute('SELECT 1 FROM batch_permits WHERE permit=?',(permit_id,)).fetchone(),
                        'BATCH_PERMIT_ALREADY_CONSUMED')
                db.execute('INSERT INTO batch_permits VALUES(?,?)',(permit_id,key))
            owner=uuid.uuid4().hex
            db.execute('INSERT INTO executions(key,binding,owner,claimed_at,status) VALUES(?,?,?,?,?)',
                       (key,encoded(binding).decode(),owner,now.isoformat(),'CLAIMED'))
            return owner,self._record(db,key)

    def read_execution(self,key):
        with closing(self._open()) as db:return self._record(db,key)

    def save(self,key,owner,field,value,now):
        require(field in ('payload','accepted','generated','delivered','outbox'),'EXECUTION_FIELD_INVALID')
        text=encoded(value).decode()
        with self._transaction() as db:
            row=db.execute('SELECT owner,status FROM executions WHERE key=?',(key,)).fetchone()
            require(row is not None and row['owner']==owner and row['status']=='CLAIMED','EXECUTION_FENCED')
            prior=db.execute('SELECT value FROM stages WHERE key=? AND field=?',(key,field)).fetchone()
            require(prior is None or prior['value']==text,'EXECUTION_IMMUTABLE_FIELD')
            if prior is None:db.execute('INSERT INTO stages VALUES(?,?,?,?)',(key,field,text,now.isoformat()))

    def finish(self,key,owner,status,now):
        require(status in ('RECEIVER_ACKNOWLEDGED','FAILED_OR_OUTCOME_UNKNOWN','OUTBOX_WRITTEN'),'EXECUTION_STATUS_INVALID')
        with self._transaction() as db:
            row=db.execute('SELECT owner,status FROM executions WHERE key=?',(key,)).fetchone()
            require(row is not None and row['owner']==owner and row['status']=='CLAIMED','EXECUTION_FENCED')
            db.execute('UPDATE executions SET status=?,finished_at=? WHERE key=?',(status,now.isoformat(),key))
