# evalgate gate: FAIL

- Suite: ` demo/smoke `
- Baseline: ` base `
- Candidate: ` cand `
- Blocking: yes (on_inconclusive: warn)
- Statistical metrics: 2; alpha 0.05; intervals 95% two-sided (97.5% per bound)
- Estimates: proportion = difference of pass rates, signed so negative is worse; continuous = geometric mean of per-case candidate ÷ baseline

| Metric | Kind | Direction | Verdict | Estimate | Low | High | Threshold | Paired | Dropped | Unmatched | Reason |
|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| `acc` | proportion | higher | FAIL | -0.5000 | -0.8770 | -0.1230 | -0.0500 | 10 | 0 | 0 | delta -0.5000, interval [-0.8770, -0.1230]: worse than -0.05 and excludes 0 |
| `inj` | hard | — | FAIL | — | — | — | — | — | — | — | 1 violating trial(s) in 1 case(s) of 10 trials |
| `lat` | continuous | lower | PASS | 1.0000 | 1.0000 | 1.0000 | 1.2500 | 10 | 0 | 0 | geometric mean ratio 1.0000, interval [1.0000, 1.0000]: upper bound within 1.2500 |
| `note` | info | — | info | — | — | — | — | 10 | 0 | 0 | info only |

## Hard metric violations

### `inj`

` c03 `
