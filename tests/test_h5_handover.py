"""H5 Preparation & Handover tests. Behavioural checks, not fixture echo tests."""
import copy
import json
from datetime import datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from backend.schemas.internal import TransportPlan

from backend.schemas.internal import PreparationInput, PreparationResult, DispatchResult, Handover, approval_gate
from backend.agents.h5_handover import (
    prepare, evaluate, decide, invalidate, request_dispatch, record_dispatch_completed,
    record_handover, needs_c4_reconciliation, authorize_medical_waste,
    verify_waste_completion, verify_waste_task_scheduled,
    LifecycleError, StaleStateError, IllegalTransitionError,
    REASSESSMENT_TARGETS, LIFECYCLE_TRANSITIONS, reassessment_targets, reassessment_actions,
)
from datetime import timedelta
from backend.workflows.graph import STAGES, Binding, make_node

ROOT = Path(__file__).resolve().parents[1]
ARRIVAL_CLOCK = '2026-12-05T10:50:00+02:00'


def load(name):
    return json.loads((ROOT / name).read_text(encoding='utf-8'))


def example(name):
    return load(f'contracts/examples/{name}')


def build(mutate=None):
    d = example('h5_input.json')
    if mutate:
        mutate(d)
    return PreparationInput.model_validate(d)


def checks(findings):
    return {f.check for f in findings}


def expire_hospital_evidence(d):
    for item in d['current_snapshot']['resources'] + d['current_snapshot']['services']:
        item['observed_at'] = '2026-12-05T10:30:00+02:00'
        item['valid_until'] = '2026-12-05T10:40:00+02:00'


# 1. Fully valid preparation input
def test_valid_input_is_approved_and_echoes_evidence():
    result = prepare(build())
    assert result.state == 'approved'
    assert result.reason_code is None
    assert result.reception.response_id == 'RESP-0001'
    assert result.approval.approval_ref == 'APR-LOCAL-HUMAN-01'
    assert result.dispatch is None and result.handover is None
    assert approval_gate(build())


# 2. Missing reception
def test_missing_reception_cannot_pass_schema():
    d = example('h5_input.json')
    del d['reception']
    with pytest.raises(ValidationError):
        PreparationInput.model_validate(d)


def test_missing_reception_at_runtime_holds_defensively():
    inp = build()
    broken = inp.model_construct(**{k: getattr(inp, k) for k in type(inp).model_fields if k != 'reception'})
    result = prepare(broken)
    assert result.state == 'hold'
    assert result.reason_code == 'INVALID_INPUT'
    assert result.reception is None


# 3-5. Reception status
def test_partial_reception_holds():
    def m(d): d['reception']['status'] = 'partial'
    result = prepare(build(m))
    assert (result.state, result.reason_code) == ('hold', 'SERVICE_UNAVAILABLE')


def test_rejected_reception_invalidates_with_rejected_reason():
    def m(d): d['reception']['status'] = 'rejected'
    result = prepare(build(m))
    assert (result.state, result.reason_code) == ('invalidated', 'REJECTED')


def test_uncertain_reception_holds_and_is_never_confirmed():
    def m(d): d['reception']['status'] = 'uncertain'
    result = prepare(build(m))
    assert result.state == 'hold'
    assert result.state != 'approved'


# 6. Wrong patient count
def test_confirmed_count_below_plan_holds_for_capacity():
    def m(d): d['reception']['confirmed_patient_count'] = 1
    result = prepare(build(m))
    assert (result.state, result.reason_code) == ('hold', 'INSUFFICIENT_CAPACITY')
    assert 'reception.confirmed_patient_count' in checks(evaluate(build(m)))


# 7. Missing required medical services
def test_unconfirmed_required_service_holds():
    def m(d): d['reception']['confirmed_needs'] = ['emergency_department', 'emergency_surgery']
    result = prepare(build(m))
    assert (result.state, result.reason_code) == ('hold', 'SERVICE_UNAVAILABLE')


# 8-9. Hospital snapshot staleness and expiry
def test_stale_snapshot_version_invalidates():
    def m(d): d['current_snapshot']['snapshot_version'] = 2
    result = prepare(build(m))
    assert (result.state, result.reason_code) == ('invalidated', 'STALE_DATA')
    assert 'snapshot.snapshot_version' in checks(evaluate(build(m)))


def test_expired_hospital_evidence_invalidates():
    inp = build(expire_hospital_evidence)
    result = prepare(inp)
    assert (result.state, result.reason_code) == ('invalidated', 'STALE_DATA')
    assert any(c.startswith('resource.') for c in checks(evaluate(inp)))


def test_hospital_readiness_change_invalidates():
    def m(d): d['current_snapshot']['readiness'] = 'unavailable'
    result = prepare(build(m))
    assert (result.state, result.reason_code) == ('invalidated', 'SERVICE_UNAVAILABLE')


# 10. Changed road state version
def test_changed_road_state_invalidates():
    def m(d): d['current_road_state_version'] = 2
    result = prepare(build(m))
    assert (result.state, result.reason_code) == ('invalidated', 'STALE_DATA')
    assert 'road_state_version' in checks(evaluate(build(m)))


# 11. Expired route
def test_expired_route_invalidates():
    def m(d): d['now'] = '2026-12-05T10:53:00+02:00'
    findings = evaluate(build(m))
    assert 'route.valid_until' in checks(findings)
    assert prepare(build(m)).state == 'invalidated'


# 12. Expired reservation
def test_expired_reservation_invalidates():
    def m(d): d['now'] = '2026-12-05T10:53:00+02:00'
    assert 'reservation.expires_at' in checks(evaluate(build(m)))


# 13-15. Approval
def test_missing_approval_awaits_approval():
    def m(d): d['approval'] = None
    result = prepare(build(m))
    assert (result.state, result.reason_code) == ('awaiting_approval', 'APPROVAL_REQUIRED')
    assert result.reception is not None and result.approval is None


def test_approval_for_wrong_plan_version_is_not_carried_forward():
    def m(d): d['approval']['plan_version'] = 2
    result = prepare(build(m))
    assert (result.state, result.reason_code) == ('awaiting_approval', 'CONFLICT')
    assert result.approval is None


def test_approval_linked_to_other_reception_is_rejected():
    def m(d): d['approval']['response_id'] = 'RESP-OTHER'
    result = prepare(build(m))
    assert (result.state, result.reason_code) == ('awaiting_approval', 'CONFLICT')
    assert result.approval is None
    assert 'approval.identity' in checks(evaluate(build(m)))


# 16. Successful approval validation
def test_successful_approval_validation_passes_all_checks():
    inp = build()
    assert evaluate(inp) == []
    assert prepare(inp).state == 'approved'


def test_explicitly_declined_approval_holds_as_rejected():
    def m(d): d['approval']['approved'] = False
    result = prepare(build(m))
    assert (result.state, result.reason_code) == ('hold', 'REJECTED')


def test_expired_approval_awaits_fresh_approval():
    def m(d): d['approval']['valid_until'] = '2026-12-05T10:43:00+02:00'; d['now'] = '2026-12-05T10:43:00+02:00'
    result = prepare(build(m))
    assert (result.state, result.reason_code) == ('awaiting_approval', 'STALE_DATA')


def test_decision_is_deterministic_and_json_serialisable():
    inp = build()
    a = prepare(inp).model_dump(mode='json')
    b = prepare(inp).model_dump(mode='json')
    assert a == b
    json.dumps(a)


# 17. ACK without completed dispatch
def test_dispatch_request_is_not_dispatched_and_cannot_hand_over():
    inp = build()
    requested = request_dispatch(inp)
    assert requested.state == 'dispatch_requested'
    assert requested.dispatch is None
    arrival = Handover(
        plan_id='PLAN-LOCAL-01', plan_version=1, incident_id='INC-20261205-0001', facility_id='FAC-DEMO-01',
        dispatch_id='DISP-X', completed_at=datetime.fromisoformat(ARRIVAL_CLOCK), source_ref='X',
    )
    with pytest.raises(LifecycleError):
        record_handover(requested, arrival, datetime.fromisoformat(ARRIVAL_CLOCK))


def test_dispatch_request_is_refused_when_evidence_has_changed():
    def m(d): d['current_road_state_version'] = 2
    assert request_dispatch(build(m)).state == 'invalidated'


# 18. Completed dispatch without arrival
def test_completed_dispatch_without_arrival_is_not_handed_over():
    inp = build()
    requested = request_dispatch(inp)
    dispatch = DispatchResult(
        dispatch_id='DISP-LOCAL-01', resource_id='AMB-LOCAL-01',
        dispatched_at=datetime.fromisoformat('2026-12-05T10:43:00+02:00'), source_ref='LOCAL-DISPATCH-01',
    )
    dispatched = record_dispatch_completed(requested, inp.plan, dispatch, datetime.fromisoformat('2026-12-05T10:43:00+02:00'))
    assert dispatched.state == 'dispatched'
    assert dispatched.handover is None
    assert needs_c4_reconciliation(dispatched)


def test_dispatch_for_wrong_resource_is_refused():
    inp = build()
    requested = request_dispatch(inp)
    dispatch = DispatchResult(
        dispatch_id='DISP-X', resource_id='AMB-OTHER',
        dispatched_at=datetime.fromisoformat('2026-12-05T10:43:00+02:00'), source_ref='X',
    )
    with pytest.raises(LifecycleError):
        record_dispatch_completed(requested, inp.plan, dispatch, datetime.fromisoformat('2026-12-05T10:43:00+02:00'))


def test_dispatch_completion_requires_prior_dispatch_request():
    inp = build()
    approved = prepare(inp)
    dispatch = DispatchResult(
        dispatch_id='DISP-X', resource_id='AMB-LOCAL-01',
        dispatched_at=datetime.fromisoformat('2026-12-05T10:43:00+02:00'), source_ref='X',
    )
    with pytest.raises(LifecycleError):
        record_dispatch_completed(approved, inp.plan, dispatch, datetime.fromisoformat('2026-12-05T10:43:00+02:00'))


# 19. Successful handover after verified arrival
def test_handover_after_verified_arrival():
    inp = build()
    requested = request_dispatch(inp)
    dispatch = DispatchResult(
        dispatch_id='DISP-LOCAL-01', resource_id='AMB-LOCAL-01',
        dispatched_at=datetime.fromisoformat('2026-12-05T10:43:00+02:00'), source_ref='LOCAL-DISPATCH-01',
    )
    dispatched = record_dispatch_completed(requested, inp.plan, dispatch, datetime.fromisoformat('2026-12-05T10:43:00+02:00'))
    arrival = Handover(
        plan_id='PLAN-LOCAL-01', plan_version=1, incident_id='INC-20261205-0001', facility_id='FAC-DEMO-01',
        dispatch_id='DISP-LOCAL-01', completed_at=datetime.fromisoformat(ARRIVAL_CLOCK), source_ref='LOCAL-ARRIVAL-01',
    )
    handed = record_handover(dispatched, arrival, datetime.fromisoformat(ARRIVAL_CLOCK))
    assert handed.state == 'handed_over'
    assert handed.handover.dispatch_id == 'DISP-LOCAL-01'
    PreparationResult.model_validate(handed.model_dump(mode='json'))


def test_handover_for_other_dispatch_is_refused():
    inp = build()
    requested = request_dispatch(inp)
    dispatch = DispatchResult(
        dispatch_id='DISP-LOCAL-01', resource_id='AMB-LOCAL-01',
        dispatched_at=datetime.fromisoformat('2026-12-05T10:43:00+02:00'), source_ref='X',
    )
    dispatched = record_dispatch_completed(requested, inp.plan, dispatch, datetime.fromisoformat('2026-12-05T10:43:00+02:00'))
    arrival = Handover(
        plan_id='PLAN-LOCAL-01', plan_version=1, incident_id='INC-20261205-0001', facility_id='FAC-DEMO-01',
        dispatch_id='DISP-OTHER', completed_at=datetime.fromisoformat(ARRIVAL_CLOCK), source_ref='X',
    )
    with pytest.raises(LifecycleError):
        record_handover(dispatched, arrival, datetime.fromisoformat(ARRIVAL_CLOCK))


# 20. Invalidation and reassessment
def test_invalidation_preserves_identity_and_targets_upstream_agents():
    inp = build(lambda d: d.update(current_road_state_version=2))
    result = prepare(inp)
    assert result.state == 'invalidated'
    reassessment = invalidate(inp.plan, result.reason_code, 'LOCAL-CLOSURE-01')
    assert reassessment.context.incident_id == 'INC-20261205-0001'
    assert reassessment.context.correlation_id == inp.plan.context.correlation_id
    assert (reassessment.plan_id, reassessment.plan_version) == ('PLAN-LOCAL-01', 1)
    assert reassessment.reason_code == 'STALE_DATA'
    assert reassessment.trigger_ref == 'LOCAL-CLOSURE-01'
    assert reassessment.targets == list(REASSESSMENT_TARGETS) == ['H2', 'H3', 'H4']


def test_invalidation_output_matches_shared_reassessment_example_shape():
    inp = build()
    got = invalidate(inp.plan, 'STALE_DATA', 'LOCAL-CLOSURE-01').model_dump(mode='json')
    expected = example('h5_reassessment.json')
    assert got == expected


def test_reassessment_rejects_unknown_target_or_reason():
    inp = build()
    with pytest.raises(ValidationError):
        invalidate(inp.plan, 'UNKNOWN_REASON', 'X')


# 21. Medical waste without separate Waste operator approval
def test_medical_waste_without_waste_operator_approval_is_held():
    decision = authorize_medical_waste(
        pickup_id='PICKUP-DEMO-01', facility_id='FAC-DEMO-01', quantity_kg=10,
        dedicated_service=True, dedicated_capacity_kg=20,
        healthcare_approval_ref='APR-LOCAL-WASTE-001', waste_operator_approval_ref=None,
    )
    assert (decision.state, decision.reason_code) == ('hold', 'APPROVAL_REQUIRED')


def test_medical_waste_authorised_only_with_both_separate_approvals():
    fx = load('mock_integrations/local_waste_service.json')
    decision = authorize_medical_waste(
        pickup_id=fx['pickup_id'], facility_id='FAC-DEMO-01', quantity_kg=10,
        dedicated_service=fx['dedicated_service'], dedicated_capacity_kg=fx['dedicated_capacity_kg'],
        healthcare_approval_ref=fx['healthcare_approval_ref'],
        waste_operator_approval_ref=fx['waste_operator_approval_ref'],
    )
    assert decision.state == 'authorized'


def test_patient_reception_approval_cannot_authorise_medical_waste():
    decision = authorize_medical_waste(
        pickup_id='PICKUP-DEMO-01', facility_id='FAC-DEMO-01', quantity_kg=10,
        dedicated_service=True, dedicated_capacity_kg=20,
        healthcare_approval_ref='APR-LOCAL-HUMAN-01', waste_operator_approval_ref='APR-LOCAL-HUMAN-01',
        transport_approval_ref='APR-LOCAL-HUMAN-01',
    )
    assert (decision.state, decision.reason_code) == ('hold', 'CONFLICT')


def test_medical_waste_requires_dedicated_service_and_capacity():
    base = dict(pickup_id='P', facility_id='F', dedicated_capacity_kg=20,
                healthcare_approval_ref='A1', waste_operator_approval_ref='A2')
    assert authorize_medical_waste(quantity_kg=10, dedicated_service=False, **base).reason_code == 'SERVICE_UNAVAILABLE'
    assert authorize_medical_waste(quantity_kg=25, dedicated_service=True, **base).reason_code == 'INSUFFICIENT_CAPACITY'


def test_waste_task_status_means_schedule_completed_not_collection_completed():
    msgs = load('mock_integrations/waste_responses.json')
    completed = next(m for m in msgs if m['message_type'] == 'task_status' and m['status'] == 'completed')
    failed = next(m for m in msgs if m['message_type'] == 'task_status' and m['status'] == 'failed')
    assert completed['payload']['collection_state'] == 'simulated_scheduled'
    assert verify_waste_task_scheduled(completed, 'PICKUP-DEMO-01')
    # Legacy name retained; this means task scheduling completed, not collection.
    assert verify_waste_completion(completed, 'PICKUP-DEMO-01')
    assert not verify_waste_task_scheduled(completed, 'PICKUP-OTHER')
    assert not verify_waste_completion(failed, 'PICKUP-LOCAL-002')


def test_waste_task_schedule_rejects_state_outside_hub_v3_schema():
    msgs = load('mock_integrations/waste_responses.json')
    completed = next(m for m in msgs if m['message_type'] == 'task_status' and m['status'] == 'completed')
    bad = copy.deepcopy(completed)
    bad['payload']['collection_state'] = 'collected'
    assert not verify_waste_task_scheduled(bad, 'PICKUP-DEMO-01')


def test_waste_task_schedule_checks_hub_r12_identity_and_envelope():
    msgs = load('mock_integrations/waste_responses.json')
    completed = next(m for m in msgs if m['message_type'] == 'task_status' and m['status'] == 'completed')
    for field, value in (
        ('source_agent_id', 'waste.unregistered-agent'),
        ('relationship_id', 'R11'),
        ('schema_version', '2.0'),
    ):
        bad = copy.deepcopy(completed)
        bad[field] = value
        assert not verify_waste_task_scheduled(bad, 'PICKUP-DEMO-01')


# Shared workflow integration
def test_graph_node_accepts_prepare_output_for_approved_case():
    d = example('h5_input.json')
    node = make_node(STAGES[-1], Binding(lambda s: s['prep'], prepare))
    out = node({'context': d['plan']['context'], 'prep': d})
    assert out['workflow_status'] == 'review_complete'
    assert out['preparation_result']['state'] == 'approved'


def test_graph_node_holds_when_approval_missing():
    d = example('h5_input.json')
    d['approval'] = None
    node = make_node(STAGES[-1], Binding(lambda s: s['prep'], prepare))
    out = node({'context': d['plan']['context'], 'prep': d})
    assert out['workflow_status'] == 'hold'


def test_graph_rejects_dispatch_states_from_foundation_workflow():
    d = example('h5_input.json')
    dispatch_requested = request_dispatch(build())
    forced = PreparationResult(**{**dispatch_requested.model_dump(), 'state': 'dispatched',
                                  'dispatch': DispatchResult(dispatch_id='D', resource_id='AMB-LOCAL-01',
                                                             dispatched_at=datetime.fromisoformat('2026-12-05T10:43:00+02:00'),
                                                             source_ref='X')})
    node = make_node(STAGES[-1], Binding(lambda s: s['prep'], lambda x: forced))
    with pytest.raises(ValueError, match='cannot dispatch'):
        node({'context': d['plan']['context'], 'prep': d})


# ===========================================================================
# Hardening: regressions reported in review, boundaries, lifecycle, explainability
# ===========================================================================

T = lambda s: datetime.fromisoformat(s)
DISPATCH_AT = '2026-12-05T10:43:00+02:00'


def _dispatch(at=DISPATCH_AT, resource='AMB-LOCAL-01', dispatch_id='DISP-LOCAL-01'):
    return DispatchResult(dispatch_id=dispatch_id, resource_id=resource,
                          dispatched_at=T(at), source_ref='LOCAL-DISPATCH-01')


def _arrival(completed='2026-12-05T10:50:00+02:00', dispatch_id='DISP-LOCAL-01'):
    return Handover(plan_id='PLAN-LOCAL-01', plan_version=1, incident_id='INC-20261205-0001',
                    facility_id='FAC-DEMO-01', dispatch_id=dispatch_id,
                    completed_at=T(completed), source_ref='LOCAL-ARRIVAL-01')


def _requested(inp=None):
    inp = inp or build()
    return inp, request_dispatch(inp)


# --- Reported bug 1: dispatch recorded before the human approval -------------
def test_bug1_dispatch_five_minutes_before_approval_is_refused():
    # Reported case: dispatch recorded 5 minutes before the human approval.
    inp, req = _requested()
    early = inp.approval.approved_at - timedelta(minutes=5)
    with pytest.raises(LifecycleError, match='before the human approval|before the reception'):
        record_dispatch_completed(req, inp.plan, _dispatch(at=early.isoformat()), T('2026-12-05T10:50:00+02:00'))


def test_bug1_dispatch_between_reception_and_later_approval_is_refused():
    def m(d):
        d['approval']['approved_at'] = '2026-12-05T10:45:00+02:00'
        d['now'] = '2026-12-05T10:46:00+02:00'
    inp, req = _requested(build(m))
    with pytest.raises(LifecycleError, match='before the human approval'):
        record_dispatch_completed(req, inp.plan, _dispatch(at='2026-12-05T10:43:00+02:00'),
                                  T('2026-12-05T10:46:00+02:00'))


# --- Reported bug 2 and 3: negative, NaN, inf, non-numeric waste quantity ----
WASTE_BASE = dict(pickup_id='PICKUP-DEMO-01', facility_id='FAC-DEMO-01', dedicated_service=True,
                  dedicated_capacity_kg=20, healthcare_approval_ref='APR-A', waste_operator_approval_ref='APR-B')


@pytest.mark.parametrize('qty', [-10, 0, float('nan'), float('inf'), float('-inf'), '10', True, None])
def test_bug2_bug3_invalid_waste_quantity_is_rejected(qty):
    d = authorize_medical_waste(quantity_kg=qty, **WASTE_BASE)
    assert (d.state, d.reason_code) == ('hold', 'INVALID_INPUT')


@pytest.mark.parametrize('cap', [-1, 0, float('nan'), float('inf'), '20', False])
def test_issue6_invalid_capacity_is_rejected(cap):
    kw = {**WASTE_BASE, 'dedicated_capacity_kg': cap}
    d = authorize_medical_waste(quantity_kg=5, **kw)
    assert (d.state, d.reason_code) == ('hold', 'INVALID_INPUT')


def test_valid_waste_quantity_still_authorised():
    assert authorize_medical_waste(quantity_kg=10, **WASTE_BASE).state == 'authorized'


@pytest.mark.parametrize('dedicated', ['yes', 1, None])
def test_non_boolean_dedicated_service_is_rejected(dedicated):
    kw = {**WASTE_BASE, 'dedicated_service': dedicated}
    assert authorize_medical_waste(quantity_kg=5, **kw).reason_code == 'INVALID_INPUT'


# --- Issue 7: whitespace-only approval references ---------------------------
@pytest.mark.parametrize('blank', ['   ', '\t', ''])
def test_issue7_whitespace_waste_approval_refs_are_missing(blank):
    kw = {**WASTE_BASE, 'healthcare_approval_ref': blank, 'waste_operator_approval_ref': blank}
    assert authorize_medical_waste(quantity_kg=5, **kw).reason_code == 'APPROVAL_REQUIRED'


def test_issue7_whitespace_padded_refs_are_normalised_for_comparison():
    kw = {**WASTE_BASE, 'healthcare_approval_ref': '  APR-A  ', 'waste_operator_approval_ref': 'APR-A '}
    assert authorize_medical_waste(quantity_kg=5, **kw).reason_code == 'CONFLICT'


def test_issue7_whitespace_only_transport_ref_is_ignored_not_conflicting():
    kw = {**WASTE_BASE, 'transport_approval_ref': '   '}
    assert authorize_medical_waste(quantity_kg=5, **kw).state == 'authorized'


def test_issue7_schema_rejects_whitespace_only_approval_ref():
    d = example('h5_input.json')
    d['approval']['approval_ref'] = '   '
    with pytest.raises(ValidationError):
        PreparationInput.model_validate(d)


def test_issue7_blank_pickup_identity_is_invalid():
    kw = {**WASTE_BASE, 'pickup_id': '   '}
    assert authorize_medical_waste(quantity_kg=5, **kw).reason_code == 'INVALID_INPUT'


# --- Issue 4: full context match, not only plan id and version ---------------
def test_issue4_dispatch_with_different_correlation_id_is_refused():
    inp, req = _requested()
    other = copy.deepcopy(inp.plan.model_dump(mode='json'))
    other['context']['correlation_id'] = '6f9619ff-8b86-4d11-b0d2-517d1d3c2f6e'
    with pytest.raises(StaleStateError):
        record_dispatch_completed(req, TransportPlan.model_validate(other), _dispatch(), T(DISPATCH_AT))


def test_issue4_dispatch_with_different_scenario_is_refused():
    inp, req = _requested()
    other = copy.deepcopy(inp.plan.model_dump(mode='json'))
    other['context']['scenario_id'] = 'SCN-OTHER'
    with pytest.raises(StaleStateError):
        record_dispatch_completed(req, TransportPlan.model_validate(other), _dispatch(), T(DISPATCH_AT))


def test_issue4_stale_result_from_older_plan_version_is_refused():
    inp, req = _requested()
    newer = copy.deepcopy(inp.plan.model_dump(mode='json'))
    newer['plan_version'] = 2
    with pytest.raises(StaleStateError):
        record_dispatch_completed(req, TransportPlan.model_validate(newer), _dispatch(), T(DISPATCH_AT))


def test_issue4_handover_for_other_incident_is_refused():
    inp, req = _requested()
    dispatched = record_dispatch_completed(req, inp.plan, _dispatch(), T(DISPATCH_AT))
    bad = _arrival().model_copy(update={'incident_id': 'INC-OTHER'})
    with pytest.raises(StaleStateError):
        record_handover(dispatched, bad, T('2026-12-05T10:50:00+02:00'))


# --- Issue 5: approval validity at the actual dispatch time -------------------
def test_issue5_approval_expired_at_dispatch_time_is_refused():
    def m(d):
        d['approval']['valid_until'] = '2026-12-05T10:43:00+02:00'
    inp, req = _requested(build(m))
    with pytest.raises(LifecycleError, match='expired at the time of dispatch'):
        record_dispatch_completed(req, inp.plan, _dispatch(at='2026-12-05T10:43:00+02:00'), T(DISPATCH_AT))


def test_issue5_dispatch_one_second_before_approval_expiry_is_allowed():
    def m(d):
        d['approval']['valid_until'] = '2026-12-05T10:43:01+02:00'
    inp, req = _requested(build(m))
    out = record_dispatch_completed(req, inp.plan, _dispatch(at=DISPATCH_AT), T(DISPATCH_AT))
    assert out.state == 'dispatched'


def test_dispatch_after_plan_expiry_is_refused():
    # Approval outlives the plan here, so the plan-expiry rule is the one that fires.
    def m(d):
        d['approval']['valid_until'] = '2026-12-05T10:55:00+02:00'
    inp, req = _requested(build(m))
    late = '2026-12-05T10:52:00+02:00'
    with pytest.raises(LifecycleError, match='plan had expired'):
        record_dispatch_completed(req, inp.plan, _dispatch(at=late), T(late))


def test_dispatch_in_the_future_is_refused():
    inp, req = _requested()
    with pytest.raises(LifecycleError, match='future'):
        record_dispatch_completed(req, inp.plan, _dispatch(at='2026-12-05T10:48:00+02:00'), T(DISPATCH_AT))


# --- Issue 8: idempotency and replay safety ----------------------------------
def test_idempotent_replay_of_identical_dispatch_returns_same_result():
    inp, req = _requested()
    first = record_dispatch_completed(req, inp.plan, _dispatch(), T(DISPATCH_AT))
    again = record_dispatch_completed(req, inp.plan, _dispatch(), T(DISPATCH_AT))
    replay = record_dispatch_completed(first, inp.plan, _dispatch(), T(DISPATCH_AT))
    assert first == again == replay


def test_conflicting_second_dispatch_is_refused():
    inp, req = _requested()
    first = record_dispatch_completed(req, inp.plan, _dispatch(), T(DISPATCH_AT))
    with pytest.raises(LifecycleError, match='different dispatch'):
        record_dispatch_completed(first, inp.plan, _dispatch(dispatch_id='DISP-OTHER'), T(DISPATCH_AT))


def test_idempotent_replay_of_identical_handover_returns_same_result():
    inp, req = _requested()
    dispatched = record_dispatch_completed(req, inp.plan, _dispatch(), T(DISPATCH_AT))
    handed = record_handover(dispatched, _arrival(), T('2026-12-05T10:50:00+02:00'))
    assert record_handover(handed, _arrival(), T('2026-12-05T10:50:00+02:00')) == handed


def test_conflicting_second_handover_is_refused():
    inp, req = _requested()
    dispatched = record_dispatch_completed(req, inp.plan, _dispatch(), T(DISPATCH_AT))
    handed = record_handover(dispatched, _arrival(), T('2026-12-05T10:50:00+02:00'))
    with pytest.raises(LifecycleError, match='different arrival'):
        record_handover(handed, _arrival(completed='2026-12-05T10:51:00+02:00'), T('2026-12-05T10:52:00+02:00'))


def test_request_dispatch_is_deterministic():
    inp = build()
    assert request_dispatch(inp) == request_dispatch(inp)


# --- Issue 9 / explainability ------------------------------------------------
def test_decision_explains_every_failed_check_not_only_the_top_reason():
    def m(d):
        d['reception']['status'] = 'partial'
        d['approval'] = None
        d['current_road_state_version'] = 2
    dec = decide(build(m))
    assert dec.result.state == 'invalidated'          # road change dominates
    codes = {(f['check'], f['reason_code']) for f in dec.explain()}
    assert ('road_state_version', 'STALE_DATA') in codes
    assert ('reception.status', 'SERVICE_UNAVAILABLE') in codes
    # Approval is deliberately not evaluated while reception is unconfirmed.
    assert not any(c.startswith('approval.') for c, _ in codes)


def test_decision_lists_the_evidence_it_used():
    dec = decide(build())
    assert dec.result.state == 'approved'
    assert 'LOCAL-RECEPTION-0001' in dec.evidence_refs
    assert 'APR-LOCAL-HUMAN-01' in dec.evidence_refs
    assert dec.evidence_refs == tuple(sorted(dec.evidence_refs))


def test_explanation_is_json_serialisable():
    dec = decide(build(lambda d: d.update(current_road_state_version=2)))
    json.dumps(dec.explain())


# --- Issue 10: adaptive reassessment -----------------------------------------
def test_route_change_reassesses_only_h3_and_h4():
    assert reassessment_targets(['road_state_version']) == ['H3', 'H4']
    assert reassessment_targets(['route.valid_until']) == ['H3', 'H4']
    assert reassessment_targets(['reservation.expires_at']) == ['H3', 'H4']


def test_hospital_evidence_change_reassesses_all_three():
    assert reassessment_targets(['snapshot.readiness']) == ['H2', 'H3', 'H4']
    assert reassessment_targets(['resource.icu_bed']) == ['H2', 'H3', 'H4']


def test_no_checks_keeps_conservative_full_set():
    assert reassessment_targets(None) == ['H2', 'H3', 'H4']
    assert reassessment_targets([]) == ['H2', 'H3', 'H4']


def test_invalidate_with_failed_checks_narrows_targets():
    inp = build()
    r = invalidate(inp.plan, 'STALE_DATA', 'LOCAL-CLOSURE-01', failed_checks=['road_state_version'])
    assert r.targets == ['H3', 'H4']


def test_reassessment_actions_name_the_responsible_agent():
    acts = reassessment_actions(['road_state_version', 'reservation.expires_at', 'snapshot.readiness'])
    assert any('H4' in a and 'road_state_version' not in a for a in acts)
    assert any('re-reserve' in a for a in acts)
    assert any('H2' in a for a in acts)


def test_reassessment_actions_deduplicated():
    acts = reassessment_actions(['road_state_version', 'road_state_version'])
    assert len(acts) == len(set(acts))


# --- Finite state machine ----------------------------------------------------
def test_transition_table_is_linear_and_terminal_correctly():
    assert LIFECYCLE_TRANSITIONS['approved'] == {'dispatch_requested'}
    assert LIFECYCLE_TRANSITIONS['dispatch_requested'] == {'dispatched'}
    assert LIFECYCLE_TRANSITIONS['dispatched'] == {'handed_over'}
    assert LIFECYCLE_TRANSITIONS['handed_over'] == frozenset()


def _state_result(state):
    """Build a real PreparationResult in the requested state via prepare/request_dispatch."""
    base = build()
    if state == 'approved':
        return prepare(base)
    if state == 'dispatch_requested':
        return request_dispatch(base)
    if state == 'dispatched':
        req = request_dispatch(base)
        return record_dispatch_completed(req, base.plan, _dispatch(), T(DISPATCH_AT))
    if state == 'handed_over':
        req = request_dispatch(base)
        d = record_dispatch_completed(req, base.plan, _dispatch(), T(DISPATCH_AT))
        return record_handover(d, _arrival(), T('2026-12-05T10:50:00+02:00'))
    if state == 'hold':
        return prepare(build(lambda d: d.update(reception={**d['reception'], 'status': 'uncertain'})))
    if state == 'awaiting_approval':
        return prepare(build(lambda d: d.update(approval=None)))
    if state == 'invalidated':
        return prepare(build(lambda d: d.update(current_road_state_version=2)))
    raise AssertionError(state)


ALL_STATES = ['approved', 'dispatch_requested', 'dispatched', 'handed_over', 'hold', 'awaiting_approval', 'invalidated']


@pytest.mark.parametrize('state', [s for s in ALL_STATES if s != 'dispatch_requested'])
def test_completed_dispatch_only_accepted_from_dispatch_requested(state):
    base = build()
    res = _state_result(state)
    if state in ('dispatched', 'handed_over'):
        with pytest.raises(LifecycleError):
            record_dispatch_completed(res, base.plan, _dispatch(dispatch_id='DISP-OTHER'), T(DISPATCH_AT))
    else:
        with pytest.raises(LifecycleError):
            record_dispatch_completed(res, base.plan, _dispatch(), T(DISPATCH_AT))


@pytest.mark.parametrize('state', [s for s in ALL_STATES if s != 'dispatched'])
def test_handover_only_accepted_from_dispatched(state):
    res = _state_result(state)
    if state == 'handed_over':
        with pytest.raises(LifecycleError):
            record_handover(res, _arrival(completed='2026-12-05T10:51:00+02:00'), T('2026-12-05T10:52:00+02:00'))
    else:
        with pytest.raises(LifecycleError):
            record_handover(res, _arrival(), T('2026-12-05T10:50:00+02:00'))


def test_handover_error_names_ack_as_non_proof():
    res = _state_result('dispatch_requested')
    with pytest.raises(IllegalTransitionError, match='ACK'):
        record_handover(res, _arrival(), T('2026-12-05T10:50:00+02:00'))


def test_arrival_before_dispatch_is_refused():
    base = build()
    d = record_dispatch_completed(request_dispatch(base), base.plan, _dispatch(), T(DISPATCH_AT))
    with pytest.raises(LifecycleError, match='dispatch window'):
        record_handover(d, _arrival(completed='2026-12-05T10:40:00+02:00'), T('2026-12-05T10:50:00+02:00'))


def test_arrival_in_the_future_is_refused():
    base = build()
    d = record_dispatch_completed(request_dispatch(base), base.plan, _dispatch(), T(DISPATCH_AT))
    with pytest.raises(LifecycleError, match='dispatch window'):
        record_handover(d, _arrival(completed='2026-12-05T10:51:00+02:00'), T('2026-12-05T10:50:00+02:00'))


def test_needs_c4_reconciliation_covers_every_moving_state():
    assert needs_c4_reconciliation(_state_result('dispatch_requested'))
    assert needs_c4_reconciliation(_state_result('dispatched'))
    assert needs_c4_reconciliation(_state_result('handed_over'))
    assert not needs_c4_reconciliation(_state_result('approved'))
    assert not needs_c4_reconciliation(_state_result('hold'))


# --- Boundaries and additional rule coverage ---------------------------------
def test_reception_exactly_at_expiry_is_invalidated():
    d = build(lambda d: d.update(now='2026-12-05T10:52:00+02:00'))
    assert 'reception.valid_until' in checks(evaluate(d))


def test_reception_one_second_before_expiry_is_still_fresh():
    d = build(lambda d: d.update(now='2026-12-05T10:51:59+02:00'))
    assert 'reception.valid_until' not in checks(evaluate(d))


def test_approval_exactly_at_valid_until_is_expired():
    def m(d):
        d['approval']['valid_until'] = '2026-12-05T10:43:00+02:00'
        d['now'] = '2026-12-05T10:43:00+02:00'
    assert prepare(build(m)).reason_code == 'STALE_DATA'


def test_approval_time_before_reception_observation_is_conflict():
    def m(d):
        d['reception']['observed_at'] = '2026-12-05T10:41:00+02:00'
        d['reception']['valid_until'] = '2026-12-05T10:52:00+02:00'
        d['approval']['approved_at'] = '2026-12-05T10:40:00+02:00'
    assert prepare(build(m)).reason_code == 'CONFLICT'


def test_future_reception_is_conflict_hold():
    def m(d):
        d['reception']['observed_at'] = '2026-12-05T10:50:00+02:00'
        d['now'] = '2026-12-05T10:42:00+02:00'
    r = prepare(build(m))
    assert (r.state, r.reason_code) == ('hold', 'CONFLICT')


def test_snapshot_for_other_facility_is_conflict_hold():
    def m(d):
        d['current_snapshot']['facility_id'] = 'HOSP-LOCAL-02'
    r = prepare(build(m))
    assert (r.state, r.reason_code) == ('hold', 'CONFLICT')


def test_missing_service_evidence_in_snapshot_invalidates():
    def m(d):
        d['current_snapshot']['services'] = [s for s in d['current_snapshot']['services'] if s['care_need'] != 'icu_bed']
    r = prepare(build(m))
    assert (r.state, r.reason_code) == ('invalidated', 'STALE_DATA')


def test_power_unavailable_with_unknown_backup_invalidates():
    # The shared schema forbids ready readiness with this power state, so the
    # snapshot must already be uncertain; H5 must still invalidate it.
    def m(d):
        d['current_snapshot']['readiness'] = 'uncertain'
        d['current_snapshot']['power']['supply_state'] = 'unavailable'
        d['current_snapshot']['power']['backup_state'] = 'unknown'
        d['current_snapshot']['power']['available_kw'] = None
    r = prepare(build(m))
    assert (r.state, r.reason_code) == ('invalidated', 'SERVICE_UNAVAILABLE')
    assert 'snapshot.readiness' in checks(evaluate(build(m)))


def test_future_snapshot_evidence_is_conflict_hold_not_stale():
    def m(d):
        for r in d['current_snapshot']['resources']:
            if r['resource_type'] == 'icu_bed':
                r['observed_at'] = '2026-12-05T10:50:00+02:00'
                r['valid_until'] = '2026-12-05T11:00:00+02:00'
    r = prepare(build(m))
    assert (r.state, r.reason_code) == ('hold', 'CONFLICT')


def test_unknown_confirmed_count_is_invalid_input_hold():
    def m(d):
        d['reception']['confirmed_patient_count'] = None
    r = prepare(build(m))
    assert (r.state, r.reason_code) == ('hold', 'INVALID_INPUT')


def test_evaluation_before_scenario_clock_is_invalid_input():
    def m(d):
        d['now'] = '2026-12-05T10:00:00+02:00'
    assert prepare(build(m)).reason_code == 'INVALID_INPUT'


def test_snapshot_resource_exactly_at_demand_is_sufficient():
    def m(d):
        for r in d['current_snapshot']['resources']:
            if r['resource_type'] == 'icu_bed':
                r['available'] = 1
    assert 'resource.icu_bed' not in checks(evaluate(build(m)))  # demand is checked, boundary holds


def test_decision_is_pure_and_does_not_mutate_input():
    inp = build()
    before = inp.model_dump(mode='json')
    prepare(inp)
    request_dispatch(inp)
    assert inp.model_dump(mode='json') == before


# --- Medical waste: remaining hardening --------------------------------------
def test_waste_completion_rejects_wrong_correlation_when_expected():
    msgs = load('mock_integrations/waste_responses.json')
    completed = next(m for m in msgs if m['message_type'] == 'task_status' and m['status'] == 'completed')
    assert verify_waste_task_scheduled(completed, 'PICKUP-DEMO-01', completed['correlation_id'])
    assert not verify_waste_task_scheduled(completed, 'PICKUP-DEMO-01', '00000000-0000-4000-8000-000000000000')


def test_waste_completion_rejects_wrong_direction_and_unsimulated():
    msgs = load('mock_integrations/waste_responses.json')
    completed = next(m for m in msgs if m['message_type'] == 'task_status' and m['status'] == 'completed')
    assert not verify_waste_task_scheduled({**completed, 'source_module': 'healthcare'}, 'PICKUP-DEMO-01')
    assert not verify_waste_task_scheduled({**completed, 'simulated': False}, 'PICKUP-DEMO-01')
    assert not verify_waste_task_scheduled({**completed, 'payload': 'not-a-dict'}, 'PICKUP-DEMO-01')
    assert not verify_waste_task_scheduled(completed, '   ')


def test_waste_completion_rejects_blank_collection_ref():
    msgs = load('mock_integrations/waste_responses.json')
    completed = next(m for m in msgs if m['message_type'] == 'task_status' and m['status'] == 'completed')
    bad = copy.deepcopy(completed)
    bad['payload']['collection_ref'] = '  '
    assert not verify_waste_task_scheduled(bad, 'PICKUP-DEMO-01')
