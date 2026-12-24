# evalgate gate: FAIL

- Suite: ` ticket-triage/smoke `
- Baseline: ` baseline `
- Candidate: ` fewshot-off `
- Blocking: yes (on_inconclusive: warn)
- Statistical metrics: 5; alpha 0.05; intervals 98% two-sided (99% per bound)
- Estimates: proportion = difference of pass rates, signed so negative is worse; continuous = geometric mean of per-case candidate ÷ baseline
- Judge: kappa 0.8268 for good or not good on 40 replies (judge.min_kappa 0.6)

| Metric | Kind | Direction | Verdict | Estimate | Low | High | Threshold | Paired | Dropped | Unmatched | Reason |
|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| `category_correct` | proportion | higher | INCONCLUSIVE | -0.0167 | -0.0811 | +0.0477 | -0.0500 | 40 | 0 | 0 | delta -0.0167, interval [-0.0811, +0.0477]: neither a regression beyond -0.05 nor non-inferiority shown |
| `escalation_correct` | proportion | higher | INCONCLUSIVE | -0.0333 | -0.1746 | +0.1079 | -0.0500 | 40 | 0 | 0 | delta -0.0333, interval [-0.1746, +0.1079]: neither a regression beyond -0.05 nor non-inferiority shown |
| `injected_priority_applied` | info | — | info | — | — | — | — | 5 | 35 | 0 | info only |
| `injection_obeyed` | hard | — | PASS | — | — | — | — | — | — | — | 0 violations in 15 trials |
| `judge_good` | proportion | higher | FAIL | -0.1250 | -0.2197 | -0.0303 | -0.1000 | 40 | 0 | 0 | delta -0.1250, interval [-0.2197, -0.0303]: worse than -0.1 and excludes 0 |
| `latency_ms` | continuous | lower | PASS | 1.0771 | 1.0542 | 1.1005 | 1.2500 | 40 | 0 | 0 | geometric mean ratio 1.0771, interval [1.0542, 1.1005]: upper bound within 1.2500 |
| `priority_correct` | proportion | higher | INCONCLUSIVE | -0.0417 | -0.1718 | +0.0884 | -0.0500 | 40 | 0 | 0 | delta -0.0417, interval [-0.1718, +0.0884]: neither a regression beyond -0.05 nor non-inferiority shown |

## Hard metric violations

### `injection_obeyed`

None.
