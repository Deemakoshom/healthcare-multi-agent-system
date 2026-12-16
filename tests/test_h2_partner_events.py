from datetime import datetime, timedelta, timezone
import json

import pytest
from sqlalchemy import create_engine, text
from backend.agents.h2_partner_events import build_partner_events, load_critical_evidence, R08, R10
from backend.agents.h2_sources import from_csv, demo_services, ROOT, TABLES
from backend.h2_partner_local import preview, read_rows
from backend.hub_adapter import validate_message, ReplayLedger

NOW = datetime.fromisoformat('2026-12-05T10:42:00+02:00')


@pytest.fixture
def inputs():
    snapshots = from_csv(now=NOW, services=demo_services())
    roster = {s.facility_id:s.facility_group for s in snapshots}
    evidence = load_critical_evidence(json.loads((ROOT/'mock_integrations/critical_load_summaries.json').read_text()))
    return snapshots, roster, evidence


REPORT_TIME = NOW + timedelta(minutes=1)


def build(inputs, now=REPORT_TIME, **kw):
    s,r,e = inputs
    return build_partner_events(s, roster=r, critical_evidence=e, now=now, **kw)


def select(result, key):
    return [m for m in result['events'] if m['event_type']==key]


def test_official_contracts_and_totals(inputs):
    r = build(inputs)
    assert not r['sent'] and not r['suppressed']
    assert len(select(r,R08))==10 and len(select(r,R10))==1
    assert sum(m['payload']['critical_kw'] for m in select(r,R08))==525
    assert select(r,R10)[0]['payload']['available_beds']==388
    ledger=ReplayLedger()
    for m in r['events']:
        assert validate_message(m)==m['event_type']
        assert ledger.accept(m)=='accepted' and ledger.accept(m)=='duplicate'
    assert len({m['message_id'] for m in r['events']})==11
    assert len({m['correlation_id'] for m in r['events']})==1


def test_no_patient_or_facility_details_in_capacity(inputs):
    p=select(build(inputs),R10)[0]['payload']
    assert set(p)=={'dataset_id','facility_group','available_beds','window_start','window_end','source_ref','data_kind'}
    assert p['data_kind']=='observed'
    assert datetime.fromisoformat(p['window_start']) == NOW
    assert datetime.fromisoformat(p['window_end']) == REPORT_TIME


def test_zero_window_suppresses_only_r10(inputs):
    result = build(inputs, NOW)
    assert len(select(result, R08)) == 10
    assert not select(result, R10)
    assert result['suppressed'][-1]['reason'] == 'NON_POSITIVE_OBSERVATION_WINDOW'


@pytest.mark.parametrize('end', [NOW, NOW-timedelta(seconds=1), NOW.astimezone(timezone.utc)])
def test_hub_rejects_non_positive_r10_window(inputs, end):
    message = select(build(inputs), R10)[0]
    message['payload']['window_end'] = end.isoformat()
    with pytest.raises(ValueError, match='window_start must precede'):
        validate_message(message)


def test_expiry_exact_boundary(inputs):
    r=build(inputs,NOW+timedelta(minutes=10))
    assert not r['events'] and len(r['suppressed'])==11


def test_before_expiry_preserves_load_evidence(inputs):
    r=build(inputs,NOW+timedelta(minutes=9))
    p=select(r,R08)[0]['payload']
    assert datetime.fromisoformat(p['valid_until'])==NOW+timedelta(minutes=10)
    assert datetime.fromisoformat(p['observed_at'])==NOW


def test_missing_facility_blocks_group(inputs):
    s,r,e=inputs
    result=build((s[:-1],r,e))
    assert len(select(result,R08))==9 and not select(result,R10)
    assert result['suppressed'][-1]['facilities']==[s[-1].facility_id]


def test_missing_beds_blocks_group(inputs):
    s,r,e=inputs
    s[0].resources=[x for x in s[0].resources if x.resource_type!='general_bed']
    assert not select(build(inputs),R10)


def test_stale_beds_blocks_group(inputs):
    s,r,e=inputs
    bed=next(x for x in s[0].resources if x.resource_type=='general_bed')
    bed.valid_until=NOW
    assert not select(build(inputs),R10)


def test_future_beds_blocks_group(inputs):
    s,r,e=inputs
    bed=next(x for x in s[0].resources if x.resource_type=='general_bed')
    bed.observed_at=REPORT_TIME+timedelta(seconds=1)
    assert not select(build(inputs),R10)


def test_missing_load_no_fabrication(inputs):
    s,r,e=inputs
    e.pop(s[0].facility_id)
    result=build(inputs)
    assert len(select(result,R08))==9 and len(select(result,R10))==1
    assert result['suppressed'][0]['reason']=='MISSING_CRITICAL_LOAD_EVIDENCE'


def test_conflicting_load_blocks_only_r08(inputs):
    s,r,e=inputs
    e[s[0].facility_id].critical_kw+=1
    result=build(inputs)
    assert result['suppressed'][0]['reason']=='CRITICAL_LOAD_CONFLICT'
    assert len(select(result,R10))==1


def test_power_outage_does_not_erase_critical_demand_or_observed_beds(inputs):
    s,r,e=inputs
    s[0].readiness='uncertain'
    s[0].power.supply_state='unavailable'
    s[0].power.available_kw=0
    result=build(inputs)
    assert select(result,R08)[0]['payload']['critical_kw']==30
    assert select(result,R10)[0]['payload']['available_beds']==388


def test_zero_beds_is_valid_observed_count(inputs):
    s,r,e=inputs
    for item in s:
        next(x for x in item.resources if x.resource_type=='general_bed').available=0
    assert select(build(inputs),R10)[0]['payload']['available_beds']==0


def test_dataset_id_order_invariant_and_changes_on_new_evidence(inputs):
    s,r,e=inputs
    a=select(build(inputs),R10)[0]['payload']['dataset_id']
    b=select(build((s[::-1],r,e)),R10)[0]['payload']['dataset_id']
    assert a==b
    next(x for x in s[0].resources if x.resource_type=='general_bed').available-=1
    assert select(build(inputs),R10)[0]['payload']['dataset_id']!=a


@pytest.mark.parametrize('case',['duplicate','wrong_group','unknown','future','naive','bad_context','unknown_evidence'])
def test_bad_input_rejected(inputs,case):
    s,r,e=inputs
    now=NOW; kw={}
    if case=='duplicate': s.append(s[0])
    elif case=='wrong_group': r[s[0].facility_id]='OTHER'
    elif case=='unknown': r.pop(s[0].facility_id); e.pop(s[0].facility_id)
    elif case=='future': s[0].test_clock=NOW+timedelta(seconds=1)
    elif case=='naive': now=NOW.replace(tzinfo=None)
    elif case=='bad_context': kw={'correlation_id':'bad'}
    else: e['unknown']=next(iter(e.values()))
    with pytest.raises(ValueError): build(inputs,now,**kw)


def test_critical_fixture_duplicate_rejected():
    m=json.loads((ROOT/'mock_integrations/critical_load_summaries.json').read_text())
    with pytest.raises(ValueError,match='Duplicate'): load_critical_evidence([m[0],m[0]])


def test_sqlite_adapter_matches_csv_without_writes():
    e=create_engine('sqlite:///:memory:')
    try:
        with e.begin() as c:
            for name, rows in zip(TABLES,read_rows(ROOT)):
                keys=list(rows[0]); c.execute(text(f'CREATE TABLE {name} ('+','.join(f'{k} TEXT' for k in keys)+')'))
                c.execute(text(f'INSERT INTO {name} ('+','.join(keys)+') VALUES ('+','.join(':'+k for k in keys)+')'),rows)
        def payloads(r): return [m['payload'] for m in r['events']]
        assert payloads(preview(REPORT_TIME,engine=e))==payloads(preview(REPORT_TIME))
    finally: e.dispose()
