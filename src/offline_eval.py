"""Deterministic offline synthetic evaluation runner and bidirectional verifier.

Executes none, caveman, and ast_prune through ObservationPipeline without
provider calls or live judges. All local counts are o200k_base message-content
tokens and UTF-8 bytes; multi-turn cache calculations are explicitly labeled
analytical simulations and never measured provider billing.
"""

from __future__ import annotations

import argparse
from decimal import Decimal, ROUND_HALF_UP
import json
from pathlib import Path
import sys

from .compressors import (
    CompressorError,
    check_compressor_artifacts,
    make_compressor,
)
from .contracts import safe_child, validate
from .eda_report import scan_public_text
from .measurement import (
    TOKENIZER_SHA256,
    UNITS,
    billed_unavailable,
    counts,
    load_encoder,
    reductions,
)
from .pipeline import ObservationPipeline
from .protection import ProtectionViolation, canonical, digest, parse_request


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_FIXTURES = Path("fixtures/offline-eval")
DEFAULT_OUTPUT = Path("runs/offline-eval")

MEASUREMENT_CONFIG = {
    "tokenizer": "o200k_base",
    "tiktoken_version": "0.14.0",
    "cache_env": "TIKTOKEN_CACHE_DIR",
    "table_sha256": TOKENIZER_SHA256,
}
MEASUREMENT_SCOPE = (
    "message_content_only; no role framing, tools schema or provider billing"
)
RESULT_LABELS = {
    "measured_local": True,
    "measured_billed": False,
    "synthetic": True,
    "projected_cache_model": True,
}
ANALYTICAL_PRICE_BASIS = {
    "kind": "analytical_fixed_10_to_1_rates_not_provider_billing",
    "input_per_million_usd": "2.5",
    "cached_input_per_million_usd": "0.25",
    "output_per_million_usd": "15",
}
CACHE_SIMULATION_CAVEAT = (
    "Analytical token-level LCP simulation using fixed 10:1 rates "
    "($2.50 uncached / $0.25 cached / $15.00 output per 1M); not measured "
    "provider billing, no provider minimum-prefix threshold or TTL modeled."
)
CONDITIONS = ("none", "caveman", "ast_prune")
CONDITION_SPECS = {
    "none": {"version": "unavailable", "options": {}},
    "caveman": {
        "version": "stdlib-1.0.0",
        "options": {
            "mode": "telegraphic_log_v1",
            "collapse_repeats": True,
            "strip_filler_words": True,
            "strip_repeated_timestamps": True,
        },
    },
    "ast_prune": {
        "version": "stdlib-1.0.0",
        "options": {
            "mode": "signatures_and_errors",
            "keep_docstrings": False,
            "prune_bodies": True,
        },
    },
}


def offline_billed_unavailable() -> dict:
    return {**billed_unavailable(), "invoice_reconciled": False}


def offline_judge_unavailable() -> dict:
    return {"kind": "unavailable", "status": "not_run", "score": None}


def _format_decimal(value: Decimal) -> str:
    if value == 0:
        return "0"
    rendered = format(value, "f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    return rendered or "0"


def _concat_message_tokens(messages: list[dict], encoder) -> list[int]:
    tokens: list[int] = []
    for message in messages:
        tokens.extend(encoder.encode(message["content"], disallowed_special=()))
    return tokens


def _lcp_length(left: list[int], right: list[int]) -> int:
    limit = min(len(left), len(right))
    matched = 0
    while matched < limit and left[matched] == right[matched]:
        matched += 1
    return matched


def _analytical_input_cost_usd(total_tokens: int, cached_tokens: int) -> Decimal:
    if total_tokens < 0 or cached_tokens < 0 or cached_tokens > total_tokens:
        raise ValueError("Invalid token counts for analytical cache simulation")
    uncached = total_tokens - cached_tokens
    return (
        Decimal(uncached) * Decimal(ANALYTICAL_PRICE_BASIS["input_per_million_usd"])
        + Decimal(cached_tokens) * Decimal(ANALYTICAL_PRICE_BASIS["cached_input_per_million_usd"])
    ) / Decimal(1_000_000)


def _find_multi_turn_request(
    manifest: dict,
    sources_by_path: dict[str, bytes],
) -> tuple[dict, int]:
    candidates: list[tuple[dict, int]] = []
    for entry in manifest["requests"]:
        payload = parse_request(sources_by_path[entry["path"]])
        messages = payload["messages"]
        if len(messages) < 4:
            continue
        assistant_indices = [
            index
            for index, msg in enumerate(messages)
            if msg.get("role") == "assistant" and 2 <= index < len(messages) - 1
        ]
        if assistant_indices:
            candidates.append((entry, assistant_indices[0]))
    if len(candidates) != 1:
        raise ValueError(
            "Offline evaluation requires exactly one multi-turn fixture "
            f"for LCP cache simulation; found {len(candidates)}"
        )
    return candidates[0]


def _simulate_multi_turn_cache(
    entry: dict,
    turn1_message_count: int,
    original_payload: dict,
    transformed_payload: dict,
    encoder,
) -> dict:
    turn1_tokens = _concat_message_tokens(
        original_payload["messages"][:turn1_message_count], encoder
    )
    turn2_before_tokens = _concat_message_tokens(original_payload["messages"], encoder)
    turn2_after_tokens = _concat_message_tokens(transformed_payload["messages"], encoder)

    lcp_before = _lcp_length(turn1_tokens, turn2_before_tokens)
    lcp_after = _lcp_length(turn1_tokens, turn2_after_tokens)
    lcp_lost = lcp_before - lcp_after
    prefix_preserved = lcp_after == len(turn1_tokens)

    cost_before = _analytical_input_cost_usd(len(turn2_before_tokens), lcp_before)
    cost_after = _analytical_input_cost_usd(len(turn2_after_tokens), lcp_after)
    cost_delta = cost_after - cost_before
    if cost_before == 0:
        delta_percent = None
    else:
        quantized = ((cost_delta * Decimal(100)) / cost_before).quantize(
            Decimal("0.0001"), rounding=ROUND_HALF_UP
        )
        delta_percent = float(quantized)

    return {
        "kind": "analytical_simulation_not_provider_billing",
        "invoice_reconciled": False,
        "fixture_record_id": entry["record_id"],
        "turn1_message_count": turn1_message_count,
        "turn2_message_count": len(original_payload["messages"]),
        "price_basis": dict(ANALYTICAL_PRICE_BASIS),
        "turn1_prefix_tokens": len(turn1_tokens),
        "turn2_input_tokens_before": len(turn2_before_tokens),
        "turn2_input_tokens_after": len(turn2_after_tokens),
        "lcp_tokens_before": lcp_before,
        "lcp_tokens_after": lcp_after,
        "lcp_lost_tokens": lcp_lost,
        "prefix_preserved": prefix_preserved,
        "analytical_turn2_input_cost_before_usd": _format_decimal(cost_before),
        "analytical_turn2_input_cost_after_usd": _format_decimal(cost_after),
        "analytical_turn2_input_cost_delta_usd": _format_decimal(cost_delta),
        "analytical_turn2_input_cost_delta_percent": delta_percent,
        "caveat": CACHE_SIMULATION_CAVEAT,
    }


def _load_fixtures(fixtures_dir: Path) -> tuple[dict, bytes, dict[str, bytes]]:
    root = fixtures_dir.resolve()
    manifest_path = safe_child(root, "manifest.json")
    if not manifest_path.is_file():
        raise ValueError("Missing manifest.json in fixtures directory")
    manifest_bytes = manifest_path.read_bytes()
    manifest = parse_request(manifest_bytes)
    validate(manifest, "frozen-input.schema.json")
    if manifest["kind"] != "synthetic_fixture":
        raise ValueError("Offline evaluation only accepts synthetic_fixture manifests")

    seen_ids: set[str] = set()
    sources_by_path: dict[str, bytes] = {}
    for entry in manifest["requests"]:
        if entry["record_id"] in seen_ids:
            raise ValueError(f"Duplicate fixture record_id: {entry['record_id']}")
        seen_ids.add(entry["record_id"])
        request_path = safe_child(root, entry["path"])
        if not request_path.is_file():
            raise ValueError(f"Missing fixture request: {entry['path']}")
        source = request_path.read_bytes()
        if digest(source) != entry["sha256"]:
            raise ValueError(f"Fixture SHA-256 differs from manifest: {entry['path']}")
        sources_by_path[entry["path"]] = source
    return manifest, manifest_bytes, sources_by_path


def _evaluate_condition(
    condition_name: str,
    manifest: dict,
    sources_by_path: dict[str, bytes],
    multi_turn_entry: dict,
    turn1_message_count: int,
    encoder,
) -> dict:
    configuration = {
        "name": condition_name,
        "tools": {condition_name: CONDITION_SPECS[condition_name]},
    }
    check_compressor_artifacts(configuration, condition_name)
    compressor = make_compressor(configuration, None)
    try:
        pipeline = ObservationPipeline(compressor)
        request_records: list[dict] = []
        total_before = {name: 0 for name in UNITS}
        total_after = {name: 0 for name in UNITS}
        total_protection = {
            "candidate_segments": 0,
            "candidate_utf8_bytes": 0,
            "protected_segments": 0,
            "protected_utf8_bytes": 0,
        }
        simulated_cache: dict | None = None

        for entry in manifest["requests"]:
            source = sources_by_path[entry["path"]]
            original_payload = parse_request(source)
            transformed, checked, originals, compressed = pipeline.transform(
                source, entry["sha256"], entry["segments"]
            )
            before_counts = counts(original_payload, originals, encoder)
            after_counts = counts(
                transformed, [result.text for result in compressed], encoder
            )
            for name in UNITS:
                total_before[name] += before_counts[name]
                total_after[name] += after_counts[name]
            for field in total_protection:
                total_protection[field] += checked[field]

            span_observations = [
                {
                    "span_index": index,
                    "input_sha256": digest(original.encode("utf-8")),
                    "output_sha256": digest(result.text.encode("utf-8")),
                    "tool_reported": result.tool_reported,
                    "audit": result.audit,
                }
                for index, (original, result) in enumerate(
                    zip(originals, compressed, strict=True)
                )
            ]

            request_records.append(
                {
                    "record_id": entry["record_id"],
                    "path": entry["path"],
                    "source_sha256": entry["sha256"],
                    "transformed_canonical_sha256": checked["transformed_canonical_sha256"],
                    "protection_passed": True,
                    "protection": {
                        "kind": "verification",
                        "status": "passed",
                        "candidate_segments": checked["candidate_segments"],
                        "candidate_utf8_bytes": checked["candidate_utf8_bytes"],
                        "protected_segments": checked["protected_segments"],
                        "protected_utf8_bytes": checked["protected_utf8_bytes"],
                    },
                    "measured_local": {
                        "kind": "measured",
                        "source": "local_utf8_and_tiktoken",
                        "before": before_counts,
                        "after": after_counts,
                    },
                    "reductions": reductions(before_counts, after_counts),
                    "span_observations": span_observations,
                }
            )

            if entry["record_id"] == multi_turn_entry["record_id"]:
                simulated_cache = _simulate_multi_turn_cache(
                    entry,
                    turn1_message_count,
                    original_payload,
                    transformed,
                    encoder,
                )
    finally:
        compressor.close()

    if simulated_cache is None:
        raise ValueError("Multi-turn cache simulation was not computed")

    return {
        "condition": condition_name,
        "compressor": {**compressor.metadata, "target": "identified_log_spans"},
        "protection_passed": True,
        "protection": {
            "kind": "verification",
            "status": "passed",
            **total_protection,
        },
        "measured_local": {
            "kind": "measured",
            "source": "local_utf8_and_tiktoken",
            "before": total_before,
            "after": total_after,
        },
        "reductions": reductions(total_before, total_after),
        "requests": request_records,
        "simulated_cache_analysis": simulated_cache,
    }


def _fmt_pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.2f}%"


def _fmt_signed_pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value:+.2f}%"


def render_report(summary_body: dict) -> str:
    lines = [
        "# Offline Synthetic Adapter Evaluation Report",
        "",
        "## Evidence Boundary and Non-Billing Notice",
        "",
        f"- **Dataset:** `{summary_body['dataset']}` (`input_kind={summary_body['input_kind']}`)",
        f"- **Manifest SHA-256:** `{summary_body['manifest_sha256']}`",
        f"- **Tokenizer:** `{summary_body['measurement']['tokenizer']}` (`tiktoken=={summary_body['measurement']['tiktoken_version']}`)",
        "- **Model calls:** `0` (`synthetic=true`)",
        "- **Measured provider billing:** `status=not_measured`, `input_tokens=null`, `cached_input_tokens=null`, `output_tokens=null`, `cost_usd=null`, `invoice_reconciled=false`",
        "- **Judge quality evaluation:** `status=not_run`, `score=null`",
        "- **Caveat:** Local token/byte reductions are measured strictly on synthetic message-content spans via `o200k_base` and UTF-8. Multi-turn cache numbers below are formula-derived analytical simulations at fixed 10:1 rates, NOT measured provider billing or invoice reconciliation.",
        "",
        "## Aggregate Local Measurements (All Synthetic Fixtures)",
        "",
        "| Condition | Protection | Msg Tokens (Before -> After) | Msg Token Saved | Candidate Tokens (Before -> After) | Candidate Saved | Candidate UTF-8 Bytes (Before -> After) | Measured Billed | Judge |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | --- | --- |",
    ]

    for cond in summary_body["conditions"]:
        before = cond["measured_local"]["before"]
        after = cond["measured_local"]["after"]
        pct = cond["reductions"]["saved_percent"]
        lines.append(
            f"| `{cond['condition']}` | `{'passed' if cond['protection_passed'] else 'failed'}` "
            f"| {before['message_content_tokens']} -> {after['message_content_tokens']} "
            f"| {_fmt_pct(pct['message_content_tokens'])} "
            f"| {before['candidate_tokens_separately']} -> {after['candidate_tokens_separately']} "
            f"| {_fmt_pct(pct['candidate_tokens_separately'])} "
            f"| {before['candidate_utf8_bytes']} -> {after['candidate_utf8_bytes']} "
            f"| `not_measured` | `not_run` |"
        )

    lines.extend([
        "",
        "## Per-Fixture Local Breakdown",
        "",
        "| Condition | Fixture | Msg Tokens (Before -> After) | Candidate Tokens (Before -> After) | Candidate Saved | Adapter Observation |",
        "| --- | --- | ---: | ---: | ---: | --- |",
    ])

    for cond in summary_body["conditions"]:
        for req in cond["requests"]:
            before = req["measured_local"]["before"]
            after = req["measured_local"]["after"]
            pct = req["reductions"]["saved_percent"]
            obs_notes = []
            for span in req["span_observations"]:
                rep = span["tool_reported"]
                if cond["condition"] == "none":
                    obs_notes.append("identity")
                elif cond["condition"] == "caveman":
                    obs_notes.append(
                        f"collapsed={rep['collapsed_lines']}, fillers={rep['stripped_filler_count']}, ts={rep['stripped_timestamp_count']}"
                    )
                else:
                    obs_notes.append(
                        f"{rep['parse_status']} (docstrings={rep['docstrings_stripped']}, pruned_fns={rep['functions_pruned']}, fallback_rm={rep['fallback_removed_lines']})"
                    )
            lines.append(
                f"| `{cond['condition']}` | `{req['record_id']}` "
                f"| {before['message_content_tokens']} -> {after['message_content_tokens']} "
                f"| {before['candidate_tokens_separately']} -> {after['candidate_tokens_separately']} "
                f"| {_fmt_pct(pct['candidate_tokens_separately'])} "
                f"| {'; '.join(obs_notes)} |"
            )

    lines.extend([
        "",
        "## Multi-Turn Prefix Cache Simulation (Analytical Only — Not Provider Billing)",
        "",
        "- **Kind:** `analytical_simulation_not_provider_billing` (`invoice_reconciled=false`)",
        "- **Rate basis:** Fixed 10:1 analytical rates (`$2.50` uncached input / `$0.25` cached input / `$15.00` output per 1M tokens)",
        f"- **Caveat:** {CACHE_SIMULATION_CAVEAT}",
        "",
        "| Condition | Turn 1 Prefix Tokens | Turn 2 Input Tokens (Before -> After) | LCP Cached Tokens (Before -> After) | Prefix Preserved | Analytical Turn-2 Input Cost USD (Before -> After) | Analytical Delta % |",
        "| --- | ---: | ---: | ---: | --- | ---: | ---: |",
    ])

    for cond in summary_body["conditions"]:
        sim = cond["simulated_cache_analysis"]
        lines.append(
            f"| `{cond['condition']}` | {sim['turn1_prefix_tokens']} "
            f"| {sim['turn2_input_tokens_before']} -> {sim['turn2_input_tokens_after']} "
            f"| {sim['lcp_tokens_before']} -> {sim['lcp_tokens_after']} "
            f"| `{'true' if sim['prefix_preserved'] else 'false'}` "
            f"| `${sim['analytical_turn2_input_cost_before_usd']}` -> `${sim['analytical_turn2_input_cost_after_usd']}` "
            f"| {_fmt_signed_pct(sim['analytical_turn2_input_cost_delta_percent'])} |"
        )

    lines.append("")
    return "\n".join(lines)


def build_evaluation(
    manifest: dict,
    manifest_bytes: bytes,
    sources_by_path: dict[str, bytes],
    encoder,
) -> tuple[dict, str]:
    multi_turn_entry, turn1_message_count = _find_multi_turn_request(
        manifest, sources_by_path
    )
    condition_results = [
        _evaluate_condition(
            condition_name,
            manifest,
            sources_by_path,
            multi_turn_entry,
            turn1_message_count,
            encoder,
        )
        for condition_name in CONDITIONS
    ]
    manifest_sha256 = digest(manifest_bytes)
    fixture_hashes = {
        entry["path"]: entry["sha256"] for entry in manifest["requests"]
    }
    summary_body = {
        "schema_version": 1,
        "record_type": "offline_eval_summary",
        "input_kind": "synthetic_fixture",
        "dataset": manifest["dataset"],
        "manifest_sha256": manifest_sha256,
        "fixture_hashes": fixture_hashes,
        "measurement": {
            "tokenizer": MEASUREMENT_CONFIG["tokenizer"],
            "tiktoken_version": MEASUREMENT_CONFIG["tiktoken_version"],
            "tokenizer_table_sha256": MEASUREMENT_CONFIG["table_sha256"],
            "scope": MEASUREMENT_SCOPE,
            "units": UNITS,
        },
        "labels": dict(RESULT_LABELS),
        "measured_billed": offline_billed_unavailable(),
        "judge": offline_judge_unavailable(),
        "model_calls": 0,
        "conditions": condition_results,
    }
    report_text = render_report(summary_body)
    artifacts = {
        "manifest.json": manifest_sha256,
        "report.md": digest(report_text.encode("utf-8")),
        **fixture_hashes,
    }
    summary = {**summary_body, "artifacts": artifacts}
    validate(summary, "offline-eval-result.schema.json")
    return summary, report_text


def run_eval(fixtures_dir: Path, output_dir: Path) -> dict:
    encoder = load_encoder(MEASUREMENT_CONFIG)
    manifest, manifest_bytes, sources_by_path = _load_fixtures(fixtures_dir)
    summary, report_text = build_evaluation(
        manifest, manifest_bytes, sources_by_path, encoder
    )

    summary_text = json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    scan_public_text(summary_text, "summary.json")
    scan_public_text(report_text, "report.md")

    resolved_output = output_dir.resolve()
    resolved_output.mkdir(parents=True, exist_ok=True)
    safe_child(resolved_output, "manifest.json").write_bytes(manifest_bytes)
    for rel_path, source_bytes in sources_by_path.items():
        target = safe_child(resolved_output, rel_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source_bytes)
    safe_child(resolved_output, "report.md").write_text(report_text, encoding="utf-8")
    safe_child(resolved_output, "summary.json").write_text(summary_text, encoding="utf-8")

    return verify_eval(resolved_output, fixtures_dir=fixtures_dir)


def verify_eval(output_dir: Path, fixtures_dir: Path | None = None) -> dict:
    resolved_output = output_dir.resolve()
    if not resolved_output.is_dir():
        raise ValueError("Output directory does not exist")

    summary_path = safe_child(resolved_output, "summary.json")
    report_path = safe_child(resolved_output, "report.md")
    manifest_path = safe_child(resolved_output, "manifest.json")
    for path, label in (
        (summary_path, "summary.json"),
        (report_path, "report.md"),
        (manifest_path, "manifest.json"),
    ):
        if not path.is_file():
            raise ValueError(f"Missing required offline eval output: {label}")

    summary_bytes = summary_path.read_bytes()
    summary_text = summary_bytes.decode("utf-8")
    report_text = report_path.read_text(encoding="utf-8")
    scan_public_text(summary_text, "summary.json")
    scan_public_text(report_text, "report.md")

    summary = parse_request(summary_bytes)
    validate(summary, "offline-eval-result.schema.json")

    manifest, manifest_bytes, sources_by_path = _load_fixtures(resolved_output)
    manifest_sha256 = digest(manifest_bytes)
    if summary["manifest_sha256"] != manifest_sha256:
        raise ValueError("Recorded manifest_sha256 differs from manifest.json")

    expected_fixture_hashes = {
        entry["path"]: entry["sha256"] for entry in manifest["requests"]
    }
    if summary["fixture_hashes"] != expected_fixture_hashes:
        raise ValueError("Recorded fixture_hashes differ from manifest requests")

    if fixtures_dir is not None:
        ext_manifest, ext_manifest_bytes, ext_sources = _load_fixtures(fixtures_dir)
        if digest(ext_manifest_bytes) != manifest_sha256:
            raise ValueError("External fixtures manifest differs from recorded run")
        for rel_path, expected_sha in expected_fixture_hashes.items():
            if rel_path not in ext_sources or digest(ext_sources[rel_path]) != expected_sha:
                raise ValueError(f"External fixture differs from recorded run: {rel_path}")
        if ext_manifest != manifest:
            raise ValueError("External fixtures manifest content differs from recorded run")

    expected_artifacts = {
        "manifest.json",
        "report.md",
        *expected_fixture_hashes.keys(),
    }
    if set(summary["artifacts"]) != expected_artifacts:
        raise ValueError("Incomplete or unexpected artifact inventory in summary.json")
    for rel_path, expected_hash in summary["artifacts"].items():
        artifact_path = safe_child(resolved_output, rel_path)
        if not artifact_path.is_file():
            raise ValueError(f"Missing artifact declared in summary.json: {rel_path}")
        if digest(artifact_path.read_bytes()) != expected_hash:
            raise ValueError(f"Artifact SHA-256 differs in either direction: {rel_path}")

    encoder = load_encoder(MEASUREMENT_CONFIG)
    recomputed_summary, recomputed_report = build_evaluation(
        manifest, manifest_bytes, sources_by_path, encoder
    )

    if report_text != recomputed_report:
        raise ValueError("Recorded report.md differs in either direction from recomputed report")
    if summary != recomputed_summary:
        raise ValueError("Recorded summary.json differs in either direction from recomputed outputs")

    none_condition = next(
        cond for cond in summary["conditions"] if cond["condition"] == "none"
    )
    if any(value != 0 for value in none_condition["reductions"]["saved"].values()):
        raise ValueError("none condition is not an exact identity transformation")
    if none_condition["simulated_cache_analysis"]["prefix_preserved"] is not True:
        raise ValueError("none condition must preserve the Turn 1 prefix")

    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m src.offline_eval",
        description="Run and bidirectionally verify offline synthetic adapter evaluations.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="Run offline synthetic evaluation")
    run_parser.add_argument(
        "--fixtures",
        type=Path,
        default=DEFAULT_FIXTURES,
        help="Path to frozen synthetic fixtures directory",
    )
    run_parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="Path to output directory for summary.json and report.md",
    )

    verify_parser = subparsers.add_parser(
        "verify", help="Bidirectionally verify an offline evaluation output directory"
    )
    verify_parser.add_argument(
        "output_dir",
        type=Path,
        help="Output directory produced by `run`",
    )
    verify_parser.add_argument(
        "--fixtures",
        type=Path,
        default=None,
        help="Optional external fixtures directory to cross-check hashes against",
    )

    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            verified = run_eval(args.fixtures, args.output)
            print(
                json.dumps(
                    {
                        "status": "completed",
                        "verified": True,
                        "dataset": verified["dataset"],
                        "manifest_sha256": verified["manifest_sha256"],
                        "model_calls": verified["model_calls"],
                        "measured_billed_status": verified["measured_billed"]["status"],
                        "judge_status": verified["judge"]["status"],
                        "conditions": [
                            {
                                "condition": cond["condition"],
                                "protection_passed": cond["protection_passed"],
                                "message_tokens_before": cond["measured_local"]["before"]["message_content_tokens"],
                                "message_tokens_after": cond["measured_local"]["after"]["message_content_tokens"],
                                "prefix_preserved": cond["simulated_cache_analysis"]["prefix_preserved"],
                                "analytical_turn2_cost_delta_percent": cond["simulated_cache_analysis"]["analytical_turn2_input_cost_delta_percent"],
                            }
                            for cond in verified["conditions"]
                        ],
                    },
                    ensure_ascii=False,
                )
            )
            return 0
        verified = verify_eval(args.output_dir, fixtures_dir=args.fixtures)
        print(
            json.dumps(
                {
                    "status": "verified",
                    "dataset": verified["dataset"],
                    "manifest_sha256": verified["manifest_sha256"],
                    "model_calls": verified["model_calls"],
                    "conditions": [cond["condition"] for cond in verified["conditions"]],
                },
                ensure_ascii=False,
            )
        )
        return 0
    except (ValueError, OSError, KeyError, CompressorError, ProtectionViolation) as error:
        print(f"Offline evaluation stopped: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
