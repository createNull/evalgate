# Eval files

| File | What it is |
|---|---|
| `policy.yaml`, `mutants.yaml` | the gate's policy and the mutation study |
| `labeling_guide.md` | the rules for labeling a reply, copied from `../data/spec.md` |
| `labeled_run.jsonl` | one run of the full suite (60 tickets, 1 trial), with the LLM judge's labels |
| `labels.jsonl` | labels for 40 of its replies, to compare with the judge |

## Where the labels come from

**They are not independent human labels,** although the field is called `human_label`.

1. The maintainer labeled the 40 replies and called all of them `good`.
2. At the maintainer's request, Claude (Opus 5.6) checked all 40 against the guide. It read only the tickets and the replies, not the judge's labels. It found seven `bad` ones.
3. The maintainer read the seven reasons and agreed.

Claude also wrote the reply rules and the judge's prompt, and it had seen the judge's decisions on earlier runs. So the agreement between these labels and the judge is probably higher than it would be with a person who had nothing to do with either. Labels from such a person would be a better test.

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
