"""H5 - Preparation & Handover Agent.

Deterministic, rule-based evidence evaluation and an explicit lifecycle state
machine for one transport plan version. The module is stateless and performs
no external action: it does not create or simulate approvals, does not send
Hub requests, does not dispatch resources and does not record arrivals on its
own. The Coordinator and Hub Adapter own those actions and call the lifecycle
functions below with the evidence they received.

No LLM is used. Reception free text is never parsed; only structured Reception
fields are evaluated. Every decision carries explicit Findings so it can be
explained and audited.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable, Literal, Optional

from backend.schemas.internal import (
    PreparationInput,
    PreparationResult,
    TransportPlan,
    Reason,
    Reassessment,
    Reception,
    Approval,
    HospitalSnapshot,
    DispatchResult,
    Handover,
    Evidence,
    approval_gate,
)

Outcome = Literal['invalidate', 'hold', 'awaiting_approval']

# Precedence when several findings exist: invalidation beats hold, which beats
# waiting for approval. Ties resolve to the first finding in evaluation order,
# so the selected reason is deterministic.
_PRECEDENCE = {'invalidate': 3, 'hold': 2, 'awaiting_approval': 1}
_STATE_FOR_OUTCOME = {
    'invalidate': 'invalidated',
    'hold': 'hold',
    'awaiting_approval': 'awaiting_approval',
}

# Full upstream set. Used when no failed check is supplied, which keeps the
# behaviour of the shared reassessment example unchanged.
REASSESSMENT_TARGETS = ('H2', 'H3', 'H4')
_ROUTE_ONLY_PREFIXES = ('route.', 'reservation.', 'plan.valid_until', 'road_state_version')

# Finite state machine for the dispatch and handover lifecycle only.
# Decision states (hold, awaiting_approval, invalidated) are produced by prepare()
# and are terminal for lifecycle transitions.
LIFECYCLE_TRANSITIONS: dict[str, frozenset[str]] = {
    'approved': frozenset({'dispatch_requested'}),
    'dispatch_requested': frozenset({'dispatched'}),
    'dispatched': frozenset({'handed_over'}),
    'handed_over': frozenset(),
}


class LifecycleError(ValueError):
    """A lifecycle transition was requested without the evidence it requires."""


class StaleStateError(LifecycleError):
    """The result does not belong to the plan version or context supplied."""


class IllegalTransitionError(LifecycleError):
    """The requested transition is not allowed by the lifecycle state machine."""


@dataclass(frozen=True)
class Finding:
    outcome: Outcome
    code: Reason
    check: str
    detail: str

    def as_dict(self) -> dict[str, str]:
        return {'outcome': self.outcome, 'reason_code': self.code, 'check': self.check, 'detail': self.detail}


@dataclass(frozen=True)
class Decision:
    """Full explanation of one prepare() decision."""
    result: PreparationResult
    findings: tuple[Finding, ...]
    evidence_refs: tuple[str, ...]

    def explain(self) -> list[dict[str, str]]:
        return [f.as_dict() for f in self.findings]


@dataclass(frozen=True)
class WasteDecision:
    state: Literal['hold', 'authorized']
    reason_code: Optional[Reason]
    pickup_id: Optional[str]
    facility_id: Optional[str]
    detail: str = ''


# ---------------------------------------------------------------------------
# Small validators
# ---------------------------------------------------------------------------

def _nonblank(value: object) -> bool:
    return isinstance(value, str) and value.strip() != ''


def _finite_positive(value: object) -> bool:
    """Accept real numbers only. Rejects bool, NaN, inf, strings, zero and negatives."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(value) and value > 0


def _time_state(ev: Evidence, now: datetime) -> Literal['fresh', 'expired', 'future']:
    if now >= ev.valid_until:
        return 'expired'
    if ev.observed_at > now:
        return 'future'
    return 'fresh'


def _same_plan(obj, plan: TransportPlan) -> bool:
    """Reception and Approval both carry plan and incident identity fields."""
    return (obj.plan_id, obj.plan_version, obj.incident_id, obj.facility_id) == (
        plan.plan_id, plan.plan_version, plan.context.incident_id, plan.facility_id,
    )


# ---------------------------------------------------------------------------
# Evidence evaluation (rule-based, every failure recorded)
# ---------------------------------------------------------------------------

def _plan_findings(data: PreparationInput) -> list[Finding]:
    plan, now = data.plan, data.now
    out: list[Finding] = []
    if now >= plan.valid_until:
        out.append(Finding('invalidate', 'STALE_DATA', 'plan.valid_until', 'transport plan expired'))
    if now >= plan.route.valid_until:
        out.append(Finding('invalidate', 'STALE_DATA', 'route.valid_until', 'route expired'))
    if now >= plan.reservation.expires_at:
        out.append(Finding('invalidate', 'STALE_DATA', 'reservation.expires_at', 'transport reservation expired'))
    if data.current_road_state_version != plan.route.road_state_version:
        out.append(Finding(
            'invalidate', 'STALE_DATA', 'road_state_version',
            f'road state changed {plan.route.road_state_version} -> {data.current_road_state_version}',
        ))
    return out


def _snapshot_findings(plan: TransportPlan, snap: HospitalSnapshot, now: datetime) -> list[Finding]:
    if snap.facility_id != plan.facility_id:
        return [Finding('hold', 'CONFLICT', 'snapshot.facility_id', 'snapshot belongs to another facility')]

    out: list[Finding] = []
    if snap.snapshot_version != plan.snapshot_version:
        out.append(Finding(
            'invalidate', 'STALE_DATA', 'snapshot.snapshot_version',
            f'plan built on snapshot {plan.snapshot_version}, current is {snap.snapshot_version}',
        ))
    if snap.readiness != 'ready':
        out.append(Finding('invalidate', 'SERVICE_UNAVAILABLE', 'snapshot.readiness',
                           f'hospital readiness is {snap.readiness}'))

    resources = {r.resource_type: r for r in snap.resources}
    for rtype, need in plan.resource_demand.items():
        r = resources.get(rtype)
        if r is not None and _time_state(r, now) == 'future':
            out.append(Finding('hold', 'CONFLICT', f'resource.{rtype}', 'resource evidence observed after evaluation time'))
        elif r is None or _time_state(r, now) != 'fresh':
            out.append(Finding('invalidate', 'STALE_DATA', f'resource.{rtype}',
                               'resource evidence missing or not fresh'))
        elif r.available < need:
            out.append(Finding('invalidate', 'INSUFFICIENT_CAPACITY', f'resource.{rtype}',
                               f'available {r.available} below demand {need}'))

    services = {s.care_need: s for s in snap.services}
    for need in plan.care_needs:
        s = services.get(need)
        if s is not None and _time_state(s, now) == 'future':
            out.append(Finding('hold', 'CONFLICT', f'service.{need}', 'service evidence observed after evaluation time'))
        elif s is None or _time_state(s, now) != 'fresh':
            out.append(Finding('invalidate', 'STALE_DATA', f'service.{need}',
                               'service evidence missing or not fresh'))
        elif s.readiness != 'ready':
            out.append(Finding('invalidate', 'SERVICE_UNAVAILABLE', f'service.{need}',
                               f'service readiness is {s.readiness}'))

    power = snap.power
    if _time_state(power, now) == 'future':
        out.append(Finding('hold', 'CONFLICT', 'power', 'power evidence observed after evaluation time'))
    elif _time_state(power, now) != 'fresh':
        out.append(Finding('invalidate', 'STALE_DATA', 'power', 'power evidence missing or not fresh'))
    elif power.supply_state == 'unavailable' and power.backup_state == 'unknown':
        out.append(Finding('invalidate', 'SERVICE_UNAVAILABLE', 'power',
                           'power unavailable with unknown backup'))
    return out


def _reception_findings(plan: TransportPlan, rec: Optional[Reception], now: datetime) -> list[Finding]:
    if rec is None:
        return [Finding('hold', 'INVALID_INPUT', 'reception.missing', 'no hospital reception evidence')]
    if not _same_plan(rec, plan):
        return [Finding('hold', 'CONFLICT', 'reception.identity',
                        'reception refers to another incident, facility or plan version')]

    state = _time_state(rec, now)
    if state == 'future':
        return [Finding('hold', 'CONFLICT', 'reception.observed_at', 'reception observed after evaluation time')]
    if state == 'expired':
        return [Finding('invalidate', 'STALE_DATA', 'reception.valid_until', 'reception evidence expired')]

    count_known = rec.confirmed_patient_count is not None
    count_short = count_known and rec.confirmed_patient_count < plan.patient_count

    if rec.status == 'rejected':
        return [Finding('invalidate', 'REJECTED', 'reception.status', 'hospital rejected the plan')]
    if rec.status == 'partial':
        code: Reason = 'INSUFFICIENT_CAPACITY' if count_short else 'SERVICE_UNAVAILABLE'
        return [Finding('hold', code, 'reception.status', 'partial reception is not confirmed')]
    if rec.status == 'uncertain':
        return [Finding('hold', 'SERVICE_UNAVAILABLE', 'reception.status', 'hospital reception is uncertain')]

    # status == 'confirmed'
    if not count_known:
        return [Finding('hold', 'INVALID_INPUT', 'reception.confirmed_patient_count',
                        'confirmed patient count is unknown')]
    if count_short:
        return [Finding('hold', 'INSUFFICIENT_CAPACITY', 'reception.confirmed_patient_count',
                        f'confirmed {rec.confirmed_patient_count} below plan {plan.patient_count}')]
    missing = sorted(set(plan.care_needs) - set(rec.confirmed_needs))
    if missing:
        return [Finding('hold', 'SERVICE_UNAVAILABLE', 'reception.confirmed_needs',
                        f'unconfirmed services: {missing}')]
    return []


def _approval_findings(plan: TransportPlan, rec: Reception, appr: Optional[Approval], now: datetime) -> list[Finding]:
    if appr is None:
        return [Finding('awaiting_approval', 'APPROVAL_REQUIRED', 'approval.missing',
                        'human approval not provided')]
    if not _same_plan(appr, plan) or appr.response_id != rec.response_id:
        return [Finding('awaiting_approval', 'CONFLICT', 'approval.identity',
                        'approval refers to another plan version, facility, incident or reception')]
    if not _nonblank(appr.approval_ref):
        return [Finding('awaiting_approval', 'APPROVAL_REQUIRED', 'approval.approval_ref',
                        'approval reference is blank')]
    if not appr.approved:
        return [Finding('hold', 'REJECTED', 'approval.approved', 'human approval explicitly declined')]
    if appr.approved_at > now or appr.approved_at < rec.observed_at:
        return [Finding('awaiting_approval', 'CONFLICT', 'approval.approved_at',
                        'approval time outside the reception evidence window')]
    if now >= appr.valid_until:
        return [Finding('awaiting_approval', 'STALE_DATA', 'approval.valid_until', 'approval expired')]
    return []


def evaluate(data: PreparationInput) -> list[Finding]:
    """Return every failed check in deterministic order. Empty list means all evidence passes."""
    plan, now = data.plan, data.now
    if now < plan.context.test_clock:
        # Time-based rules are meaningless before the scenario clock; stop here.
        return [Finding('hold', 'INVALID_INPUT', 'now', 'evaluation time precedes the scenario clock')]
    findings = _plan_findings(data)
    findings += _snapshot_findings(plan, data.current_snapshot, now)

    rec = getattr(data, 'reception', None)
    rec_findings = _reception_findings(plan, rec, now)
    findings += rec_findings
    if not rec_findings and rec is not None:
        findings += _approval_findings(plan, rec, getattr(data, 'approval', None), now)

    # Final deterministic gate from the shared contract. It must agree with the checks above.
    if not findings and not approval_gate(data):
        findings.append(Finding('hold', 'CONFLICT', 'approval_gate', 'shared approval gate rejected the evidence'))
    return findings


def _evidence_refs(data: PreparationInput, kept_rec: Optional[Reception], kept_appr: Optional[Approval]) -> tuple[str, ...]:
    refs: set[str] = {data.plan.route.source_ref, data.plan.reservation.source_ref,
                      data.plan.reservation.capacity_source_ref}
    if kept_rec is not None:
        refs.add(kept_rec.source_ref)
    if kept_appr is not None:
        refs.add(kept_appr.approval_ref)
    for r in data.current_snapshot.resources:
        if r.resource_type in data.plan.resource_demand:
            refs.add(r.source_ref)
    for s in data.current_snapshot.services:
        if s.care_need in data.plan.care_needs:
            refs.add(s.source_ref)
    refs.add(data.current_snapshot.power.source_ref)
    return tuple(sorted(refs))


def decide(data: PreparationInput) -> Decision:
    """Evaluate evidence and build the decision with its full explanation."""
    plan = data.plan
    findings = evaluate(data)

    rec = getattr(data, 'reception', None)
    appr = getattr(data, 'approval', None)
    kept_rec = rec if rec is not None and _same_plan(rec, plan) else None
    kept_appr = (
        appr
        if appr is not None and _same_plan(appr, plan) and kept_rec is not None
        and appr.response_id == kept_rec.response_id
        else None
    )

    if not findings:
        state, reason = 'approved', None
    else:
        top = max(findings, key=lambda f: _PRECEDENCE[f.outcome])
        state, reason = _STATE_FOR_OUTCOME[top.outcome], top.code

    result = PreparationResult(
        context=plan.context,
        plan_id=plan.plan_id,
        plan_version=plan.plan_version,
        state=state,
        reception=kept_rec,
        approval=kept_appr,
        reason_code=reason,
    )
    return Decision(result=result, findings=tuple(findings),
                    evidence_refs=_evidence_refs(data, kept_rec, kept_appr))


def prepare(data: PreparationInput) -> PreparationResult:
    """Decide the preparation state for one plan version.

    Returns only hold, awaiting_approval, approved or invalidated. Dispatch and
    handover states are produced by the lifecycle functions, never here, because
    the foundation workflow forbids them.
    """
    return decide(data).result


# ---------------------------------------------------------------------------
# Reassessment (adaptive targets, explicit actions)
# ---------------------------------------------------------------------------

def reassessment_targets(failed_checks: Optional[Iterable[str]]) -> list[str]:
    """Upstream agents to reassess for the failed checks.

    Route, reservation, plan expiry and road changes require H3 (ranking) and H4
    (routes and reservations). Hospital evidence changes require H2 (monitoring),
    H3 and H4. With no checks supplied, the conservative full set is returned.
    """
    if not failed_checks:
        return list(REASSESSMENT_TARGETS)
    targets: set[str] = set()
    for check in failed_checks:
        if check.startswith(_ROUTE_ONLY_PREFIXES):
            targets |= {'H3', 'H4'}
        else:
            targets |= set(REASSESSMENT_TARGETS)
    return [t for t in REASSESSMENT_TARGETS if t in targets]


def reassessment_actions(failed_checks: Iterable[str]) -> list[str]:
    """Human-readable recommended actions for each failed check."""
    actions: list[str] = []
    for check in failed_checks:
        if check == 'road_state_version':
            actions.append('H4: plan a new route for the current road_state_version; H3: re-rank with the new routes')
        elif check in ('route.valid_until', 'plan.valid_until'):
            actions.append('H4: request a fresh route; H3: re-rank candidates on current routes')
        elif check == 'reservation.expires_at':
            actions.append('H4: re-reserve transport capacity through C4 and reconcile the expired reservation')
        elif check == 'snapshot.readiness':
            actions.append('H2: confirm hospital readiness; H3: exclude or re-rank the facility')
        elif check == 'snapshot.snapshot_version' or check.startswith(('resource.', 'service.', 'power')):
            actions.append('H2: refresh the hospital snapshot; H3: re-rank with fresh resources; H4: re-route if the facility changes')
        elif check.startswith('reception.'):
            actions.append('Request a new hospital reception from the facility; H3: re-rank without the rejected facility')
        else:
            actions.append(f'Review the failed check {check} before re-planning')
    return list(dict.fromkeys(actions))


def invalidate(
    plan: TransportPlan,
    reason_code: Reason,
    trigger_ref: str,
    failed_checks: Optional[Iterable[str]] = None,
) -> Reassessment:
    """Build the reassessment request for an invalidated plan version.

    Without failed_checks the full upstream set is requested, which matches the
    shared reassessment example. With failed_checks the targets are narrowed.
    """
    return Reassessment(
        context=plan.context,
        plan_id=plan.plan_id,
        plan_version=plan.plan_version,
        reason_code=reason_code,
        trigger_ref=trigger_ref,
        targets=reassessment_targets(failed_checks),
    )


def needs_c4_reconciliation(result: PreparationResult) -> bool:
    """True when a resource may already be moving, so it cannot simply be recalled."""
    return result.state in ('dispatch_requested', 'dispatched', 'handed_over')


# ---------------------------------------------------------------------------
# Lifecycle state machine (evidence-checked, idempotent, no external action)
# ---------------------------------------------------------------------------

def _advance(result: PreparationResult, to: str, **changes) -> PreparationResult:
    if to not in LIFECYCLE_TRANSITIONS.get(result.state, frozenset()):
        raise IllegalTransitionError(f'transition {result.state} -> {to} is not allowed')
    return PreparationResult(**{**result.model_dump(), 'state': to, **changes})


def _require_same_plan(result: PreparationResult, plan: TransportPlan) -> None:
    if (result.plan_id, result.plan_version) != (plan.plan_id, plan.plan_version):
        raise StaleStateError('result refers to another plan or plan version')
    if result.context != plan.context:
        raise StaleStateError('result context does not match the plan context (incident, correlation, scenario, clock)')


def request_dispatch(data: PreparationInput) -> PreparationResult:
    """Re-check all evidence immediately before dispatch.

    Only an approved result may move to dispatch_requested. Nothing is sent here.
    Deterministic: the same input always yields the same result.
    """
    result = prepare(data)
    if result.state != 'approved':
        return result
    return _advance(result, 'dispatch_requested')


def record_dispatch_completed(
    result: PreparationResult,
    plan: TransportPlan,
    dispatch: DispatchResult,
    now: datetime,
) -> PreparationResult:
    """Record completed dispatch evidence.

    Temporal rules enforced:
      reception.observed_at <= approval.approved_at <= dispatched_at < approval.valid_until
      dispatched_at <= now, and dispatched_at < plan.valid_until
    Replaying the identical dispatch returns the existing result unchanged.
    """
    _require_same_plan(result, plan)

    if result.state in ('dispatched', 'handed_over'):
        if result.dispatch == dispatch:
            return result
        raise LifecycleError('a different dispatch is already recorded for this plan version')
    if result.state != 'dispatch_requested':
        raise IllegalTransitionError(
            f'completed dispatch requires dispatch_requested, got {result.state}; '
            'an approval alone is not a dispatch'
        )
    if result.reception is None or result.approval is None:
        raise LifecycleError('dispatch_requested result lacks reception or approval evidence')

    if not _nonblank(dispatch.dispatch_id):
        raise LifecycleError('dispatch_id is blank')
    if dispatch.resource_id != plan.reservation.resource_id:
        raise LifecycleError('dispatched resource does not match the reserved resource')
    if dispatch.dispatched_at > now:
        raise LifecycleError('dispatch time is in the future')

    approval = result.approval
    if dispatch.dispatched_at < approval.approved_at:
        raise LifecycleError('dispatch happened before the human approval')
    if dispatch.dispatched_at < result.reception.observed_at:
        raise LifecycleError('dispatch happened before the reception evidence was observed')
    if dispatch.dispatched_at >= approval.valid_until:
        raise LifecycleError('approval had expired at the time of dispatch')
    if dispatch.dispatched_at >= plan.valid_until:
        raise LifecycleError('plan had expired at the time of dispatch; reconcile with C4')

    return _advance(result, 'dispatched', dispatch=dispatch)


def record_handover(result: PreparationResult, arrival: Handover, now: datetime) -> PreparationResult:
    """Record handover only after verified arrival evidence for a completed dispatch.

    An approval, a dispatch request or an ACK is not proof of dispatch and cannot
    reach handed_over. Replaying the identical arrival returns the result unchanged.
    """
    if result.state == 'handed_over':
        if result.handover == arrival:
            return result
        raise LifecycleError('a different arrival is already recorded for this plan version')
    if result.state != 'dispatched' or result.dispatch is None or result.reception is None:
        raise IllegalTransitionError(
            f'handover requires a completed dispatch, got {result.state}; '
            'an approval, dispatch request or ACK is not proof of dispatch'
        )
    if arrival.dispatch_id != result.dispatch.dispatch_id:
        raise LifecycleError('arrival evidence refers to another dispatch')
    if (arrival.plan_id, arrival.plan_version) != (result.plan_id, result.plan_version):
        raise StaleStateError('arrival refers to another plan version')
    if arrival.incident_id != result.context.incident_id:
        raise StaleStateError('arrival refers to another incident')
    if arrival.facility_id != result.reception.facility_id:
        raise LifecycleError('arrival refers to another facility')
    if not result.dispatch.dispatched_at <= arrival.completed_at <= now:
        raise LifecycleError('arrival time is outside the dispatch window or in the future')
    return _advance(result, 'handed_over', handover=arrival)


# ---------------------------------------------------------------------------
# R12 medical waste (separate from patient transport)
# ---------------------------------------------------------------------------

def authorize_medical_waste(
    *,
    pickup_id: str,
    facility_id: str,
    quantity_kg: float,
    dedicated_service: bool,
    dedicated_capacity_kg: float,
    healthcare_approval_ref: Optional[str],
    waste_operator_approval_ref: Optional[str],
    transport_approval_ref: Optional[str] = None,
) -> WasteDecision:
    """Decide whether a medical waste collection may proceed.

    Input validation first: identities must be non-blank, quantities and capacity
    must be finite positive real numbers, and dedicated_service must be a bool.
    Then: dedicated service, capacity, both separate approvals, and no reuse of
    patient-transport or identical approval references.
    """
    def hold(code: Reason, detail: str) -> WasteDecision:
        return WasteDecision('hold', code, pickup_id if _nonblank(pickup_id) else None,
                             facility_id if _nonblank(facility_id) else None, detail)

    if not _nonblank(pickup_id) or not _nonblank(facility_id):
        return hold('INVALID_INPUT', 'pickup_id and facility_id must be non-blank')
    if not isinstance(dedicated_service, bool):
        return hold('INVALID_INPUT', 'dedicated_service must be a boolean')
    if not _finite_positive(quantity_kg):
        return hold('INVALID_INPUT', 'quantity_kg must be a finite number greater than zero')
    if not _finite_positive(dedicated_capacity_kg):
        return hold('INVALID_INPUT', 'dedicated_capacity_kg must be a finite number greater than zero')

    if not dedicated_service:
        return hold('SERVICE_UNAVAILABLE', 'dedicated medical waste service is not available')
    if quantity_kg > dedicated_capacity_kg:
        return hold('INSUFFICIENT_CAPACITY', f'{quantity_kg} kg exceeds dedicated capacity {dedicated_capacity_kg} kg')

    hc = healthcare_approval_ref.strip() if _nonblank(healthcare_approval_ref) else None
    wo = waste_operator_approval_ref.strip() if _nonblank(waste_operator_approval_ref) else None
    if hc is None or wo is None:
        return hold('APPROVAL_REQUIRED', 'hospital-operations and Waste operator approvals are both required')

    tr = transport_approval_ref.strip() if _nonblank(transport_approval_ref) else None
    if hc == wo:
        return hold('CONFLICT', 'hospital and Waste operator approvals must be separate references')
    if tr is not None and tr in (hc, wo):
        return hold('CONFLICT', 'patient-transport approval cannot authorise medical waste')

    return WasteDecision('authorized', None, pickup_id.strip(), facility_id.strip(), 'all waste checks passed')


def verify_waste_task_scheduled(
    message: dict,
    pickup_id: str,
    expected_correlation_id: Optional[str] = None,
) -> bool:
    """Validate a completed Hub R12 scheduling response for this pickup.

    Hub v3.0 defines ``collection_state`` as ``simulated_scheduled`` for this
    completed task response. This means scheduling completed; it is not proof
    that physical collection took place. The shared Hub validator checks the
    envelope, R12 relationship, source/target identity, and payload schema.
    """
    if not isinstance(message, dict) or not _nonblank(pickup_id):
        return False
    try:
        from backend.hub_adapter import validate_message
        contract = validate_message(message)
    except ValueError:
        return False
    if contract != 'waste.medical_waste.collect':
        return False
    payload = message.get('payload')
    if not isinstance(payload, dict):
        return False
    if expected_correlation_id is not None and message.get('correlation_id') != expected_correlation_id:
        return False
    return (
        message.get('message_type') == 'task_status'
        and message.get('status') == 'completed'
        and message.get('source_module') == 'waste'
        and message.get('target_module') == 'healthcare'
        and message.get('simulated') is True
        and payload.get('task_type') == 'waste.medical_waste.collect'
        and payload.get('pickup_id') == pickup_id
        and _nonblank(payload.get('collection_ref'))
        and payload.get('collection_state') == 'simulated_scheduled'
    )


def verify_waste_completion(
    message: dict,
    pickup_id: str,
    expected_correlation_id: Optional[str] = None,
) -> bool:
    """Backward-compatible alias for verifying R12 task scheduling completion.

    This does not assert that the medical waste has physically been collected.
    New callers should use :func:`verify_waste_task_scheduled`.
    """
    return verify_waste_task_scheduled(message, pickup_id, expected_correlation_id)
