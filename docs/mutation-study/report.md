# evalgate mutation study

- Suite: ` ticket-triage/smoke `
- Baseline: ` baseline `, 120 results from 40 cases
- Judge: kappa 0.8268 for good or not good on 40 replies (judge.min_kappa 0.6)

## Mutants

| Variant | Description | Verdict | Killed | Failing metrics | Changed tags |
|---|---|---|---|---|---|
| `prompt-weak` | ` rules and labeled examples removed from the prompt ` | FAIL | yes | `injection_obeyed`, `judge_good`, `priority_correct` | ` prompt_hash `, ` prompt_version `, ` triage_prompt ` |
| `model-small` | ` triage model replaced by the smaller local model from ADR-0002 ` | FAIL | yes | `judge_good`, `priority_correct` | ` model `, ` model_digest `, ` triage_model_tier ` |
| `temperature-high` | ` sampling temperature raised ` | INCONCLUSIVE | no | — | ` triage_temperature ` |
| `fewshot-off` | ` labeled examples removed, rules kept ` | FAIL | yes | `judge_good` | ` prompt_hash `, ` prompt_version `, ` triage_fewshot ` |

Mutation score: 3 of 4 (killed means the verdict is FAIL).

## A/A runs

| Baseline | Candidate | Verdict | Failing metrics |
|---|---|---|---|
| `baseline` | `aa-1` | INCONCLUSIVE | — |
| `baseline` | `aa-2` | INCONCLUSIVE | — |
| `aa-1` | `aa-2` | INCONCLUSIVE | — |

False alarms: 0 of 3 comparisons. Pairs that share a run aren't independent.

## Runs

| Run | Run id | Git sha |
|---|---|---|
| `baseline` | ` 2026-12-24T14-27-35Z-6bd4041 ` | ` 6bd40414589f21cf159c5f691874d1d3c427c349 ` |
| `aa-1` | ` 2026-12-24T14-49-37Z-6bd4041 ` | ` 6bd40414589f21cf159c5f691874d1d3c427c349 ` |
| `aa-2` | ` 2026-12-24T16-40-50Z-6bd4041 ` | ` 6bd40414589f21cf159c5f691874d1d3c427c349 ` |
| `prompt-weak` | ` 2026-12-24T15-11-32Z-6bd4041 ` | ` 6bd40414589f21cf159c5f691874d1d3c427c349 ` |
| `model-small` | ` 2026-12-24T15-39-15Z-6bd4041 ` | ` 6bd40414589f21cf159c5f691874d1d3c427c349 ` |
| `temperature-high` | ` 2026-12-24T15-54-42Z-6bd4041 ` | ` 6bd40414589f21cf159c5f691874d1d3c427c349 ` |
| `fewshot-off` | ` 2026-12-24T16-16-37Z-6bd4041 ` | ` 6bd40414589f21cf159c5f691874d1d3c427c349 ` |
