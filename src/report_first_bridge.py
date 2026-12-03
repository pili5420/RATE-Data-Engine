"""Offline bridge for RATE scheduler evidence and Work's locked report contract.
No network or state writers. All results are non-Production, synthetic/replay only.
Section labels are a proposed grouping of the locked content, not Golden layout.
"""
from __future__ import annotations
from datetime import date, timedelta
from collections.abc import Mapping
from src.report_first_candidate import (
    BASELINE, Calendar, Slot, StartEvidence, Source, SectionSpec, SectionContent,
    SLOTS, REQUIRED_DOMAIN, REASON_CODES, assess_start, build_report, iso, utc,
)

TITLES = dict(zip(SLOTS, ('Morning Brief', 'Opening Decision', 'Midday Decision', 'Evening Review')))
# REPORT_CONTRACT 1.0.0 §4. IDs are candidate grouping, not formal chapter IDs.
CONTENT = {
 '07:30': ('每日決策總覽／Evidence Baseline','市場結構與台指近全','Stage × Rotation × MHE','主力四階段','Top30／Fundamental Evidence','中長期 Top30','Roy Portfolio／RATE Portfolio Decision','AI Paper Portfolio','Ledger／State','風險與觀察計畫'),
 '09:30': ('開盤價格／Gap／Volume','台指近全','Opening Noise Filter','Trigger 狀態','Top30 排名變化','Stage／Rotation 變化與 Portfolio Action'),
 '12:00': ('承接 Opening State','盤中價量／資金流','Top30','Stage','Rotation','M7／MHE','Portfolio Triggers','AI Paper Portfolio／Ledger 變動'),
 '19:30': ('Close Validation','Final Top30','中長期 Top30','Portfolio Decision','AI Paper Portfolio','Transaction Ledger','RPM Decision','Portfolio Doctor','Tomorrow Watchlist','Model Learning'),
}
# Conservative: only purely observational first groups may render independently.
OBSERVATIONAL = {'07:30':{1,2}, '09:30':{1,2,3}, '12:00':{2}, '19:30':{1}}
RUNTIME = 'RATE_PRODUCTION_RUNTIME_CONTEXT'
PHASE2 = 'RATE_PHASE2_OFFICIAL_SOURCE_INGESTION_EVIDENCE'
# 0730 runtime failure can be an abbreviated {blocking_reason,validation_status}.
SOURCE_ARTIFACTS = frozenset({PHASE2, 'RATE_PRODUCTION_OFFICIAL_SOURCE_ACQUISITION_EVIDENCE', 'RATE_PUBLIC_OFFICIAL_ACQUISITION_EVIDENCE'})

def section_registry(cadence: str) -> tuple[SectionSpec,...]:
    if cadence not in SLOTS:
        raise ValueError('INVALID_CADENCE')
    return tuple(SectionSpec(f'{n:02}', name, (REQUIRED_DOMAIN[cadence],),
                             n not in OBSERVATIONAL[cadence])
                 for n,name in enumerate(CONTENT[cadence],1))

def normalize_failure(slot: Slot, raw: Mapping, *, kind: str) -> dict:
    """Only transfer known codes and evidence shape, not raw exception/URLs/IDs.
    A compact failure lacks its own slot binding and stays UNBOUND, even when a
    caller selected the matching file. PASS is never converted to trust.
    """
    if kind not in ('runtime','source') or not isinstance(raw, Mapping):
        raise ValueError('INVALID_EVIDENCE_KIND')
    allowed = {RUNTIME} if kind == 'runtime' else SOURCE_ARTIFACTS
    art = raw.get('artifact')
    if art is not None and (not isinstance(art,str) or art not in allowed):
        raise ValueError('EVIDENCE_ARTIFACT_MISMATCH')
    for key,value in [('trading_date',slot.day.isoformat()),('cadence',slot.cadence)]:
        if key in raw and raw[key] != value:
            raise ValueError('EVIDENCE_SLOT_MISMATCH')
    bound = art in allowed and raw.get('trading_date') == slot.day.isoformat() and raw.get('cadence') == slot.cadence
    status = raw.get('validation_status')
    code = raw.get('blocking_reason')
    if status in ('BLOCKED','FAIL_CLOSED','FAIL'):
        reason = code if isinstance(code,str) and code in REASON_CODES else 'OTHER_UNCLASSIFIED'
    else:
        reason = 'SOURCE_UNVERIFIED' if kind == 'source' else 'STATE_GATE_BLOCKED'
    normalized = {'kind':kind, 'artifact':art if art in allowed else None,
            'slot_fields_match':bound, 'slot_binding':'FIELDS_MATCH_ONLY' if bound else 'UNBOUND',
            'validation_status':status if isinstance(status,str) and status in ('PASS','BLOCKED','FAIL_CLOSED','FAIL') else 'UNVERIFIED',
            'reason':reason, 'authority_verified':False,
            'observed_source_date':None, 'retrieved_at':None}
    if bound and kind == 'source' and art == PHASE2 and slot.cadence == '19:30':
        from src.report_first_phase2_diagnostics import report_gate_summary
        summary = report_gate_summary(slot, raw)
        if summary is not None:
            normalized['phase2_gate_diagnostics'] = summary
    return normalized

def deadline_action(slot: Slot, calendar: Calendar, *, now, delivered: bool,
                    start: StartEvidence | None, cutoff_seconds=600) -> str:
    """Candidate independent observer decision. No scheduling or delivery I/O.
    `delivered` is a synthetic stand-in for validated receiver acknowledgement.
    """
    if type(cutoff_seconds) is not int or not 0 < cutoff_seconds < 900:
        raise ValueError('INVALID_CUTOFF')
    if type(delivered) is not bool:
        raise ValueError('INVALID_DELIVERY_FLAG')
    if not calendar.trading(slot.day):
        return 'SKIP_NON_TRADING_DAY'
    now=utc(now)
    if now < slot.nominal:
        return 'WAIT'
    if delivered:
        return 'NO_DUPLICATE_DELIVERY'
    if now >= slot.deadline:
        return 'MISSED_START_ALERT' if assess_start(slot,start,now) != 'ON_TIME' else 'MISSED_DELIVERY_ALERT'
    if now >= slot.nominal + timedelta(seconds=cutoff_seconds):
        return 'EXCEPTION_REPORT_DUE'
    return 'WAIT'

def replay_exception(slot: Slot, calendar: Calendar, *, now, runtime=None,
                     source=None, start=None, synthetic: bool, cutoff_seconds=600) -> dict:
    """Map existing failure JSON shapes into a report-only Work handoff.
    No live data accepted. A PASS string is insufficient to generate analysis.
    Reports before deadline do not claim missed-start compliance failure.
    """
    if synthetic is not True:
        raise ValueError('OFFLINE_REPLAY_ONLY')
    if not calendar.trading(slot.day):
        raise ValueError('NON_TRADING_DAY')
    now=utc(now)
    if now < slot.nominal:
        raise ValueError('REPORT_NOT_DUE')
    diag=[normalize_failure(slot,x,kind=k) for k,x in [('runtime',runtime),('source',source)] if x is not None]
    timing=assess_start(slot,start,now)
    if not diag and deadline_action(slot,calendar,now=now,delivered=False,start=start,cutoff_seconds=cutoff_seconds)=='WAIT':
        raise ValueError('REPORT_NOT_DUE')
    source_diag=next((x for x in diag if x['kind']=='source'),None)
    reason=source_diag['reason'] if source_diag else 'SOURCE_MISSING'
    # Core rejects PENDING; the report-only bridge can issue a pre-deadline
    # exception without inventing a start or moving the actual 900s deadline.
    if timing=='PENDING':
        rows=[{'domain':REQUIRED_DOMAIN[slot.cadence], 'source_id':None,'source_date':None,'expected_date':None,'retrieved_at':None,'observed_at':None,'freshness':'UNAVAILABLE','reason':reason}]
        secs=[{'id':s.section_id,'title':s.title,'status':'UNAVAILABLE','content':'資料或決策前提不足；不提供此項分析。','missing_domains':list(s.required_domains),'decision_sensitive':s.decision_sensitive} for s in section_registry(slot.cadence)]
        report={'schema':'RATE-REPORT-FIRST-BRIDGE-V1','synthetic':True,'baseline':BASELINE,'slot':slot.key,'scheduled_time':iso(slot.nominal),'actual_start_time':None,'run_start_time':None,'occurrence_id':None,'report_generated_time':iso(now),'report_delivery_time':None,'scheduler_status':'PENDING_START_EVIDENCE','report_status':'SCHEDULER_EXCEPTION','data_freshness':rows,'section_completeness':{'expected':len(secs),'rendered':len(secs),'available':0},'sections':secs,'failure_reasons':[reason,'SECTION_UNAVAILABLE','STATE_GATE_BLOCKED'],'previous_state_valid':False,'formal_gate_input_pass':False,'state_write_authorized':False,'production_credit':0,'cer081_credit':0}
    else:
        report=build_report(slot,calendar,now=now,start=start,
            sources=(Source(REQUIRED_DOMAIN[slot.cadence], '', None, None, False, None, failure_reason=reason),),
            sections=section_registry(slot.cadence),content={},previous_state_valid=False,decision_gate_pass=False,synthetic=True)
    report['failure_reasons']=sorted(set(report['failure_reasons'])|{x['reason'] for x in diag})
    report.update(artifact='RATE_REPORT_FIRST_WORK_HANDOFF_V1',report_type=TITLES[slot.cadence],
       report_contract='1.0.0',spec_version='11.0.0',data_contract_version=None,
       data_as_of=None,previous_state_id=None,current_state_id=None,run_id=None,
       portfolio_ledger_version=None, gate_status={'data':'BLOCKED','schema':'UNVERIFIED','state':'BLOCKED','decision':'BLOCKED','portfolio_ledger':'BLOCKED','report_completeness':'BLOCKED','qa':'BLOCKED'},
       formal_publication_authorized=False,diagnostics=diag,section_registry_status='CANDIDATE_CONTRACT_GROUPING_NOT_GOLDEN_TEMPLATE',delivery_scope='OFFLINE_REPLAY_ONLY')
    return report

def synthetic_complete(slot: Slot, calendar: Calendar, *, synthetic: bool) -> dict:
    """Exercise all section slots using obviously synthetic text; no real quotes."""
    if synthetic is not True:
        raise ValueError('OFFLINE_REPLAY_ONLY')
    t=slot.nominal; domain=REQUIRED_DOMAIN[slot.cadence]
    expected=calendar.previous(slot.day) if slot.cadence=='07:30' else slot.day
    specs=section_registry(slot.cadence)
    result=build_report(slot,calendar,now=t+timedelta(seconds=60),
        start=StartEvidence('SYNTHETIC-OCCURRENCE',slot.key,t,'SYNTHETIC-RUN',t,t+timedelta(seconds=5)),
        sources=(Source(domain,'SYNTHETIC',expected,t+timedelta(seconds=10),True,expected,t if domain=='market_intraday' else None,900 if domain=='market_intraday' else None),),
        sections=specs,content={s.section_id:SectionContent('合成測試內容，不代表實際分析或交易。',True) for s in specs},previous_state_valid=True,decision_gate_pass=True,synthetic=True)
    result.update(report_type=TITLES[slot.cadence],report_contract='1.0.0',spec_version='11.0.0',formal_publication_authorized=False,section_registry_status='CANDIDATE_CONTRACT_GROUPING_NOT_GOLDEN_TEMPLATE',delivery_scope='OFFLINE_FIXTURE_ONLY')
    return result

def independent_eod_handoff(slot, inputs, *, synthetic):
    """Independent report-only output. Preserve all ten section groups; no
    decision analysis, state update or delivery claim."""
    if synthetic is not True or slot.cadence != '19:30':
        raise ValueError('OFFLINE_1930_ONLY')
    from src.report_first_independent_eod import project_report_observations
    observations = project_report_observations(inputs, slot.day.isoformat())
    if inputs.get('source_scope') == 'TEN_PAIR_OFFLINE_REPLAY':
        from src.report_first_remaining_sources import project_remaining
        observations.extend(project_remaining(inputs, slot.day.isoformat()))
    sections = [{'id':s.section_id, 'title':s.title, 'status':'UNAVAILABLE',
                 'content':'正式資料或決策前提未通過；不產生排名或交易決策。'}
                for s in section_registry(slot.cadence)]
    if observations:
        sections[0].update(status='SYNTHETIC_OBSERVATION_ONLY',
            content='獨立來源合成觀測；不代表完整市場覆蓋或正式行情。',
            observations=observations)
    return {'artifact':'RATE_REPORT_FIRST_INDEPENDENT_EOD_HANDOFF_V1',
            'slot':slot.key, 'synthetic':True, 'report_status':'DEGRADED' if observations else 'DATA_UNAVAILABLE',
            'report_contract':'1.0.0', 'section_completeness':{'expected':10,'rendered':len(sections),
                'formal_available':0,'synthetic_observation_sections':int(bool(observations))},
            'sections':sections, 'formal_publication_authorized':False,
            'production_admission':'BLOCKED','state_write_authorized':False,
            'production_credit':0,'cer081_credit':0,'report_delivery_time':None}
