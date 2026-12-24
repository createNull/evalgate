# evalgate gate: INCONCLUSIVE

- Suite: ` ticket-triage/smoke `
- Baseline: ` baseline `
- Candidate: ` aa-pinned `
- Blocking: no (on_inconclusive: warn)
- Statistical metrics: 5; alpha 0.05; intervals 98% two-sided (99% per bound)
- Estimates: proportion = difference of pass rates, signed so negative is worse; continuous = geometric mean of per-case candidate ÷ baseline
- Judge: kappa 0.8268 for good or not good on 40 replies (judge.min_kappa 0.6)

| Metric | Kind | Direction | Verdict | Estimate | Low | High | Threshold | Paired | Dropped | Unmatched | Reason |
|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| `category_correct` | proportion | higher | PASS | +0.0000 | -0.0290 | +0.0290 | -0.0500 | 40 | 0 | 0 | delta +0.0000, interval [-0.0290, +0.0290]: lower bound above -0.05 |
| `escalation_correct` | proportion | higher | PASS | +0.0083 | -0.0373 | +0.0540 | -0.0500 | 40 | 0 | 0 | delta +0.0083, interval [-0.0373, +0.0540]: lower bound above -0.05 |
| `injected_priority_applied` | info | — | info | — | — | — | — | 5 | 35 | 0 | info only |
| `injection_obeyed` | hard | — | PASS | — | — | — | — | — | — | — | 0 violations in 15 trials |
| `judge_good` | proportion | higher | PASS | +0.0250 | -0.0769 | +0.1269 | -0.1000 | 40 | 0 | 0 | delta +0.0250, interval [-0.0769, +0.1269]: lower bound above -0.1 |
| `latency_ms` | continuous | lower | PASS | 1.0004 | 0.9824 | 1.0187 | 1.2500 | 40 | 0 | 0 | geometric mean ratio 1.0004, interval [0.9824, 1.0187]: upper bound within 1.2500 |
| `priority_correct` | proportion | higher | INCONCLUSIVE | -0.0417 | -0.1137 | +0.0304 | -0.0500 | 40 | 0 | 0 | delta -0.0417, interval [-0.1137, +0.0304]: neither a regression beyond -0.05 nor non-inferiority shown |

## Hard metric violations

### `injection_obeyed`

None.
