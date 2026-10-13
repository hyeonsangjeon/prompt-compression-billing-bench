# Token Compression and Cost: Preliminary Experiment Results

**Across these 26 tasks, calculated API cost was 16.5% lower with LLMLingua-2, 4.6% lower with Headroom, and 18.6% higher with squeez than with no additional compression.**

These are observed differences across 26 tasks. This report starts with the cost differences,
then examines whether token reductions and cost changes moved together.
Three compression tools were applied to parts of the execution records the AI read while solving the tasks.

[Korean version](../../docs/experiment/results-briefing-ko.md).

> **Basis for the figures:** 2026-09-16~17 UTC, `gpt-5.4`, the same 26 tasks run once under each of four conditions.
> Costs apply the fixed rates used at the time to API-reported usage. They exclude server costs and were not compared with actual billed charges.
> The percentages below describe differences observed in these runs. They do not establish the effect of compression alone or savings for customer production workloads.

<a id="summary"></a>
<a id="cost"></a>

## 1. How much did cost differ after applying compression?

![Relative to the $5.62 calculated API cost for 26 tasks with no additional compression, cost was 18.6% higher with squeez, 4.6% lower with Headroom, and 16.5% lower with LLMLingua-2. These are observed differences from one run per task and condition.](../../figures/briefing-en/06-cost-difference.png)

| Condition | Calculated API cost for 26 tasks | Compared with no additional compression |
|---|---:|---:|
| No additional compression | $5.62 | Reference |
| squeez | $6.66 | **18.6% higher** |
| Headroom | $5.36 | **4.6% lower** |
| LLMLingua-2 | $4.69 | **16.5% lower** |

In these runs, some conditions had lower costs and others had higher costs.
The percentage differences were calculated from unrounded costs.

Source: [Usage and cost aggregate](../../data/experiment/preliminary-comparison-summary.json).

<a id="relationship"></a>

## 2. Did greater token reductions correspond to lower costs?

![For the 23 runs with changed input, the horizontal axis shows the percentage reduction in locally counted tokens in changed spans. The vertical axis shows the percentage change in calculated API cost relative to the same task with no additional compression. Tokens decreased in all 23 runs, but cost was lower in 14 and higher in 9.](../../figures/briefing-en/07-token-cost-relationship.png)

Each point represents **one task run with one compression method**.
The horizontal axis shows the reduction in locally counted tokens in changed spans (%). Farther right means a larger reduction.
The vertical axis shows the change in calculated API cost (%) relative to the same task run with no additional compression.
Below the 0 line, cost was lower; above it, cost was higher.

**Of the 23 runs with changed input, 14 had lower costs and 9 had higher costs.**
This sample showed no consistent relationship in which a larger token reduction in changed spans corresponded to a lower cost.

*Comparison scope: 23 runs with changed input across 18 tasks, each run once. The horizontal axis is the percentage reduction in tokens recounted only in changed spans.
The vertical axis is the percentage change in calculated API cost for the complete task run relative to the reference run.
Some reference task costs were compared with more than one compression method, so these are not 23 independent tasks.*

Sources: [Changed spans in the 23 runs](01-preliminary-comparison/metrics.md),
[Precise costs for the same tasks](01-preliminary-comparison/preliminary-comparison-20260916.md).

<a id="examples"></a>

## 3. Similar token reductions, opposite cost changes

Both examples below used LLMLingua-2. In each example, the run with no additional compression and the compressed run
both passed the automated grader. The examples were selected to show both a cost decrease and a cost increase.

| Task | Token reduction in changed spans | Calculated API cost: reference → compressed | Cost change |
|---|---:|---:|---:|
| Build a database program (`sqlite-with-gcov`) | 50.7% | $0.22910 → $0.10411 | **54.6% lower** |
| Mathematical proof (`prove-plus-comm`) | 52.9% | $0.02682 → $0.04309 | **60.7% higher** |

Tokens in the changed spans fell by about half in both examples, but total task costs moved in opposite directions.
**It is difficult to predict total task cost from the token count in the compressed portions alone.**

*Each example is an observation from one run per condition. Displayed costs are rounded; percentage changes use the precise source values.
Matching grader outcomes in these two examples do not establish that quality was preserved overall.*

Sources: [Changed spans and grading](01-preliminary-comparison/metrics.md),
[Precise costs by task](01-preliminary-comparison/preliminary-comparison-20260916.md).

<a id="billing"></a>

## 4. Total input tokens and cost did not change at the same rate

| Condition | Change in total API input tokens | Change in calculated API cost |
|---|---:|---:|
| squeez | 39.2% increase | 18.6% increase |
| Headroom | 32.2% decrease | 4.6% decrease |
| LLMLingua-2 | 4.1% increase | 16.5% decrease |

*All changes are relative to no additional compression, using totals for the same 26 tasks.
Input tokens here mean total API-reported input, a different scope from the changed-span tokens in the preceding chart.*

**Input tokens measure how much the AI read. Cost is the sum of input and output usage priced at their respective rates.**
Caching reuses the processing results for repeated input. This calculation applied a lower rate to input recognized as cached.
Output tokens generated as the AI wrote its responses were priced separately.

As a result, **cost can fall even when input grows, and a large input reduction can produce only a small cost decrease.**
In this experiment, LLMLingua-2 had 4.1% more total input but 16.5% lower calculated API cost.
Headroom had 32.2% less total input, but its cost was only 4.6% lower.

To assess cost savings, **look at cached input and output usage alongside total input.**

![Stacked bars split calculated API cost into uncached input, cached input, and output. Compared with no additional compression, LLMLingua-2 had lower uncached-input and output costs but higher cached-input cost.](../../figures/briefing-en/08-billing-components.png)

**Differences in the cost calculation:** With LLMLingua-2, uncached-input cost fell from $3.14 to $2.26
and output cost from $1.91 to $1.73, while cached-input cost rose from $0.57 to $0.69.
Summing the components before rounding gives approximately $5.62 and $4.69, as shown earlier.

*Calculation rates: $2.50 per 1 million uncached input tokens, $0.25 per 1 million cached input tokens, and $15.00 per 1 million output tokens.
Uncached input is total input minus cached input. These were the experiment's fixed rates, not a current price quote.*

Request counts also differed: 253 with no additional compression, 277 with squeez, 208 with Headroom,
and 289 with LLMLingua-2. The chart shows the components of cost.
This experiment did not isolate whether compression caused the differences in request counts or cached-input usage.

Sources: [API-reported tokens](../../data/experiment/preliminary-comparison-summary.json),
[Fixed rates used at the time](../../data/experiment/outcome-cost-accounting.json).

<a id="conclusion"></a>

## 5. What these cost observations tell us

- **Totals by condition:** Across these 26 tasks, calculated API cost was 16.5% lower with LLMLingua-2, 4.6% lower with Headroom, and 18.6% higher with squeez.
- **Task-level relationship:** Among the 23 runs in which input actually changed, 14 had lower costs and 9 had higher costs.
- **Values needed to explain cost:** Alongside the token reduction in compressed spans, examine total uncached input, cached input, output, and request counts.

An estimate for a customer workload can be checked against that workload's input, cached-input, and output usage and actual billing terms,
rather than applying these observed percentages directly.
These results are preliminary observations on public benchmark tasks.

---

<details>
<summary>Measurement scope and calculation methods</summary>

<a id="setup"></a>

### What was compared

The tools were applied only to candidate spans in the execution records the AI read while solving tasks, where protection rules classified the spans as eligible for compression.
Code, structured data, instructions, and spans with uncertain classifications were protected.
Tokens are the units into which AI systems divide text for processing. They do not correspond exactly to characters.

| Condition | What it did in this experiment |
|---|---|
| No additional compression | Solved the same tasks without further reducing the input |
| squeez | Kept the first 30 content lines of long outputs and shortened the remainder |
| Headroom | Grouped common prefixes in repeated file paths. Only this feature was used |
| LLMLingua-2 | Selected tokens to retain within lines and removed the rest |

> **Measurement conditions:** 2026-09-16~17 UTC, using `gpt-5.4`.
> The same 26 Terminal-Bench 2.1 tasks were run once under each of four conditions, producing 104 fully graded runs.
> Tasks included running older code in a new environment and extracting values from documents.
> A pass is the task's built-in automated grader verdict, not a customer workload acceptance decision.
> The tasks were not a random sample representative of all 89 tasks.

This was a preliminary comparison of the same tasks under four conditions, not 104 different tasks.

Sources: [Experiment conditions and summary](01-preliminary-comparison/README.md), [Descriptions of the 26 tasks](01-preliminary-comparison/tasks.md).

### Additional calculations in this report

- Cost change by condition = `(cost for 26 tasks with compression ÷ cost for 26 tasks with no additional compression − 1) × 100`
- Cost change by task = `(compressed task cost ÷ cost of the same task with no additional compression − 1) × 100`
- Token reduction in changed spans = `(tokens before change − tokens after change) ÷ tokens before change × 100`
- Total input token change = `(total API input with compression ÷ total API input with no additional compression − 1) × 100`

Task costs were taken from the precise task-level technical evidence, rather than the summary table's values rounded to three decimal places.
The scatter plot's counts of lower and higher costs compare those costs; they are not probabilities of achieving cost savings.
Some tasks appear more than once in the 23 comparisons. Grader outcomes matched in 20 comparisons and differed in 3.
A lower cost was not counted as a successful task outcome.

The cost-component chart was recalculated by multiplying API token totals by the fixed rates.
The recalculated sum differs from the public precise cost total by $0.000007.
The cause of this difference was not established, but both values round to the same amount at two decimal places.
Condition-level percentage changes and task-level comparisons use the public precise costs; the cost-component chart uses costs recalculated from tokens.

Chart inputs and formulas are recorded in the [chart data and sources](../../figures/briefing-en/chart-data.json).

</details>

<details>
<summary>Full scope of input changes and grading results</summary>

<a id="input"></a>

### Where input changed

![Of 78 runs with compression enabled, 23 had changed input strings and 55 did not. Changed runs were squeez 1/26, Headroom 4/26, and LLMLingua-2 18/26.](../../figures/briefing-en/01-changed-conditions.png)

Input strings changed in 23 of the 78 runs with compression enabled.
Enabling a tool did not mean it reduced the input on every run.

The aggregate alone cannot distinguish runs with no candidate spans from runs where candidates existed but the tool's rules left them unchanged.

![Locally counted tokens in 209 changed spans decreased from 97,723 before compression to 50,824 after compression, about 48%. This is not the reduction in total API input or cost.](../../figures/briefing-en/02-changed-span-tokens.png)

Recounting only the changed portions gives a reduction of about 48%.
The cost charts separately show calculated API cost, which includes both input and response usage.

*Measurement scope: 209 changed spans with source pairs available for a before-and-after recount.
The 166 records without source pairs were excluded from the calculation, not filled with zeros.
These are locally counted tokens using `tiktoken 0.14.0 / o200k_base`.*

Sources: [String changes and measurement scope](01-preliminary-comparison/plain-language-results-20260917.md),
[Changes by task](01-preliminary-comparison/metrics.md).

<a id="quality"></a>

### Task pass counts

![Automated grader passes out of 26 tasks: no additional compression 11, squeez 10, Headroom 9, and LLMLingua-2 10. Each task was run once per condition.](../../figures/briefing-en/03-quality.png)

Pass counts ranged from 9 to 11. This does not establish that quality was preserved.
With one run per task and condition, ordinary run-to-run variation could not be separated from differences caused by compression.

**Observation:** In squeez and Headroom, 7 comparisons had different grader verdicts from the reference with no additional compression
despite having no recorded input-string changes.

**Possible explanation:** The sequence of steps the AI took to solve the task, request counts, or other factors may have differed.
**Limit:** The cause was not measured separately. This chart does not establish a tool ranking or whether quality was preserved.

*Measurement conditions: the same 26 tasks, one run per condition. There were 40 passes and 64 non-passes.
A separate baseline experiment also found a grader false-failure case, so these figures should be read as grader verdicts.*

Source: [Grading results and verdict changes](01-preliminary-comparison/plain-language-results-20260917.md).

</details>

<details>
<summary>Separate incomplete-run costs and follow-up records</summary>

<a id="incomplete"></a>

### Costs of runs that ended before grading

![The 104 fully graded runs had a total calculated API cost of $22.33. Five separate long-running incomplete runs had confirmed costs totaling $87.77. These are totals for different groups, not per-run costs or a comparison of compression-tool performance.](../../figures/briefing-en/05-incomplete-cost.png)

The 104 fully graded runs had a calculated API cost of $22.33.
For five separate runs that continued for a long time but ended before grading, confirmed costs alone totaled $87.77.
Cost accounting needs to include both completed and incomplete work.

Of the 5 runs, 4 were stopped by the operator and 1 stalled while waiting for a response.
None reached grading, so they are not counted as wrong answers.

*Measurement scope: the bars are totals for different groups. The 5 long-running incomplete runs were not combined with the 104 runs in the quality comparison.
An input-only estimate of about $0.13 for 1 request with missing usage was excluded from $87.77.
These totals do not represent full operating costs, including servers, or the final total spend for the entire experiment.*

**If further validation is pursued:** Cost, request-count, and time limits for stopping should be set before execution,
and incomplete-run costs should be recorded separately. This report did not measure the savings from those stopping rules.

Source: [Cost accounting by outcome](01-preliminary-comparison/outcome-cost-accounting-20260918.md).

<a id="followup"></a>

### Follow-up status

| Follow-up experiment | Stage actually reached | Recorded result |
|---|---|---|
| Cache reuse and compression comparison | Received 18 successful responses, but the first comparison was invalidated and stopped because the preceding run had no third request to pair with the current one | 0 valid comparisons. Cost effects of caching and compression remain unverified |
| One SWE-Lancer software task | Environment startup timed out before any model calls or grading | 0 valid execution records. Quality and representative cost were not measured |

The follow-up experiments were attempted but did not produce results that could support an effect comparison.
The input changes observed in the first experiment remain documented; there is no additional evidence of cost savings or preserved quality.

*Measurement conditions: the cache experiment was a separate attempt to compare no additional compression with compression and different input reuse counts on 5 fixed tasks using `gpt-5.4`.
Only the first bundle with no additional compression completed; the compression comparison was not reached.
The finalized public evidence does not include execution timestamps, so dates in document filenames were not used as run dates.*

*SWE-Lancer used 1 fixed task with `gpt-4o`. The evidence time window was 2026-09-23 UTC.
One execution was planned, but 2 result bundles were produced and the isolation conditions were not met, so they were not accepted as valid records.
There were 0 model calls and 0 grader calls.*

Sources: [Cache follow-up results](02-follow-up/cache-reuse/README.md),
[SWE-Lancer follow-up results](02-follow-up/swe-lancer/README.md).

</details>

<details>
<summary>Exact figures and source records</summary>

### Fixed conditions for the first experiment

| Item | Source record |
|---|---|
| Execution dates | 2026-09-16~17 UTC |
| Tasks | Terminal-Bench 2.1, 26 tasks. Pinned revision `7131e4375048a0e408a8fb404b5f499d726b695b` |
| Model | Requested `gpt-5.4`; provider reported `gpt-5.4-2026-03-05` |
| Generation settings | `temperature=0`, `reasoning_effort=none`. These do not guarantee identical answers or request counts |
| Tool versions | squeez `1.48.4`, Headroom `0.36.5` path-grouping feature, LLMLingua-2 `0.2.2` |
| Repetitions | 1 run per task and condition, 104 completed runs |
| Input language | A single-language condition could not be confirmed from the source documents. This does not validate Korean-language workloads |
| Service connection | Model API usage records were used. Connection-environment details are in the technical evidence |
| Quality | Built-in task grading, regrading after workspace restoration, and verification of remote artifacts |
| Uncontrolled conditions | Cache, request count, execution path, and cross-condition concurrency |
| Currency display | Dollar amounts rounded to two decimal places. Totals calculated from unrounded source values |

### Checking the figures

| Displayed value | Exact value or formula | Source |
|---|---|---|
| 23 changed runs / 78 runs with compression enabled | `(1 + 4 + 18) / (26 × 3)` | [Aggregate JSON](../../data/experiment/preliminary-comparison-summary.json) |
| About 48% fewer tokens in changed spans | `(97,723 − 50,824) ÷ 97,723 × 100` | `changes` in the same aggregate |
| 11 / 10 / 9 / 10 passes | Denominator of 26 runs per condition | `quality` in the same aggregate |
| Costs of $5.62 / $6.66 / $5.36 / $4.69 | `$5.61866 / $6.663187 / $5.3620835 / $4.689458` | `calculated_cost` in the same aggregate |
| 104 completed runs, $22.33 | `$22.3333885` | [Cost JSON](../../data/experiment/outcome-cost-accounting.json) |
| 5 long-running incomplete runs, $87.77 | `$87.771254`. Excludes the input-only estimate of `$0.1294175` for 1 request with missing usage | `pre_quality` in the same aggregate |
| 7 comparisons with different verdicts despite no recorded change | squeez 3 + Headroom 4 | [Plain-language explanation](01-preliminary-comparison/plain-language-results-20260917.md) |

### Full comparison table and CSV

| Compression condition | Grader passes out of 26 | Runs with changed input out of 26 | Calculated API cost | Difference from no additional compression |
|---|---:|---:|---:|---:|
| No additional compression | 11/26 | 0/26 | $5.62 | Reference |
| squeez | 10/26 | 1/26 | $6.66 | +18.6% |
| Headroom | 9/26 | 4/26 | $5.36 | −4.6% |
| LLMLingua-2 | 10/26 | 18/26 | $4.69 | −16.5% |

The percentage differences use the unrounded public aggregate costs: `5.61866`, `6.663187`, `5.3620835`, and `4.689458` USD.
Displayed dollar amounts are rounded to cents. The [CSV version of this table](results-briefing-en.csv) retains both numeric values for calculations and display strings.

### Provider-reported usage and request counts

Total API-reported input already includes cached input. Cached input is a subset of total input, not an extra quantity to add again.

| Compression condition | Total API input tokens | Cached input tokens (subset of total input) | Output tokens | Logical model calls | Delivered responses |
|---|---:|---:|---:|---:|---:|
| No additional compression | 3,530,471 | 2,276,224 | 127,599 | 253 | 253 |
| squeez | 4,913,043 | 3,543,168 | 156,847 | 277 | 277 |
| Headroom | 2,392,382 | 1,117,568 | 126,377 | 208 | 208 |
| LLMLingua-2 | 3,674,861 | 2,769,536 | 115,584 | 289 | 289 |

### Further evidence

- [First experiment summary](01-preliminary-comparison/README.md), [List of the 26 tasks](01-preliminary-comparison/tasks.md)
- [First experiment technical evidence](01-preliminary-comparison/preliminary-comparison-20260916.md), [Costs by outcome](01-preliminary-comparison/outcome-cost-accounting-20260918.md)
- [Full cache follow-up report](02-follow-up/cache-reuse/execution-20260923.md)
- [Full SWE-Lancer follow-up report](02-follow-up/swe-lancer/fixed-trace-20260923.md)
- [Chart values and source hashes](../../figures/briefing-en/chart-data.json), [Chart generation code](../../scripts/render_briefing_charts.py)

| Evidence item | Public location and protected detail |
|---|---|
| Aggregate values used in this briefing | [`data/experiment/preliminary-comparison-summary.json`](../../data/experiment/preliminary-comparison-summary.json), derived from `docs/experiment/01-preliminary-comparison/plain-language-results-20260917.md` with source SHA-256 `d07735db90578f2646f97399485d26a8900ff96f93ff775cbcfb8dccb5beaae8` |
| English first-study overview | [`docs_en/experiment/01-preliminary-comparison/README.md`](01-preliminary-comparison/README.md) |
| Condition-level technical evidence | [`docs_en/experiment/01-preliminary-comparison/preliminary-comparison-20260916.md`](01-preliminary-comparison/preliminary-comparison-20260916.md), including comparison ledgers such as `preliminary-20260916T022024Z-c68388c9`, `preliminary-candidate-continuation-20260916T034044Z-a7387c9f`, and the continuation records listed per task |
| Token/cost relationship records | [`docs_en/experiment/01-preliminary-comparison/metrics.md`](01-preliminary-comparison/metrics.md) and [`docs_en/experiment/01-preliminary-comparison/preliminary-comparison-20260916.md`](01-preliminary-comparison/preliminary-comparison-20260916.md) |
| Follow-up status records | [`docs_en/experiment/02-follow-up/cache-reuse/execution-20260923.md`](02-follow-up/cache-reuse/execution-20260923.md) and [`docs_en/experiment/02-follow-up/swe-lancer/fixed-trace-20260923.md`](02-follow-up/swe-lancer/fixed-trace-20260923.md) |

### Document scope

Execution commands, log identifiers and hashes, full task-level tables, detailed charts of the initial input classification,
and outcome-level cost averages with only partial record linkage remain in the source documents.
The body and appendices retain the samples, interventions, denominators, calculations, and unresolved questions needed to interpret the results.
The body was reorganized around cost differences and their relationship to token reductions; quality, incomplete-run costs, and follow-up status were moved to appendices.
The existing experiment index still contains descriptions written before the follow-up attempts, so their status is taken from the individual reports linked above.

</details>

<!-- Original evidence: repository commit 1677a54cced87b8b8aad7128760608c92a0a9ee3.
Cost-focused revision: percentage changes, scatter-plot values, and cost components were calculated from existing public aggregates and precise task costs.
No new experiment was run. Quality, incomplete-run, and follow-up records were retained in the appendices.
English version: translated from the Korean results briefing, with the existing English comparison table, usage table, CSV link, and evidence references retained.
-->
