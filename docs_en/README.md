# English Documentation

This directory preserves the reviewed English documentation while the original
`docs/` paths continue to serve the Korean documents shared with the Korean-speaking audience.

## First-study briefing

- [Cost results briefing with English charts](experiment/results-briefing-en.md)
- [Copy-ready GBB share text](experiment/gbb-share-en.md)

## Current follow-up

- [Follow-up study entry](experiment/02-follow-up/README.md)
- [Cache reuse summary](experiment/02-follow-up/cache-reuse/README.md)
- [SWE-Lancer summary](experiment/02-follow-up/swe-lancer/README.md)

These are independent substudies. The Cache attempt produced zero valid cycles,
and the SWE-Lancer attempt produced zero valid protocol traces. Neither record
supports an effect, ranking, stability, pass-rate, or model-quality conclusion.

## Preserved historical entry points

- [Repository overview](../README.md)
- [Exploratory data analysis](eda/README.md)
- [Historical experiment record](experiment/README.md)
- [First-study preliminary comparison](experiment/01-preliminary-comparison/README.md)
- [Examples guide](../examples/README_en.md)
- [Ledger guide](../ledgers/README_en.md)
- [Snapshot provenance and hashes](SNAPSHOT.md)

The historical experiment index and snapshot retain their reviewed bytes and older
status text, except for the [documented customer-name removal](SNAPSHOT.md#customer-name-removal). Use the current follow-up entry above for the later work.

## Post-snapshot measured results

The following complete reports were added after the preserved English snapshot and
are not part of its byte-identity inventory:

- [Cache reuse execution result](experiment/02-follow-up/cache-reuse/execution-20260923.md) —
  actual provider execution reached 18 successful calls, but the attempted
  cycle was invalid and produced zero valid cycles, so no cache comparison was
  produced.
- [SWE-Lancer fixed-trace result](experiment/02-follow-up/swe-lancer/fixed-trace-20260923.md) —
  two runner groups breached the one-execution contract and both timed out
  during sandbox startup, before any provider or grader call; zero valid
  protocol traces were produced.
- [First-study cost briefing](experiment/results-briefing-en.md) and
  [CSV table](experiment/results-briefing-en.csv) — the final first-study briefing
  with English charts, token and cost comparisons, and expandable evidence appendices.
  It uses the same public measurements as the [Korean briefing](../docs/experiment/results-briefing-ko.md).

Current English-only implementation guides remain at their established paths:

- [Runtime-owner handoff](../docs/runtime-owner-handoff.md)
- [Cache-reuse contract](../docs/cache-reuse.md)
- [Native execution contract](../docs/native-contract.md)
- [Accountless native record](../docs/accountless-native.md)
- [Local native record](../docs/local-native.md)
- [Local recovery contract](../docs/squeez-recovery.md)
