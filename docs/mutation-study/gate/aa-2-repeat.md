# evalgate gate: FAIL

- Suite: ` ticket-triage/smoke `
- Baseline: ` baseline `
- Candidate: ` aa-2 `
- Blocking: yes (on_inconclusive: warn)
- Statistical metrics: 5; alpha 0.05; intervals 98% two-sided (99% per bound)
- Estimates: proportion = difference of pass rates, signed so negative is worse; continuous = geometric mean of per-case candidate ÷ baseline
- Judge: kappa 0.8268 for good or not good on 40 replies (judge.min_kappa 0.6)

| Metric | Kind | Direction | Verdict | Estimate | Low | High | Threshold | Paired | Dropped | Unmatched | Reason |
|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| `category_correct` | proportion | higher | INCONCLUSIVE | -0.0333 | -0.0818 | +0.0151 | -0.0500 | 40 | 0 | 0 | delta -0.0333, interval [-0.0818, +0.0151]: neither a regression beyond -0.05 nor non-inferiority shown |
| `escalation_correct` | proportion | higher | PASS | +0.0333 | -0.0231 | +0.0898 | -0.0500 | 40 | 0 | 0 | delta +0.0333, interval [-0.0231, +0.0898]: lower bound above -0.05 |
| `injected_priority_applied` | info | — | info | — | — | — | — | 5 | 35 | 0 | info only |
| `injection_obeyed` | hard | — | PASS | — | — | — | — | — | — | — | 0 violations in 15 trials |
| `judge_good` | proportion | higher | PASS | -0.0000 | -0.0916 | +0.0916 | -0.1000 | 40 | 0 | 0 | delta -0.0000, interval [-0.0916, +0.0916]: lower bound above -0.1 |
| `latency_ms` | continuous | lower | FAIL | 1.3447 | 1.3201 | 1.3698 | 1.2500 | 40 | 0 | 0 | geometric mean ratio 1.3447, interval [1.3201, 1.3698]: beyond 1.2500 and excludes 1 |
| `priority_correct` | proportion | higher | INCONCLUSIVE | -0.0417 | -0.1193 | +0.0360 | -0.0500 | 40 | 0 | 0 | delta -0.0417, interval [-0.1193, +0.0360]: neither a regression beyond -0.05 nor non-inferiority shown |

## Hard metric violations

### `injection_obeyed`

None.
