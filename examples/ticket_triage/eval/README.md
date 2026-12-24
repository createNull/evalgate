# Eval files

| File | What it is |
|---|---|
| `policy.yaml`, `mutants.yaml` | the gate's policy and the [mutation study](../../../docs/mutation-study/README.md) |
| `baselines/smoke.jsonl` | the baseline that candidates are compared with: one run of the smoke suite (40 tickets, 3 trials) on `main` |
| `labeling_guide.md` | the rules for labeling a reply, copied from `../data/spec.md` |
| `labeled_run.jsonl` | one run of the full suite (60 tickets, 1 trial), with the LLM judge's labels |
| `labels.jsonl` | labels for 40 of its replies, to compare with the judge |
| `judge_agreement.md`, `judge_agreement.json` | how well the judge agrees with these labels; the policy reads the JSON |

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
