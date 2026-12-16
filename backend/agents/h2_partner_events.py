"""Build synthetic outgoing R08/R10 events, without transport or writes.

Critical demand is independent of supply. R10 reports observed general beds,
not routing eligibility or forecast capacity. A complete authoritative roster
is required to prevent a missing facility from silently shrinking a group.
"""
from collections import defaultdict
from datetime import datetime
from hashlib import sha256
import json
from uuid import uuid4

from backend.schemas.internal import Evidence, HospitalSnapshot, Number, Str
from backend.hub_adapter import CATALOG, validate_message

R08 = 'healthcare.critical_load.summary'
R10 = 'healthcare.capacity.summary'


class CriticalLoadEvidence(Evidence):
    facility_id: Str
    critical_kw: Number


def aware(now):
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise ValueError('Aware simulation clock required')
    return now


def load_critical_evidence(messages):
    """Extract explicit dated evidence from official simulated R08 fixtures.

    Do not derive its freshness from incoming power status or the replay clock.
    Reject ambiguous duplicate facility records (no selection by arrival order).
    """
    evidence = {}
    for m in messages:
        if validate_message(m) != R08:
            raise ValueError('Expected outgoing R08 critical load evidence')
        e = CriticalLoadEvidence.model_validate(m['payload'])
        if datetime.fromisoformat(m['timestamp'].replace('Z', '+00:00')) < e.observed_at:
            raise ValueError('Fixture timestamp precedes load observation')
        if e.facility_id in evidence:
            raise ValueError('Duplicate critical load evidence')
        evidence[e.facility_id] = e
    return evidence


def _envelope(key, payload, now, scenario_id, correlation_id):
    c = CATALOG[key]
    m = dict(schema_version='3.0', message_id=str(uuid4()), correlation_id=correlation_id,
             message_type='event', source_module=c['source_agent_id'].split('.')[0],
             source_agent_id=c['source_agent_id'], target_module=c['target_agent_id'].split('.')[0],
             relationship_id=c['rid'], event_type=key, timestamp=now.isoformat(),
             simulated=True, scenario_id=scenario_id, payload=payload)
    validate_message(m)
    return m


def build_partner_events(snapshots, *, roster, critical_evidence, now,
                         scenario_id='SCN-h2-partner-replay', correlation_id=None):
    """Return validated local envelopes and explicit suppressions.

    roster maps every directory facility ID to its group (not inferred from
    available snapshots). R10 windows cover observed sample times through the
    report clock, not future validity. A zero-duration window is suppressed.
    No forecast, patient/incident information, or readiness inference is used.
    Repeated calls generate new message IDs; durable dedup is a later layer.
    """
    now = aware(now)
    correlation_id = str(uuid4()) if correlation_id is None else correlation_id
    if not roster or any(not isinstance(k, str) or not k.strip() or not isinstance(v, str) or not v.strip() for k,v in roster.items()):
        raise ValueError('Complete nonempty facility roster required')
    if set(critical_evidence) - set(roster):
        raise ValueError('Unknown facility in critical load evidence')
    # Validate context even when no messages are emitted.
    from backend.hub_adapter import uuid4 as valid_uuid4
    if not valid_uuid4(correlation_id) or not isinstance(scenario_id, str) or not scenario_id.startswith('SCN-'):
        raise ValueError('Invalid simulated context')
    indexed = {}
    for item in snapshots:
        s = HospitalSnapshot.model_validate(item.model_dump())
        if s.facility_id in indexed:
            raise ValueError('Duplicate facility snapshot')
        if roster.get(s.facility_id) != s.facility_group:
            raise ValueError('Unknown facility or group mismatch')
        if s.test_clock > now:
            raise ValueError('Future snapshot clock')
        indexed[s.facility_id] = s
    events, suppressed = [], []
    groups = defaultdict(list)
    for fid, group in sorted(roster.items()):
        groups[group].append(fid)
        s = indexed.get(fid)
        e = critical_evidence.get(fid)
        reason = None
        if s is None: reason = 'MISSING_SNAPSHOT'
        elif e is None: reason = 'MISSING_CRITICAL_LOAD_EVIDENCE'
        else:
            e = CriticalLoadEvidence.model_validate(e.model_dump() if isinstance(e, CriticalLoadEvidence) else e)
            if e.facility_id != fid or e.critical_kw != s.critical_kw:
                reason = 'CRITICAL_LOAD_CONFLICT'
            elif not e.fresh(now): reason = 'CRITICAL_LOAD_NOT_CURRENT'
        if reason:
            suppressed.append(dict(relationship_id='R08', facility_id=fid, reason=reason))
        else:
            events.append(_envelope(R08, e.model_dump(mode='json'), now, scenario_id, correlation_id))
    for group, ids in sorted(groups.items()):
        rows, missing = [], []
        for fid in ids:
            s = indexed.get(fid)
            r = next((x for x in s.resources if x.resource_type == 'general_bed'), None) if s else None
            if r is None or not r.fresh(now): missing.append(fid)
            else: rows.append((fid, r))
        if missing:
            suppressed.append(dict(relationship_id='R10', facility_group=group,
                                   reason='INCOMPLETE_CURRENT_GENERAL_BEDS', facilities=missing))
            continue
        window_start = min(r.observed_at for _, r in rows)
        if window_start >= now:
            suppressed.append(dict(relationship_id='R10', facility_group=group,
                                   reason='NON_POSITIVE_OBSERVATION_WINDOW'))
            continue
        evidence = [(fid, r.model_dump(mode='json')) for fid,r in rows]
        fingerprint = sha256(json.dumps([group,evidence], sort_keys=True, separators=(',',':')).encode()).hexdigest()
        p = dict(dataset_id='H2-CAP-'+fingerprint[:24], facility_group=group,
                 available_beds=sum(r.available for _,r in rows),
                 window_start=window_start.isoformat(), window_end=now.isoformat(),
                 source_ref='H2-GENERAL-BED-'+fingerprint, data_kind='observed')
        events.append(_envelope(R10, p, now, scenario_id, correlation_id))
    return dict(simulated=True, sent=False, events=events, suppressed=suppressed)
