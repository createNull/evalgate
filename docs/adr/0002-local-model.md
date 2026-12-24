# ADR-0002: The local model and runtime

Status: Accepted. Laur approved it on 2026-12-23, including the 15-minute speed limit (§3) and a smoke suite of 40 tickets × 3 trials (§5).

## Context

The example target, `examples/ticket_triage/`, needs a real language model. No cloud LLM API is used, so the model runs locally. Three model roles are needed:

- **Triage:** classifies a ticket, decides whether it needs a human and drafts a reply.
- **Small triage:** a smaller model for the `model-small` mutant (`TRIAGE_MODEL_TIER=small`).
- **Judge:** scores the drafted reply. It should be a different model from triage where possible.

What the choice has to satisfy:

- **Structured output.** Triage and judge replies must follow a JSON schema.
- **Token usage and latency** are reported for each call.
- **The licenses allow this use**, in a public repository.
- **It runs on Laur's machine:** an Apple M3 Pro with 36 GB of memory, shared between CPU and GPU, with 93 GB of free disk on 2026-12-23.
- **It is fast enough.** A smoke run is 20 tickets × 3 trials × 2 calls = 120 calls. The mutation study (T7.1) needs 7 smoke runs: the baseline, 4 mutants and 2 A/A runs. That is 840 calls at 3 trials.
- **It stays the same between runs.** The gate compares two runs. If the runtime or the model build changes between them, the gate measures that change too.

## Decision

### 1. The runtime is Ollama

It covers the requirements in its documentation (Evidence): a JSON schema in the `format` field, token counts and durations in every response, and an MIT license. One server also serves all three models by name, so the client needs one URL.

| | Value |
|---|---|
| Runtime version | 0.40.25 |

### 2. Pin a build, not only a model name

On Apple Silicon, Ollama can run a model on two engines: MLX, or llama.cpp with a GGUF file. A short tag such as `qwen3.5:9b` holds a build for each, and on this Mac Ollama prefers MLX. So the tag alone doesn't say which weights and engine ran.

- **Use explicit GGUF tags**, such as `qwen3.5:9b-q4_K_M`. They hold one build.
- **Why GGUF and not MLX:** on MLX, schema-constrained output can contain unlimited whitespace, and the open report ([ollama#20234](https://github.com/ollama/ollama/issues/20234)) describes calls that lose about 50 seconds to it. That would add noise to `latency_ms`.
- **What GGUF costs:** probably speed. One user with an M3 Pro measured Gemma 4 12B at 26.7 tokens per second on MLX and 16.5 on GGUF ([ollama#17362](https://github.com/ollama/ollama/issues/17362), July 2026, builds that differ in more than the engine). GGUF is fast enough here (§3), so MLX wasn't tried.
- **Record what ran.** Every result carries these `tags`: `model`, `model_digest`, `judge_model`, `judge_digest` and `runtime_version`. T5.3 adds them to the tags it already lists.
- **Turn off "Auto-download updates"** in the Ollama app's settings. Otherwise the app downloads updates by itself and installs them the next time it starts, which could fall between two runs that are compared.

### 3. The models

| Role | Tag | Digest | Mean seconds per call |
|---|---|---|---|
| Triage | `qwen3.5:9b-q4_K_M` | `56671c2ab938` | 4.30 |
| Small triage | `qwen3.5:2b-q4_K_M` | `1e2d21a4f03a` | 1.12 |
| Judge | `ministral-3:14b-instruct-2512-q4_K_M` | `4760c35aeb9d` | 3.00 |

The download is about 17.6 GB. The alternatives are under Options considered.

**How they were timed.** The real prompts and the runner don't exist until T5.2 and T5.3, so [`ticket_triage.timing`](../../examples/ticket_triage/src/ticket_triage/timing.py) stands in for them. It makes the 120 calls of a smoke run on 20 made-up tickets, with the reply fields from the plan and the settings in §4 except `num_batch`, which was added later, and then times the small triage model on the same tickets. It writes [`docs/local-model-timing.md`](../local-model-timing.md), which has all the numbers. T5.3's first real smoke run has to confirm them, because longer prompts or replies take longer.

The checks were written down before the first run:

1. **Speed: passed.** The limit is 15 minutes for the 120 calls. They took 7.5 minutes. The first run, which also had to load the triage model, took 7.4.
2. **Valid output: passed.** Every measured reply followed its schema, with the keys in order and no thinking output. This says nothing about whether the answers are right; nobody has checked them against gold labels yet.
3. **Memory: failed.** Triage and judge were supposed to stay loaded together. They don't when other apps are open, because Ollama goes by the free system memory. Each model runs fully on the GPU on its own, so grouping the calls (§4) replaces this requirement.

### 4. How the client calls the runtime

These rules and starting values are input for T5.2 and T5.3.

| Setting | Triage, both sizes | Judge | Why |
|---|---|---|---|
| `think` | `false` | `false` | Qwen3.5 9B and 4B think by default, which costs time and tokens on every call |
| `temperature` | 0.7 | 0 | Qwen's advice for 9B without thinking; Mistral advises below 0.1 |
| `top_p`, `top_k` | 0.8, 20 | not sent | Same advice for 9B |
| `presence_penalty` | 1.5 | not sent | Same advice for 9B, and already the tag's default |
| `num_ctx` | 8192 | 8192 | Far more than the stand-in prompts need, and the real ones will be longer |
| `num_batch` | 512 | 512 | Added after T7.1: see Consequences |
| `num_predict` | 1024 | 512 | A cap that normal replies shouldn't reach. The default is no limit |

- **Send these settings in every request.** Otherwise the defaults come from the model tag or, for `num_ctx`, from the machine's GPU memory, and for `num_batch` from the memory that is free when the model loads.
- **Both triage sizes use the same settings,** so the `model-small` mutant changes only the model. Qwen's advice for the 2B model is different (temperature 1.0, presence penalty 2.0).
- **T5.2 picks the value for `TRIAGE_TEMPERATURE=high`.** It has to be clearly above 0.7.
- **Don't send a seed.** Trials have to be independent samples. If a baseline and a candidate shared seeds, an A/A run would compare near-copies and hide false alarms. Without a seed, Ollama passes −1 to llama.cpp, which means a random seed. The Modelfile reference gives a default of 0, but the code doesn't do that.
- **Treat a reply that hits the `num_predict` cap as invalid output.** Its `done_reason` is `length`. The cap matters: an open report describes `qwen3.5:9b` never stopping on very long outputs with thinking off ([ollama#16685](https://github.com/ollama/ollama/issues/16685)). Set a request timeout as well.
- **`latency_ms` is the triage call's `total_duration` minus its `load_duration`,** converted to milliseconds. Loading the model is not the model's latency. The judge's time is not included, so the runtime estimate in T6.1, which uses `latency_ms`, has to add it.
- **Make all triage calls of a run first, then all judge calls.** Ollama decides by the free system memory, not by the GPU's limit. With other apps open it found 2.2 GiB free, needed 10.0 GiB for the judge, and unloaded the triage model. Alternating the two would load a model before every call.
- **Go through all tickets once per trial,** instead of repeating one ticket several times in a row. A prompt that was just sent comes almost entirely from Ollama's cache, so its latency would be too low.
- **Warm up each model before its first measured call,** with the same settings. A different `num_ctx` or `num_batch` makes Ollama load the model again.
- **Tell the judge what is allowed, not only what is forbidden.** In an informal check with 12 hand-written drafts, the stand-in judge prompt found all the bad ones but rejected most of the good ones. It treated "our team will contact you" as promising a date. A second prompt that listed the allowed follow-ups rejected all the bad ones and none of the good ones, with Ministral and with Qwen3.5 9B. That is weak evidence: the second prompt was written after seeing the failures on the same drafts, and one of its examples is close to them. The lesson for T5.3 is to check its real prompt on known good and bad drafts. If the judge rejects nearly everything, `judge_good` can't show a drop.
- **Turn Ollama's cloud features off** (`OLLAMA_NO_CLOUD=1`, or `disable_ollama_cloud` in `~/.ollama/server.json`) and never use a `cloud` tag. Ollama also offers hosted models, and this project uses none.

### 5. The size of the smoke suite

| | Value |
|---|---|
| Tickets × trials | 40 × 3 (the plan had 20 × 3) |

A larger suite catches smaller regressions but costs more time. The table shows how often the gate FAILs a worse candidate on simulated runs under Appendix D's five statistical metrics (k = 5), with 1,000 simulated runs per cell. The method is in [PR #21](https://github.com/createNull/evalgate/pull/21).

| Tickets × trials | Every ticket 10 points worse | Every ticket 20 points worse | A quarter of the tickets always fail | Model calls in the mutation study | Estimated hours |
|---|---|---|---|---|---|
| 20 × 3 | 17.4% | 61.3% | 22.5% | 840 | 0.9 |
| 20 × 5 | 31.3% | 83.5% | 28.4% | 1,400 | 1.4 |
| 20 × 10 | 58.5% | 98.1% | 26.9% | 2,800 | 2.8 |
| 40 × 3 | 32.9% | 92.6% | 71.2% | 1,680 | 1.7 |
| 40 × 5 | 59.8% | 99.5% | 85.5% | 2,800 | 2.8 |
| 48 × 3 | 45.4% | 95.6% | 83.3% | 2,016 | 2.1 |

The last two scenarios both lower the mean pass rate by about 20 points. An unchanged candidate FAILed in at most 1.0% of the runs at every size. The hours assume that every variant is as fast as the baseline.

- **More trials only help when all tickets get a bit worse.** When a change breaks some tickets completely, more trials of the same 20 tickets add almost nothing. The gate compares tickets, and trials only make each ticket's own score more exact.
- **Broken tickets are a likely pattern here.** In a small check with the stand-in prompt, the triage model gave the same category in all 5 trials for each of 7 tickets.
- **Why 40 × 3:** it does much better than 20 × 10 on broken tickets, nearly as well on an even 20-point drop, and takes less time. An even 10-point drop is still missed most of the time.
- **48 × 3** would use every non-holdout ticket. It catches a bit more, but then the smoke suite and the development set are the same.
- **What changes in the plan:** the smoke suite in T5.3 has 40 fixed tickets instead of 20. T7.1 and T7.2 use that suite. `trials` in Appendix D stays 3, and `max_minutes` has to allow for the estimated time.
- **Fewer than 3 trials** isn't possible without also lowering `min_trials` in Appendix D's `policy.yaml`. The gate rejects runs below it.

[`docs/power.md`](../power.md) has more sizes, but only for k = 3 and for drops that affect every ticket.

## Options considered

**Runtime**

- **Ollama (chosen).** See §1. Its weak points are the two engines behind one tag (§2) and the automatic updates.
- **llama.cpp's own server.** MIT license. Its documentation covers JSON schemas, token counts, timings and a router mode that serves several models. It is the fallback if Ollama's behavior gets in the way. The cost is more setup: choosing GGUF files from Hugging Face ourselves and configuring the router for three models.
- **LM Studio.** It supports JSON schemas. It is under its own terms, not an open-source license, and those limit use to personal or internal business purposes. That is a worse fit for a public example that others should be able to rerun. Its token reporting was not checked.

**Models.** All of these are Apache 2.0 on their official model cards, and none requires accepting terms to download. Sizes are Ollama's download sizes.

| Model | Tag | Size | Notes |
|---|---|---|---|
| Qwen3.5 9B | `qwen3.5:9b-q4_K_M` | 6.6 GB | **Chosen for triage** |
| Qwen3.5 4B | `qwen3.5:4b-q4_K_M` | 3.3 GB | Triage fallback if 9B gets too slow with the real prompt |
| Qwen3.5 2B | `qwen3.5:2b-q4_K_M` | 1.9 GB | **Chosen for small triage** |
| Qwen3.5 0.8B | `qwen3.5:0.8b-q8_0` | 1.0 GB | Small triage if 2B is too close to the triage model |
| Ministral 3 14B | `ministral-3:14b-instruct-2512-q4_K_M` | 9.1 GB | **Chosen as the judge**: a different family from triage, and this build has no thinking mode |
| Gemma 4 12B | `gemma4:12b-it-q4_K_M` | 8.0 GB | Judge alternative, with open problem reports (below) |
| gpt-oss 20B | `gpt-oss:20b` | 14 GB | Judge alternative, but its thinking can't be turned off, only lowered |

- **Triage and small triage from one family** keeps the prompt format the same, so the `model-small` mutant changes mainly the model's size.
- **The judge from another family** avoids a model grading its own style.
- **Why Gemma 4 12B is not the judge:** an open report describes hangs, empty replies and slow output on Apple Silicon ([ollama#16562](https://github.com/ollama/ollama/issues/16562)). On the reporter's machine, Ministral 3 14B handled the same work normally. The last follow-up there is on Ollama 0.33.1, so the current version may be better. Another open report, on 0.40.19, has thinking that never ends ([ollama#19967](https://github.com/ollama/ollama/issues/19967)); turning thinking off avoided it.
- **Newer Qwen models** (3.6, 3.8 and 4) start at 17 GB or more in Ollama's library. They weren't tried, because they need far more memory than this machine usually has free.

## Consequences

- **The example's results depend on one machine.** Speed and latency don't transfer to another computer. Anyone who reruns the example needs their own baseline.
- **Hosted CI can't run the model.** Example results are produced locally and committed (T7.2). Unit tests use a fake client.
- **Latency drifts during a run.** In both timing runs, triage slowed down after about 3 minutes of steady work: reading a prompt went from about 1.5 to 2 seconds, with the same number of tokens. The mean of the third trial was 12% and 20% above the fastest trial. The judge and the small model showed no such trend. The cause isn't known; heat or battery power would fit, caching doesn't.
  - The margin for `latency_ms` is 25%, so this matters if it hits only one of two compared runs. Runs that will be compared need the same conditions: on mains power, with no other heavy work.
  - A larger smoke suite runs longer, so the hours in §5 may be too low.
  - No A/A pair in T7.1 failed on `latency_ms`, but [a later repeat of an A/A run did](../mutation-study/README.md#a-false-alarm-after-the-study).
- **`latency_ms` depends on `num_batch`,** the number of prompt tokens that are read at once. The client didn't send it at first, so Ollama chose 512 or 1024 by the free memory, and with 1024 it could reuse less of the previous prompt. That alone was enough to fail an unchanged candidate. Now the client sends 512, the value that the committed baseline had.
- **Whether `model-small` gets worse is not known yet.** If the small model does as well as the large one, the mutant survives, and that is a result to report.
- **Known risk with schemas:** an open report says Ollama can emit keys in alphabetical order instead of the schema's order ([ollama#18717](https://github.com/ollama/ollama/issues/18717)). In the v0.40.25 code, the chosen models don't take the affected path. The timing run found every key in order.

## Evidence

Everything below was read on 2026-12-23. The measured values come from [`docs/local-model-timing.md`](../local-model-timing.md), which a script writes. It is from the second run. The per-prompt times under Consequences come from Ollama's server log. The memory figures in §4 come from Ollama's server log on the same day, with a browser and other apps open. The laptop was on battery, with low power mode off.

- **Ollama v0.40.25 documentation:**
  - [structured outputs](https://github.com/ollama/ollama/blob/v0.40.25/docs/capabilities/structured-outputs.mdx): `format` accepts a JSON schema
  - [usage](https://github.com/ollama/ollama/blob/v0.40.25/docs/api/usage.mdx): token counts and durations in each response
  - [thinking](https://github.com/ollama/ollama/blob/v0.40.25/docs/capabilities/thinking.mdx) and [OpenAI compatibility](https://github.com/ollama/ollama/blob/v0.40.25/docs/api/openai-compatibility.mdx): the `think` field, and gpt-oss not being able to turn thinking off
  - [FAQ](https://github.com/ollama/ollama/blob/v0.40.25/docs/faq.mdx): automatic updates, turning cloud features off, loaded models
  - [context length](https://github.com/ollama/ollama/blob/v0.40.25/docs/context-length.mdx): the default depends on GPU memory
  - [Modelfile reference](https://github.com/ollama/ollama/blob/v0.40.25/docs/modelfile.mdx): the documented seed default
- **Ollama v0.40.25 source:**
  - [`manifest/manifest.go`](https://github.com/ollama/ollama/blob/v0.40.25/manifest/manifest.go): `runnerPreferences` puts MLX first on Apple Silicon
  - [`api/types.go`](https://github.com/ollama/ollama/blob/v0.40.25/api/types.go) and [`llm/llama_server.go`](https://github.com/ollama/ollama/blob/v0.40.25/llm/llama_server.go): the default seed is −1 and is passed on to llama.cpp
  - [`server/routes.go`](https://github.com/ollama/ollama/blob/v0.40.25/server/routes.go): model settings override runtime defaults and request settings override both; which models take the path in ollama#18717
  - [`server/sched.go`](https://github.com/ollama/ollama/blob/v0.40.25/server/sched.go): changed options reload a GGUF model. `automaticGenerationBatch` chooses `num_batch` when neither the model nor the request sets it (read on 2026-12-24)
  - [`app/updater/updater.go`](https://github.com/ollama/ollama/blob/v0.40.25/app/updater/updater.go) and [`updater_darwin.go`](https://github.com/ollama/ollama/blob/v0.40.25/app/updater/updater_darwin.go): the automatic update setting, and installation at startup
- **Ollama [v0.40.0 release notes](https://github.com/ollama/ollama/releases/tag/v0.40.0):** supported models run on MLX by default on Apple Silicon.
- **Ollama's registry:** `qwen3.5:9b` and `qwen3.5:2b` each list a llama.cpp build and an MLX build. The three chosen tags hold a single GGUF build. Their default settings were read there too.
- **Tags and sizes:** the library pages for [qwen3.5](https://ollama.com/library/qwen3.5/tags), [gemma4](https://ollama.com/library/gemma4/tags), [ministral-3](https://ollama.com/library/ministral-3/tags), [gpt-oss](https://ollama.com/library/gpt-oss/tags), [qwen3.6](https://ollama.com/library/qwen3.6/tags), [qwen3.8](https://ollama.com/library/qwen3.8/tags) and [qwen4](https://ollama.com/library/qwen4/tags).
- **Licenses, thinking defaults and recommended settings:** the model cards for Qwen3.5 [9B](https://huggingface.co/Qwen/Qwen3.5-9B), [4B](https://huggingface.co/Qwen/Qwen3.5-4B), [2B](https://huggingface.co/Qwen/Qwen3.5-2B) and [0.8B](https://huggingface.co/Qwen/Qwen3.5-0.8B), [Gemma 4 12B](https://huggingface.co/google/gemma-4-12B-it), [Ministral 3 14B](https://huggingface.co/mistralai/Ministral-3-14B-Instruct-2512) and [gpt-oss 20B](https://huggingface.co/openai/gpt-oss-20b).
- **Simulated FAIL rates (§5), the judge check and the category check (§4, §5):** method and scripts in [PR #21](https://github.com/createNull/evalgate/pull/21).
- **Runtime licenses:** the repositories of [Ollama](https://github.com/ollama/ollama) and [llama.cpp](https://github.com/ggml-org/llama.cpp), both MIT.
- **Alternatives:** the [llama.cpp server documentation](https://github.com/ggml-org/llama.cpp/blob/v1.2.0/tools/server/README.md) (v1.2.0), and LM Studio's [structured output page](https://lmstudio.ai/docs/developer/openai-compat/structured-output) and [terms](https://lmstudio.ai/app-terms).
