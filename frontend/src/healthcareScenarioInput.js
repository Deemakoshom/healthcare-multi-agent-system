export const DEFAULT_SCENARIO_INPUT = Object.freeze({
  scenario_id: 'SCN-medical-01',
  simulation_time: '2026-12-05T10:42:00+02:00',
  patient_count: 2,
  critical_count: 1,
  care_needs: ['emergency_department', 'icu_bed', 'emergency_surgery'],
  icu_beds_available: 2,
  route_available: true,
});

const allowedNeeds = new Set(['emergency_department', 'icu_bed', 'emergency_surgery']);

export function validateScenarioInput(value) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('The JSON root must be an object.');
  const keys = Object.keys(DEFAULT_SCENARIO_INPUT);
  if (Object.keys(value).some(k => !keys.includes(k)) || keys.some(k => !(k in value))) throw new Error('JSON fields do not match the Healthcare scenario format.');
  if (value.scenario_id !== DEFAULT_SCENARIO_INPUT.scenario_id) throw new Error(`scenario_id must be ${DEFAULT_SCENARIO_INPUT.scenario_id}.`);
  if (value.simulation_time !== DEFAULT_SCENARIO_INPUT.simulation_time) throw new Error(`simulation_time must be ${DEFAULT_SCENARIO_INPUT.simulation_time}.`);
  if (!Number.isInteger(value.patient_count) || value.patient_count < 1 || value.patient_count > 12) throw new Error('patient_count must be an integer from 1 to 12.');
  if (!Number.isInteger(value.critical_count) || value.critical_count < 0 || value.critical_count > value.patient_count) throw new Error('critical_count must be an integer from 0 to patient_count.');
  if (!Number.isInteger(value.icu_beds_available) || value.icu_beds_available < 0 || value.icu_beds_available > 6) throw new Error('icu_beds_available must be an integer from 0 to 6.');
  if (!Array.isArray(value.care_needs) || !value.care_needs.length || value.care_needs.some(n => !allowedNeeds.has(n)) || new Set(value.care_needs).size !== value.care_needs.length) throw new Error('care_needs must contain unique supported care needs.');
  if (typeof value.route_available !== 'boolean') throw new Error('route_available must be true or false.');
  return value;
}

// Pure transaction: malformed files return the original state unchanged.
export function applyScenarioFile(current, text, fileName) {
  try {
    const input = validateScenarioInput(JSON.parse(text));
    return { ok: true, error: '', state: { ...current, input, result: null, fileName } };
  } catch (error) {
    const message = error instanceof SyntaxError ? 'malformed JSON.' : error.message;
    return { ok: false, error: `Could not load ${fileName}: ${message} Current scenario inputs and last result were preserved.`, state: current };
  }
}
