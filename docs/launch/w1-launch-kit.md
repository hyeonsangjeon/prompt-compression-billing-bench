# W1 Launch Kit — `prompt-compression-billing-bench`

> **Publication & Evidence Gate:** Every measured number in this launch kit is drawn directly from committed repository artifacts (`data/experiment/preliminary-comparison-summary.json`, `data/experiment/outcome-cost-accounting.json`, `docs_en/experiment/results-briefing-en.md`, `docs_en/experiment/02-follow-up/cache-reuse/execution-20260923.md`, and `docs_en/experiment/02-follow-up/swe-lancer/fixed-trace-20260923.md`). Analytical formulas and offline/synthetic harnesses are explicitly separated from measured provider runs.
>
> **Execution Status of External Actions:** Sections 4, 5, and 6 contain **unexecuted proposals** (`gh repo edit`, sibling-repository cross-link snippet, and release/PR/posting checklists). **None of these external commands or posts have been executed; all require explicit maintainer approval.**

---

## Section 1: Evidence Fact Sheet

Use this section as the single source of truth for all public claims, summaries, and Q&A replies. Do not strip caveats or merge distinct units (local tokens, API-reported tokens, calculated API cost, server compute cost, and reconciled invoices).

### 1.1 Preliminary Native Comparison (Measured — Preliminary, 1 Run per Condition)

- **Sample & design:** `26` Terminal-Bench 2.1 tasks (pinned revision `7131e4375048a0e408a8fb404b5f499d726b695b`; non-random subset of 89 tasks) × `4` conditions (`none`, `squeez` `1.48.4`, `Headroom` `0.36.5` paths-only profile, `LLMLingua-2` `0.2.2`) = **`104` fully graded condition runs**, with **`1` repetition per task and condition** (`repetitions_per_condition = 1`). The four conditions are paired on the same 26 tasks, not 104 independent tasks.
- **Model & execution window:** `gpt-5.4` (provider-reported `gpt-5.4-2026-03-05`), `temperature=0`, `reasoning_effort=none` (settings record only; does not establish deterministic outputs or request counts), executed `2026-09-16~17 UTC`.
- **Pricing & billing boundary:** Calculated API cost applies a fixed historical rate table (`$2.50` / 1M uncached input tokens, `$0.25` / 1M cached input tokens, `$15.00` / 1M output tokens) to provider-reported usage. Cached input is a **subset** of total API input, not an additive quantity. These figures are **calculated API cost, not reconciled invoices**, and they exclude server/host compute cost.

| Condition | Grader passes / 26 | Runs with changed input / 26 | Changed spans | Total API input tokens | Cached input tokens (subset) | Output tokens | Logical calls / delivered | Calculated API cost (rounded) | Exact calculated cost (USD) | Cost delta vs `none` | Total input delta vs `none` |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `none` (reference) | 11 | 0 | 0 | 3,530,471 | 2,276,224 | 127,599 | 253 | `$5.62` | `$5.61866` | Reference | Reference |
| `squeez` (`1.48.4`) | 10 | 1 | 2 | 4,913,043 | 3,543,168 | 156,847 | 277 | `$6.66` | `$6.663187` | **`+18.6%`** | `+39.2%` |
| `Headroom` (`0.36.5`, paths-only) | 9 | 4 | 53 | 2,392,382 | 1,117,568 | 126,377 | 208 | `$5.36` | `$5.3620835` | **`-4.6%`** | `-32.2%` |
| `LLMLingua-2` (`0.2.2`) | 10 | 18 | 154 | 3,674,861 | 2,769,536 | 115,584 | 289 | `$4.69` | `$4.689458` | **`-16.5%`** | `+4.1%` |

- **Local changed-span token reduction (distinct from total API input or cost):**
  - Out of `78` runs with compression enabled (`26 × 3`), **`23` runs had changed input strings** (`squeez` `1`, `Headroom` `4`, `LLMLingua-2` `18`) and `55` had no recorded string change.
  - Across **`209` changed spans** (`738` measurable pairs, `529` unchanged pairs; `166` missing source pairs excluded rather than zero-filled), locally recounted tokens (`tiktoken 0.14.0` / `o200k_base`) fell from **`97,723` → `50,824` (`-48.0%`**, exact `-47.99%`).
  - **Scope rule:** `-48.0%` applies solely to the 209 changed spans, never to total API input or billed cost.
- **Task-level token reduction vs. calculated cost direction:**
  - Across the **`23` changed runs** (spanning `18` distinct tasks; baseline costs repeat when multiple compressors changed the same task), **`14` had lower calculated API cost** and **`9` had higher calculated API cost** than the same task under `none`.
  - **Same-magnitude token cuts, opposite cost moves** (both `LLMLingua-2`, both `pass` under `none` and compressed):
    - `sqlite-with-gcov`: changed-span tokens `-50.7%` (`284 → 140`, 4 spans), calculated API cost `$0.22910 → $0.10411` (**`-54.6%`**).
    - `prove-plus-comm`: changed-span tokens `-52.9%` (`446 → 210`, 7 spans), calculated API cost `$0.02682 → $0.04309` (**`+60.7%`**).
- **Cost-component shift (`none` → `LLMLingua-2`):** Uncached input cost moved `$3.14 → $2.26`, output cost `$1.91 → $1.73`, and cached input cost `$0.57 → $0.69` (component-recalculated sums differ from the published precise aggregate by `$0.000007` across the four conditions; both round identically to cents).
- **Quality & single-repetition limit:** Total grader verdicts across the `104` graded runs were `40` `pass` and `64` `wrong_answer`. In `squeez` (`3`) and `Headroom` (`4`), **`7` comparisons changed grader verdict despite zero recorded input-string changes**. With `1` run per condition and uncontrolled cache, request count, execution trajectory, and cross-condition concurrency, these observations **do not establish compressor rankings, causal compression effects, quality non-inferiority, or production savings**.
- **Completed vs. incomplete-run cost accounting (`data/experiment/outcome-cost-accounting.json`):**
  - **`104` graded runs:** **`$22.33`** confirmed calculated API cost (exact `$22.3333885`; `1,027` logical calls / delivered responses; completed-cohort arithmetic `$0.56` per pass = `$22.3333885 ÷ 40`, not program-wide cost per pass and not customer acceptance).
  - **`5` separate long-running incomplete runs** (stopped before grading: `4` operator-stopped at `$80.879013`, `1` stalled HTTP response at `$6.892241`; excludes an unconfirmed input-only estimate of `$0.1294175` for 1 request with missing usage): **`$87.77`** confirmed calculated API cost (exact `$87.771254`; `2,783` logical calls, `2,782` successful responses) — roughly `3.9×` the entire 104-run graded cohort. These two totals come from different cohorts and are neither per-run averages nor a compressor comparison.

### 1.2 Follow-Up Studies (Measured — Zero-Valid-Result Honesty Preserved)

| Follow-up study | Planned unit | Valid outcome denominator | Observed execution summary | Calculated API cost & billing boundary | Strict quotation boundary |
|---|---|---|---|---|---|
| **Cache reuse** (`docs_en/experiment/02-follow-up/cache-reuse/execution-20260923.md`) | `10` initial valid cycles (`60` bundles, `300` task trials; `{none, squeez}` × reuse `{0, 1, 2}`, 5 fixed tasks, `gpt-5.4`) | **`0 valid cycles`** (`1` attempted, `1` invalid, `0` replacements) | `2` bundles started (`1` complete), `6` task trials started (`5` complete, `3/5` passed — completed trials only). Stopped before dispatch (`stopped_invalid_cycle`) when `none`/reuse-1 `cancel-async-tasks` reached ordinal `3` while reuse-0 had only `2` requests. Planned `squeez` never ran. `18` successful provider calls, `65,423` input, `0` cached input, `9,690` output tokens. | **`$0.3089075`** calculated API cost (input `$0.1635575` + output `$0.14535`); invoice **`not_measured`**. | **No cache-effect estimate, miss rate, reuse contrast, savings estimate, or stability result.** `cached input 0` is descriptive partial-cycle API usage, never a 0% cache effect or miss rate. Execution date/window/timezone is not retained in the sealed public record. |
| **SWE-Lancer fixed trace** (`docs_en/experiment/02-follow-up/swe-lancer/fixed-trace-20260923.md`) | `1` fixed execution of candidate `28565_1001` (`diamond` / `ic_swe`, `gpt-4o` / `gpt-4o-2024-11-20` pinned pre-dispatch, `disable_internet=true`) | **`0 valid protocol traces`** (`invalid_protocol_trace`) | Initial pre-dispatch check `27/29` (failed `task.row`, `image.config`), later `31/31`. **`2` runner groups** observed against a 1-execution plan; guarded start observed `allow_internet=true` vs configured `disable_internet=true`. **`2` sandbox startup timeouts** (`computer_startup_timeout`); `0` sandbox ready; **`0` provider, model, API, tool, and grader calls**. | **`$0.000000`** calculated API cost (zero dispatched requests; **not an invoice**). Provider-reported cost, invoice, and host-compute cost are all **`not_measured`**. | Grader **`not_run`**; task quality **`not_measured`**. The two `correct=False` rows are startup-error placeholders, not graded failures. Does not support pass rate, candidate quality, reliability, or cost claims. |

### 1.3 Analytical Model vs. Measured Billing (Strictly Separated)

- **Label:** **Analytical / formula-derived — NEVER measured provider billing.**
- **10:1 Cache-Invalidation Break-Even Formula (`r*(h) = 0.90h`):**
  - Under the study's fixed 10:1 uncached-to-cached input rate ratio (`$2.50` uncached vs. `$0.25` cached per 1M tokens, so `alpha = 0.25 / 2.50 = 0.10` and cache discount `1 - alpha = 0.90`), suppose a leading prompt prefix has baseline cache hit rate `h` (`0 <= h <= 1`).
  - If compressing that prefix cuts its token count by fraction `r` (`0 <= r < 1`) while invalidating prefix-cache reuse (dropping hit rate from `h` to `0`), holding output tokens and request counts fixed, input cost breaks even only when:
    ```text
    (1 - r) = (1 - h) + 0.10 * h = 1 - 0.90 * h
    ==>  r*(h) = 0.90h
    ```
  - **Analytical reference points:** at `h = 0.50`, break-even requires `r* = 45.0%`; at `h = 0.70`, `r* = 63.0%`; at `h = 0.80`, `r* = 72.0%`; at `h = 0.90`, `r* = 81.0%`.
  - **Boundary:** Purely algebraic input-only bound assuming full cache invalidation and constant request/output trajectories. In live agent loops, output tokens (`$15.00`/1M — 6× uncached input, 60× cached input) and request counts also move. This formula is **not** empirically validated by the cache-reuse follow-up (`0 valid cycles`).

### 1.4 Offline / Synthetic Adapter Harness (`caveman`, `ast_prune`) — Strictly Local-Only

- **Label:** **Synthetic / local-only** — zero provider calls, zero billing measurements, zero quality judgments.
- **Required telemetry & contract fields:**
  - `measured_billed = billed_unavailable()` (`measured_billed=not_measured`: `status="not_measured"`, `cost_usd=None`, `input_tokens=None`, `cached_input_tokens=None`, `output_tokens=None`)
  - `judge.status = "not_run"`
  - `model_calls = 0`
  - `synthetic = true`
- **Scope:** Local `o200k_base` token deltas produced by `caveman` or `ast_prune` in offline runs verify protection boundaries, determinism, and schema/telemetry plumbing (including OpenTelemetry GenAI / Langfuse-compatible export). They **never** substantiate live API savings, cache preservation, or task pass rates.

---

## Section 2: Show HN Launch Draft (English)

### Title Options (<= 80 characters)

1. `Show HN: Prompt compression cut changed tokens 48%, API cost rose in 9/23 runs` (78 chars)
2. `Show HN: Prompt-Compression-Billing-Bench – Fewer tokens != lower LLM API cost` (78 chars)
3. `Show HN: Benchmarking prompt compression vs. calculated LLM API cost (offline)` (78 chars)

### Post Body

We built **prompt-compression-billing-bench** to test an assumption we kept seeing in agent engineering: that dropping 40–50% of local prompt tokens automatically cuts your LLM bill by 40–50%.

Repo: `https://github.com/hyeonsangjeon/prompt-compression-billing-bench`

**What we actually observed (26 Terminal-Bench 2.1 tasks × 4 conditions = 104 graded runs, `gpt-5.4`, 1 run per condition):**

- Across the 78 runs with compression enabled (`squeez`, `Headroom` paths-only profile, `LLMLingua-2`), input strings actually changed in 23 runs (209 changed spans, after protecting code, structured data, and instructions).
- Local `o200k_base` tokens in those 209 changed spans dropped from **97,723 → 50,824 (-48.0%)**.
- Yet across those **23 changed runs**, calculated API cost was **lower in 14 and higher in 9** relative to same-task `none`.
- Aggregate calculated API cost across all 26 tasks (fixed rates: $2.50/1M uncached input, $0.25/1M cached input, $15.00/1M output — calculated API cost, not reconciled invoices, excluding server compute):
  - `none`: **$5.62** (reference, 11/26 pass)
  - `squeez`: **$6.66 (+18.6%)**, total API input +39.2% (10/26 pass)
  - `Headroom` (paths-only): **$5.36 (-4.6%)**, total API input -32.2% (9/26 pass)
  - `LLMLingua-2`: **$4.69 (-16.5%)**, total API input +4.1% (10/26 pass)
- Two `LLMLingua-2` tasks where both baseline and compressed runs passed the grader show why local token cuts don't predict bills:
  - `sqlite-with-gcov`: -50.7% changed-span tokens → **$0.22910 → $0.10411 (-54.6%)**
  - `prove-plus-comm`: -52.9% changed-span tokens → **$0.02682 → $0.04309 (+60.7%)**
- Separately, **5 long-running incomplete runs** stopped before grading racked up **$87.77** in confirmed calculated API cost vs. **$22.33** for all **104 graded runs** combined. Unbounded trajectories dwarfed every compression delta.

**Why local token counts decouple from bills:**

1. **Prompt caching (analytical model, not measured billing):** At a 10:1 uncached-to-cached input rate ($2.50 vs. $0.25/1M), if mutating a leading prefix invalidates cache reuse (hit rate `h -> 0`) with output and calls held fixed, the analytical input-only break-even reduction is **`r*(h) = 0.90h`** (72% reduction just to break even at 80% cache hit rate). We label this strictly analytical/formula-derived, not measured provider billing.
2. **Output tokens & extra turns:** At $15/1M output (6× uncached input, 60× cached input), a small shift in agent turns or output length easily swamps input savings.
3. **Zero-valid-result follow-ups (kept public, not buried):** We attempted two follow-up studies and kept both failed denominators on the front page:
   - *Cache-reuse follow-up:* **0 valid cycles** (1 attempted, 18 successful provider calls, 65,423 input, 0 cached input, 9,690 output, $0.3089075 calculated cost; stopped pre-dispatch when reuse-1 produced a 3rd request with no reuse-0 ordinal-3 predecessor — no cache-effect estimate).
   - *SWE-Lancer fixed trace:* **0 valid protocol traces** (candidate `28565_1001`, 2 runner groups against a 1-execution plan, 2 sandbox startup timeouts, 0 provider/grader calls, $0.000000 calculated cost, not an invoice).

**Try it offline in one command (zero API keys):**

```bash
make eval
```

`make eval` runs deterministic offline verification, protection-boundary checks, analytical cache break-even calculations, synthetic local-only adapter runs (`caveman` / `ast_prune` — explicitly tagged `synthetic=true`, `model_calls=0`, `judge.status="not_run"`, `measured_billed=not_measured`), and OpenTelemetry GenAI / Langfuse-compatible JSON trace export so observability pipelines never mix synthetic local token counts with live billing data.

**Companion LLM FinOps benchmark:** This repo is part of a two-repo FinOps empirical series alongside [`hyeonsangjeon/when-reasoning-pays-off`](https://github.com/hyeonsangjeon/when-reasoning-pays-off), which examines the other half of agent spend — when extra reasoning/output tokens actually pay off versus burn budget.

Happy to answer questions on the measurement contract, why we refused to turn invalid cycles into estimates, or what a properly powered multi-repetition study would need.

### Anticipated Skeptical HN Q&A

**Q1: Only 1 repetition per condition? With stochastic agent loops, doesn't that make the +/-18% condition deltas pure noise?**
Yes — that is a central point of the report, not something we hide. Even with `temperature=0` and `reasoning_effort=none`, 7 comparisons in `squeez` (3) and `Headroom` (4) flipped grader verdicts despite **zero** recorded input-string changes. That is exactly why our claim boundary says these 104 runs do **not** rank compressors, prove non-inferiority, or establish causal savings. What 1 run per condition *does* refute cleanly is the naive rule of thumb that "-48% local tokens in compressed spans translates directly into -48% billed cost," because the billing components (uncached input, cached input, output, request counts) move independently.

**Q2: Why publish follow-ups with 0 valid cycles and 0 valid protocol traces instead of dropping them or silently rerunning until they pass?**
Because silently retrying until a run looks clean is how benchmark selection bias creeps in. In the cache-reuse follow-up, `cancel-async-tasks` emitted 3 logical requests on reuse-1 vs. 2 on reuse-0, so there was no valid ordinal-3 pair; our guard stopped before dispatch and recorded `$0.3089075` and `0 valid cycles` rather than fabricating a cache miss rate from `cached input = 0`. In SWE-Lancer, 2 runner groups appeared against a 1-execution plan, the observed network flag contradicted `disable_internet=true`, and both timed out during sandbox startup with `0` provider/grader calls (`$0.000000` calculated cost, invoice/host cost `not_measured`). Preserving invalid runs and their exact failure classes is part of the reproducibility contract.

**Q3: Why report "calculated API cost" instead of actual reconciled provider invoices?**
We multiply provider-reported token usage by the fixed historical price table ($2.50 uncached input, $0.25 cached input, $15.00 output per 1M tokens) and explicitly mark `invoice_reconciled: false`. We did not reconcile individual experiment runs against end-of-month billing statements or include full server/host compute in the condition totals, so calling those numbers "actual invoices" would be false. The schema enforces three separate fields (`tool_reported`, `measured_local`, `measured_billed`) precisely to prevent conflating local counts, rate-table calculations, and billed charges.

**Q4: Why ship offline `caveman` and `ast_prune` adapters if they don't measure live billing savings?**
Because developers still need a fast, zero-spend harness to test span protection (making sure code, instructions, and structured payloads aren't mangled), deterministic token accounting, and OTel/Langfuse export before spending money on live agent runs. To prevent anyone from misquoting offline runs as billing wins, the contract hard-codes `measured_billed = billed_unavailable()` (`status="not_measured"`, `cost_usd=None`, `input_tokens=None`), `judge.status="not_run"`, `model_calls=0`, and `synthetic=true`.

**Q5: Does the analytical formula `r*(h) = 0.90h` prove that prompt compression always loses money when prompt caching is active?**
No — it is strictly an **analytical, input-only break-even bound** for the case where compression mutates a shared prefix and drives cache reuse from `h` to `0` at a 10:1 input/cache price ratio while holding output and request counts constant. If compression is applied *after* the cached prefix boundary (preserving cache hits on the static prefix) or reduces downstream agent turns/output tokens, total cost can still drop. Conversely, if compression breaks prefix hits without a huge reduction — or adds extra recovery turns — total cost rises.

---

## Section 3: GeekNews Launch Draft (Korean)

### 제목 후보

1. `프롬프트 토큰을 48% 줄였는데 계산 비용은 23건 중 9건에서 올랐습니다 (prompt-compression-billing-bench)`
2. `prompt-compression-billing-bench: 로컬 토큰 절감과 LLM API 계산 비용이 어긋나는 이유`
3. `LLM 프롬프트 압축 벤치마크 공개 — 로컬 -48.0% vs API 계산 비용 +18.6% ~ -16.5%`

### 3줄 핵심 요약

- Terminal-Bench 2.1 26개 과제 × 4개 조건(104건, `gpt-5.4`, 조건당 1회) 예비 비교에서 실제 문자열이 바뀐 209개 구간의 로컬 토큰은 `97,723 → 50,824`로 48.0% 줄었지만, 변경이 발생한 23건 중 API 계산 비용은 14건에서 낮아지고 9건에서 오히려 높아졌습니다.
- 전체 API 계산 비용은 추가 압축 없음(`$5.62`) 대비 `squeez` `$6.66`(+18.6%), `Headroom`(경로 묶기 프로필) `$5.36`(-4.6%), `LLMLingua-2` `$4.69`(-16.5%)로 엇갈렸고, 채점 전 중단된 장기 미완료 5건의 확인 비용(`$87.77`)이 완결 104건 전체(`$22.33`)의 약 3.9배를 차지했습니다.
- API 키 없이 `make eval` 한 줄로 오프라인 보호 규칙·합성 어댑터·해석적 캐시 손익분기식(`r*(h) = 0.90h`)·OTel/Langfuse 트레이스 내보내기를 재현할 수 있으며, 유효 결과 0건으로 끝난 후속 실험 2건도 그대로 공개했습니다.

### 본문

에이전트 워크로드에서 로그나 긴 출력을 압축해 로컬 토큰을 절반 가까이 줄이면 API 요금도 비슷하게 줄어들 것이라는 전제가 자주 쓰입니다. 실제로 그 전제가 성립하는지 확인하려고 측정 계약과 공개 집계, 오프라인 검증 하네스를 묶어 저장소로 정리했습니다.

- 저장소: `https://github.com/hyeonsangjeon/prompt-compression-billing-bench`

#### 1. 예비 비교 실측 수치 (26과제 × 4조건 = 104건, `gpt-5.4`, 조건당 1회)

2026-09-16~17 UTC에 Terminal-Bench 2.1의 26개 과제를 네 조건으로 각각 1회 실행했습니다(`gpt-5.4` / 제공자 보고 `gpt-5.4-2026-03-05`, `temperature=0`, `reasoning_effort=none`). 비용은 제공자 보고 토큰에 당시 고정 단가(일반 입력 `$2.50`/1M, 캐시 입력 `$0.25`/1M, 출력 `$15.00`/1M)를 곱한 **API 계산 비용**이며, 실제 청구서 대사 금액이 아니고 서버 컴퓨팅 비용은 제외했습니다.

| 조건 | 채점 통과 / 26 | 문자열 변경 / 26 | 전체 API 입력 변화 | API 계산 비용 | 기준 대비 변화 |
|---|---:|---:|---:|---:|---:|
| `none` (기준) | 11 | 0 | 기준 (`3,530,471`) | `$5.62` (`$5.61866`) | 기준 |
| `squeez` (`1.48.4`) | 10 | 1 | `+39.2%` | `$6.66` (`$6.663187`) | **`+18.6%`** |
| `Headroom` (`0.36.5`, 경로 묶기) | 9 | 4 | `-32.2%` | `$5.36` (`$5.3620835`) | **`-4.6%`** |
| `LLMLingua-2` (`0.2.2`) | 10 | 18 | `+4.1%` | `$4.69` (`$4.689458`) | **`-16.5%`** |

- **로컬 변경 구간 토큰:** 압축 조건 78건 중 실제 문자열이 바뀐 23건(209개 구간)만 `tiktoken 0.14.0 / o200k_base`로 다시 세면 `97,723 → 50,824`(**`-48.0%`**)였습니다. 전체 입력이나 청구 토큰의 감소율이 아닙니다.
- **같은 50%대 압축, 정반대 비용 방향:** 두 사례 모두 `LLMLingua-2` 적용 후 기준·압축 모두 채점을 통과했지만 결과는 갈렸습니다.
  - `sqlite-with-gcov`: 변경 구간 토큰 `-50.7%` → 계산 비용 `$0.22910 → $0.10411` (**`-54.6%`**)
  - `prove-plus-comm`: 변경 구간 토큰 `-52.9%` → 계산 비용 `$0.02682 → $0.04309` (**`+60.7%`**)
- **미완료 롱테일 비용:** 완결·채점된 104건의 합계는 **`$22.33`**(`$22.3333885`)인 반면, 채점 전 끝난 별도 장기 미완료 5건(운영자 종료 4건 + HTTP 응답 정체 1건; 사용량 누락 1요청의 입력 전용 추정 `$0.1294175` 제외)의 확인 비용만 **`$87.77`**(`$87.771254`)이었습니다.

#### 2. 왜 로컬 토큰 감소와 비용이 어긋나는가

- **해석적 10:1 캐시 손익분기식 (`r*(h) = 0.90h`, 실측 청구액 아님):** 고정 단가 기준 일반 입력(`$2.50`)과 캐시 입력(`$0.25`)은 10:1 비율(90% 할인)입니다. 출력 토큰과 요청 수가 같다고 가정할 때, 압축이 앞부분 프리픽스 캐시를 깨뜨려 적중률 `h`가 `0`이 되면 입력 비용만 본전을 맞추는 데도 `r*(h) = 0.90h`만큼 줄여야 합니다(예: 캐시 적중률 80%면 72% 절감 필요). 이 수식은 **실측 과금이 아니라 산식 기반 해석 모델**입니다.
- **출력 토큰과 요청 수 변화:** 출력 단가(`$15.00`/1M)는 일반 입력의 6배, 캐시 입력의 60배입니다. 실제로 `LLMLingua-2`는 전체 API 입력이 4.1% 늘고도 일반 입력·출력 비용이 낮아져 총 계산 비용은 16.5% 낮았고, `Headroom`은 전체 입력이 32.2% 줄고도 비용은 4.6%만 낮았습니다.

#### 3. 유효 결과 0건인 후속 실험도 숨기지 않고 기록했습니다

- **캐시 재사용 후속 실행:** **유효 사이클 `0`회** (시도 1회, 무효 1회; 성공 호출 18회, 입력 `65,423`, 캐시 입력 `0`, 출력 `9,690`, 계산 비용 `$0.3089075`, 청구서 `not_measured`). `none`/reuse-1에서 `cancel-async-tasks`가 3번째 요청에 도달했을 때 reuse-0에는 요청이 2개뿐이라 비교 가능성 검증이 송신 전 중단시켰고 `squeez`에 도달하지 못했습니다. 캐시 효과·미스율 추정치는 없으며, 부분 무효 사이클의 `cached input 0`을 미스율로 인용하면 안 됩니다.
- **SWE-Lancer 고정 트레이스:** **유효 프로토콜 트레이스 `0`건** (후보 `28565_1001`, 1회 계획 대비 러너 그룹 2개 관측, 네트워크 설정 불일치 `disable_internet=true` vs `allow_internet=true`, 샌드박스 시작 타임아웃 2회, 제공자·채점기 호출 `0`회, 계산 비용 `$0.000000` — 청구서 아님, 청구서·호스트 비용 `not_measured`).

#### 4. 해석 경계

이 기록은 조건당 1회 실행한 예비 관측이며, `squeez`(3건)와 `Headroom`(4건)에서는 문자열 변경이 전혀 없는데도 채점 판정이 달라진 비교가 7건 나왔습니다. 따라서 도구 순위, 인과적 절감 효과, 품질 비열등성, 실제 프로덕션 절감률을 확정하지 않습니다.

#### 5. API 키 없이 바로 실행 (`make eval`)

```bash
git clone https://github.com/hyeonsangjeon/prompt-compression-billing-bench.git
cd prompt-compression-billing-bench
make eval
```

`make eval`은 라이브 모델 호출 없이 보호 구간 검증, 해석적 캐시 손익분기 계산, 오프라인 합성 어댑터(`caveman`, `ast_prune`), OpenTelemetry GenAI / Langfuse 호환 JSON 트레이스 내보내기를 실행합니다. 오프라인·합성 실행은 라이브 과금 절감으로 오독되지 않도록 항상 `measured_billed.status="not_measured"`(`cost_usd=None`, `input_tokens=None`), `judge.status="not_run"`, `model_calls=0`, `synthetic=true`를 고정 기록합니다.

#### 6. 동반 LLM FinOps 벤치마크 시리즈

이 저장소는 추론·출력 토큰을 더 쓸 때 언제 비용 대비 효과가 나는지 다루는 동반 저장소 [`hyeonsangjeon/when-reasoning-pays-off`](https://github.com/hyeonsangjeon/when-reasoning-pays-off)와 함께 LLM FinOps 실증 시리즈를 구성합니다.

---

## Section 4: Approval Gate A — GitHub Repository Topics & Metadata Proposal

> **STATUS: NOT YET EXECUTED — REQUIRES EXPLICIT MAINTAINER APPROVAL.**
> Do not run `gh repo edit` automatically. Review the exact 12 topics and optional description below, then run manually after approval.

### Proposed 12 Topics (Exact Set)

1. `prompt-compression`
2. `prompt-caching`
3. `llm-finops`
4. `llm-cost-optimization`
5. `llm-benchmark`
6. `token-optimization`
7. `context-engineering`
8. `ai-agents`
9. `opentelemetry`
10. `langfuse`
11. `terminal-bench`
12. `reproducible-research`

### Ready-to-Run Command (Unexecuted — Requires Approval)

```bash
gh repo edit hyeonsangjeon/prompt-compression-billing-bench \
  --add-topic prompt-compression \
  --add-topic prompt-caching \
  --add-topic llm-finops \
  --add-topic llm-cost-optimization \
  --add-topic llm-benchmark \
  --add-topic token-optimization \
  --add-topic context-engineering \
  --add-topic ai-agents \
  --add-topic opentelemetry \
  --add-topic langfuse \
  --add-topic terminal-bench \
  --add-topic reproducible-research
```

### Optional Metadata Description Proposal (Unexecuted — Requires Approval)

```bash
gh repo edit hyeonsangjeon/prompt-compression-billing-bench \
  --description "Reproducible LLM FinOps benchmark comparing local prompt compression against calculated API billing, cache break-even math, and incomplete-run cost"
```

---

## Section 5: Approval Gate B — Sibling Repository Cross-Link Snippet

> **STATUS: SEPARATE REPOSITORY (`hyeonsangjeon/when-reasoning-pays-off`) — NOT YET APPLIED — REQUIRES EXPLICIT MAINTAINER APPROVAL.**
> This snippet targets a separate repository and must not be committed or pushed without explicit maintainer approval in that repository.

### Ready-to-Apply Markdown Block (FinOps Series Table)

```markdown
## Companion LLM FinOps Empirical Series

This repository is part of an open, evidence-bounded LLM FinOps benchmark series separating local token heuristics from measured usage, calculated API costs, and execution failure modes:

| Repository | FinOps question | Scope & evidence boundary |
|---|---|---|
| [`hyeonsangjeon/when-reasoning-pays-off`](https://github.com/hyeonsangjeon/when-reasoning-pays-off) | When do extra reasoning and output tokens pay off versus waste spend? | Companion reasoning-budget benchmark (see that repository's README for its own measured conditions and limits). |
| [`hyeonsangjeon/prompt-compression-billing-bench`](https://github.com/hyeonsangjeon/prompt-compression-billing-bench) | Why do local prompt-token reductions not map 1:1 to lower LLM API bills? | 26 Terminal-Bench 2.1 tasks × 4 conditions (104 graded runs, `gpt-5.4`, 1 run/condition; calculated API cost, not reconciled invoices), zero-valid follow-up records preserved, analytical 10:1 cache break-even `r*(h) = 0.90h`, and zero-key `make eval` offline verification with OTel/Langfuse export (`measured_billed=not_measured`). |
```

---

## Section 6: Approval Gate C — Release / PR / External Posting Checklist

> **STATUS: PENDING — REQUIRES EXPLICIT MAINTAINER APPROVAL BEFORE ANY `git push`, `gh pr create`, RELEASE TAG, `gh repo edit`, OR EXTERNAL POST.**

### C.1 Automated Evidence, Privacy & Contract Pre-Flight

- [ ] Verify zero hash-locked files were added, modified, or deleted (`data/**`, `ledgers/*.toml`, `ledgers/*.json`, `uv.lock`, `pyproject.toml`, `examples/experiment/benchmark.yaml`, `schemas/benchmark-request.schema.json`, `schemas/static-ledger.schema.json`, `docs_en/SNAPSHOT.md` and snapshot-locked docs, `docs/pages-home.md`, `config/pages-static.json`, `THIRD_PARTY_NOTICES.md`, `src/accountless_native.py`, `fixtures/accountless-native/gsm8k-test-record-0000.json`).
- [ ] Run `src.eda_report.scan_public_text()` across `docs/launch/w1-launch-kit.md` and all new public docs, figures, and telemetry exports (confirm zero private paths, emails, UUIDs, customer names, credentials/endpoints, or internal work-environment names).
- [ ] Run `tests/test_launch_kit.py` and the full repository unit test suite (`python -m unittest discover -s tests -v`).
- [ ] Run `make eval` in an isolated offline checkout (no provider credentials) and verify synthetic outputs record `measured_billed.status="not_measured"`, `cost_usd=None`, `input_tokens=None`, `judge.status="not_run"`, `model_calls=0`, `synthetic=true`.
- [ ] Verify `evidence.py audit-files .` passes after integration registers newly authored public files in `PUBLIC_FILES`.

### C.2 Git, Pull Request & Release Approval Gate

- [ ] Maintainer reviews final branch diff and signs off explicitly before running `git push`.
- [ ] Maintainer approves PR title, body, and evidence links before running `gh pr create`.
- [ ] CI checks pass on the PR branch before merge.
- [ ] Maintainer explicitly approves any release tag or GitHub Release notes before publishing.

### C.3 Repository Metadata & Sibling Cross-Link Gate

- [ ] Maintainer approves **Approval Gate A** (`gh repo edit` for the 12 topics and optional description) before execution.
- [ ] Maintainer approves **Approval Gate B** and opens/merges the cross-link PR separately in `hyeonsangjeon/when-reasoning-pays-off`.

### C.4 External Posting Gate (Show HN & GeekNews)

- [ ] Maintainer selects final Show HN title (Section 2) and GeekNews title (Section 3) and confirms all URLs resolve publicly on the default branch.
- [ ] Confirm both drafts retain all mandatory caveats: `1` repetition per condition, calculated API cost (not reconciled invoice, excludes server compute), analytical `r*(h) = 0.90h` vs. measured distinction, offline `measured_billed=not_measured`, and zero-valid follow-up honesty (`0 valid cycles`, `0 valid protocol traces`).
- [ ] Maintainer explicitly approves publication timing and posts manually to Show HN (`news.ycombinator.com`) and GeekNews (`news.hada.io`).
- [ ] During post-launch comment threads, answer skeptical questions strictly within Section 1 boundaries (never extrapolate preliminary 1-run deltas into customer production savings or tool rankings).
