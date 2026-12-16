from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
import json
from uuid import uuid4

import pytest
from backend.agents.h2_energy import EnergyMonitor
from backend.schemas.internal import HospitalInput

NOW = datetime.fromisoformat('2026-12-05T10:42:00+02:00')
ROOT = Path(__file__).resolve().parents[1]
EVENTS = json.loads((ROOT/'mock_integrations/energy_events.json').read_text(encoding='utf-8'))


def base(fac='FAC-DEMO-01', critical=30.0):
    e = dict(source_ref='LOCAL-BASE', observed_at=NOW, valid_until=NOW+timedelta(minutes=20))
    return HospitalInput(facility_id=fac, location=dict(lat=31.53, lon=35.1),
        facility_group='DEMO', critical_kw=critical, test_clock=NOW,
        resources=[dict(**e, resource_type='general_bed', total=60, available=23)],
        services=[dict(**e, care_need='emergency_department', readiness='ready')],
        power=dict(**e, supply_state='available', backup_state='available', available_kw=90.0))


def event(**changes):
    m = deepcopy(EVENTS[0]); m['message_id'] = str(uuid4()); m['payload'].update(changes)
    return m


def test_real_fixture_outage():
    h = EnergyMonitor(base()); r = h.apply(EVENTS[0], NOW)
    assert r.status == 'accepted' and r.snapshot.readiness == 'uncertain'
    assert r.snapshot.snapshot_version == 2 and r.notify == ('H3','H5')
    assert r.snapshot.resources[0].available == 23
    assert r.snapshot.power.source_ref == 'FIX-POWER-01'


def test_real_fixture_limited():
    h = EnergyMonitor(base('HOSP-LOCAL-03',40)); r = h.apply(EVENTS[2], NOW)
    assert r.snapshot.readiness == 'uncertain' and 'POWER_BELOW_CRITICAL_LOAD' in r.snapshot.alerts


def test_duplicate_and_id_collision():
    h = EnergyMonitor(base()); first = h.apply(EVENTS[0], NOW)
    again = h.apply(EVENTS[0], NOW)
    assert again.status == 'duplicate' and again.snapshot == first.snapshot and not again.notify
    m = deepcopy(EVENTS[0]); m['payload']['available_kw'] = 30
    with pytest.raises(ValueError, match='Conflicting message ID'): h.apply(m, NOW)
    assert h.snapshot == first.snapshot


def test_conflict_and_recovery():
    h = EnergyMonitor(base()); h.apply(EVENTS[0], NOW)
    m = event(supply_state='available',backup_state='available',available_kw=90)
    r = h.apply(m, NOW)
    assert r.status == 'conflict' and r.snapshot.readiness == 'uncertain'
    assert 'CONFLICTING_POWER_EVIDENCE' in r.snapshot.alerts
    assert h.apply(event(supply_state='available',backup_state='available',available_kw=90), NOW).status == 'conflict'
    later = NOW+timedelta(minutes=1)
    m = event(supply_state='available',backup_state='available',available_kw=90,observed_at=later.isoformat()); m['timestamp']=later.isoformat()
    r=h.apply(m,later)
    assert r.snapshot.readiness == 'ready' and 'CONFLICTING_POWER_EVIDENCE' not in r.snapshot.alerts


@pytest.mark.parametrize('reverse',[False,True])
def test_conflicting_order_safe(reverse):
    a=EVENTS[0]; b=event(supply_state='available',backup_state='available',available_kw=90)
    h=EnergyMonitor(base())
    for m in ([b,a] if reverse else [a,b]): r=h.apply(m,NOW)
    assert r.snapshot.readiness=='uncertain' and r.snapshot.power.available_kw is None


def test_old_event_cannot_override():
    h=EnergyMonitor(base()); first=h.apply(EVENTS[0],NOW)
    r=h.apply(event(observed_at=(NOW-timedelta(minutes=1)).isoformat(),supply_state='available',available_kw=90),NOW)
    assert r.status=='out_of_order' and r.snapshot==first.snapshot


def test_expired_new_reading_conservative():
    h=EnergyMonitor(base()); later=NOW+timedelta(minutes=2)
    m=event(observed_at=(NOW+timedelta(minutes=1)).isoformat(),valid_until=later.isoformat()); m['timestamp']=later.isoformat()
    r=h.apply(m,later)
    assert r.status=='expired' and r.snapshot.readiness=='uncertain'


def test_tick_expiry_once():
    h=EnergyMonitor(base()); r=h.tick(NOW+timedelta(minutes=20))
    assert r.snapshot.readiness=='uncertain' and r.notify==('H3','H5')
    r2=h.tick(NOW+timedelta(minutes=21)); assert not r2.notify and r2.snapshot.snapshot_version==r.snapshot.snapshot_version


def test_same_value_shorter_expiry():
    h=EnergyMonitor(base()); h.apply(EVENTS[0],NOW)
    r=h.apply(event(valid_until=(NOW+timedelta(minutes=5)).isoformat()),NOW)
    assert r.status=='equivalent' and r.snapshot.power.valid_until==NOW+timedelta(minutes=5)
    r=h.apply(event(valid_until=(NOW+timedelta(minutes=9)).isoformat()),NOW)
    assert r.snapshot.power.valid_until==NOW+timedelta(minutes=5) and not r.notify


def test_future_retry():
    h=EnergyMonitor(base()); later=NOW+timedelta(minutes=1)
    m=event(observed_at=later.isoformat()); m['timestamp']=later.isoformat()
    assert h.apply(m,NOW).status=='future_or_invalid_time'
    assert h.apply(m,later).status=='accepted'


@pytest.mark.parametrize('change',[{'facility_id':'HOSP-LOCAL-02'},{'available_kw':-5},{'backup_state':'bad'}])
def test_invalid_no_mutation(change):
    h=EnergyMonitor(base()); before=h.snapshot
    with pytest.raises(ValueError): h.apply(event(**change),NOW)
    assert h.snapshot==before


def test_invalid_envelope():
    h=EnergyMonitor(base()); m=event(); m['relationship_id']='R10'
    with pytest.raises(ValueError): h.apply(m,NOW)


def test_no_clock_rewind_or_naive():
    h=EnergyMonitor(base())
    for t in (NOW-timedelta(seconds=1), NOW.replace(tzinfo=None)):
        with pytest.raises(ValueError): h.tick(t)


def test_returned_snapshot_isolated():
    h=EnergyMonitor(base()); r=h.apply(EVENTS[0],NOW); r.snapshot.resources[0].available=0
    assert h.snapshot.resources[0].available==23


def test_optional_asset_id_kept_in_message_identity():
    h = EnergyMonitor(base())
    m = event(asset_id='POWER-ASSET-DEMO-01')
    r = h.apply(m, NOW)
    assert r.status == 'accepted' and r.snapshot.readiness == 'uncertain'
    assert h.apply(m, NOW).status == 'duplicate'
    m['payload']['asset_id'] = 'POWER-ASSET-DEMO-02'
    with pytest.raises(ValueError, match='Conflicting message ID'):
        h.apply(m, NOW)


@pytest.mark.parametrize('asset', ['', None, 123])
def test_invalid_asset_id_rejected(asset):
    h = EnergyMonitor(base())
    before = h.snapshot
    with pytest.raises(ValueError):
        h.apply(event(asset_id=asset), NOW)
    assert h.snapshot == before
