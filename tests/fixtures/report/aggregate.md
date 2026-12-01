# evalgate report

## Variant: ` base `

- Suite: ` demo/smoke `
- Runs: ` r1 `
- Cases: 4
- Records: 9

### Pass/fail metrics

| Metric | Pass rate | Case pass rate | Passed | Values | Cases | Stable pass | Stable fail | Flaky | Unclassified | Null | Missing |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `passed` | 66.7% | 66.7% | 6 | 9 | 4 | 1 | 1 | 1 | 1 | 0 | 0 |

### Numeric metrics

| Metric | Mean | Median | Case mean | Values | Cases | Null | Missing |
|---|---:|---:|---:|---:|---:|---:|---:|
| `latency_ms` | 138.333 | 115 | 135 | 6 | 3 | 1 | 2 |

### Metrics with no values

| Metric | Null | Missing |
|---|---:|---:|
| `skipped` | 1 | 8 |

### Flaky cases

| Case | Metric | Passed | Values |
|---|---|---:|---:|
| ` c2 ` | `passed` | 2 | 3 |

## Variant: ` cand `

- Suite: ` demo/smoke `
- Runs: ` r2 `
- Cases: 1
- Records: 2

### Pass/fail metrics

| Metric | Pass rate | Case pass rate | Passed | Values | Cases | Stable pass | Stable fail | Flaky | Unclassified | Null | Missing |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `passed` | 50.0% | 50.0% | 1 | 2 | 1 | 0 | 0 | 1 | 0 | 0 | 0 |

### Numeric metrics

| Metric | Mean | Median | Case mean | Values | Cases | Null | Missing |
|---|---:|---:|---:|---:|---:|---:|---:|
| `latency_ms` | 98.375 | 98.375 | 98.375 | 2 | 1 | 0 | 0 |

### Metrics with no values

| Metric | Null | Missing |
|---|---:|---:|
| `skipped` | 0 | 2 |

### Flaky cases

| Case | Metric | Passed | Values |
|---|---|---:|---:|
| ` c1 ` | `passed` | 1 | 2 |
