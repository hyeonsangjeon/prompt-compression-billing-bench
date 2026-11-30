# prompt-compression-billing-bench

**Cutting prompt tokens by 48% still raised calculated API cost in 9 of 23 agent runs — a reproducible benchmark for prompt compression, cache invalidation, and real billing.**

<p>
  <a href="https://github.com/hyeonsangjeon/prompt-compression-billing-bench/actions/workflows/check.yml"><img src="https://github.com/hyeonsangjeon/prompt-compression-billing-bench/actions/workflows/check.yml/badge.svg" alt="Record contracts CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="License: MIT"></a>
  <a href="#one-command-offline-reproduction-make-eval--telemetry-export"><img src="https://img.shields.io/badge/Offline_Eval-Zero_API_Keys-16a34a.svg" alt="Offline eval: zero API keys"></a>
</p>

> **LLM FinOps Benchmark Series:** Paired with [`hyeonsangjeon/when-reasoning-pays-off`](https://github.com/hyeonsangjeon/when-reasoning-pays-off) (reasoning effort vs. hidden thinking-token cost) — together separating local token heuristics from calculated API spend.

Documentation: [English results briefing](docs_en/experiment/results-briefing-en.md) ·
[Korean results briefing](docs/experiment/results-briefing-ko.md) ·
[current Korean follow-up](docs/experiment/02-follow-up/README.md) ·
[current English follow-up](docs_en/experiment/02-follow-up/README.md) ·
[Korean experiment records](docs/experiment/README.md) (preserved historical index) ·
[English GBB documentation](docs_en/README.md) ·
[snapshot provenance](docs_en/SNAPSHOT.md)

The current follow-up keeps its two attempted studies separate:
[Cache reuse (한국어)](docs/experiment/02-follow-up/cache-reuse/README.md) ·
[Cache reuse (English)](docs_en/experiment/02-follow-up/cache-reuse/README.md) ·
[SWE-Lancer (한국어)](docs/experiment/02-follow-up/swe-lancer/README.md) ·
[SWE-Lancer (English)](docs_en/experiment/02-follow-up/swe-lancer/README.md).
The [Korean](docs/experiment/README.md) and
[English](docs_en/experiment/README.md) experiment indexes are preserved historical
records; their older status text is not the current follow-up entry.

## The Billing Paradox (First-Study Measured Evidence)

Across **26 Terminal-Bench 2.1 tasks × 4 conditions (104 graded runs, `gpt-5.4`, `2026-09-16~17 UTC`, 1 run per condition)**, compressing eligible log spans cut locally recounted `o200k_base` tokens in the **209 changed spans** from **97,723 → 50,824 (-48.0%)** — yet across the **23 runs where input strings actually changed**, calculated API cost fell in **14** runs and **rose in 9** relative to the same task under `none`.

![Scatter plot of 23 runs with changed input: locally recounted changed-span token reduction on the x-axis versus task-level calculated API cost change relative to none on the y-axis. Tokens decreased in all 23 runs, while calculated API cost was lower in 14 runs and higher in 9.](figures/briefing-en/07-token-cost-relationship.svg)

![Stacked bar chart splitting calculated API cost across the 26 tasks into uncached input, cached input, and output components. Compared with none, LLMLingua-2 lowered uncached-input ($3.14 to $2.26) and output ($1.91 to $1.73) cost while cached-input cost rose ($0.57 to $0.69).](figures/briefing-en/08-billing-components.svg)

| Condition | Grader passes / 26 | Runs with changed input / 26 | Changed spans | Total API input (vs. `none`) | Cached input (subset) | Output tokens | Logical calls | Calculated API cost | Cost delta vs. `none` |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `none` (reference) | 11 | 0 | 0 | 3,530,471 (ref) | 2,276,224 | 127,599 | 253 | **$5.62** (`$5.61866`) | Reference |
| `squeez` (`1.48.4`) | 10 | 1 | 2 | 4,913,043 (+39.2%) | 3,543,168 | 156,847 | 277 | **$6.66** (`$6.663187`) | **+18.6%** |
| `Headroom` (`0.36.5`, paths-only) | 9 | 4 | 53 | 2,392,382 (-32.2%) | 1,117,568 | 126,377 | 208 | **$5.36** (`$5.3620835`) | **-4.6%** |
| `LLMLingua-2` (`0.2.2`) | 10 | 18 | 154 | 3,674,861 (+4.1%) | 2,769,536 | 115,584 | 289 | **$4.69** (`$4.689458`) | **-16.5%** |

- **Same local cut, opposite bill:** Under `LLMLingua-2` (both baseline and compressed runs passing the grader), `sqlite-with-gcov` cut changed-span tokens by **-50.7%** (`284 → 140`) and dropped calculated API cost `$0.22910 → $0.10411` (**-54.6%**), whereas `prove-plus-comm` cut changed-span tokens by **-52.9%** (`446 → 210`) and raised calculated API cost `$0.02682 → $0.04309` (**+60.7%**).
- **Changed-span scope vs. total API input:** `-48.0%` (`97,723 → 50,824`, `tiktoken 0.14.0` / `o200k_base`) covers only the 209 changed spans (`738` measurable pairs, `529` unchanged, `166` missing source pairs excluded — never total API input or billed cost). Output tokens (`$15.00`/1M — 6× uncached input, 60× cached input) and cached-input share move independently: `LLMLingua-2` used **+4.1%** more total API input yet cost **-16.5%** less, while `Headroom` used **-32.2%** less total API input yet cost only **-4.6%** less.
- **Incomplete-run tail dwarfs compression deltas:** All **104 graded runs** totaled **$22.33** (`$22.3333885`; `40` `pass`, `64` `wrong_answer`, `1,027` logical calls). Separately, **5 long-running incomplete runs** stopped before grading (`4` operator-stopped at `$80.879013`, `1` stalled HTTP response at `$6.892241`, excluding `$0.1294175` unconfirmed estimate for 1 missing-usage request) totaled **$87.77** (`$87.771254`) — roughly **3.9×** the entire graded cohort.

> **Measurement limits (read before quoting):**
> - **1 run per condition (`repetitions_per_condition = 1`):** Cannot establish causal compression savings, quality preservation / non-inferiority, or tool ranking. Even with `temperature=0` and `reasoning_effort=none`, **7 comparisons** in `squeez` (3) and `Headroom` (4) changed grader verdict despite **zero** recorded input-string changes.
> - **Calculated API cost, not a reconciled invoice (`invoice_reconciled = false`):** Computed from provider-reported usage using fixed historical rates (**$2.50** uncached input / **$0.25** cached input / **$15.00** output per 1M tokens). Host/server compute costs are excluded. Cached input is a subset of total API input, not additive.
> - **Sources:** [Aggregate usage & cost JSON](data/experiment/preliminary-comparison-summary.json) · [Outcome cost accounting JSON](data/experiment/outcome-cost-accounting.json) · [English results briefing](docs_en/experiment/results-briefing-en.md) · [Plain-language Korean summary](docs/experiment/01-preliminary-comparison/plain-language-results-20260917.md).

## When Compression Breaks Prompt Caching (Analytical Break-Even & Follow-Up Evidence)

> **ANALYTICAL MODEL — NOT MEASURED PROVIDER BILLING:** The break-even curves below are formula-derived from the fixed 10:1 uncached-to-cached input rate ratio (`$2.50` vs. `$0.25` per 1M tokens; 90% cache discount). They are **not** measured provider cache behavior and are **not** empirically validated by the cache-reuse follow-up below.

If mutating a shared prompt prefix invalidates prompt-cache reuse (dropping baseline cache hit rate `h` to `0`) while holding output tokens and call count fixed, input cost breaks even only when total input tokens drop by at least:

```text
(1 - r) = (1 - h) + 0.10 * h = 1 - 0.90 * h   ==>   r*(h) = 0.90*h
```

At `h = 50%` baseline cache hit rate, breaking the prefix requires a **45%** total input reduction just to break even; at `h = 80%`, **72%**; at `h = 90%`, **81%**. Partial cache degradation (retaining half of cache hits) yields `r*(h) = 0.45*h / (1 - 0.45*h)`, and extra output tokens (`$15.00`/1M, 60× cached input) push the required reduction higher still.

![ANALYTICAL MODEL (formula-derived from fixed 10:1 rates, NOT measured provider cache behavior): required total input-token reduction r*(h) versus baseline cache hit rate h for full cache invalidation r*(h) = 0.90*h, partial cache degradation, and full invalidation with +5% extra output tokens.](figures/cache-invalidation-breakeven.svg)

### Follow-Up Studies (Zero-Valid-Result Honesty Preserved)

Both attempted follow-up studies stopped before producing a valid comparative denominator and are kept strictly separated from the first-study measurements and the analytical curve above:

| Follow-up study | Valid denominator | Observed execution summary | Calculated API cost & boundary | Full report |
|---|---|---|---|---|
| **Cache reuse** | **0 valid cycles** (`1` attempted, `1` invalid, `0` replacements; planned `10` cycles / `60` bundles / `300` trials) | `2` bundles started (`1` complete), `6` trials started (`5` complete, `3/5` passed). Stopped pre-dispatch (`stopped_invalid_cycle`) when `none`/reuse-1 `cancel-async-tasks` reached ordinal `3` while reuse-0 had only `2` requests; `squeez` never ran. `18` successful provider calls, `65,423` input, `0` cached input, `9,690` output tokens. | **$0.3089075** calculated API cost (`$0.1635575` input + `$0.14535` output; invoice `not_measured`). **No cache-effect estimate, miss rate, or reuse contrast** — `0` cached input is descriptive partial-cycle usage only. | [Complete English execution result](docs_en/experiment/02-follow-up/cache-reuse/execution-20260923.md) · [Study index](docs/experiment/02-follow-up/cache-reuse/README.md) |
| **SWE-Lancer fixed trace** | **0 valid protocol traces** (`invalid_protocol_trace`; candidate `28565_1001`) | Planned `1` fixed execution (`disable_internet=true`), observed **2 runner groups** (`allow_internet=true` on guarded start) and **2 sandbox startup timeouts** (`computer_startup_timeout`); `0` sandbox ready; **0 provider, model, API, tool, and grader calls**. | **$0.000000** calculated API cost (**not an invoice**; provider-reported cost, invoice, and host compute cost all `not_measured`; grader `not_run`). | [Complete English fixed-trace result](docs_en/experiment/02-follow-up/swe-lancer/fixed-trace-20260923.md) · [Study index](docs/experiment/02-follow-up/swe-lancer/README.md) |

<details>
<summary>View follow-up execution stop diagrams (Cache reuse &amp; SWE-Lancer)</summary>

| Cache reuse (`0 valid cycles`) | SWE-Lancer (`0 valid protocol traces`) |
|---|---|
| ![Cache-reuse execution denominators: 10 planned cycles, 1 attempted, 0 valid, stopped pre-dispatch at ordinal 3 with 18 calls and $0.3089075 calculated cost.](figures/follow-up/cache-execution-denominators-en.svg) | ![SWE-Lancer protocol outcome: 1 planned fixed execution, 2 observed runner groups, 2 sandbox startup timeouts, 0 valid protocol traces, 0 provider or grader calls, $0.000000 calculated cost.](figures/follow-up/swe-protocol-outcome-en.svg) |

</details>

## One-Command Offline Reproduction (`make eval`) & Telemetry Export

Run the deterministic offline evaluation suite with **zero API keys**, **zero provider calls**, and a **hash-verified `o200k_base` tokenizer table**:

```bash
make eval
```

`make eval` prepares and hash-checks the `o200k_base` tokenizer table, runs and bidirectionally verifies [`src/offline_eval.py`](src/offline_eval.py) on the frozen synthetic fixtures ([`fixtures/offline-eval/manifest.json`](fixtures/offline-eval/manifest.json)), exports and verifies synthetic OTLP/JSON and Langfuse telemetry via [`src/telemetry_export.py`](src/telemetry_export.py), and checks the committed figures and accounting aggregates (`src.eda --check`, `src.outcome_cost_accounting --check`, and [`src/cache_breakeven_figure.py`](src/cache_breakeven_figure.py) `--check`). Direct invocation:

```bash
uv run --locked python -m src.offline_eval run --output runs/offline-eval
uv run --locked python -m src.offline_eval verify runs/offline-eval
```

### Offline Synthetic Adapter Summary (`offline-eval-synthetic-v1`)

> **Strictly Local / Synthetic (`measured_local` / `synthetic_fixture`):** `measured_billed = not_measured` (`cost_usd = null`, `input_tokens = null`, `invoice_reconciled = false`), `judge.status = not_run`, `model_calls = 0`, `synthetic = true`. Never merge these local offline numbers into the live billing table above.

| Condition | Protection | Msg tokens (`o200k_base`, Before → After) | Msg token saved | Candidate tokens (Before → After) | Candidate saved | Analytical Turn-2 LCP prefix preserved* | Analytical Turn-2 input cost delta* | Measured billed / Judge |
|---|---|---:|---:|---:|---:|:---:|---:|:---:|
| `none` | `passed` | `3,023 → 3,023` | `0.00%` | `2,771 → 2,771` | `0.00%` | `true` (`1,247 → 1,247`) | `+0.00%` (`$0.00090675 → $0.00090675`) | `not_measured` / `not_run` |
| `caveman` | `passed` | `3,023 → 1,530` | `49.39%` | `2,771 → 1,278` | `53.88%` | `false` (`1,247 → 52`) | `-7.58%` (`$0.00090675 → $0.000838`) | `not_measured` / `not_run` |
| `ast_prune` | `passed` | `3,023 → 2,452` | `18.89%` | `2,771 → 2,200` | `20.61%` | `false` (`1,247 → 52`) | `+294.60%` (`$0.00090675 → $0.003578`) | `not_measured` / `not_run` |

*\*Multi-turn prefix simulation on `offline-0002-multi-turn-cache-prefix` uses exact `Decimal` token-level longest-common-prefix (LCP) arithmetic at fixed 10:1 analytical rates (`$2.50` uncached / `$0.25` cached per 1M). It is strictly an **analytical formula simulation**, not measured provider billing. Breaking the shared Turn-1 prefix (`1,247 → 52` LCP cached tokens) raises analytical Turn-2 input cost by `+294.60%` under `ast_prune` and leaves only `-7.58%` net savings under `caveman` despite cutting `80.87%` of candidate tokens in that fixture.*

### OpenTelemetry (OTLP/JSON) & Langfuse Batch Telemetry Export

Export deterministic, privacy-safe observability bundles for both offline synthetic runs and the first-study measured aggregate:

```bash
make export-telemetry
```

Direct CLI invocation via [`src/telemetry_export.py`](src/telemetry_export.py) (validated against [`schemas/telemetry-export-contract.schema.json`](schemas/telemetry-export-contract.schema.json)):

```bash
uv run --locked python -m src.telemetry_export export \
  --input data/experiment/preliminary-comparison-summary.json \
  --source-kind first-study-aggregate \
  --otel-out runs/telemetry/first-study.otel.json \
  --langfuse-out runs/telemetry/first-study.langfuse.json

uv run --locked python -m src.telemetry_export verify \
  --otel runs/telemetry/first-study.otel.json \
  --langfuse runs/telemetry/first-study.langfuse.json
```

- **Deterministic IDs:** SHA-256-derived 32-hex OTLP `traceId`, 16-hex `spanId`, and `lf-` 24-hex Langfuse event IDs with reproducible UTC timestamps — identical inputs produce byte-identical JSON exports.
- **Privacy guarantees:** Enforces `contains_raw_prompts: false`, rejects forbidden prompt/response keys fail-closed, and runs public-text leak scanning on every exported payload.
- **Billing-label separation:** Synthetic `offline-eval` exports emit `bench.evidence.kind="synthetic_offline_local"`, `bench.billing.measured=false`, `bench.synthetic=true`, `bench.cost.invoice_reconciled=false`, and forbid `gen_ai.usage.*` or cost attributes; `first-study-aggregate` exports emit `bench.evidence.kind="measured_first_study_aggregate"`, `bench.billing.measured=true`, `bench.synthetic=false`, and `bench.cost.invoice_reconciled=false`.

## LLM FinOps Benchmark Series

This repository is part of a two-repository empirical LLM FinOps series separating local token heuristics from calculated API spend:

| Repository | FinOps question | Scope & evidence boundary |
|---|---|---|
| [`hyeonsangjeon/when-reasoning-pays-off`](https://github.com/hyeonsangjeon/when-reasoning-pays-off) | **Reasoning effort vs. hidden thinking-token bill:** when do extra reasoning and output tokens pay off versus waste budget? | Companion reasoning-budget benchmark (see its repository README for its own measured conditions and limits). |
| [`hyeonsangjeon/prompt-compression-billing-bench`](https://github.com/hyeonsangjeon/prompt-compression-billing-bench) *(this repo)* | **Prompt compression vs. cache invalidation & bill:** why do local prompt-token reductions not map 1:1 to lower API bills? | 26 Terminal-Bench 2.1 tasks × 4 conditions (104 graded runs, `gpt-5.4`, 1 run/condition; calculated API cost, not reconciled invoices), zero-valid follow-ups preserved, analytical 10:1 cache break-even `r*(h) = 0.90*h`, and zero-key `make eval` + OTLP/Langfuse export (`measured_billed=not_measured`). |

See [`docs/launch/w1-launch-kit.md`](docs/launch/w1-launch-kit.md) for the reconciled evidence fact sheet, launch drafts, and unexecuted maintainer approval checklists.

## Historical EDA: Identified Candidate Share

Measure **candidate share**—code-excluded identified candidate bytes divided by
each task's request-content UTF-8 bytes—without confusing it with achieved
compression, tool estimates, local token counts or provider usage.

![Historical candidate byte shares across five purpose-selected tasks; two classification rounds, not achieved compression.](figures/task-candidate-share.svg)

| Observed minimum | Observed maximum | Observed sample |
|:---:|:---:|:---:|
| **0.48%** | **35.29%** | **5 purpose-selected tasks** |

These are Terminal-Bench 2.1 purpose-selected tasks, not a representative sample.
Each task aggregates its existing three runs, including retransmitted message history.
Code-reading and mixed-code spans are excluded. This is an **identified candidate
range, not a validated upper bound**. Actual compression rate, quality and billed
savings were not measured.

### Decide in 30 seconds

The chart is generated from [aggregate bytes and sample counts](data/eda/task-candidate-share.csv),
not from a new compression or billing experiment. The instruction classifications
for the two benchmarks contain no review-only task; current performance on mixed
review-and-fix tasks is unmeasured.

The [two-round EDA review (Korean)](docs/eda/README.md) collects the existing
benchmark/input figures and tables with sample counts, denominators and measurement
labels. Its ten figures use relative paths; tool-behavior experiments are separate.

For external sharing, start with the [first-study one-page summary](docs/experiment/01-preliminary-comparison/README.md),
then use the [plain-language Korean summary](docs/experiment/01-preliminary-comparison/plain-language-results-20260917.md),
the [Korean experiment-design appendix](docs/experiment/01-preliminary-comparison/experiment-briefing-20260919.md)
and [plain-language visualization guide](docs/experiment/01-preliminary-comparison/visualization-guide-20260919.md),
then use the [technical evidence report](docs/experiment/01-preliminary-comparison/preliminary-comparison-20260916.md)
for condition-level figures, run identifiers and hashes. The preserved historical
[experiment record (Korean)](docs/experiment/README.md) separates the fixed protocol,
the measured none baseline, static compressor measurements, preliminary comparison
and open decisions as recorded before the current follow-up. The none baseline completed 20 repetitions but stopped
inconclusive under its predeclared rule; the preliminary comparison is one run per
condition, not the preregistered repeated evaluation.

Static token reductions do not establish native quality, prompt-cache behavior,
recovery overhead or cost savings. Setting temperature to zero or reasoning effort
to none does not make a model deterministic or undo the native harness's existing
output elision.

A [deterministic local static-site candidate](docs/pages-static.md) renders the
public allowlist as a navigable first page and evidence documents. Its workflow
builds and checks only; GitHub Pages deployment and repository visibility changes
remain disabled.

## Try it in five minutes

### Cached accountless native run

The repository now has a measured accountless path that makes a real local
model call and applies a native exact-answer judge. One corrected execution with
the pinned Qwen2.5 0.5B snapshot completed in **7.761 seconds** and returned
`wrong_format`. That non-passing verdict is preserved; the proof is about path
completion, not model quality.

Use Python 3.10.12 with the exact versions in
[`requirements/accountless-native.txt`](requirements/accountless-native.txt)
and an already-present model snapshot matching
[`ledgers/accountless-native.json`](ledgers/accountless-native.json). Then choose
a new output root and run ID:

```bash
export ACCOUNTLESS_MODEL_ROOT=/path/to/the/pinned/local/snapshot
export ACCOUNTLESS_NATIVE_OUTPUT_ROOT="$PWD/_work/accountless-native-runs"

python3 -B -m src.accountless_native check ledgers/accountless-native.json
python3 -B -m src.accountless_native run ledgers/accountless-native.json \
  --run-id accountless-native-001
python3 -B -m src.accountless_native verify \
  "$ACCOUNTLESS_NATIVE_OUTPUT_ROOT/accountless-native-001"
```

Exit 0 is a native pass; exit 1 is a completed `wrong_answer` or `wrong_format`.
The cached measurement includes asset preflight, a fresh Python process, runtime
import, model load, inference, judging, and result write. Dependency installation,
model download, and repository clone time are excluded. The proof used no service,
credential, VM, container, paid call, or external provider. It does not establish
cold setup time, representative GSM8K performance, rank, non-inferiority,
determinism, or cost savings. See the [accountless native contract and measured
record](docs/accountless-native.md) for source rights, hashes, timings, the
preserved recorder red, and failure diagnostics.

### Provider-backed benchmark contract check

Run from a clean committed checkout with Python 3.12+ and `uv`. The YAML names
one real Terminal-Bench 2.1 task. The default command validates the task, current
Git commit, public reference ledger and JSON output contract without calling a model.

```bash
uv sync --locked
uv run --locked python run.py experiment examples/experiment/benchmark.yaml
uv run --locked python run.py experiment \
  --verify-result runs/readme-benchmark-result.json
```

The user-facing fields are the experiment type, endpoint environment-variable
name, benchmark name/revision/task, model, condition and JSON output. The wrapper
selects the committed low-level reference ledger and records its SHA-256, replay
protection and retry settings. It detects the current clean `HEAD`; no
`SOURCE_COMMIT` input is needed. `status=checked` with
`outcome=preflight_passed` means the real task identifier and contracts passed
without a provider call. It is not a quality result.

Actual execution is opt-in only:

```bash
uv sync --locked --extra native
# A deployment operator supplies the named endpoint, approved operational ledger,
# benchmark checkout, inventory, queue, retrieval and tokenizer environment values.
uv run --locked python run.py experiment examples/experiment/benchmark.yaml --execute
```

`--execute` verifies that the approved operational ledger changes only the
runtime evidence, approval, calculated-cost ceilings and UTC deadline fields
allowed by the public reference. The fixed call, wall-time, request-size and
output-token boundaries are documented in the
[provider execution safety policy](docs/experiment/execution-safety-policy.md). It then
delegates the selected task to the existing `screening_run --diagnose-task`
path; it does not implement another benchmark engine. The checked path above is
measured in the [current repository validation record](data/experiment/readme-benchmark-validation-20260920.json).
A provider-backed five-minute
completion is a target, not a verified result: this change made no provider call.
`status=failed` with `outcome=technical_incomplete` is not a wrong answer.

The earlier synthetic static example remains a wiring fixture, not the default
five-minute path. Its YAML and result are available in `examples/experiment/`
for offline contract tests only.

For squeez, supply the executable matching the version and SHA-256 in the ledger
through `SQUEEZ_BINARY`. Change **only** `compressor.name` in a ledger copy:

```bash
mkdir -p _work
sed 's/^name = "none"$/name = "squeez"/' ledgers/demo.toml > _work/demo-squeez.toml
uv run --locked python run.py static --source-commit "$SOURCE_COMMIT" _work/demo-squeez.toml
```

The pinned Linux x86-64 binary is version 1.48.4, 2,056,992 bytes, with SHA-256
`ef956365ace3aa5f362847afc000aa008d5b4a26db4ee2c5bcc0d2718d043773`. On
2026-09-19, its versioned release and tag URLs returned `404`. An authenticated
GitHub Actions artifact linked to source commit
`6d7be4e633f04f2276f5384175d435b29141562e` matched the pinned binary, but the
artifact is scheduled to expire on 2026-12-02 and is not a permanent anonymous
download. Keep `SQUEEZ_BINARY` bring-your-own: the npm package's 1.48.4 installer
points to `releases/latest`, so the package version does not pin the downloaded
binary. Verify the final executable's version and SHA-256 before use. There is no
automatic download or fallback to a newer version, and the binary and archive are
not part of this repository's public file set.

## Implementation

- Two static conditions and four native conditions, one frozen-observation pipeline, pinned execution ledgers and result schemas.
- A user-facing YAML request binds to one hash-pinned low-level TOML ledger. `run.py experiment` checks by default and delegates execution to the existing runner; it does not implement a second execution path.
- Separate `tool_reported`, `measured_local` and `measured_billed` fields. No API calls means billing is **not measured**, not a measured zero.
- A reproducible aggregate EDA chart; raw historical requests are not distributed.
- A deterministic static-document renderer with independent Markdown comparison,
  repository-prefix HTTP checks and narrow/wide Chromium checks; it does not deploy.
- A measured [accountless cached local-model path](docs/accountless-native.md)
  for one rights-cleared GSM8K item, separate from the historical
  [Ollama native runner](docs/local-native.md) and not connected to the
  compressor pipeline.
- An opt-in [Harbor/Foundry candidate-compression runner](docs/native-contract.md) for none, squeez, a Headroom paths-only profile and LLMLingua-2, with a shared protected transport, per-task workload metrics, a five-repetition continuation gate and local-first Blob result retrieval. A none baseline is measured; a preliminary native comparison for 26 tasks × four conditions is complete with one run per condition, but the preregistered repeated evaluation remains unexecuted.
- A disabled [local squeez recovery contract](docs/squeez-recovery.md) with byte-exact source verification, run-scoped stores, exact-file cleanup and an owner-only UNIX-socket capability boundary. It is not wired into an agent or the native runner.
- An offline synthetic adapter evaluation harness ([`src/offline_eval.py`](src/offline_eval.py), [`schemas/offline-eval-result.schema.json`](schemas/offline-eval-result.schema.json)) covering `none`, `caveman`, and `ast_prune` over frozen synthetic fixtures with `model_calls = 0`, `measured_billed = not_measured`, `judge.status = not_run`, and exact `Decimal` analytical multi-turn LCP cache simulation.
- A deterministic pure-SVG analytical cache-invalidation break-even renderer ([`src/cache_breakeven_figure.py`](src/cache_breakeven_figure.py)) bound read-only to `data/experiment/outcome-cost-accounting.json`.
- An offline, privacy-safe OpenTelemetry OTLP/JSON and Langfuse batch telemetry exporter ([`src/telemetry_export.py`](src/telemetry_export.py), [`schemas/telemetry-export-contract.schema.json`](schemas/telemetry-export-contract.schema.json)) enforcing deterministic IDs, zero raw prompts, and strict billing-label isolation.

## Protection

The offline path applies either **no added compression** (`none`) or **squeez**
to the same hash-bound log spans. Code, mixed-code output, instructions, message
roles and request settings remain protected. The shared pipeline stops on a
protection failure; it does not silently switch to a different baseline path.

The protected-span check is structural, not proof that every log is safe to lose.
The frozen classification and conservative live Harbor policy are separate.

## Reproduce and compare

Replace the directory placeholders with the paths printed by completed runs.

```bash
uv run --locked python run.py static --verify runs/<run-id>
uv run --locked python -m src.compare runs/<none-run-id> runs/<squeez-run-id> \
  --source-commit "$SOURCE_COMMIT" --output _work/static-comparison
uv run --locked python -m src.eda --check
uv run --locked python -m unittest discover -s tests -v
uv run --locked python evidence.py audit-files .
```

Comparison refuses differences beyond `compressor.name`. It emits JSON/CSV,
including a swap proof, task aggregates, local span counts and separate tool diagnostics.
Full stdout, including squeez headers and retrieval markers, counts toward size;
an expanding result is recorded as an expansion rather than hidden.

## Contracts and next steps

The real accountless Ollama path remains available separately, but its historical
cached runs exceeded five minutes. The no-call benchmark check is not a substitute
for measuring provider-backed wall time.
The native path has one real none baseline with verified result retrieval and
host deallocation. A compressor comparison and deployment-wide caller isolation
have not been validated.

| Need | Read |
|---|---|
| First-study billing paradox briefing (English & Korean) | [English briefing](docs_en/experiment/results-briefing-en.md) · [Korean briefing](docs/experiment/results-briefing-ko.md) |
| Analytical cache-invalidation break-even figure & renderer | [Break-even SVG](figures/cache-invalidation-breakeven.svg) · [Renderer](src/cache_breakeven_figure.py) |
| Offline synthetic adapter evaluation harness (`caveman`, `ast_prune`) | [Offline eval runner](src/offline_eval.py) · [Result schema](schemas/offline-eval-result.schema.json) |
| OpenTelemetry OTLP/JSON & Langfuse batch telemetry exporter | [Telemetry exporter](src/telemetry_export.py) · [Contract schema](schemas/telemetry-export-contract.schema.json) |
| Reconciled evidence fact sheet & unexecuted launch checklists | [W1 launch kit](docs/launch/w1-launch-kit.md) |
| First preliminary comparison in one page | [First-study summary](docs/experiment/01-preliminary-comparison/README.md) |
| Experiment-design review and remaining gaps | [Experiment-design appendix](docs/experiment/01-preliminary-comparison/experiment-briefing-20260919.md) |
| Preliminary results in plain Korean | [Plain-language sharing summary](docs/experiment/01-preliminary-comparison/plain-language-results-20260917.md) |
| User-facing benchmark YAML and JSON contract | [Single-task YAML](examples/experiment/benchmark.yaml) · [Result schema](schemas/experiment-result.schema.json) |
| Offline synthetic contract fixture | [Static YAML](examples/experiment/static.yaml) · [Static JSON](examples/experiment/static-result.json) |
| All EDA and preliminary-result charts | [Plain-language visualization guide](docs/experiment/01-preliminary-comparison/visualization-guide-20260919.md) |
| Condition-level evidence, run identifiers and hashes | [Preliminary comparison evidence](docs/experiment/01-preliminary-comparison/preliminary-comparison-20260916.md) |
| Exact execution, provenance, adapter and measurement contracts | [Static contract](docs/static-contract.md) |
| Disabled local squeez source recovery and lifecycle boundary | [Local recovery contract](docs/squeez-recovery.md) |
| Accountless native execution and historical evidence | [Local native runner](docs/local-native.md) |
| Opt-in Foundry path, workload metrics and proposed baseline rule | [Native contract](docs/native-contract.md) |
| Hash-bound cache runtime launcher and its still-required owner context | [Cache reuse contract](docs/cache-reuse.md) |
| Provider-backed Cache execution with zero valid cycles and no comparison | [Complete English execution result](docs_en/experiment/02-follow-up/cache-reuse/execution-20260923.md) |
| Current follow-up study and separate Cache/SWE reading paths | [한국어](docs/experiment/02-follow-up/README.md) · [English](docs_en/experiment/02-follow-up/README.md) |
| Historical protocol, baseline, static compressors and open decisions | [Preserved experiment record](docs/experiment/README.md) |
| Deferred SWE-Lancer candidate evaluation and no-trace boundary | [SWE-Lancer candidate evaluation](docs/experiment/swe-lancer-candidate-evaluation-20260920.md) |
| SWE-Lancer fixed trace with zero valid protocol traces and zero provider calls | [Complete English fixed-trace result](docs_en/experiment/02-follow-up/swe-lancer/fixed-trace-20260923.md) |
| Unsupported paths and readiness gaps | [Status](STATUS.md) |
| What may be shared and what stays private | [Publication grades](docs/publication.md) |
| Third-party provenance and exact license copies | [Third-party notices](THIRD_PARTY_NOTICES.md) |
| Local static first page, checks and non-deployment boundary | [Static Pages candidate](docs/pages-static.md) |

## License

Project-authored source is licensed under the [MIT License](LICENSE).
Third-party materials remain subject to their own terms; see
[Third-party notices](THIRD_PARTY_NOTICES.md). The root license does not grant
rights to unapproved assets or resolve the documented DeepSWE and LLMLingua2
redistribution boundaries.

No raw run, prompt, recovery stash, imported tree or private work note is published automatically.
