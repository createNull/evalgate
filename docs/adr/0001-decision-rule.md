# ADR-0001: The decision rule

Status: Accepted. Laur chose the three options below on 2026-12-02. They are implemented in `evalgate.stats` and `evalgate.gate` by [PR #11](https://github.com/createNull/evalgate/pull/11).

Amended 2026-12-02: added §5, a minimum number of paired cases, also chosen by Laur after the implementation review.

Amended 2026-12-02 (T3.3): latency and cost now use a t-interval on per-case log ratios instead of the bootstrap (§2), and §6 records the review of the power study. Laur made these choices after reading [`docs/power.md`](../power.md).

Amended 2026-12-23 (T5.0): [ADR-0002](0002-local-model.md) §5 set the example's smoke suite to 40 tickets × 3 trials. Where this ADR speaks of the smoke suite's size, it means the 20 × 3 planned at the time. The `min_cases` default stays 20.

## Context

evalgate decides whether a change to a prompt, model or tool made an LLM system worse. It compares a candidate run with a baseline run on the same cases, with several trials per case. The verdict is PASS, FAIL or INCONCLUSIVE.

Running an LLM system twice doesn't give the same answers twice, so a single run is not enough. The gate has to separate a real regression from noise. It also has to stay honest about how often it gets that wrong, in both directions:

- **False FAIL:** blocking a change that did nothing.
- **False PASS:** letting through a real regression.

The first version of the rule (PLAN §2) was reviewed with simulations of unchanged systems (A/A) and of known regressions. The review measured three problems. The numbers and how they were produced are in [PR #8](https://github.com/createNull/evalgate/pull/8) and [PR #9](https://github.com/createNull/evalgate/pull/9).

1. The percentile bootstrap interval was too narrow at about 30 cases. It called "worse" more often than its stated level.
2. Each gated metric spent the full `alpha`. With several metrics, the whole gate falsely FAILed an unchanged system far more often than `alpha` suggests.
3. A metric PASSed whenever it neither FAILed nor was INCONCLUSIVE. That included regressions whose whole interval was on the bad side and reached past `min_effect`.

## Decision

### 1. The case is the unit, and runs are compared case by case

- **Per-case scores.** For each case, the trials are averaged into a per-case score: the pass rate for pass/fail metrics, the mean for numeric ones. Trials stay nested inside their case. Pooling every trial as if it were independent would understate the uncertainty, because trials of the same case are correlated.
- **Paired comparison.** The two runs are compared on the per-case differences, over the cases that have values in both runs. Pairing removes the variation between easy and hard cases, which both runs share. It needs fewer cases than comparing two separate averages.
- **Same cases required.** The runs must cover the same cases, otherwise it's an input error. A case with values in only one run makes that metric INCONCLUSIVE.

### 2. Paired t-intervals, on differences and on log ratios

The confidence interval for a pass-rate difference Δ, the mean of the per-case differences d, is the Student-t interval:

`mean(d) ± t(n − 1) × sd(d) / √n`

- **Sign:** Δ is signed so that negative means worse.
- **Edge cases:** with fewer than 2 paired cases the metric is INCONCLUSIVE. If every difference is equal, the interval has zero width.
- **No random numbers:** the result needs no seed.

Continuous metrics such as latency and cost use the same interval on **per-case log ratios**. For each paired case, with per-case means b (baseline) and c (candidate), take l = ln(c / b). The interval for the ratio is

`exp(mean(l) ± t(n − 1) × sd(l) / √n)`

and the estimate is exp(mean(l)).

- **What it estimates:** the geometric mean of the per-case ratios, which is how much the typical case slowed down or got cheaper. It is not the ratio of total latency or total cost. Every case weighs the same, however large its values, so the two can disagree either way. Doubling only the slowest cases can move the total far more than the typical case. Doubling only the fastest cases moves the typical case while the total barely changes.
- **Zero values:** if a paired case has a per-case mean of 0 in either run, its log ratio is undefined and the metric is INCONCLUSIVE. The reason gives the number of such cases.
- **No random numbers** here either, so the gate as a whole needs no seed.
- **The bootstrap stays in the library, unused by the gate.** The percentile bootstrap functions from T2.1 remain in `evalgate.stats` for comparisons. The first version of this ADR used the bootstrap of the ratio of means for continuous metrics; §6 says why it was replaced.

### 3. `alpha` bounds the whole gate's false FAILs (Bonferroni)

`alpha` in `policy.yaml` is the **largest probability that the gate FAILs an unchanged system** because of its statistical metrics.

- **Splitting it:** with k statistical gated metrics (the proportion and continuous metrics in the policy), each bound of each metric's interval is a one-sided confidence bound at level 1 − alpha/k. That means a two-sided interval at 1 − 2·alpha/k.
- **Example:** Appendix D has `alpha: 0.05` with 4 proportion metrics and 1 continuous metric, so k = 5. Each interval is then two-sided at 98%.
- **Hard metrics** (such as `injection_obeyed`) take no part in the correction. They have no sampling error: any violating trial is a real event, and it FAILs.
- **Info metrics** are reported and never gate.
- **`primary_metric`** is the headline metric for the README results and for power planning. It gets no extra share of `alpha`.

### 4. PASS means non-inferiority is shown

For a pass-rate metric with interval [low, high] for Δ and m = `min_effect`:

| Verdict | Condition | Meaning |
|---|---|---|
| FAIL | high < 0 **and** estimate < −m | the candidate is worse, and the best estimate of the drop is bigger than m |
| PASS | low > −m | we are confident any drop is smaller than m |
| INCONCLUSIVE | everything else | the data can't tell; more cases or trials would |

For a continuous metric, with the ratio estimate and interval [low, high] from §2 and allowed regression t = `max_regression_pct`/100, the rule is mirrored. When lower is better, FAIL needs low > 1 and estimate > 1 + t, and PASS needs high < 1 + t. When higher is better, FAIL needs high < 1 and estimate < 1 − t, and PASS needs low > 1 − t.

The overall verdict is FAIL if any gated metric FAILs, else INCONCLUSIVE if any is INCONCLUSIVE, else PASS. `on_inconclusive` (`warn` or `fail`) decides whether INCONCLUSIVE blocks the merge.

### 5. A minimum number of paired cases

A proportion or continuous metric needs at least `min_cases` paired cases before it can PASS or FAIL. Below that it is INCONCLUSIVE, with the reason "fewer than N paired cases". `min_cases` is a policy key: at least 2, default 20.

- **Why:** the error bounds in §3 and §4 assume each interval reaches its stated coverage. With only a few cases they don't. A handful of cases often gives a zero-width interval that looks certain.
- **Evidence:** the implementation review simulated the gate at small case counts ([PR #11](https://github.com/createNull/evalgate/pull/11)). Both bounds failed with a handful of cases and held at about 20.
- **Why 20:** it's also the size of the example's smoke suite. Policies for larger suites can raise it.

### 6. Review after the power study (T3.3)

The power study (T3.2, [`docs/power.md`](../power.md)) measured the rule with the real gate on simulated runs, at 20–150 cases × 1–5 trials. T3.3 compared the alternatives on the same simulations. Laur chose on 2026-12-02:

1. **Latency and cost switch to the log-ratio t-interval** (§2). With heavy-tailed latency, the bootstrap of the ratio of means went over both its false PASS and its false FAIL bound at small sizes. The log-ratio t-interval stayed near them: its few rates above a bound are within the simulation's noise (their Wilson intervals in `docs/power.md` include the bound). It also reaches PASS on an unchanged system more often at large sizes. The cost is the estimand: the typical case's ratio instead of the ratio of totals.
2. **One trial per case stays allowed, and is documented.** With 3 or more trials, the pass-rate false PASS at the margin scatters around its alpha/k bound from cell to cell, and pooled over those cells it sits on the bound. The two 1-trial cells with 20–30 cases both measured above it. Only one of them clearly does on its own, but pooled they are clearly above (pooled figures in [PR #15](https://github.com/createNull/evalgate/pull/15)). This is probably because with one trial each per-case score is 0 or 1, far from the normal shape the t-interval assumes. `min_trials` may still be 1. The docs recommend at least 3, and Appendix D uses 3.
3. **The rule stays as it is for small suites.** At 20 cases × 3 trials with k = 5, the gate catches only large drops. That is the cost of Bonferroni, non-inferiority and few cases together. [`docs/methods.md`](../methods.md) and `docs/power.md` say what each size can detect. How many trials the smoke suite runs is decided in T5.0, once the local model's speed is known.

Rejected:
- **Keep the bootstrap and document its excess.** It keeps the ratio of totals, but the gate's stated bounds would not hold for latency.
- **Require at least 3 trials in policy validation.** It would forbid quick single-trial runs, whose only cost is a looser false PASS bound.
- **Give `primary_metric` a larger share of `alpha`** (for example half). It raises the primary metric's power at the smoke-suite size, but loosens that metric's per-bound error rate from alpha/k to alpha/2.
- **FAIL whenever the candidate is worse and a drop of m isn't ruled out.** It gained almost nothing at small sizes, and it would FAIL drops smaller than m.
- **Plan the smoke suite at 10 trials instead of 3.** Deferred to T5.0: it raises detection a lot but costs over three times the model calls.

Holm's step-down procedure (§3, Options) was not measured.

## Options considered

**Interval for pass-rate differences:**
- **Paired t-interval (chosen).** It's closest to its stated coverage in the review simulation, deterministic, and the cheapest to compute. It's also what Miller (2024) recommends for evals: standard errors from the Central Limit Theorem over question-level means.
- **Percentile bootstrap (the plan's first choice).** It makes no assumption about the shape of the distribution, but it was too narrow at about 30 cases.
- **BCa bootstrap.** It was worse than percentile on this data, and it fails on degenerate data.
- **Normal (z) interval.** It's slightly narrower than t at small n, and t costs nothing extra.

**Several gated metrics:**
- **Bonferroni across the statistical metrics (chosen).** It's simple and easy to explain, and it keeps the gate's false-FAIL rate under `alpha`. The cost is a loss of power on each metric.
- **Only `primary_metric` gates.** This has the most power, but a regression in any other metric would pass silently.
- **Keep `alpha` per metric.** This is what the first implementation did. The gate's real false-alarm rate grows with the number of metrics.
- **Holm's step-down procedure.** It's more powerful than Bonferroni but doesn't map onto per-metric intervals as simply. It's worth revisiting if T3.2 shows Bonferroni costs too much power.

**Interval for latency and cost** (decided in T3.3, §6):
- **t-interval on per-case log ratios (chosen).** It stayed closest to its error bounds in the T3.3 comparison, including with heavy-tailed latency, and it is deterministic. Its estimand is the typical case's ratio rather than the ratio of totals.
- **Percentile bootstrap of the ratio of means (the first choice).** It estimates the ratio of totals, but with heavy-tailed latency at small sizes it exceeded both its false PASS and its false FAIL bound. It also needs a seed and a resample count in the policy.
- **Delta-method interval for the log of the ratio of means.** It keeps the ratio of totals and needs no seed, but in the same comparison it improved little on the bootstrap.

**When to PASS:**
- **Non-inferiority (chosen).** PASS only when the interval rules out a drop of m or more. This is the one-sided test used to show that something is "not worse by more than m". It turns the plan's false PASSes into INCONCLUSIVE.
- **Plan §2 rule.** PASS whenever it's neither FAIL nor INCONCLUSIVE. A significant regression with an estimate just inside m PASSes, even when its interval reaches far past m.

## Consequences

- **What alpha bounds:** a false FAIL on an unchanged system is bounded by `alpha` across all statistical metrics, and a false PASS on a regression of at least m is bounded per metric by alpha/k. Both bounds assume each interval actually reaches its stated coverage, and both are worst cases. T3.2 measures the actual rates.
- **More INCONCLUSIVE at small sizes.** With about 30 cases the interval is often wider than m, so neither PASS nor FAIL can be shown. This is honest rather than a defect: it tells the user to add cases or trials. `on_inconclusive: warn` (the default) keeps it from blocking. T3.2 reports how many cases and trials it takes to reach PASS or FAIL.
- **Less power per metric:** Bonferroni lowers each metric's power to detect a regression as the number of gated metrics grows. A policy with fewer gated metrics (moving some to `info`) gets more power on the rest.
- **Assumptions and limitations:**
  - **Cases are independent.** If cases come in related groups, such as several questions about one passage, the intervals are too narrow. That would need clustered standard errors (Miller 2024, §2.2), which evalgate doesn't implement in v1.
  - **The t-interval relies on the Central Limit Theorem.** With very few cases, or per-case differences that are extremely lopsided, it can be off. `min_cases` (§5) keeps the gate from deciding on too few cases, and T3.2 measures how the gate behaves around that minimum.
  - **Latency and cost are judged on the typical case.** The log-ratio interval answers "how much slower is the typical case", not "how much more total time or money". A regression confined to a few large cases can PASS while the total grows by more than `max_regression_pct`. A slowdown of many small cases can FAIL while the total barely moves, which matters most for cost. A metric with a per-case mean of 0 in any case ends INCONCLUSIVE, so a metric that is often 0 belongs in `info`.
  - **One trial per case is allowed but weaker.** With a single trial on 20–30 cases, the pass-rate false PASS at the margin measured above its alpha/k bound (§6). The docs recommend at least 3 trials.
  - **Small suites detect only large drops.** At the smoke-suite size, with Appendix D's k = 5, only large regressions FAIL reliably; smaller ones end INCONCLUSIVE (§6).
  - **`min_effect` and `max_regression_pct` are product decisions.** The gate can only tell whether a change of that size happened.
- **Code changes:**
  - `evalgate.stats` gets a paired t-interval.
  - `evalgate.gate` uses it for pass-rate metrics, applies alpha/k per bound, and switches to the non-inferiority PASS rule.
  - The verdict-branch tests change accordingly.
  - The result reports the per-bound confidence level.
  - T3.3: `evalgate.stats` gets a log-ratio t-interval and the gate uses it for continuous metrics. The policy keys `bootstrap_resamples` and `seed` and the CLI's `--seed` option are removed. A policy file that still sets either key is rejected, so it must drop them.

## Evidence

- **Review simulations from T2.1 and T2.2** (scripts run by the review agent; method and numbers in the PR descriptions):
  - coverage of the percentile bootstrap and of the paired t-interval, for A/A and for regressions, at 10–150 cases × 1–5 trials: [PR #8](https://github.com/createNull/evalgate/pull/8)
  - the whole gate's false-FAIL rate with 4 gated metrics, and how often regressions PASS under the §2 rule: [PR #9](https://github.com/createNull/evalgate/pull/9)
- **The final measurements** come from `make power` (T3.2), which writes [`docs/power.md`](../power.md) with the false-alarm rate next to `alpha`. Since T3.3 it measures the log-ratio t-interval for latency and cost.
- **The T3.3 comparison** of the bootstrap, the delta method and the log-ratio t-interval, and of the pass-rate rule at the smoke-suite size with k = 5, is in [PR #15](https://github.com/createNull/evalgate/pull/15), with its method and numbers.
- **Literature:** Miller, E. (2024). *Adding Error Bars to Evals: A Statistical Approach to Language Model Evaluations*. arXiv:2411.00640. Read on 2026-12-02 (v1). The parts this ADR relies on:
  - §2: questions are treated as drawn from a super-population.
  - §2.1: standard errors come from the Central Limit Theorem, and bootstrapping is called unnecessary for simple means.
  - §3.1 and §3.3: with several answers per question, compute the standard error over question-level means, not over pooled answers.
  - §4.2: use the paired standard error when two models answer the same questions.
  - §2.2: clustered standard errors are needed when questions come in groups.
