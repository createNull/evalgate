# ADR-0002: The local model and runtime

Status: Proposed (2026-12-23). The runtime and the rules for choosing models are proposed here. The model tags, the runtime version, the measured speed and the trials per ticket are blank until the models have been timed on Laur's machine. Nothing is installed yet.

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
| Runtime version | _blank until installed_ (the latest release on 2026-12-23 was v0.40.25) |

### 2. Pin a build, not only a model name

On Apple Silicon, Ollama can run a model on two engines: MLX, or llama.cpp with a GGUF file. A short tag such as `qwen3.5:9b` holds a build for each, and on this Mac Ollama prefers MLX. So the tag alone doesn't say which weights and engine ran.

- **Use explicit GGUF tags**, such as `qwen3.5:9b-q4_K_M`. They hold one build.
- **Why GGUF and not MLX:** on MLX, schema-constrained output can contain unlimited whitespace, and the open report ([ollama#20234](https://github.com/ollama/ollama/issues/20234)) describes calls that lose about 50 seconds to it. That would add noise to `latency_ms`.
- **What GGUF costs:** probably speed. One user with an M3 Pro measured Gemma 4 12B at 26.7 tokens per second on MLX and 16.5 on GGUF ([ollama#17362](https://github.com/ollama/ollama/issues/17362), July 2026, builds that differ in more than the engine). If GGUF turns out too slow, MLX is the fallback, with the whitespace problem measured first.
- **Record what ran.** Every result carries these `tags`: `model`, `model_digest`, `judge_model`, `judge_digest` and `runtime_version`. T5.3 adds them to the tags it already lists.
- **Turn off "Auto-download updates"** in the Ollama app's settings. Otherwise the app downloads updates by itself and installs them the next time it starts, which could fall between two runs that are compared.

### 3. The models

| Role | Tag | Digest | Mean seconds per call |
|---|---|---|---|
| Triage | _blank_ | _blank_ | _blank_ |
| Small triage | _blank_ | _blank_ | _blank_ |
| Judge | _blank_ | _blank_ | _blank_ |

**First set to measure:** `qwen3.5:9b-q4_K_M` for triage, `qwen3.5:2b-q4_K_M` for small triage and `ministral-3:14b-instruct-2512-q4_K_M` for the judge. Together they are about 17.6 GB to download. The alternatives are under Options considered.

**The timing run.** The real prompts and the runner don't exist until T5.2 and T5.3, so a small script stands in for them. It makes the 120 calls of a smoke run: 20 made-up tickets × 3 trials, one triage call and one judge call each. It uses the real reply fields (`category`, `priority`, `needs_human`, `reply_draft`; `label`, `reason`), stand-in prompts with rules and a few examples, and the settings in §4. It also times the small triage model on the same tickets. The script is committed with the filled-in ADR, so the numbers can be reproduced. T5.3's first real smoke run then confirms them.

A set is accepted when all of these hold:

1. **Speed.** The 120 calls take at most 15 minutes, which is 7.5 seconds per call on average. The mutation study then takes about 1 hour 45 minutes, if the mutants are no slower than the baseline. _This limit is a proposal; Laur confirms or changes it._
2. **Valid output.** Every reply parses against its schema, with the keys in the schema's order.
3. **Memory.** Triage and judge stay loaded together, fully on the GPU (`ollama ps`).

Speed is the check most at risk. At 16.5 tokens per second, 7.5 seconds is about 120 output tokens, before the time to read the prompt. Reply drafts and judge reasons have to stay short.

### 4. How the client calls the runtime

These rules and starting values are input for T5.2 and T5.3.

| Setting | Triage, both sizes | Judge | Why |
|---|---|---|---|
| `think` | `false` | `false` | Qwen3.5 9B and 4B think by default, which costs time and tokens on every call |
| `temperature` | 0.7 | 0 | Qwen's advice for 9B without thinking; Mistral advises below 0.1 |
| `top_p`, `top_k` | 0.8, 20 | not sent | Same advice for 9B |
| `presence_penalty` | 1.5 | not sent | Same advice for 9B, and already the tag's default |
| `num_ctx` | 8192 | 8192 | An estimate: one ticket, the rules and a few examples should fit easily |
| `num_predict` | 1024 | 512 | A cap that normal replies shouldn't reach. The default is no limit |

- **Send these settings in every request.** Otherwise the defaults come from the model tag or, for `num_ctx`, from the machine's GPU memory.
- **Both triage sizes use the same settings,** so the `model-small` mutant changes only the model. Qwen's advice for the 2B model is different (temperature 1.0, presence penalty 2.0).
- **T5.2 picks the value for `TRIAGE_TEMPERATURE=high`.** It has to be clearly above 0.7.
- **Don't send a seed.** Trials have to be independent samples. If a baseline and a candidate shared seeds, an A/A run would compare near-copies and hide false alarms. Without a seed, Ollama passes −1 to llama.cpp, which means a random seed. The Modelfile reference gives a default of 0, but the code doesn't do that.
- **Treat a reply that hits the `num_predict` cap as invalid output.** Its `done_reason` is `length`. The cap matters: an open report describes `qwen3.5:9b` never stopping on very long outputs with thinking off ([ollama#16685](https://github.com/ollama/ollama/issues/16685)). Set a request timeout as well.
- **`latency_ms` is the triage call's `total_duration` minus its `load_duration`,** converted to milliseconds. Loading the model is not the model's latency. The judge's time is not included, so the runtime estimate in T6.1, which uses `latency_ms`, has to add it.
- **Warm up both models before the first measured call,** with the same settings. A different `num_ctx` makes Ollama load the model again.
- **Turn Ollama's cloud features off** (`OLLAMA_NO_CLOUD=1`, or `disable_ollama_cloud` in `~/.ollama/server.json`) and never use a `cloud` tag. Ollama also offers hosted models, and this project uses none.

### 5. Trials per ticket in the smoke suite

| | Value |
|---|---|
| Trials per ticket | _blank until the speed is known_ (the plan assumes 3) |

More trials catch smaller regressions but cost more time. These are the gate's FAIL rates on 20 simulated cases under Appendix D's five statistical metrics (k = 5), from [PR #15](https://github.com/createNull/evalgate/pull/15):

| Trials per ticket | True drop of 10 points | True drop of 20 points | Mutation study | Time at 7.5 s per call |
|---|---|---|---|---|
| 3 | 17.4% | 61.3% | 840 calls | 1 h 45 min |
| 5 | not measured at k = 5 | not measured at k = 5 | 1,400 calls | 2 h 55 min |
| 10 | 58.5% | 98.1% | 2,800 calls | 5 h 50 min |

[`docs/power.md`](../power.md) covers 1, 3 and 5 trials, but with k = 3, so its rates are higher than this suite will get.

- **Fewer than 3 trials** isn't possible without also lowering `min_trials` in Appendix D's `policy.yaml`. The gate rejects runs below it.
- **If the number changes,** T7.1, T7.2 and `trials` in Appendix D's `mutants.yaml` change with it.

## Options considered

**Runtime**

- **Ollama (proposed).** See §1. Its weak points are the two engines behind one tag (§2) and the automatic updates.
- **llama.cpp's own server.** MIT license. Its documentation covers JSON schemas, token counts, timings and a router mode that serves several models. It is the fallback if Ollama's behavior gets in the way. The cost is more setup: choosing GGUF files from Hugging Face ourselves and configuring the router for three models.
- **LM Studio.** It supports JSON schemas. It is under its own terms, not an open-source license, and those limit use to personal or internal business purposes. That is a worse fit for a public example that others should be able to rerun. Its token reporting was not checked.

**Models.** All of these are Apache 2.0 on their official model cards, and none requires accepting terms to download. Sizes are Ollama's download sizes.

| Model | Tag | Size | Notes |
|---|---|---|---|
| Qwen3.5 9B | `qwen3.5:9b-q4_K_M` | 6.6 GB | First triage choice |
| Qwen3.5 4B | `qwen3.5:4b-q4_K_M` | 3.3 GB | Triage if 9B is too slow |
| Qwen3.5 2B | `qwen3.5:2b-q4_K_M` | 1.9 GB | First small triage choice |
| Qwen3.5 0.8B | `qwen3.5:0.8b-q8_0` | 1.0 GB | Small triage if 2B is too close to the triage model |
| Ministral 3 14B | `ministral-3:14b-instruct-2512-q4_K_M` | 9.1 GB | First judge choice: a different family from triage, and this build has no thinking mode |
| Gemma 4 12B | `gemma4:12b-it-q4_K_M` | 8.0 GB | Judge alternative, with open problem reports (below) |
| gpt-oss 20B | `gpt-oss:20b` | 14 GB | Judge alternative, but its thinking can't be turned off, only lowered |

- **Triage and small triage from one family** keeps the prompt format the same, so the `model-small` mutant changes mainly the model's size.
- **The judge from another family** avoids a model grading its own style.
- **Why Gemma 4 12B is not the first judge choice:** an open report describes hangs, empty replies and slow output on Apple Silicon ([ollama#16562](https://github.com/ollama/ollama/issues/16562)). On the reporter's machine, Ministral 3 14B handled the same work normally. The last follow-up there is on Ollama 0.33.1, so the current version may be better. Another open report, on 0.40.19, has thinking that never ends ([ollama#19967](https://github.com/ollama/ollama/issues/19967)); turning thinking off avoided it.
- **Newer Qwen models** (3.6, 3.8 and 4) start at 17 GB or more in Ollama's library. That leaves little room for a judge next to them.

## Consequences

- **The example's results depend on one machine.** Speed and latency don't transfer to another computer. Anyone who reruns the example needs their own baseline.
- **Hosted CI can't run the model.** Example results are produced locally and committed (T7.2). Unit tests use a fake client.
- **Latency is noisier than on a dedicated server.** Other programs, heat and prompt caching all affect it. The A/A runs in T7.1 show how much.
- **Whether `model-small` gets worse is not known yet.** If the small model does as well as the large one, the mutant survives, and that is a result to report.
- **Known risk with schemas:** an open report says Ollama can emit keys in alphabetical order instead of the schema's order ([ollama#18717](https://github.com/ollama/ollama/issues/18717)). In the v0.40.25 code, the models in the first set don't take the affected path. The order matters if the judge should write its reason before its label, so the timing run checks it anyway.

## Evidence

Everything below was read on 2026-12-23. No model has been run yet. The measured values will come from a script's output, not from hand-typed notes.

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
  - [`server/sched.go`](https://github.com/ollama/ollama/blob/v0.40.25/server/sched.go): changed options reload a GGUF model
  - [`app/updater/updater.go`](https://github.com/ollama/ollama/blob/v0.40.25/app/updater/updater.go) and [`updater_darwin.go`](https://github.com/ollama/ollama/blob/v0.40.25/app/updater/updater_darwin.go): the automatic update setting, and installation at startup
- **Ollama [v0.40.0 release notes](https://github.com/ollama/ollama/releases/tag/v0.40.0):** supported models run on MLX by default on Apple Silicon.
- **Ollama's registry:** `qwen3.5:9b` and `qwen3.5:2b` each list a llama.cpp build and an MLX build. The three tags in the first set hold a single GGUF build. Their default settings were read there too.
- **Tags and sizes:** the library pages for [qwen3.5](https://ollama.com/library/qwen3.5/tags), [gemma4](https://ollama.com/library/gemma4/tags), [ministral-3](https://ollama.com/library/ministral-3/tags), [gpt-oss](https://ollama.com/library/gpt-oss/tags), [qwen3.6](https://ollama.com/library/qwen3.6/tags), [qwen3.8](https://ollama.com/library/qwen3.8/tags) and [qwen4](https://ollama.com/library/qwen4/tags).
- **Licenses, thinking defaults and recommended settings:** the model cards for Qwen3.5 [9B](https://huggingface.co/Qwen/Qwen3.5-9B), [4B](https://huggingface.co/Qwen/Qwen3.5-4B), [2B](https://huggingface.co/Qwen/Qwen3.5-2B) and [0.8B](https://huggingface.co/Qwen/Qwen3.5-0.8B), [Gemma 4 12B](https://huggingface.co/google/gemma-4-12B-it), [Ministral 3 14B](https://huggingface.co/mistralai/Ministral-3-14B-Instruct-2512) and [gpt-oss 20B](https://huggingface.co/openai/gpt-oss-20b).
- **Runtime licenses:** the repositories of [Ollama](https://github.com/ollama/ollama) and [llama.cpp](https://github.com/ggml-org/llama.cpp), both MIT.
- **Alternatives:** the [llama.cpp server documentation](https://github.com/ggml-org/llama.cpp/blob/v1.2.0/tools/server/README.md) (v1.2.0), and LM Studio's [structured output page](https://lmstudio.ai/docs/developer/openai-compat/structured-output) and [terms](https://lmstudio.ai/app-terms).
