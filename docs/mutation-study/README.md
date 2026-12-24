# Mutation study of the ticket_triage example

Does the gate catch a real regression, and does it stay quiet when nothing changed? [methods.md](../methods.md#testing-the-gate-itself-mutants-and-aa-runs) explains the method and the terms.

| File | What it is |
|---|---|
| [`report.md`](report.md), [`report.json`](report.json) | the kill table and the A/A runs |
| [`gate/`](gate/) | the gate report of each run against the baseline, with the size of every change and its interval. `aa-2-repeat.md` and `aa-pinned.md` aren't part of the study: see [below](#a-false-alarm-after-the-study) |

`evalgate` wrote all of these files. Don't edit them by hand. The runs were made one after the other on one Mac, from the same commit, with the models of [ADR-0002](../adr/0002-local-model.md) and the policy in [`eval/policy.yaml`](../../examples/ticket_triage/eval/policy.yaml).

## What it shows

- **Caught:** the prompt without rules and examples (`prompt-weak`), the smaller model (`model-small`), and the prompt without its labeled examples (`fewshot-off`).
- **Caught only by the judge, and only just:** [`fewshot-off`](gate/fewshot-off.md) fails on `judge_good` and on nothing else, and its estimate is only a little past the limit. So this kill is only as good as the judge, and the labels that the judge was checked against [aren't independent human labels](../../examples/ticket_triage/eval/README.md#where-the-labels-come-from). They also cover only replies made with the normal prompt and model.
- **Not caught:** [`temperature-high`](gate/temperature-high.md) gets INCONCLUSIVE, the same verdict as the unchanged runs. The study can't tell whether the higher temperature does no harm or whether the harm is too small for this suite to show.
- **No false alarm** in the study's A/A runs, but [one after it](#a-false-alarm-after-the-study). And none of the study's A/A pairs got a PASS either: all of them are INCONCLUSIVE. For some pass/fail metrics the interval still reaches past the policy's limit, even though nothing changed. With `on_inconclusive: warn` that doesn't block a merge, but it also doesn't confirm that a change is safe.

## A false alarm after the study

`aa-2` was repeated later the same evening, from the same commit. [The repeat](gate/aa-2-repeat.md) FAILs on `latency_ms`, although nothing had changed in the component.

The calls really were slower. `num_batch` is the number of prompt tokens that the model reads at once. The client didn't send it, so Ollama chose it by the free memory. Its server log shows 512 for the triage calls of the baseline and the study's A/A runs, and 1024 for the repeat. With 1024, Ollama can reuse less of the previous prompt and has to read more of each new one. In the study itself, `prompt-weak` and `model-small` also ran with 1024. Neither fails on `latency_ms`, so no verdict depends on it.

`alpha` limits false alarms from chance. It can't cover a difference in the surroundings like this one. The client now always sends 512 ([ADR-0002](../adr/0002-local-model.md#consequences)). [One more unchanged run](gate/aa-pinned.md) with that setting PASSes on `latency_ms`, at about the baseline's speed. It ends INCONCLUSIVE overall, like the study's A/A runs.

## What it doesn't show

- **A false-alarm rate.** There are only a few A/A pairs, and they share runs. [power.md](../power.md) measures the rate, on simulated data.
- **How often the gate catches each mutant.** Every mutant ran once. `fewshot-off` is so close to the limit that a repeat could end INCONCLUSIVE.
- **How the gate does on other regressions.** We chose these mutants, and two of them, `prompt-weak` and `model-small`, are large changes.
- **Exact times.** In the study's last run, `aa-2`, another program used the same model server and the judge's calls took longer. The judge's time isn't in any metric, and `latency_ms`, which covers only the triage calls, passes in that run.

## Run it again

It takes between two and three hours. Keep other programs off the GPU and the model server. Don't commit or change files during the study: each run records the commit it started from, and all of them should be the same, the baseline's too. That is why the new baseline replaces the committed one only at the end. If the study stops early, repeat the `mutate run` command with `--resume`.

```bash
out=examples/ticket_triage/out/study
files=examples/ticket_triage/eval
caffeinate -i make example-eval OUT="$out/baseline.jsonl" &&
caffeinate -i uv run evalgate mutate run --yes \
  --config "$files/mutants.yaml" --policy "$files/policy.yaml" \
  --baseline "$out/baseline.jsonl" --out-dir "$out/runs" \
  --report docs/mutation-study/report.md --json docs/mutation-study/report.json &&
cp "$out/baseline.jsonl" "$files/baselines/smoke.jsonl" &&
for run in aa-1 aa-2 prompt-weak model-small temperature-high fewshot-off; do
  uv run evalgate gate --policy "$files/policy.yaml" --baseline "$files/baselines/smoke.jsonl" \
    --candidate "$out/runs/$run.jsonl" --report "docs/mutation-study/gate/$run.md"
done
```
