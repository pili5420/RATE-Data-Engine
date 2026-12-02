"""Report-only candidate; no I/O, credentials, network or production state writer.
Inputs are synthetic or already validated by an external, authorized adapter.
This is NOT the existing RATE renderer or a production admission validator.
"""
from __future__ import annotations
from dataclasses import dataclass, asdict
from datetime import date, datetime, time, timedelta, timezone
import hashlib
import json
from typing import Mapping

SLOTS = ('07:30', '09:30', '12:00', '19:30')
TAIPEI = timezone(timedelta(hours=8))
LIMIT = 900
BASELINE = '0334d18bde3bbc8ba0176ab2a51a5d07881e2bd7'
REQUIRED_DOMAIN = {'07:30':'market_daily','09:30':'market_intraday','12:00':'market_intraday','19:30':'market_daily'}
REASON_CODES = frozenset({'STALE_OR_FUTURE_CATALOGUE','LATEST_PASS_1930_STATE_REQUIRED','LIVE_PREVIOUS_PRODUCTION_STATE_MISSING','EXTERNAL_AUTHORIZED_INTRADAY_FEED_DEPENDENCY','SOURCE_MISSING','SOURCE_UNVERIFIED','SOURCE_STALE','SOURCE_FUTURE','SOURCE_TIMESTAMP_INVALID','SOURCE_DATE_MISMATCH','SECTION_UNAVAILABLE','STATE_GATE_BLOCKED','SCHEDULER_START_MISSING','SCHEDULER_START_LATE','SCHEDULER_START_INVALID','REPORT_NOT_DELIVERED','OTHER_UNCLASSIFIED'})

def utc(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError('TIMEZONE_REQUIRED')
    return value.astimezone(timezone.utc)

def iso(value: datetime | None) -> str | None:
    return None if value is None else utc(value).isoformat().replace('+00:00','Z')

def digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()

@dataclass(frozen=True)
class Calendar:
    version: str
    # Explicit daily coverage. No weekday inference; unknown days fail closed.
    days: Mapping[date, bool]
    def trading(self, day: date) -> bool:
        if not self.version or day not in self.days or type(self.days[day]) is not bool:
            raise ValueError('CALENDAR_COVERAGE_UNKNOWN')
        return self.days[day]
    def previous(self, day: date) -> date:
        d = day - timedelta(days=1)
        while not self.trading(d):
            d -= timedelta(days=1)
        return d

@dataclass(frozen=True)
class Slot:
    day: date
    cadence: str
    def __post_init__(self):
        if type(self.day) is not date or self.cadence not in SLOTS:
            raise ValueError('INVALID_SLOT')
    @property
    def key(self):
        return f'{self.day.isoformat()}/{self.cadence}'
    @property
    def nominal(self):
        return datetime.combine(self.day, time.fromisoformat(self.cadence), TAIPEI).astimezone(timezone.utc)
    @property
    def deadline(self):
        return self.nominal + timedelta(seconds=LIMIT)

@dataclass(frozen=True)
class StartEvidence:
    occurrence_id: str
    slot_key: str
    nominal: datetime
    run_id: str
    run_start: datetime
    actual_start: datetime

def assess_start(slot: Slot, start: StartEvidence | None, now: datetime) -> str:
    now = utc(now)
    if start is None:
        return 'PENDING' if now < slot.deadline else 'SCHEDULER_START_MISSING'
    try:
        run, actual = utc(start.run_start), utc(start.actual_start)
        if (not start.occurrence_id or not start.run_id or start.slot_key != slot.key
                or utc(start.nominal) != slot.nominal or not slot.nominal <= run <= actual <= now):
            return 'SCHEDULER_START_INVALID'
    except (ValueError, TypeError):
        return 'SCHEDULER_START_INVALID'
    return 'ON_TIME' if actual <= slot.deadline else 'SCHEDULER_START_LATE'

@dataclass(frozen=True)
class Source:
    domain: str
    source_id: str
    source_date: date | None
    retrieved_at: datetime | None
    # A trusted upstream validator must supply this flag. Not authority by itself.
    validated: bool
    expected_date: date | None
    # Required for intraday; provided by upstream authorized data contract.
    observed_at: datetime | None = None
    max_age_seconds: int | None = None
    failure_reason: str | None = None

def assess_source(slot: Slot, source: Source, now: datetime, calendar: Calendar) -> dict:
    now = utc(now)
    result = {'domain':source.domain,'source_id':source.source_id,
              'source_date':source.source_date.isoformat() if source.source_date else None,
              'expected_date':source.expected_date.isoformat() if source.expected_date else None,
              'retrieved_at':None,'observed_at':None,'freshness':'UNVERIFIED','reason':None}
    reason = None
    if source.failure_reason:
        reason = source.failure_reason if source.failure_reason in REASON_CODES else 'OTHER_UNCLASSIFIED'
    elif not source.source_id or source.validated is not True:
        reason = 'SOURCE_UNVERIFIED'
    elif source.source_date is None or source.retrieved_at is None or source.expected_date is None:
        reason = 'SOURCE_MISSING'
    try:
        result['retrieved_at'] = iso(source.retrieved_at)
        result['observed_at'] = iso(source.observed_at)
        required = REQUIRED_DOMAIN[slot.cadence]
        if source.domain == required:
            expected = calendar.previous(slot.day) if slot.cadence == '07:30' else slot.day
            if source.expected_date != expected and reason is None:
                reason = 'SOURCE_DATE_MISMATCH'
        if reason is None:
            if source.source_date > now.astimezone(TAIPEI).date() or utc(source.retrieved_at) > now:
                reason = 'SOURCE_FUTURE'
            elif source.source_date != source.expected_date:
                reason = 'SOURCE_STALE' if source.source_date < source.expected_date else 'SOURCE_DATE_MISMATCH'
            elif source.domain == 'market_intraday':
                if (source.observed_at is None or type(source.max_age_seconds) is not int or source.max_age_seconds <= 0):
                    reason = 'SOURCE_UNVERIFIED'
                elif not (utc(source.observed_at) <= utc(source.retrieved_at) <= now) or utc(source.observed_at).astimezone(TAIPEI).date() != slot.day:
                    reason = 'SOURCE_TIMESTAMP_INVALID'
                elif (now - utc(source.observed_at)).total_seconds() > source.max_age_seconds:
                    reason = 'SOURCE_STALE'
    except (ValueError, TypeError, AttributeError):
        reason = reason or 'SOURCE_TIMESTAMP_INVALID'
    result['reason'] = reason
    result['freshness'] = 'VALID' if reason is None else ('STALE' if reason == 'SOURCE_STALE' else 'UNAVAILABLE')
    return result

@dataclass(frozen=True)
class SectionSpec:
    section_id: str
    title: str
    required_domains: tuple[str, ...]
    decision_sensitive: bool = False

@dataclass(frozen=True)
class SectionContent:
    text: str
    # Must be produced by existing, trusted report renderer; candidate does not invent analysis.
    validated: bool = False

def build_report(slot: Slot, calendar: Calendar, *, now: datetime, start: StartEvidence | None,
                 sources: tuple[Source, ...], sections: tuple[SectionSpec, ...],
                 content: Mapping[str, SectionContent], previous_state_valid: bool,
                 decision_gate_pass: bool, synthetic: bool) -> dict:
    if synthetic is not True:
        raise ValueError('CANDIDATE_SYNTHETIC_ONLY')
    if not calendar.trading(slot.day):
        raise ValueError('NON_TRADING_DAY')
    now = utc(now)
    timing = assess_start(slot, start, now)
    if now < slot.nominal or timing == 'PENDING':
        raise ValueError('REPORT_NOT_DUE')
    ids = [s.section_id for s in sections]
    if not ids or len(ids) != len(set(ids)) or any(not s.section_id or not s.title for s in sections):
        raise ValueError('INVALID_SECTION_REGISTRY')
    domains = [s.domain for s in sources]
    if len(domains) != len(set(domains)):
        raise ValueError('DUPLICATE_SOURCE_DOMAIN')
    rows = {s.domain: assess_source(slot,s,now,calendar) for s in sources}
    required = REQUIRED_DOMAIN[slot.cadence]
    for domain in {required, *(d for s in sections for d in s.required_domains)}:
        if domain not in rows:
            rows[domain] = {'domain':domain,'source_id':None,'source_date':None,'expected_date':None,'retrieved_at':None,'observed_at':None,'freshness':'UNAVAILABLE','reason':'SOURCE_MISSING'}
    gate = previous_state_valid is True and decision_gate_pass is True
    timing_ok = timing == 'ON_TIME'
    market_valid = rows[required]['freshness'] == 'VALID'
    rendered = []
    for spec in sections:
        item = content.get(spec.section_id)
        missing = [d for d in spec.required_domains if rows[d]['freshness'] != 'VALID']
        valid = bool(item and item.validated is True and isinstance(item.text,str) and item.text.strip() and spec.required_domains and not missing and timing_ok)
        if spec.decision_sensitive and (not gate or not market_valid):
            valid = False
        rendered.append({'id':spec.section_id,'title':spec.title,'status':'AVAILABLE' if valid else 'UNAVAILABLE',
                         'content':item.text if valid else '資料或決策前提不足；不提供此項分析。',
                         'missing_domains':missing,'decision_sensitive':spec.decision_sensitive})
    available = sum(r['status']=='AVAILABLE' for r in rendered)
    if not timing_ok:
        status = 'SCHEDULER_EXCEPTION'
    elif available == 0:
        status = 'DATA_UNAVAILABLE'
    elif not gate:
        status = 'DEGRADED'
    elif available == len(rendered) and market_valid and all(r['freshness']=='VALID' for r in rows.values()):
        status = 'COMPLETE'
    else:
        status = 'PARTIAL_VALID'
    reasons = sorted({r['reason'] for r in rows.values() if r['reason']} | ({timing} if not timing_ok else set()) | ({'STATE_GATE_BLOCKED'} if not gate else set()) | ({'SECTION_UNAVAILABLE'} if available != len(rendered) else set()))
    return {'schema':'RATE-REPORT-FIRST-CANDIDATE-V1','synthetic':True,'baseline':BASELINE,
            'slot':slot.key,'scheduled_time':iso(slot.nominal),'actual_start_time':iso(start.actual_start) if start and timing != 'SCHEDULER_START_INVALID' else None,
            'run_start_time':iso(start.run_start) if start and timing != 'SCHEDULER_START_INVALID' else None,
            'occurrence_id':start.occurrence_id if start and timing != 'SCHEDULER_START_INVALID' else None,
            'report_generated_time':iso(now),'report_delivery_time':None,'scheduler_status':timing,'report_status':status,
            'data_freshness':list(sorted(rows.values(),key=lambda r:r['domain'])),'section_completeness':{'expected':len(rendered),'rendered':len(rendered),'available':available},
            'sections':rendered,'failure_reasons':reasons,'previous_state_valid':previous_state_valid is True,'formal_gate_input_pass':decision_gate_pass is True,
            'state_write_authorized':False,'production_credit':0,'cer081_credit':0}

@dataclass(frozen=True)
class DeliveryReceipt:
    slot_key: str
    report_sha256: str
    delivered_at: datetime
    receipt_id: str
    synthetic: bool = True

def verify_delivery(slot: Slot, report: dict, receipt: DeliveryReceipt | None, now: datetime) -> dict:
    now=utc(now)
    generated=utc(datetime.fromisoformat(report['report_generated_time'].replace('Z','+00:00')))
    if report.get('slot') != slot.key or report.get('synthetic') is not True or report.get('scheduled_time') != iso(slot.nominal):
        raise ValueError('REPORT_SLOT_MISMATCH')
    if not slot.nominal <= generated <= now:
        raise ValueError('REPORT_TIME_INVALID')
    result={'slot':slot.key,'report_status':report['report_status'],'report_generated_time':iso(generated),'report_delivery_time':None,'receipt_id':None,'delivery_status':'PENDING' if now<slot.deadline else 'MISSING','production_credit':0,'cer081_credit':0}
    if receipt is None:
        return result
    delivered=utc(receipt.delivered_at)
    if receipt.synthetic is not True or receipt.slot_key!=slot.key or receipt.report_sha256!=digest(report) or not receipt.receipt_id or not generated<=delivered<=now:
        result['delivery_status']='INVALID_RECEIPT'
        return result
    result.update(report_delivery_time=iso(delivered),receipt_id=receipt.receipt_id,delivery_status='ON_TIME' if delivered<=slot.deadline else 'LATE')
    return result

def watchdog(slot: Slot, calendar: Calendar, *, now: datetime, start: StartEvidence | None, delivery: dict | None) -> str:
    if not calendar.trading(slot.day):
        return 'NO_REPORT_NON_TRADING_DAY'
    if utc(now)<slot.deadline:
        return 'WAIT'
    if assess_start(slot,start,now)!='ON_TIME':
        return 'SCHEDULER_EXCEPTION_REQUIRED'
    if not delivery or delivery.get('slot')!=slot.key or delivery.get('delivery_status')!='ON_TIME':
        return 'DELIVERY_EXCEPTION_REQUIRED'
    return 'NO_EXCEPTION'

def verify_three_days(calendar: Calendar, days: tuple[date,...], deliveries: tuple[dict,...]) -> dict:
    if len(days)!=3 or tuple(sorted(set(days)))!=days or not all(calendar.trading(d) for d in days) or any(calendar.previous(b)!=a for a,b in zip(days,days[1:])):
        raise ValueError('THREE_CONSECUTIVE_TRADING_DAYS_REQUIRED')
    expected={Slot(d,s).key for d in days for s in SLOTS}
    keys=[r.get('slot') for r in deliveries]
    if len(keys)!=len(set(keys)) or not set(keys)<=expected:
        raise ValueError('INVALID_DELIVERY_SET')
    receipt_ids=[r.get('receipt_id') for r in deliveries if r.get('delivery_status')=='ON_TIME']
    if None in receipt_ids or len(receipt_ids)!=len(set(receipt_ids)):
        raise ValueError('INVALID_RECEIPT_SET')
    ontime=sum(r.get('delivery_status')=='ON_TIME' for r in deliveries)
    return {'expected':12,'observed':len(keys),'on_time':ontime,'missing':sorted(expected-set(keys)), 'synthetic_delivery_target_met':ontime==12,'production_credit':0,'cer081_credit':0}
