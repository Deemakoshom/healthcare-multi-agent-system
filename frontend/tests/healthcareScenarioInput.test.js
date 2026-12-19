import test from 'node:test';
import assert from 'node:assert/strict';
import { applyScenarioFile, DEFAULT_SCENARIO_INPUT } from '../src/healthcareScenarioInput.js';

const current = {
  input: { ...DEFAULT_SCENARIO_INPUT, patient_count: 7 },
  result: { outcome: 'success' },
  fileName: 'previous.json',
};

test('malformed JSON preserves current form and result', () => {
  const applied = applyScenarioFile(current, '{ broken', 'broken.json');
  assert.equal(applied.ok, false);
  assert.equal(applied.state, current);
  assert.equal(applied.state.input.patient_count, 7);
  assert.equal(applied.state.result.outcome, 'success');
  assert.match(applied.error, /malformed JSON/);
});

test('valid JSON replaces values and clears stale result', () => {
  const next = { ...DEFAULT_SCENARIO_INPUT, icu_beds_available: 0 };
  const applied = applyScenarioFile(current, JSON.stringify(next), 'scenario_unavailable.json');
  assert.equal(applied.ok, true);
  assert.equal(applied.state.input.icu_beds_available, 0);
  assert.equal(applied.state.result, null);
  assert.equal(applied.state.fileName, 'scenario_unavailable.json');
});
