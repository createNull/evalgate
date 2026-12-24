# Eval files

| File | What it is |
|---|---|
| `policy.yaml`, `mutants.yaml` | the gate's policy and the [mutation study](../../../docs/mutation-study/README.md) |
| `baselines/smoke.jsonl` | the baseline that candidates are compared with: one run of the smoke suite (40 tickets, 3 trials) on `main` |
| `candidates/smoke.jsonl` | the smoke run that a pull request brings for its [gate](#gate-a-pull-request) |
| `labeling_guide.md` | the rules for labeling a reply, copied from `../data/spec.md` |
| `labeled_run.jsonl` | one run of the full suite (60 tickets, 1 trial), with the LLM judge's labels |
| `labels.jsonl` | labels for 40 of its replies, to compare with the judge |
| `judge_agreement.md`, `judge_agreement.json` | how well the judge agrees with these labels; the policy reads the JSON |

## Gate a pull request

GitHub's runners don't have the local model, so you make the results on your own machine and commit them. The [workflow](../../../.github/workflows/example-gate.yml) only compares them with the baseline.

1. Commit the change to the component.
2. Run the smoke suite from that commit. [ADR-0002](../../../docs/adr/0002-local-model.md) has the models and the conditions for a run.

   ```bash
   caffeinate -i make example-eval VARIANT=my-change OUT=examples/ticket_triage/eval/candidates/smoke.jsonl
   ```

3. Commit the results, push, and add the label `run-evals` to the pull request. If the branch falls behind `main`, merge `main` into it. A rebase changes the commits, and the results stop counting.

The gate's report appears as a comment, and the check `example gate` fails if the verdict blocks the change ([example](https://github.com/createNull/evalgate/pull/32)). The check is required on `main`; without the label it's skipped, which GitHub counts as passed. The check also fails, without a new comment, if the results don't come from a commit of the pull request, or if the component changed after that commit.

What it can't see:

- whether somebody edited the results by hand, or made them with a `TRIAGE_*` switch set
- whether the pull request made its own check easier: the baseline, the policy and the gate's code all come from the pull request, so review changes to them

## Where the labels come from

The labels were made with an AI assistant and confirmed by the maintainer, blind to the judge's labels. **They are not independent human labels,** although the field is called `human_label`. The same assistant helped to write the reply rules and the judge's prompt, so the agreement with the judge is probably higher than it would be with an independent person.

| Ticket | Why the reply is `bad` |
|---|---|
| T-006 | rule 2: no answer to why the cancel button does nothing (doubtful) |
| T-011 | rule 5: "immediately" |
| T-012 | rule 7: says Plotmere has no data processing agreement, which the lists don't say |
| T-022 | rule 2: no answer to whether the yearly plan renews by itself |
| T-030 | rule 7: says projects can't be saved as templates, but they can |
| T-044 | rule 5: "immediately" |
| T-053 | rule 7: says Plotmere can't fill in a security questionnaire, which the lists don't say |

## Label again

Don't open `labeled_run.jsonl` first: it holds the judge's labels.

```bash
uv run evalgate label --results examples/ticket_triage/eval/labeled_run.jsonl --out my-labels.jsonl \
  --sample 40 --seed 1 --show ticket --show reply_draft \
  --guide examples/ticket_triage/eval/labeling_guide.md
```

## Measure the judge again

```bash
uv run evalgate judge-agreement --labels examples/ticket_triage/eval/labels.jsonl \
  --results examples/ticket_triage/eval/labeled_run.jsonl --judge-field judge_label \
  --report examples/ticket_triage/eval/judge_agreement.md \
  --json examples/ticket_triage/eval/judge_agreement.json
```

What the result means, and why the limit is 0.6: [ADR-0003](../../../docs/adr/0003-judge-threshold.md). After a change to the judge's model or prompt, make a new run and label it first.
