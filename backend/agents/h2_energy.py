"""Local R08 energy evidence replay. No network, DB writes or live notifications.

A first explicit R08 event can supersede a same-time baseline reading. Two
contradictory R08 readings at the same observation time cause uncertainty until
strictly newer current evidence arrives. Replay state is per instance, not durable.
"""
from dataclasses import dataclass
from datetime import datetime
import json

from backend.agents.h2_monitoring import monitor
from backend.hub_adapter import validate_message
from backend.schemas.internal import HospitalInput, HospitalSnapshot, Power


@dataclass(frozen=True)
class EnergyResult:
    status: str
    snapshot: HospitalSnapshot
    notify: tuple[str, ...]


def _signature(power: Power):
    return power.supply_state, power.backup_state, power.available_kw


class EnergyMonitor:
    """One facility, one local sequential replay. Use an explicit aware clock."""

    def __init__(self, data: HospitalInput, *, snapshot_version: int = 1):
        self._snapshot = monitor(data, snapshot_version=snapshot_version)
        self._messages: dict[str, str] = {}
        self._event_at: datetime | None = None
        self._conflict = False

    @property
    def snapshot(self):
        return self._snapshot.model_copy(deep=True)

    def _check_clock(self, now):
        if not isinstance(now, datetime) or now.utcoffset() is None:
            raise ValueError('Aware simulation clock required')
        if now < self._snapshot.test_clock:
            raise ValueError('Simulation clock cannot move backwards')

    def _refresh(self, now, status, power=None):
        old = self._snapshot
        data = old.model_dump(include=set(HospitalInput.model_fields), mode='python')
        data['test_clock'] = now
        if power is not None:
            data['power'] = power.model_dump(mode='python')
        candidate = monitor(HospitalInput.model_validate(data), snapshot_version=old.snapshot_version)
        if self._conflict:
            candidate.alerts.append('CONFLICTING_POWER_EVIDENCE')
        # Time alone does not invalidate a plan; changed evidence, readiness or
        # alerts does. No artificial extension of evidence windows.
        changed = candidate.model_dump(exclude={'test_clock','snapshot_version'}) != old.model_dump(exclude={'test_clock','snapshot_version'})
        if changed:
            candidate.snapshot_version += 1
        self._snapshot = candidate
        return EnergyResult(status, self.snapshot, ('H3','H5') if changed else ())

    def tick(self, now: datetime) -> EnergyResult:
        self._check_clock(now)
        return self._refresh(now, 'tick')

    def apply(self, message: dict, now: datetime) -> EnergyResult:
        self._check_clock(now)
        if validate_message(message) != 'energy.supply.status':
            raise ValueError('Expected R08 energy.supply.status')
        payload = dict(message['payload'])
        if payload.pop('facility_id') != self._snapshot.facility_id:
            raise ValueError('Energy event belongs to another facility')
        # The validated wire asset identifier is metadata, not a Power field.
        # Keep it in the original envelope for message identity checks.
        payload.pop('asset_id', None)
        power = Power.model_validate(payload)
        serialized = json.dumps(message, sort_keys=True, separators=(',', ':'), allow_nan=False)
        mid = message['message_id']
        if mid in self._messages:
            if self._messages[mid] != serialized:
                raise ValueError('Conflicting message ID')
            return self._refresh(now, 'duplicate')
        sent = datetime.fromisoformat(message['timestamp'].replace('Z', '+00:00'))
        if power.observed_at > now or sent > now or sent < power.observed_at:
            return self._refresh(now, 'future_or_invalid_time')
        if power.observed_at < self._snapshot.power.observed_at:
            self._messages[mid] = serialized
            return self._refresh(now, 'out_of_order')
        # A newer but expired observation must not silently leave an older
        # ready reading in place. Monitor the expired evidence as uncertain.
        same_event_time = self._event_at == power.observed_at
        if same_event_time:
            old = self._snapshot.power
            if self._conflict or _signature(old) != _signature(power):
                # Retain the earliest expiry; never extend trust via conflict.
                power = Power(source_ref='LOCAL-R08-CONFLICT', observed_at=power.observed_at,
                              valid_until=min(old.valid_until, power.valid_until),
                              supply_state='unknown', backup_state='unknown', available_kw=None)
                self._conflict = True
                status = 'conflict'
            else:
                # Equivalent evidence must not extend the validity window.
                power = old.model_copy(update={'valid_until': min(old.valid_until, power.valid_until)})
                status = 'equivalent'
        else:
            self._conflict = False
            self._event_at = power.observed_at
            status = 'accepted' if power.fresh(now) else 'expired'
        self._messages[mid] = serialized
        return self._refresh(now, status, power)
