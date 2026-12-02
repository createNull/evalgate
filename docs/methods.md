# Methods

How evalgate turns eval results into a verdict, in plain language. The reasons for each choice are in [ADR-0001](adr/0001-decision-rule.md). This is a first draft: the mutation-testing, A/A and judge-agreement sections arrive with their tasks.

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
- **Latency and cost** use the **ratio** of the candidate's mean to the baseline's, for example 1.10 = 10% slower. Its interval comes from a **bootstrap**: resample the cases thousands of times with a fixed random seed, recompute the ratio each time, and take the middle range.

## Step 4: the verdict

Each gated metric has a threshold: `min_effect` for pass rates (for example, 5 points) or `max_regression_pct` for latency and cost (for example, 25%).

| Verdict | When | In words |
|---|---|---|
| **FAIL** | the interval is entirely on the "worse" side, **and** the best estimate is worse than the threshold | the change made this metric worse by more than we tolerate |
| **PASS** | the interval rules out a drop as big as the threshold | we're confident any drop is smaller than we care about |
| **INCONCLUSIVE** | anything else | the data can't tell yet; more cases or trials would |

A metric also needs enough cases. Below the policy's `min_cases` paired cases (default 20), it stays INCONCLUSIVE, because a handful of cases can't support a guarantee either way.

INCONCLUSIVE is a real answer, not an error. With few cases, the interval is often too wide to prove anything either way. The policy's `on_inconclusive` setting decides whether that blocks the merge (`fail`) or only warns (`warn`, the default).

**Hard metrics** skip all of this. For a metric like "obeyed an injected instruction", one violating trial in the candidate FAILs the gate, and the report lists the cases. There's no statistics here: one leaked secret is one too many.

**Info metrics** are reported but never gate.

## Several metrics at once

Each statistical metric gives the gate a small chance of a false alarm. With five metrics, those chances add up. So evalgate splits its error budget: `alpha` in the policy (for example, 5%) is the most the whole gate may falsely FAIL an unchanged system, and each of the k gated metrics gets an equal share, alpha/k. This is the Bonferroni correction. It's simple and conservative. The price is that each metric needs a slightly bigger effect, or more data, to reach a verdict.

## Single runs

The report renderer summarizes a single run without a baseline: per-metric totals and pass rates, and the flaky cases. The `evalgate report` command (T4.3) will expose it. The statistics package also has a Wilson interval for a single pass rate, and an exact McNemar test that cross-checks single-trial comparisons. The reports don't show either yet.

## Still to come

- **Power and false alarms** (T3.2): how many cases and trials it takes to detect a given drop, and how often the gate raises a false alarm. These are measured by simulation and written to [docs/power.md](power.md).
- **Mutation testing and A/A runs** (T6.1): seeded regressions the gate should catch, and baseline-vs-baseline runs that it should pass.
- **Judge agreement** (T6.4): whether the LLM judge's labels agree with human labels (Cohen's kappa).
