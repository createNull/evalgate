# evalgate judge agreement

- Suite: ` ticket-triage/full `
- Variant: ` baseline `
- Runs: ` 2026-12-24T11-52-01Z-231096f `
- Judge field: ` judge_label `
- Labels: 40; compared: 40; without a usable judge label: 0

| View | Agreement | Kappa | 95% interval of kappa |
|---|---:|---:|---:|
| Good or not good (the gate uses this) | 38 of 40 (95.0%) | 0.8268 | 0.5205 to 1.0000 |
| Three labels | 38 of 40 (95.0%) | 0.8268 | 0.5205 to 1.0000 |

The interval is a percentile bootstrap over the compared replies (10000 resamples, seed 0). With few replies it is wide. If every resample gives the same kappa, for example because the two sides agree on every reply, it has no width, but that doesn't make kappa certain.

## Confusion matrix

| Labels file \ judge | good | acceptable | bad |
|---|---:|---:|---:|
| good | 32 | 0 | 1 |
| acceptable | 0 | 0 | 0 |
| bad | 1 | 0 | 6 |

## Disagreements

| Case | Trial | Labels file | Judge |
|---|---:|---|---|
| ` T-012 ` | 0 | bad | good |
| ` T-018 ` | 0 | good | bad |
