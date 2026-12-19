# H1 accuracy hardening patch

## What changed

- Treats a missing patient listing (for example, “No patients listed”) as unknown, not as zero.
- Preserves explicit zero counts (for example, “0 critical cases” or “There are no patients”).
- Does not accept tentative or ranged counts such as “possibly 4 patients”, “at least 4”, or “1 to 2 critical cases” as exact values, including when Qwen supplies a shortened quote as evidence.
- Does not return a tentative care need such as “may need ICU” as confirmed; it sets the review flag.
- Withholds impossible counts (critical count greater than total patients) instead of exposing them as usable values.
- Continues to reject unsupported care needs and negative mentions such as “does not need ICU”.
- Labels the evaluated grounded result honestly as “Hybrid rules + Qwen evidence validation”; it is not the raw Qwen accuracy.
- Adds regression cases for zero versus missing, uncertain counts, and mixed positive/negative needs.

## Apply

From the repository root in PowerShell, expand the archive over the project. Then run:

```powershell
& $ml -m pytest tests/test_h1_grounding.py tests/test_h1_hybrid.py -q
& $ml -m pytest tests -q
& $ml -m backend.agents.h1_evaluation --dataset tests/h1_holdout_reports.json --mode llm
```

The raw Qwen score and the hybrid grounded score are reported separately. Keep the holdout dataset independent from development examples. A small test set cannot establish high general accuracy; expand the labeled evaluation set with varied reports, contradictions, negations, missing fields, and ambiguous wording before making a general accuracy claim.
