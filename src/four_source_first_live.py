"""Single-host qualification entry point. No scheduler and no remote Work receiver."""
import argparse
import base64
import json
import os
from pathlib import Path
import tempfile

from src.four_source_csv import SOURCES, _private_root, require, timestamp
from src.four_source_delivery import occurrence_binding
from src.four_source_runtime import Grant, RuntimeStore, SourceHTTPTransport, acquire_handoff, encoded, sha, utc_now, verify_signed
from src.four_source_sqlite import LocalSQLiteEvidenceStore


def run_once(*, target, raw_root, db_path, outbox, permit=None, access_evidence=None,
             authority_key=None, clock=utc_now, connection_factory=None):
    # Authorization is checked before creating any state or performing HTTP I/O.
    now=clock()
    grant=Grant(permit,authority_key)
    p=grant.check('SOURCE_HTTP',target,now,raw_root=raw_root)
    require((p['mode']=='OFFLINE_TEST')==(connection_factory is not None),'TRANSPORT_MODE_MISMATCH')
    evidence=verify_signed(access_evidence,authority_key)
    require(p.get('access_evidence_sha256')==sha(encoded(evidence)),'ACCESS_EVIDENCE_BINDING')
    require(evidence.get('mode')==p['mode'] and evidence.get('reference')==p['access_evidence_ref'],
            'ACCESS_EVIDENCE_IDENTITY')
    require(timestamp(evidence['not_before'])<=now<timestamp(evidence['expires_at']),'ACCESS_EVIDENCE_EXPIRED')
    require(timestamp(evidence['not_before'])<=timestamp(p['not_before']) and
            timestamp(p['expires_at'])<=timestamp(evidence['expires_at']),'PERMIT_EXCEEDS_ACCESS_VALIDITY')
    require(evidence.get('sources')=={k:s.url for k,s in SOURCES.items()},'ACCESS_EVIDENCE_SOURCE_SCOPE')
    require(evidence.get('automatic_access_allowed') is True,'EXTERNAL_ACCESS_REQUIRED')
    require(evidence.get('retention_evidence_ref')==p['retention_evidence_ref'],'RETENTION_EVIDENCE_BINDING')
    require(evidence.get('retention_days')==p['retention_days'],'RETENTION_EVIDENCE_POLICY')
    require(Path(evidence['private_root']).resolve()==Path(raw_root).resolve(),'ACCESS_EVIDENCE_ROOT')
    require(Path(p['metadata_path']).resolve()==Path(db_path).resolve(),'PERMIT_DATABASE_BINDING')
    require(Path(p['outbox_root']).resolve()==Path(outbox).resolve(),'PERMIT_OUTBOX_BINDING')
    binding,key,slot=occurrence_binding(p['occurrence'],expected_schedule_job_id='local-qualification/four-source')
    require(binding['trading_date']==target,'OCCURRENCE_TARGET_MISMATCH')
    require(slot.nominal<=now<slot.deadline,'OUTSIDE_1930_1945_WINDOW')
    raw_root=_private_root(raw_root);outbox=_private_root(outbox)
    require(outbox!=raw_root and Path(db_path).resolve().parent!=outbox,'PRIVATE_STORAGE_SEPARATION')
    destination=outbox/('work_handoff_'+target.replace('-','')+'.json')
    metadata=LocalSQLiteEvidenceStore(db_path,mode=p['mode'],raw_root=raw_root)
    owner,record=metadata.claim(key,binding,now,permit_id=p['permit_id'])
    require(owner is not None,'DUPLICATE_OCCURRENCE_NO_RETRY')
    try:
        require(not destination.exists(),'OUTBOX_ALREADY_EXISTS')
        transport=SourceHTTPTransport(store=RuntimeStore(raw_root=raw_root,metadata_store=metadata),
            grant=grant,clock=clock,connection_factory=connection_factory)
        handoff=acquire_handoff(transport,target_date=target,evaluated_at=now.isoformat())
        handoff['local_qualification']={'occurrence_key':key,'runtime_started_at':now.isoformat(),
            'handoff_projected_at':clock().isoformat(),'report_generated_at':None,
            'receiver_acknowledged_at':None,'independent_delivery_proof_at':None,
            'delivery_status':'LOCAL_OUTBOX_ONLY','production_store':False}
        handoff['local_qualification']['handoff_before_1945']=clock()<slot.deadline
        metadata.save(key,owner,'payload',handoff,clock())
        payload=encoded(handoff)
        temporary=None
        try:
            with tempfile.NamedTemporaryFile(dir=outbox,delete=False,suffix='.part') as stream:
                temporary=Path(stream.name);stream.write(payload);stream.flush();os.fsync(stream.fileno())
            os.link(temporary,destination)
        finally:
            if temporary is not None:temporary.unlink(missing_ok=True)
        metadata.save(key,owner,'outbox',{'filename':destination.name,'sha256':sha(payload),
            'written_at':clock().isoformat()},clock())
        metadata.finish(key,owner,'OUTBOX_WRITTEN',clock())
        return {'status':'OUTBOX_WRITTEN','outbox':str(destination),'sha256':sha(payload),
                'receiver_acknowledged':False,'PRODUCTION_CREDIT':0,'CER081_CREDIT':0}
    except Exception:
        metadata.finish(key,owner,'FAILED_OR_OUTCOME_UNKNOWN',clock())
        raise


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for arg in ('target','raw-root','db-path','outbox'):parser.add_argument('--'+arg,required=True)
    parser.add_argument('--permit');parser.add_argument('--access-evidence')
    parser.add_argument('--execute-single-live',action='store_true')
    args=parser.parse_args()
    try:
        require(args.execute_single_live,'LIVE_EXECUTION_NOT_REQUESTED')
        require(args.permit and args.access_evidence,'LIVE_PERMIT_AND_ACCESS_EVIDENCE_REQUIRED')
        key=base64.b64decode(os.environ.get('RATE_FOUR_SOURCE_AUTHORITY_KEY_B64',''),validate=True)
        permit=json.loads(Path(args.permit).read_text(encoding='utf-8'))
        require(permit['payload']['mode']=='LIVE_SINGLE_USE','LIVE_PERMIT_REQUIRED')
        result=run_once(target=args.target,raw_root=args.raw_root,db_path=args.db_path,outbox=args.outbox,
            permit=permit,access_evidence=json.loads(Path(args.access_evidence).read_text(encoding='utf-8')),authority_key=key)
        print(encoded(result).decode());return 0
    except Exception as exc:
        # Do not echo arbitrary external response text or raw data in console errors.
        print(encoded({'status':'STOPPED','reason_type':type(exc).__name__,
            'reason':str(exc) if str(exc).replace('_','').isalnum() else 'VALIDATION_OR_EXECUTION_FAILED'}).decode())
        return 2


if __name__=='__main__':raise SystemExit(main())
