"""Offline, process-local EvidenceStore double. Never a durable provider."""
from copy import deepcopy
from threading import RLock
import uuid

from src.four_source_csv import require


class MemoryEvidenceStore:
    test_only=True

    def __init__(self):
        self.lock=RLock();self.attempts=set();self.receipts={};self.executions={}

    def consume(self,permit,source,target):
        with self.lock:
            key=(permit,source,target)
            require(key not in self.attempts,'SINGLE_USE_ALREADY_CONSUMED')
            self.attempts.add(key)

    def insert_receipt(self,receipt):
        with self.lock:
            require(self.find_receipt(receipt['permit_id'],receipt['dataset_id'],receipt['target_date']) is None,
                    'RECEIPT_ALREADY_EXISTS')
            require(receipt['receipt_id'] not in self.receipts,'RECEIPT_ALREADY_EXISTS')
            self.receipts[receipt['receipt_id']]={'receipt':deepcopy(receipt),'state':'WRITING'}

    def mark_receipt(self,rid,state):
        with self.lock:
            old=self.receipts[rid]['state']
            require((old=='WRITING' and state in ('READY','PURGED')) or (old=='READY' and state=='PURGED')
                    or old==state, 'RECEIPT_STATE_TRANSITION')
            self.receipts[rid]['state']=state

    def find_receipt(self,permit,source,target):
        with self.lock:
            for rid,row in self.receipts.items():
                r=row['receipt']
                if (r['permit_id'],r['dataset_id'],r['target_date'])==(permit,source,target):return rid

    def get_receipt(self,rid):
        with self.lock:return deepcopy(self.receipts.get(rid))

    def retention_records(self):
        with self.lock:return deepcopy([r for r in self.receipts.values() if r['state']!='PURGED'])

    def claim(self,key,binding,now):
        with self.lock:
            if key in self.executions:
                record=self.executions[key]
                require(record['binding']==binding,'OCCURRENCE_BINDING_CONFLICT')
                return None,deepcopy(record)
            owner=uuid.uuid4().hex
            row={'binding':deepcopy(binding),'owner':owner,'status':'CLAIMED','claimed_at':now.isoformat(),
                 'payload':None,'accepted':None,'generated':None,'delivered':None}
            self.executions[key]=row
            return owner,deepcopy(row)

    def save(self,key,owner,field,value,now):
        with self.lock:
            require(field in ('payload','accepted','generated','delivered'),'EXECUTION_FIELD_INVALID')
            row=self.executions[key]
            require(row['owner']==owner and row['status']=='CLAIMED','EXECUTION_FENCED')
            require(row[field] is None or row[field]==value,'EXECUTION_IMMUTABLE_FIELD')
            row[field]=deepcopy(value)

    def finish(self,key,owner,status,now):
        with self.lock:
            row=self.executions[key]
            require(row['owner']==owner and row['status']=='CLAIMED','EXECUTION_FENCED')
            require(status in ('RECEIVER_ACKNOWLEDGED','FAILED_OR_OUTCOME_UNKNOWN'),'EXECUTION_STATUS_INVALID')
            row['status']=status;row['finished_at']=now.isoformat()
