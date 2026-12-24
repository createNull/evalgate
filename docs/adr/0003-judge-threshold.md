# ADR-0003: When the gate may use the LLM judge

Status: Accepted. Laur chose the limit on 2026-12-24, before anyone had compared the labels with the judge.

## Context

The ticket-triage example has a metric that no rule can compute: is the drafted reply good? An LLM judge answers that, and `judge_good` is the share of replies it calls `good`. A judge that is wrong too often would let bad changes pass or block good ones. So the policy marks the metric with `requires_judge`, and the gate needs a rule for when the judge is good enough.

The check compares the judge's labels with a labels file of 40 replies (T6.3), each `good`, `acceptable` or `bad` by the same written rules.

## Decision

### 1. The judge needs a Cohen's kappa of at least 0.6

`judge.min_kappa: 0.6` in the policy. Kappa says how much of the agreement is more than chance: 0 is chance, 1 is full agreement.

What the limit allows, for a labels file with 33 `good` and 7 `bad` replies like this one:

| Limit | A judge that is still accepted | A judge that is refused |
|---:|---|---|
| 0.4 | misses 4 of 7 bad replies and rejects 2 good ones (0.41) | misses 5 of 7 bad replies and rejects 1 good one (0.33) |
| 0.6 | misses 2 of 7 bad replies and rejects 2 good ones (0.65) | misses 3 of 7 bad replies and rejects 2 good ones (0.54) |
| 0.8 | misses 1 of 7 bad replies and rejects 1 good one (0.83) | misses 1 of 7 bad replies and rejects 2 good ones (0.75) |

(In brackets: the kappa.)

- **Lower (0.4)** would accept a judge that misses more than half of the bad replies.
- **Higher (0.8)** would turn on a single extra mistake. With 40 labels that is mostly luck.
- Landis and Koch (1977) call values above 0.6 "substantial". That scale is an opinion without evidence behind it, so it isn't a reason of its own.

### 2. Only "good or not good" counts for the gate

`judge_good` doesn't tell `acceptable` from `bad`, so a mix-up between those two can't change a verdict. The report also shows the three-label kappa.

### 3. The measured kappa is compared, not the end of its interval

The interval is wide with 40 labels. Asking for its lower end to be above 0.6 would refuse even a judge that agrees on 38 of 40 replies (see Result). The price is that a judge slightly below 0.6 can pass by luck, and the report shows the interval so that nobody reads the number as exact.

### 4. Below the limit the metric isn't used, and the report says so

The other metrics still gate. The metric is also left out when there is no limit, no agreement report or no defined kappa, and when the report compares fewer than `min_cases` replies (20 by default): two replies can give a kappa of 1. A judge nobody measured isn't trusted by default. If the primary metric needs the judge, the gate stops with an error, because it would have nothing left to decide with.

The metric doesn't count towards k in the Bonferroni split (ADR-0001 §3). That choice is made from the agreement report alone, before the gate looks at the runs, so the error guarantee holds.

### 5. A measurement belongs to one judge

Another model or prompt is another judge and has to be measured again. A test in the example fails when the judge's model or prompt is no longer the measured one. The gate itself can't notice it.

## Result

The limit was set first, then the agreement was measured once, on 2026-12-24 ([report](../../examples/ticket_triage/eval/judge_agreement.md)):

**The judge agrees on 38 of 40 replies, with a kappa of 0.83 (95% interval 0.52 to 1.00). That is above 0.6, so the gate uses `judge_good`.**

- **The judge found 6 of the 7 bad replies.** It missed T-012, where the reply says that Plotmere has no data processing agreement. Nothing in the rules' lists says that, so it's made up (rule 7).
- **It rejected one good reply,** T-018, because the reply doesn't name a contact person. The rules say that "a colleague will review" counts as an answer (rule 2).
- **The interval starts below the limit.** The judge's real kappa may be under 0.6. More labels would settle that.
- **No single label decides it.** If any one of the 40 labels were the other way round, kappa would be between 0.72 and 0.92. With any two, it stays above 0.6.
- **Nobody labeled a reply `acceptable`,** and neither did the judge. So this sample says nothing about that label, and both kappas are the same.

## Options considered

- **Percent agreement.** Rejected: a judge that calls everything `good` agrees with 33 of 40 labels here.
- **A limit on the three-label kappa.** Rejected: it would punish mix-ups that `judge_good` can't see.
- **A limit on the lower end of the interval.** Rejected for now, see §3. It becomes reasonable with a few hundred labels.
- **Stopping the whole gate when the judge isn't good enough.** Rejected: the other metrics don't depend on it.

## Consequences

- **The labels are not independent human labels.** They were made with an AI assistant and confirmed by the maintainer ([`eval/README.md`](../../examples/ticket_triage/eval/README.md)). The same assistant helped to write the reply rules and the judge's prompt, so the measured agreement is probably higher than with an independent person. Labels from such a person would be a better test, and the same command measures them.
- **One more gated metric in the example.** `judge_good` now counts towards k, so each metric gets a smaller share of `alpha`.
- **40 labels from one run** cover one version of the triage model. A mutant writes other replies, and the judge may do better or worse on those.
- **Changing the limit later** needs a new reason that doesn't come from the result.

## Evidence

- The labels, the run and the agreement report are in [`examples/ticket_triage/eval/`](../../examples/ticket_triage/eval/).
- Cohen's kappa and its interpretation: [scikit-learn](https://scikit-learn.org/stable/modules/generated/sklearn.metrics.cohen_kappa_score.html) and [Wikipedia](https://en.wikipedia.org/wiki/Cohen%27s_kappa), which also says that the scales for it are arbitrary.
