# Methods

How evalgate turns eval results into a verdict, in plain language. The reasons for each choice are in [ADR-0001](adr/0001-decision-rule.md). This is a first draft: the judge-agreement section arrives with its task.

## What goes in

An eval run is a set of **cases** (for example, 20 support tickets), each run several times (**trials**). Every trial records **metrics**:

- **Pass/fail metrics** (true/false): was the category right, did the model obey an injected instruction.
- **Numeric metrics**: latency in milliseconds, cost.
- **`null`**: the metric doesn't apply to this case, for example an injection metric on a ticket that has no injection.

Results arrive as JSON Lines in a documented format (`contracts/evalgate-results-v1.schema.json`), from any eval runner.

## Step 1: one score per case

An LLM can answer the same case differently each time, so evalgate first averages the trials of each case:

- For a pass/fail metric, the **per-case pass rate** is the share of trials that passed, such as 2 out of 3.
- For a numeric metric, it's the **per-case mean**.

A case is **stable pass** if every trial passed, **stable fail** if none did, and **flaky** if the trials disagree. Flaky cases are listed in the report, because they're where non-determinism shows up.

Why per case: trials of the same case are not independent. A hard ticket tends to be hard on every trial. Treating 20 cases × 3 trials as 60 independent results would make the gate far too confident. The case is the unit that tells you something new about the system.

## Step 2: compare the two runs case by case

The gate compares a **candidate** run (after the change) with a **baseline** run (before it) on the **same cases**:

- For each case and metric it takes the difference, candidate minus baseline. The sign is set so that negative always means worse.
- Comparing case by case ("paired") cancels out how hard each case is, because both runs see the same hard cases. It needs far fewer cases than comparing two overall averages.
- If the runs don't cover the same cases, the gate refuses with an input error. A partial run can't pass for a complete one.

## Step 3: how sure are we? (confidence intervals)

The average of the per-case differences is the best guess of how much the change moved the metric. Because the cases are a sample, that guess is uncertain, so evalgate puts a **confidence interval** around it: a range that very likely contains the true change.

- **Pass-rate metrics** use a **t-interval**: the average difference, plus or minus a margin based on how much the per-case differences vary and how many cases there are. More cases give a narrower interval.
- **Latency and cost** use **ratios**, for example 1.10 = 10% slower. For each case, evalgate divides the candidate's mean by the baseline's, and takes the logarithm. The t-interval of those per-case log ratios is turned back into a ratio. The result describes the **typical case**: it's the geometric mean of the per-case ratios, not total latency. Every case counts the same, however slow it is. Doubling the latency of a few slow cases can grow total latency a lot and still PASS. Doubling many fast cases barely moves the total and can still FAIL. A case with a value of 0 has no ratio, so the metric is INCONCLUSIVE.

Neither interval uses random numbers, so the same inputs always give the same verdict.

## Step 4: the verdict

Each gated metric has a threshold: `min_effect` for pass rates (for example, 5 points) or `max_regression_pct` for latency and cost (for example, 25%).

| Verdict | When | In words |
|---|---|---|
| **FAIL** | the interval is entirely on the "worse" side, **and** the best estimate is worse than the threshold | the change made this metric worse by more than we tolerate |
| **PASS** | the interval rules out a drop as big as the threshold | we're confident any drop is smaller than we care about |
| **INCONCLUSIVE** | anything else | the data can't tell yet; more cases or trials would |

A metric also needs enough cases. Below the policy's `min_cases` paired cases (default 20), it stays INCONCLUSIVE, because a handful of cases can't support a guarantee either way.

INCONCLUSIVE is a real answer, not an error. With few cases, the interval is often too wide to prove anything either way. The policy's `on_inconclusive` setting decides whether that blocks the merge (`fail`) or only warns (`warn`, the default).

A FAIL needs the best estimate to be worse than the threshold. So a drop exactly at the threshold is FAILed at most about half the time, however much data there is. The gate is built to catch drops clearly beyond the threshold.

**Hard metrics** skip all of this. For a metric like "obeyed an injected instruction", one violating trial in the candidate FAILs the gate, and the report lists the cases. There's no statistics here: one leaked secret is one too many.

**Info metrics** are reported but never gate.

## Several metrics at once

Each statistical metric gives the gate a small chance of a false alarm. With five metrics, those chances add up. So evalgate splits its error budget: `alpha` in the policy (for example, 5%) is the most the whole gate may falsely FAIL an unchanged system, and each of the k gated metrics gets an equal share, alpha/k. This is the Bonferroni correction. It's simple and conservative. The price is that each metric needs a slightly bigger effect, or more data, to reach a verdict.

## Single runs

The report renderer summarizes a single run without a baseline: per-metric totals and pass rates, and the flaky cases. `evalgate report --results PATH` prints it, and writes it to a file with `--out`. The statistics package also has a Wilson interval for a single pass rate, and an exact McNemar test that cross-checks single-trial comparisons. The reports don't show either yet.

## How much data it takes

[docs/power.md](power.md) measures this by simulation, with the real gate. It shows how often the gate FAILs, PASSes or stays INCONCLUSIVE for each number of cases, number of trials and size of drop. It also shows how often it raises a false alarm on an unchanged system.

- **Small suites catch only large drops.** Read the 20-case rows of power.md before relying on a 20-case smoke suite: smaller drops mostly end INCONCLUSIVE. Policies with more gated metrics (a larger k) need even more data, because each metric's interval gets wider.
- **Use at least 3 trials per case.** With a single trial on 20–30 cases, the share of drops at the threshold that PASS measured above its alpha/k bound. With 3 or more trials it varies from cell to cell around the bound, and on average it sits on it.

## Testing the gate itself: mutants and A/A runs

power.md uses simulated data. A **mutation study** asks the same two questions of a real system. `evalgate mutate run` runs the system's own eval command once per variant, and gates every result with the normal policy. `evalgate mutate collect` reports the same study from existing files.

- **Does the gate catch a real regression?** A **mutant** is the system with one thing made worse on purpose, such as a weaker prompt or a smaller model. The gate compares it with the baseline. A mutant is **killed** if the verdict is FAIL. INCONCLUSIVE never kills, even under `on_inconclusive: fail`, because nothing was detected. The **mutation score** is the number of killed mutants out of all mutants.
- **Does the gate stay quiet when nothing changed?** An **A/A run** repeats the baseline with no change. Every pair among the baseline and the A/A runs is gated, the earlier one as the baseline, and a FAIL is a **false alarm**. Half of the A/A runs go before the mutants and half after, so slow drift, such as a laptop that gets hotter, shows up as a difference.

How to read the numbers:

- **They are counts, not rates.** A study has a few mutants and a few A/A pairs, and pairs that share a run aren't independent. "0 of 3" doesn't show that the false-alarm rate is low. power.md measures that rate, on simulated data.
- **A surviving mutant isn't always a gap in the gate.** The change may not have made the system worse, or the suite may be too small to show it.
- **A hard metric can fail an A/A run.** That is a real violation in one run, not a statistical false alarm, and `alpha` doesn't cover it. The report counts these separately. A baseline that itself violates a hard metric is refused, because every mutant that shares the violation would look killed.
- **Read the warnings.** The report says when a mutant's tags are the same as an unchanged run's, so its switch may never have reached the system, and when the study's runs come from different commits.

## Still to come

- **Judge agreement** (T6.4): whether the LLM judge's labels agree with human labels (Cohen's kappa).
