import React, { useEffect, useState } from 'react';
import { applyScenarioFile, DEFAULT_SCENARIO_INPUT, validateScenarioInput } from './healthcareScenarioInput.js';

export default function HealthcareScenarioLab({ request }) {
  const [input, setInput] = useState({ ...DEFAULT_SCENARIO_INPUT, care_needs: [...DEFAULT_SCENARIO_INPUT.care_needs] });
  const [result, setResult] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [fileName, setFileName] = useState('');
  const [savedRuns, setSavedRuns] = useState([]);
  const [historyError, setHistoryError] = useState('');

  async function refreshSavedRuns() {
    try {
      const response = await request('scenarios/healthcare/runs?limit=10');
      setSavedRuns(response.runs || []);
      setHistoryError('');
    } catch (err) {
      setHistoryError(err.message || 'Could not load saved scenario history.');
    }
  }

  useEffect(() => { refreshSavedRuns(); }, []);

  function setField(key, value) { setInput(current => ({ ...current, [key]: value })); setResult(null); }

  async function loadFile(file) {
    if (!file) return;
    try {
      const loaded = applyScenarioFile({ input, result, fileName }, await file.text(), file.name);
      setError(loaded.error);
      if (loaded.ok) { setInput(loaded.state.input); setResult(loaded.state.result); setFileName(loaded.state.fileName); }
    } catch {
      setError(`Could not read ${file.name}. Current scenario inputs and last result were preserved.`);
    }
  }

  async function run(e, approve = false) {
    e?.preventDefault();
    setBusy(true); setError('');
    try {
      const payload = { ...validateScenarioInput(input), human_approval: approve, ...(approve && result?.run_id ? { run_id: result.run_id } : {}) };
      const response = await request('scenarios/healthcare/run', 'POST', undefined, payload);
      if (response.simulated !== true || response.persisted !== true || !response.run_id || !Array.isArray(response.participating_agents) || !response.outcome) throw new Error('Scenario response did not confirm database persistence.');
      setResult(response);
      await refreshSavedRuns();
    } catch (err) { setError(err.message || 'Scenario could not run.'); }
    finally { setBusy(false); }
  }

  function approvePreparation() {
    if (window.confirm('Approve this synthetic H5 preparation record? This is a simulation only; no dispatch will be sent.')) run(undefined, true);
  }

  function reset() { setInput({ ...DEFAULT_SCENARIO_INPUT, care_needs: [...DEFAULT_SCENARIO_INPUT.care_needs] }); setResult(null); setError(''); setFileName(''); }
  function toggleNeed(need, checked) {
    setInput(current => ({ ...current, care_needs: checked ? [...current.care_needs, need] : current.care_needs.filter(n => n !== need) }));
    setResult(null);
  }

  function showSavedRun(run) {
    const { human_approval, ...savedInput } = run.input;
    setInput(savedInput);
    setResult({
      simulated: run.simulated, persisted: run.persisted, external_sending: run.external_sending,
      simulation_time: run.simulation_time, input: run.input,
      participating_agents: run.participating_agents, workflow: run.workflow_result,
      outcome: run.outcome, reason: run.reason, run_id: run.run_id,
      approval_action: run.approval_action,
    });
  }

  return <section className="panel healthcare-scenario" aria-labelledby="healthcare-scenario-title">
    <header className="panel-head"><div><h2 id="healthcare-scenario-title">Healthcare scenario · H1–H5</h2><p>Manual entry and JSON playback use the same workflow · fixed synthetic clock · results and H5 approval are saved in PostgreSQL · no real dispatch</p></div><span className="tag teal">Review replay</span></header>
    <div className="scenario-callout"><strong>Scenario pair</strong><span>Both cases use the same medical incident. Only ICU availability changes: 2 beds for success, 0 for unavailable.</span></div>
    <div className="scenario-actions"><label className="secondary scenario-upload">Load JSON file<input type="file" accept=".json,application/json" onChange={e => { loadFile(e.target.files?.[0]); e.target.value = ''; }}/></label><span>{fileName || 'No file loaded · enter manually or choose a scenario JSON'}</span><a href="/scenarios/scenario_success.json" download>Success JSON</a><a href="/scenarios/scenario_unavailable.json" download>Unavailable JSON</a></div>
    <form onSubmit={run}>
      <div className="scenario-fields">
        <label>Scenario ID<input value={input.scenario_id} readOnly/></label>
        <label>Fixed simulation time<input value={input.simulation_time} readOnly required/></label>
        <label>Patients<input type="number" min="1" max="12" step="1" value={input.patient_count} onChange={e => setField('patient_count', Number(e.target.value))} required/></label>
        <label>Critical patients<input type="number" min="0" max={input.patient_count} step="1" value={input.critical_count} onChange={e => setField('critical_count', Number(e.target.value))} required/></label>
        <label>Available ICU beds<input type="number" min="0" max="6" step="1" value={input.icu_beds_available} onChange={e => setField('icu_beds_available', Number(e.target.value))} required/></label>
        <label>Route evidence<select value={String(input.route_available)} onChange={e => setField('route_available', e.target.value === 'true')}><option value="true">Available</option><option value="false">Unavailable</option></select></label>
      </div>
      <fieldset className="scenario-needs"><legend>Required care needs</legend>{[...new Set([...DEFAULT_SCENARIO_INPUT.care_needs, 'icu_bed', 'emergency_department', 'emergency_surgery'])].map(need => <label key={need}><input type="checkbox" checked={input.care_needs.includes(need)} onChange={e => toggleNeed(need, e.target.checked)}/>{need.replaceAll('_', ' ')}</label>)}</fieldset>
      <div className="scenario-actions"><button className="primary" type="submit" disabled={busy}>{busy ? 'Running workflow…' : 'Run same H1–H5 workflow'}</button><button className="secondary" type="button" onClick={reset} disabled={busy}>Reset scenario</button></div>
    </form>
    {error && <p className="h3-error" role="alert">{error}</p>}
    {result && <div className="scenario-result" role="status">
      <div className={'scenario-outcome '+(result.outcome === 'success' ? 'success' : result.outcome === 'awaiting_approval' ? 'pending' : 'unavailable')}><div><small>Workflow outcome · {result.simulation_time}</small><strong>{result.outcome.replaceAll('_', ' ').toUpperCase()}</strong></div><p>{result.reason}</p></div>
      <h3>Loaded inputs</h3><pre className="json">{JSON.stringify(result.input, null, 2)}</pre>
      <h3>Participating agents and actions</h3><ol className="scenario-agent-list">{result.participating_agents.map((a,i) => <li key={`${a.agent}-${i}`}><b>{a.agent}{a.stage ? ` · ${a.stage}` : ''}</b><span>{a.action}</span><small>{a.result || a.state || [a.readiness && `Readiness: ${a.readiness}`, a.risk_score !== undefined && `Risk score: ${a.risk_score}`, a.icu_beds_available !== undefined && `${a.icu_beds_available} ICU beds reported`].filter(Boolean).join(' · ')}</small>{a.exclusions?.map(x => <small key={x.facility_id}>{x.facility_id}: {x.reason}</small>)}{a.failures?.map(x => <small key={x.facility_id}>{x.facility_id}: {x.reason_code}</small>)}</li>)}</ol>
      <details><summary>Inspect complete workflow result</summary><pre className="json">{JSON.stringify(result.workflow, null, 2)}</pre></details>
      {result.outcome === 'awaiting_approval' && <div className="scenario-approval" role="group" aria-label="Human preparation approval"><div><strong>Reviewer approval required</strong><span>H5 has checked the plan and evidence. Approve it explicitly to continue to the approved preparation state.</span></div><button className="primary" type="button" disabled={busy} onClick={approvePreparation}>{busy ? 'Recording…' : 'Approve preparation'}</button></div>}
      {result.approval_action?.approved && <p className="scenario-approval-record" role="status">Manual simulated approval recorded by {result.approval_action.actor} · Ref {result.approval_action.approval_ref} · {result.approval_action.recorded_at}</p>}
      <p className="scenario-disclaimer">Synthetic replay · saved in PostgreSQL for review · reset clears the form only and keeps the audit record · no reservation or dispatch is sent externally.</p>
      <p className="scenario-approval-record">Database record · {result.run_id}</p>
    </div>}
    <details className="scenario-history"><summary>Saved scenario history ({savedRuns.length})</summary>
      {historyError && <p className="h3-error" role="alert">{historyError}</p>}
      {savedRuns.length === 0 ? <p className="scenario-disclaimer">No saved runs yet.</p> : <ol>{savedRuns.map(run => <li key={run.run_id}><button type="button" className="link" onClick={() => showSavedRun(run)}>{run.outcome.toUpperCase()} · {run.simulation_time} · {run.run_id}</button></li>)}</ol>}
    </details>
  </section>;
}
