# H1 extraction hardening patch

## Apply
Copy the included `backend/agents/h1_llm.py` and `backend/agents/h1_evaluation.py` into the same paths in the project, and add `tests/test_h1_grounding.py`.

## Changes
- Ask Qwen to return verbatim evidence quotes for each extracted field.
- Compare raw Qwen separately from the grounded result; do not report the grounded score as raw model accuracy.
- Accept model interpretations of unfamiliar wording only when its exact quote appears in the report and supports the claimed field.
- Keep deterministic parsing for known English patterns, preserve explicit zero, reject conflicting counts, and mark unresolved information for review.
- Do not treat a mere mention of an available resource as a patient care need.
- Let the evaluator run against an independent JSON dataset using `--dataset`.

The evidence and aliases currently support English wording only. The eight development reports are too few to establish general accuracy. Keep the holdout set untouched for final evaluation; expand it before claiming readiness.

## Verification
Run from the repository root in PowerShell:

```powershell
& $ml -m pytest tests/test_h1_grounding.py tests/test_h1_hybrid.py -q
& $ml -m pytest tests -q
& $ml -m backend.agents.h1_evaluation --dataset tests/h1_labeled_reports.json --mode both
& $ml -m backend.agents.h1_evaluation --dataset tests/h1_holdout_reports.json --mode both
```
