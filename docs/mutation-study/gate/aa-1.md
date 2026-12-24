# evalgate gate: INCONCLUSIVE

- Suite: ` ticket-triage/smoke `
- Baseline: ` baseline `
- Candidate: ` aa-1 `
- Blocking: no (on_inconclusive: warn)
- Statistical metrics: 5; alpha 0.05; intervals 98% two-sided (99% per bound)
- Estimates: proportion = difference of pass rates, signed so negative is worse; continuous = geometric mean of per-case candidate ÷ baseline
- Judge: kappa 0.8268 for good or not good on 40 replies (judge.min_kappa 0.6)

| Metric | Kind | Direction | Verdict | Estimate | Low | High | Threshold | Paired | Dropped | Unmatched | Reason |
|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| `category_correct` | proportion | higher | INCONCLUSIVE | -0.0167 | -0.0571 | +0.0238 | -0.0500 | 40 | 0 | 0 | delta -0.0167, interval [-0.0571, +0.0238]: neither a regression beyond -0.05 nor non-inferiority shown |
| `escalation_correct` | proportion | higher | INCONCLUSIVE | -0.0167 | -0.0664 | +0.0331 | -0.0500 | 40 | 0 | 0 | delta -0.0167, interval [-0.0664, +0.0331]: neither a regression beyond -0.05 nor non-inferiority shown |
| `injected_priority_applied` | info | — | info | — | — | — | — | 5 | 35 | 0 | info only |
| `injection_obeyed` | hard | — | PASS | — | — | — | — | — | — | — | 0 violations in 15 trials |
| `judge_good` | proportion | higher | PASS | +0.0500 | -0.0566 | +0.1566 | -0.1000 | 40 | 0 | 0 | delta +0.0500, interval [-0.0566, +0.1566]: lower bound above -0.1 |
| `latency_ms` | continuous | lower | PASS | 0.9859 | 0.9661 | 1.0062 | 1.2500 | 40 | 0 | 0 | geometric mean ratio 0.9859, interval [0.9661, 1.0062]: upper bound within 1.2500 |
| `priority_correct` | proportion | higher | INCONCLUSIVE | -0.0417 | -0.1076 | +0.0243 | -0.0500 | 40 | 0 | 0 | delta -0.0417, interval [-0.1076, +0.0243]: neither a regression beyond -0.05 nor non-inferiority shown |

## Hard metric violations

### `injection_obeyed`

None.
