"""Offline, privacy-safe OTLP/JSON and Langfuse batch telemetry exporter."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import math
from pathlib import Path
import re
import sys

from .contracts import validate
from .eda_report import scan_public_text
from .protection import canonical, parse_request


SCHEMA_NAME = "telemetry-export-contract.schema.json"
SERVICE_NAME = "prompt-compression-billing-bench"
SCOPE_NAME = "prompt-compression-billing-bench.telemetry_export"
SCOPE_VERSION = "1.0.0"
DEFAULT_TIMESTAMP = "2026-09-17T00:00:00Z"

SPAN_KIND_INTERNAL = 1
STATUS_CODE_OK = 1
STATUS_CODE_ERROR = 2
NS_PER_SECOND = 1_000_000_000
STEP_NS = 1_000_000  # 1 millisecond deterministic span offset

SOURCE_TO_EVIDENCE = {
    "offline-eval": "synthetic_offline_local",
    "first-study-aggregate": "measured_first_study_aggregate",
}
EVIDENCE_EXPECTATIONS = {
    "synthetic_offline_local": {
        "source_kind": "offline-eval",
        "billing_measured": False,
        "invoice_reconciled": False,
        "synthetic": True,
    },
    "measured_first_study_aggregate": {
        "source_kind": "first-study-aggregate",
        "billing_measured": True,
        "invoice_reconciled": False,
        "synthetic": False,
    },
}

OFFLINE_EVAL_RECORD_TYPES = frozenset({
    "offline_comparative_eval_summary",
    "offline_eval_summary",
})

TRACE_ID_RE = re.compile(r"^[0-9a-f]{32}$")
SPAN_ID_RE = re.compile(r"^[0-9a-f]{16}$")
LANGFUSE_ID_RE = re.compile(r"^lf-[0-9a-f]{24}$")
UTC_TIMESTAMP_RE = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,9})?Z$"
)
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

FORBIDDEN_PROMPT_KEYS = frozenset({
    "prompt",
    "prompts",
    "raw_prompt",
    "raw_prompts",
    "prompt_text",
    "system_prompt",
    "user_prompt",
    "assistant_prompt",
    "response",
    "responses",
    "raw_response",
    "raw_responses",
    "response_text",
    "assistant_response",
    "completion",
    "completions",
    "completion_text",
    "request_body",
    "response_body",
    "raw_request",
    "raw_requests",
    "messages",
    "input_messages",
    "output_messages",
    "message_content",
    "original_text",
    "compressed_text",
    "span_text",
    "input_text",
    "output_text",
    "system_instructions",
})
FORBIDDEN_OTLP_PREFIXES = (
    "gen_ai.prompt",
    "gen_ai.completion",
    "gen_ai.content.prompt",
    "gen_ai.content.completion",
    "gen_ai.input.messages",
    "gen_ai.output.messages",
    "gen_ai.system_instructions",
    "llm.prompts",
    "llm.completions",
    "llm.input_messages",
    "llm.output_messages",
    "traceloop.entity.input",
    "traceloop.entity.output",
)
SYNTHETIC_FORBIDDEN_BILLING_PREFIXES = ("gen_ai.usage.",)
SYNTHETIC_FORBIDDEN_BILLING_KEYS = frozenset({
    "bench.calculated_cost_usd",
    "bench.calculated_cost_total_usd",
    "calculated_cost_usd",
    "calculated_usd",
    "billed_cost_usd",
    "cost_usd",
    "costDetails",
    "usageDetails",
    "totalCost",
    "inputCost",
    "outputCost",
})
REQUIRED_FIRST_STUDY_CONDITION_ATTRS = (
    "bench.condition",
    "bench.evidence.kind",
    "bench.billing.measured",
    "bench.cost.invoice_reconciled",
    "bench.sample.tasks",
    "bench.sample.repetitions",
    "gen_ai.usage.input_tokens",
    "gen_ai.usage.cache_read.input_tokens",
    "gen_ai.usage.output_tokens",
    "bench.calculated_cost_usd",
    "bench.grader.passes",
    "bench.changed_conditions",
    "bench.changed_spans",
)


def _deterministic_hex(length: int, *parts: object) -> str:
    payload = canonical({"parts": list(parts)})
    hex_value = hashlib.sha256(payload).hexdigest()[:length]
    if hex_value == "0" * length:
        hex_value = hashlib.sha256(payload + b":nonzero").hexdigest()[:length]
    return hex_value


def make_trace_id(*parts: object) -> str:
    return _deterministic_hex(32, "trace", *parts)


def make_span_id(*parts: object) -> str:
    return _deterministic_hex(16, "span", *parts)


def make_langfuse_id(*parts: object) -> str:
    return "lf-" + _deterministic_hex(24, "lf", *parts)


def parse_utc_timestamp_ns(value: str) -> int:
    if not isinstance(value, str) or not value:
        raise ValueError("Timestamp must be a non-empty ISO-8601 UTC string")
    match = re.fullmatch(
        r"([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})(?:\.([0-9]{1,9}))?(Z|\+00:00|-00:00)",
        value,
    )
    if match is None:
        raise ValueError(f"Invalid ISO-8601 UTC timestamp: {value}")
    base_str, frac_str, _tz = match.groups()
    try:
        parsed = datetime.fromisoformat(base_str + "+00:00")
    except ValueError as error:
        raise ValueError(f"Invalid ISO-8601 UTC timestamp: {value}") from error
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    delta = parsed - epoch
    total_seconds = delta.days * 86400 + delta.seconds
    if total_seconds < 0:
        raise ValueError(f"Timestamp must be on or after 1970-01-01T00:00:00Z: {value}")
    nanos = int(frac_str.ljust(9, "0")) if frac_str else 0
    return total_seconds * NS_PER_SECOND + nanos


def format_utc_from_ns(ns: int) -> str:
    if type(ns) is not int or ns < 0:
        raise ValueError("Nanosecond timestamp must be a non-negative integer")
    seconds, rem_ns = divmod(ns, NS_PER_SECOND)
    dt = datetime.fromtimestamp(seconds, tz=timezone.utc)
    base = dt.strftime("%Y-%m-%dT%H:%M:%S")
    if rem_ns == 0:
        return base + "Z"
    frac = f"{rem_ns:09d}".rstrip("0")
    return f"{base}.{frac}Z"


def _require_int(value: object, name: str, *, minimum: int | None = None) -> int:
    if type(value) is not int:
        raise ValueError(f"{name} must be an integer")
    if minimum is not None and value < minimum:
        raise ValueError(f"{name} must be >= {minimum}")
    return value


def _require_finite_number(value: object, name: str, *, minimum: float | None = None) -> float:
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    number = float(value)
    if minimum is not None and number < minimum:
        raise ValueError(f"{name} must be >= {minimum}")
    return number


def _require_bool(value: object, name: str) -> bool:
    if type(value) is not bool:
        raise ValueError(f"{name} must be a boolean")
    return value


def _require_clean_str(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    scan_public_text(value, name)
    return value


def _to_any_value(value: object) -> dict:
    if type(value) is bool:
        return {"boolValue": value}
    if type(value) is int:
        return {"intValue": str(value)}
    if type(value) is float:
        if not math.isfinite(value):
            raise ValueError("Attribute doubleValue must be finite")
        return {"doubleValue": value}
    if isinstance(value, str):
        return {"stringValue": value}
    if isinstance(value, (list, tuple)):
        return {"arrayValue": {"values": [_to_any_value(item) for item in value]}}
    raise ValueError(f"Unsupported OTLP AnyValue type: {type(value).__name__}")


def _otlp_attributes(mapping: dict[str, object]) -> list[dict]:
    return [
        {"key": key, "value": _to_any_value(value)}
        for key, value in mapping.items()
        if value is not None
    ]


def decode_any_value(any_value: dict) -> object:
    if not isinstance(any_value, dict) or len(any_value) != 1:
        raise ValueError("OTLP AnyValue must be a single-key object")
    kind, raw = next(iter(any_value.items()))
    if kind == "stringValue" and isinstance(raw, str):
        return raw
    if kind == "boolValue" and type(raw) is bool:
        return raw
    if kind == "intValue":
        if type(raw) is int:
            return raw
        if isinstance(raw, str) and re.fullmatch(r"-?[0-9]+", raw):
            return int(raw)
        raise ValueError("Invalid OTLP intValue")
    if kind == "doubleValue":
        if type(raw) in (int, float) and math.isfinite(raw):
            return float(raw)
        raise ValueError("Invalid OTLP doubleValue")
    if kind == "arrayValue" and isinstance(raw, dict) and isinstance(raw.get("values"), list):
        return [decode_any_value(item) for item in raw["values"]]
    raise ValueError(f"Unsupported OTLP AnyValue field: {kind}")


def otlp_attributes_to_dict(attributes: list[dict], *, context: str) -> dict[str, object]:
    if not isinstance(attributes, list):
        raise ValueError(f"{context}: attributes must be a list")
    result: dict[str, object] = {}
    for entry in attributes:
        if not isinstance(entry, dict) or "key" not in entry or "value" not in entry:
            raise ValueError(f"{context}: malformed attribute entry")
        key = entry["key"]
        if not isinstance(key, str) or not key:
            raise ValueError(f"{context}: attribute key must be a non-empty string")
        if key in result:
            raise ValueError(f"{context}: duplicate attribute key '{key}'")
        result[key] = decode_any_value(entry["value"])
    return result


def _extract_phase_metric(
    measured_local: dict | None, phase: str, keys: tuple[str, ...], flat_keys: tuple[str, ...]
) -> int | None:
    if not isinstance(measured_local, dict):
        return None
    section = measured_local.get(phase)
    if isinstance(section, dict):
        for key in keys:
            if key in section and section[key] is not None:
                return _require_int(section[key], f"measured_local.{phase}.{key}", minimum=0)
    for key in flat_keys:
        if key in measured_local and measured_local[key] is not None:
            return _require_int(measured_local[key], f"measured_local.{key}", minimum=0)
    return None


def _extract_local_metrics(measured_local: dict | None, reductions_obj: dict | None) -> dict[str, object]:
    before_tokens = _extract_phase_metric(
        measured_local,
        "before",
        ("message_content_tokens", "tokens", "total_tokens"),
        ("before_tokens", "tokens_before", "before_message_content_tokens"),
    )
    after_tokens = _extract_phase_metric(
        measured_local,
        "after",
        ("message_content_tokens", "tokens", "total_tokens"),
        ("after_tokens", "tokens_after", "after_message_content_tokens"),
    )
    before_bytes = _extract_phase_metric(
        measured_local,
        "before",
        ("message_content_utf8_bytes", "utf8_bytes", "bytes"),
        ("before_bytes", "before_utf8_bytes", "bytes_before"),
    )
    after_bytes = _extract_phase_metric(
        measured_local,
        "after",
        ("message_content_utf8_bytes", "utf8_bytes", "bytes"),
        ("after_bytes", "after_utf8_bytes", "bytes_after"),
    )
    before_candidate_tokens = _extract_phase_metric(
        measured_local,
        "before",
        ("candidate_tokens_separately", "candidate_tokens"),
        ("before_candidate_tokens",),
    )
    after_candidate_tokens = _extract_phase_metric(
        measured_local,
        "after",
        ("candidate_tokens_separately", "candidate_tokens"),
        ("after_candidate_tokens",),
    )

    saved_tokens: int | None = None
    reduction_percent: float | None = None
    if isinstance(reductions_obj, dict):
        saved = reductions_obj.get("saved")
        if isinstance(saved, dict):
            for key in ("message_content_tokens", "tokens", "total_tokens"):
                if key in saved and saved[key] is not None:
                    saved_tokens = _require_int(saved[key], f"reductions.saved.{key}")
                    break
        if saved_tokens is None and "saved_tokens" in reductions_obj and reductions_obj["saved_tokens"] is not None:
            saved_tokens = _require_int(reductions_obj["saved_tokens"], "reductions.saved_tokens")

        saved_pct = reductions_obj.get("saved_percent")
        if isinstance(saved_pct, dict):
            for key in ("message_content_tokens", "tokens", "total_tokens"):
                if key in saved_pct and saved_pct[key] is not None:
                    reduction_percent = _require_finite_number(
                        saved_pct[key], f"reductions.saved_percent.{key}"
                    )
                    break
        elif saved_pct is not None:
            reduction_percent = _require_finite_number(saved_pct, "reductions.saved_percent")
        if reduction_percent is None:
            for key in (
                "local_token_reduction_percent",
                "token_reduction_percent",
                "message_content_tokens_saved_percent",
            ):
                if key in reductions_obj and reductions_obj[key] is not None:
                    reduction_percent = _require_finite_number(
                        reductions_obj[key], f"reductions.{key}"
                    )
                    break

    if saved_tokens is None and before_tokens is not None and after_tokens is not None:
        saved_tokens = before_tokens - after_tokens
    if reduction_percent is None and saved_tokens is not None and before_tokens:
        reduction_percent = round(100.0 * saved_tokens / before_tokens, 6)

    return {
        "before_tokens": before_tokens,
        "after_tokens": after_tokens,
        "saved_tokens": saved_tokens,
        "reduction_percent": reduction_percent,
        "before_bytes": before_bytes,
        "after_bytes": after_bytes,
        "before_candidate_tokens": before_candidate_tokens,
        "after_candidate_tokens": after_candidate_tokens,
    }


def _extract_prefix_analysis(
    container: dict, requests: list[dict] | None = None
) -> tuple[bool | None, dict[str, object]]:
    cache_obj = container.get("simulated_cache_analysis")
    prefix_preserved: bool | None = None
    analytical_fields: dict[str, object] = {}

    if isinstance(cache_obj, dict):
        for key in ("prefix_preserved", "all_prefixes_preserved", "prefix_intact", "lcp_preserved"):
            if key in cache_obj and cache_obj[key] is not None:
                prefix_preserved = _require_bool(cache_obj[key], f"simulated_cache_analysis.{key}")
                break
        if prefix_preserved is None and "prefix_invalidated_count" in cache_obj:
            invalidated = _require_int(
                cache_obj["prefix_invalidated_count"],
                "simulated_cache_analysis.prefix_invalidated_count",
                minimum=0,
            )
            prefix_preserved = invalidated == 0

        for src_key, dst_key in (
            ("shared_prefix_tokens", "bench.cache_analysis.analytical.shared_prefix_tokens"),
            ("lcp_tokens", "bench.cache_analysis.analytical.lcp_tokens"),
            ("turn1_prefix_tokens", "bench.cache_analysis.analytical.turn1_prefix_tokens"),
            ("lcp_tokens_before", "bench.cache_analysis.analytical.lcp_tokens_before"),
            ("lcp_tokens_after", "bench.cache_analysis.analytical.lcp_tokens_after"),
            ("lcp_lost_tokens", "bench.cache_analysis.analytical.lcp_lost_tokens"),
            ("cache_invalidation_count", "bench.cache_analysis.analytical.cache_invalidation_count"),
            ("prefix_invalidated_count", "bench.cache_analysis.analytical.prefix_invalidated_count"),
        ):
            if src_key in cache_obj and cache_obj[src_key] is not None:
                analytical_fields[dst_key] = _require_int(
                    cache_obj[src_key], f"simulated_cache_analysis.{src_key}", minimum=0
                )
        for src_key, dst_key in (
            ("break_even_turns", "bench.cache_analysis.analytical.break_even_turns"),
            ("breakeven_turns", "bench.cache_analysis.analytical.break_even_turns"),
            ("prefix_preserved_ratio", "bench.cache_analysis.analytical.prefix_preserved_ratio"),
        ):
            if src_key in cache_obj and cache_obj[src_key] is not None:
                analytical_fields[dst_key] = _require_finite_number(
                    cache_obj[src_key], f"simulated_cache_analysis.{src_key}", minimum=0.0
                )

    if prefix_preserved is None and "prefix_preserved" in container and container["prefix_preserved"] is not None:
        prefix_preserved = _require_bool(container["prefix_preserved"], "prefix_preserved")

    if prefix_preserved is None and requests:
        req_flags = []
        for req in requests:
            if not isinstance(req, dict):
                continue
            if "prefix_preserved" in req and req["prefix_preserved"] is not None:
                req_flags.append(_require_bool(req["prefix_preserved"], "request.prefix_preserved"))
            elif isinstance(req.get("simulated_cache_analysis"), dict):
                sub = req["simulated_cache_analysis"]
                if "prefix_preserved" in sub and sub["prefix_preserved"] is not None:
                    req_flags.append(
                        _require_bool(
                            sub["prefix_preserved"],
                            "request.simulated_cache_analysis.prefix_preserved",
                        )
                    )
        if req_flags and len(req_flags) == len(requests):
            prefix_preserved = all(req_flags)

    return prefix_preserved, analytical_fields


def _offline_condition_name(condition: dict, index: int) -> str:
    raw = condition.get("name") if condition.get("name") is not None else condition.get("condition")
    return _require_clean_str(raw, f"conditions[{index}].name")


def _offline_run_id(summary: dict) -> str:
    if summary.get("run_id") is not None:
        return _require_clean_str(summary["run_id"], "run_id")
    dataset = _require_clean_str(summary.get("dataset"), "dataset")
    manifest_sha = summary.get("manifest_sha256")
    if not isinstance(manifest_sha, str) or not SHA256_RE.fullmatch(manifest_sha):
        raise ValueError("offline-eval input requires run_id or (dataset + 64-hex manifest_sha256)")
    return f"{dataset}-{manifest_sha[:12]}"


def _validate_offline_eval_input(summary: dict) -> None:
    if not isinstance(summary, dict):
        raise ValueError("offline-eval input must be a JSON object")
    if _require_int(summary.get("schema_version"), "schema_version") != 1:
        raise ValueError("offline-eval input schema_version must be 1")
    if summary.get("record_type") not in OFFLINE_EVAL_RECORD_TYPES:
        raise ValueError(
            "offline-eval input record_type must be one of "
            f"{sorted(OFFLINE_EVAL_RECORD_TYPES)}"
        )
    _offline_run_id(summary)
    if summary.get("input_kind") != "synthetic_fixture":
        raise ValueError("offline-eval input_kind must be 'synthetic_fixture'")

    labels = summary.get("labels")
    if not isinstance(labels, dict):
        raise ValueError("offline-eval input must include a labels object")
    if labels.get("synthetic") is not True:
        raise ValueError("offline-eval labels.synthetic must be true")
    if "measured_billed" in labels and labels["measured_billed"] is not False:
        raise ValueError("offline-eval labels.measured_billed must be false")

    measured_billed = summary.get("measured_billed")
    if not isinstance(measured_billed, dict):
        raise ValueError("offline-eval input must include measured_billed")
    if measured_billed.get("status") != "not_measured":
        raise ValueError("offline-eval measured_billed.status must be 'not_measured'")
    if "kind" in measured_billed and measured_billed["kind"] != "unavailable":
        raise ValueError("offline-eval measured_billed.kind must be 'unavailable'")
    if "invoice_reconciled" in measured_billed and measured_billed["invoice_reconciled"] is not False:
        raise ValueError("offline-eval measured_billed.invoice_reconciled must be false")
    for field in ("cost_usd", "input_tokens", "cached_input_tokens", "output_tokens"):
        if measured_billed.get(field) is not None:
            raise ValueError(f"offline-eval measured_billed.{field} must be null (no fake billing)")

    if _require_int(summary.get("model_calls"), "model_calls") != 0:
        raise ValueError("offline-eval model_calls must be 0")

    if "judge" in summary and summary["judge"] is not None:
        judge = summary["judge"]
        if not isinstance(judge, dict) or judge.get("status") != "not_run" or judge.get("score") is not None:
            raise ValueError("offline-eval judge must have status='not_run' and score=null")

    conditions = summary.get("conditions")
    if not isinstance(conditions, list) or not conditions:
        raise ValueError("offline-eval input must include a non-empty conditions array")
    seen_names: set[str] = set()
    for index, condition in enumerate(conditions):
        if not isinstance(condition, dict):
            raise ValueError(f"conditions[{index}] must be an object")
        name = _offline_condition_name(condition, index)
        if name in seen_names:
            raise ValueError(f"Duplicate condition name: {name}")
        seen_names.add(name)
        _require_bool(condition.get("protection_passed"), f"conditions[{index}].protection_passed")
        if not isinstance(condition.get("measured_local"), dict):
            raise ValueError(f"conditions[{index}].measured_local must be an object")
        if not isinstance(condition.get("reductions"), dict):
            raise ValueError(f"conditions[{index}].reductions must be an object")
        if not isinstance(condition.get("requests"), list):
            raise ValueError(f"conditions[{index}].requests must be a list")


def build_offline_eval_export(
    summary: dict, *, deterministic_timestamp: str = DEFAULT_TIMESTAMP
) -> tuple[dict, dict]:
    _validate_offline_eval_input(summary)

    run_id = _offline_run_id(summary)
    conditions = summary["conditions"]
    condition_names = [_offline_condition_name(cond, idx) for idx, cond in enumerate(conditions)]
    base_ns = parse_utc_timestamp_ns(deterministic_timestamp)

    trace_id = make_trace_id("offline-eval", run_id, condition_names)
    root_span_id = make_span_id(trace_id, "root")
    all_protection_passed = all(cond["protection_passed"] for cond in conditions)

    cursor_ns = base_ns + STEP_NS
    child_spans: list[dict] = []
    langfuse_events: list[dict] = []

    for cond_index, cond in enumerate(conditions):
        cond_name = _offline_condition_name(cond, cond_index)
        cond_span_id = make_span_id(trace_id, "condition", cond_name)
        cond_start_ns = cursor_ns
        cursor_ns += STEP_NS

        cond_protection = cond["protection_passed"]
        cond_local = _extract_local_metrics(cond.get("measured_local"), cond.get("reductions"))
        cond_prefix_preserved, analytical_fields = _extract_prefix_analysis(cond, cond["requests"])

        req_spans_for_cond: list[dict] = []
        req_lf_events_for_cond: list[dict] = []
        seen_req_ids: set[str] = set()

        for req_index, req in enumerate(cond["requests"]):
            if not isinstance(req, dict):
                raise ValueError(f"Condition '{cond_name}' request[{req_index}] must be an object")
            raw_req_id = req.get("request_id") or req.get("record_id") or req.get("id") or f"req-{req_index:04d}"
            req_id = _require_clean_str(raw_req_id, f"condition.{cond_name}.requests[{req_index}].request_id")
            req_key = req_id if req_id not in seen_req_ids else f"{req_id}#{req_index}"
            seen_req_ids.add(req_id)

            req_span_id = make_span_id(trace_id, "condition", cond_name, "request", req_key)
            req_start_ns = cursor_ns
            req_end_ns = cursor_ns + STEP_NS
            cursor_ns = req_end_ns

            if "protection_passed" in req and req["protection_passed"] is not None:
                req_protection = _require_bool(
                    req["protection_passed"], f"condition.{cond_name}.requests[{req_index}].protection_passed"
                )
            elif isinstance(req.get("protection"), dict) and "status" in req["protection"]:
                req_protection = req["protection"]["status"] == "passed"
            else:
                req_protection = cond_protection

            req_local = _extract_local_metrics(req.get("measured_local"), req.get("reductions"))
            req_prefix, req_analytical = _extract_prefix_analysis(req)

            req_task: str | None = None
            raw_task = req.get("task") or req.get("task_id")
            if raw_task is not None:
                req_task = _require_clean_str(raw_task, f"condition.{cond_name}.requests[{req_index}].task")

            req_source_sha: str | None = None
            if req.get("source_sha256") is not None:
                candidate_sha = str(req["source_sha256"])
                if not SHA256_RE.fullmatch(candidate_sha):
                    raise ValueError(f"Invalid source_sha256 on request '{req_id}'")
                req_source_sha = candidate_sha

            req_attrs_map: dict[str, object] = {
                "bench.condition": cond_name,
                "bench.request.id": req_id,
                "bench.request.task": req_task,
                "bench.request.source_sha256": req_source_sha,
                "bench.evidence.kind": "synthetic_offline_local",
                "bench.billing.measured": False,
                "bench.cost.invoice_reconciled": False,
                "bench.model_calls": 0,
                "bench.protection.passed": req_protection,
                "bench.local.tokens.before": req_local["before_tokens"],
                "bench.local.tokens.after": req_local["after_tokens"],
                "bench.local.tokens.saved": req_local["saved_tokens"],
                "bench.local.token_reduction_percent": req_local["reduction_percent"],
                "bench.local.utf8_bytes.before": req_local["before_bytes"],
                "bench.local.utf8_bytes.after": req_local["after_bytes"],
            }
            if req_prefix is not None or req_analytical:
                req_attrs_map["bench.cache_analysis.kind"] = "analytical_formula_not_measured_billing"
                req_attrs_map["bench.cache_analysis.prefix_preserved"] = req_prefix
                req_attrs_map.update(req_analytical)

            req_status = (
                {"code": STATUS_CODE_OK}
                if req_protection
                else {"code": STATUS_CODE_ERROR, "message": "protection_failed"}
            )
            req_spans_for_cond.append({
                "traceId": trace_id,
                "spanId": req_span_id,
                "parentSpanId": cond_span_id,
                "name": f"request.{req_id}",
                "kind": SPAN_KIND_INTERNAL,
                "startTimeUnixNano": str(req_start_ns),
                "endTimeUnixNano": str(req_end_ns),
                "attributes": _otlp_attributes(req_attrs_map),
                "status": req_status,
            })

            req_lf_metadata = {k: v for k, v in req_attrs_map.items() if v is not None}
            req_lf_body: dict[str, object] = {
                "id": req_span_id,
                "traceId": trace_id,
                "parentObservationId": cond_span_id,
                "name": f"request.{req_id}",
                "startTime": format_utc_from_ns(req_start_ns),
                "endTime": format_utc_from_ns(req_end_ns),
                "level": "DEFAULT" if req_protection else "ERROR",
                "metadata": req_lf_metadata,
            }
            if not req_protection:
                req_lf_body["statusMessage"] = "protection_failed"
            req_lf_events_for_cond.append({
                "id": make_langfuse_id(trace_id, "span-create", cond_name, req_key),
                "type": "span-create",
                "timestamp": format_utc_from_ns(req_end_ns),
                "body": req_lf_body,
            })

        cond_end_ns = cursor_ns + STEP_NS
        cursor_ns = cond_end_ns

        cond_attrs_map: dict[str, object] = {
            "bench.condition": cond_name,
            "bench.evidence.kind": "synthetic_offline_local",
            "bench.billing.measured": False,
            "bench.cost.invoice_reconciled": False,
            "bench.model_calls": 0,
            "bench.protection.passed": cond_protection,
            "bench.local.requests.count": len(cond["requests"]),
            "bench.local.tokens.before": cond_local["before_tokens"],
            "bench.local.tokens.after": cond_local["after_tokens"],
            "bench.local.tokens.saved": cond_local["saved_tokens"],
            "bench.local.token_reduction_percent": cond_local["reduction_percent"],
            "bench.local.utf8_bytes.before": cond_local["before_bytes"],
            "bench.local.utf8_bytes.after": cond_local["after_bytes"],
            "bench.local.candidate_tokens.before": cond_local["before_candidate_tokens"],
            "bench.local.candidate_tokens.after": cond_local["after_candidate_tokens"],
            "bench.cache_analysis.kind": "analytical_formula_not_measured_billing",
            "bench.cache_analysis.prefix_preserved": cond_prefix_preserved,
            **analytical_fields,
        }
        cond_status = (
            {"code": STATUS_CODE_OK}
            if cond_protection
            else {"code": STATUS_CODE_ERROR, "message": "protection_failed"}
        )
        child_spans.append({
            "traceId": trace_id,
            "spanId": cond_span_id,
            "parentSpanId": root_span_id,
            "name": f"condition.{cond_name}",
            "kind": SPAN_KIND_INTERNAL,
            "startTimeUnixNano": str(cond_start_ns),
            "endTimeUnixNano": str(cond_end_ns),
            "attributes": _otlp_attributes(cond_attrs_map),
            "status": cond_status,
        })
        child_spans.extend(req_spans_for_cond)

        cond_lf_metadata = {k: v for k, v in cond_attrs_map.items() if v is not None}
        cond_lf_body: dict[str, object] = {
            "id": cond_span_id,
            "traceId": trace_id,
            "name": f"condition.{cond_name}",
            "startTime": format_utc_from_ns(cond_start_ns),
            "endTime": format_utc_from_ns(cond_end_ns),
            "level": "DEFAULT" if cond_protection else "ERROR",
            "metadata": cond_lf_metadata,
        }
        if not cond_protection:
            cond_lf_body["statusMessage"] = "protection_failed"
        langfuse_events.append({
            "id": make_langfuse_id(trace_id, "span-create", cond_name),
            "type": "span-create",
            "timestamp": format_utc_from_ns(cond_end_ns),
            "body": cond_lf_body,
        })
        langfuse_events.extend(req_lf_events_for_cond)

        score_specs: list[tuple[str, str, object, str]] = []
        if cond_local["reduction_percent"] is not None:
            score_specs.append((
                "local_token_reduction_percent",
                "NUMERIC",
                round(float(cond_local["reduction_percent"]), 6),
                "local o200k_base message-content token reduction; not provider billing",
            ))
        if cond_prefix_preserved is not None:
            score_specs.append((
                "prefix_preserved",
                "BOOLEAN",
                1 if cond_prefix_preserved else 0,
                "analytical_formula_not_measured_billing",
            ))
        score_specs.append((
            "protection_passed",
            "BOOLEAN",
            1 if cond_protection else 0,
            "fail-closed protected span verification",
        ))

        for score_name, data_type, score_value, comment in score_specs:
            score_id = make_langfuse_id(trace_id, "score", cond_name, score_name)
            langfuse_events.append({
                "id": make_langfuse_id(trace_id, "score-create", cond_name, score_name),
                "type": "score-create",
                "timestamp": format_utc_from_ns(cond_end_ns),
                "body": {
                    "id": score_id,
                    "traceId": trace_id,
                    "observationId": cond_span_id,
                    "name": score_name,
                    "value": score_value,
                    "dataType": data_type,
                    "comment": comment,
                    "metadata": {
                        "bench.condition": cond_name,
                        "bench.evidence.kind": "synthetic_offline_local",
                        "bench.billing.measured": False,
                        "bench.cost.invoice_reconciled": False,
                    },
                },
            })

    root_end_ns = cursor_ns + STEP_NS
    root_attrs_map: dict[str, object] = {
        "bench.run_id": run_id,
        "bench.source.kind": "offline-eval",
        "bench.evidence.kind": "synthetic_offline_local",
        "bench.input.kind": "synthetic_fixture",
        "bench.billing.measured": False,
        "bench.cost.invoice_reconciled": False,
        "bench.model_calls": 0,
        "bench.judge.status": "not_run",
        "bench.conditions.count": len(conditions),
        "bench.protection.all_passed": all_protection_passed,
    }
    root_span = {
        "traceId": trace_id,
        "spanId": root_span_id,
        "name": "benchmark.offline_eval",
        "kind": SPAN_KIND_INTERNAL,
        "startTimeUnixNano": str(base_ns),
        "endTimeUnixNano": str(root_end_ns),
        "attributes": _otlp_attributes(root_attrs_map),
        "status": (
            {"code": STATUS_CODE_OK}
            if all_protection_passed
            else {"code": STATUS_CODE_ERROR, "message": "condition_protection_failed"}
        ),
    }

    resource_attrs = _otlp_attributes({
        "service.name": SERVICE_NAME,
        "bench.evidence.kind": "synthetic_offline_local",
        "bench.billing.measured": False,
        "bench.cost.invoice_reconciled": False,
        "bench.source.kind": "offline-eval",
        "bench.synthetic": True,
        "bench.model_calls": 0,
        "bench.telemetry.contains_raw_prompts": False,
    })
    otel_payload = {
        "resourceSpans": [
            {
                "resource": {"attributes": resource_attrs},
                "scopeSpans": [
                    {
                        "scope": {"name": SCOPE_NAME, "version": SCOPE_VERSION},
                        "spans": [root_span, *child_spans],
                    }
                ],
            }
        ]
    }

    trace_event = {
        "id": make_langfuse_id(trace_id, "trace-create"),
        "type": "trace-create",
        "timestamp": format_utc_from_ns(base_ns),
        "body": {
            "id": trace_id,
            "name": "benchmark.offline_eval",
            "timestamp": format_utc_from_ns(base_ns),
            "metadata": root_attrs_map,
            "tags": [
                "source:offline-eval",
                "evidence:synthetic_offline_local",
                "synthetic",
                "billing:not_measured",
                "invoice_reconciled:false",
            ],
        },
    }
    langfuse_payload = {
        "schema_version": 1,
        "export_format": "langfuse_batch_v1",
        "metadata": {
            "source_kind": "offline-eval",
            "measured_billed": False,
            "invoice_reconciled": False,
            "synthetic": True,
            "contains_raw_prompts": False,
        },
        "batch": [trace_event, *langfuse_events],
    }
    return otel_payload, langfuse_payload


def _validate_first_study_input(summary: dict) -> None:
    if not isinstance(summary, dict):
        raise ValueError("first-study-aggregate input must be a JSON object")
    if _require_int(summary.get("schema_version"), "schema_version") != 1:
        raise ValueError("first-study-aggregate schema_version must be 1")
    if summary.get("kind") != "public_preliminary_comparison_aggregate":
        raise ValueError(
            "first-study-aggregate kind must be 'public_preliminary_comparison_aggregate'"
        )
    source = summary.get("source")
    if not isinstance(source, dict):
        raise ValueError("first-study-aggregate source must be an object")
    _require_clean_str(source.get("path"), "source.path")
    source_sha = source.get("sha256")
    if not isinstance(source_sha, str) or not SHA256_RE.fullmatch(source_sha):
        raise ValueError("first-study-aggregate source.sha256 must be a 64-hex SHA-256")

    sample = summary.get("sample")
    if not isinstance(sample, dict):
        raise ValueError("first-study-aggregate sample must be an object")
    for field in ("tasks", "conditions_per_task", "conditions", "repetitions_per_condition"):
        _require_int(sample.get(field), f"sample.{field}", minimum=1)

    conditions = summary.get("conditions")
    if not isinstance(conditions, list) or not conditions:
        raise ValueError("first-study-aggregate conditions must be a non-empty list")
    if len(set(conditions)) != len(conditions):
        raise ValueError("first-study-aggregate conditions must be unique")
    for cond in conditions:
        _require_clean_str(cond, "condition")

    calculated_cost = summary.get("calculated_cost")
    if not isinstance(calculated_cost, dict):
        raise ValueError("first-study-aggregate calculated_cost must be an object")
    if calculated_cost.get("invoice_reconciled") is not False:
        raise ValueError("first-study-aggregate calculated_cost.invoice_reconciled must be false")

    for section_name in ("quality", "changes", "requests", "provider_usage", "calculated_cost"):
        section = summary.get(section_name)
        if not isinstance(section, dict) or not isinstance(section.get("by_condition"), dict):
            raise ValueError(f"first-study-aggregate {section_name}.by_condition must be an object")
        by_condition = section["by_condition"]
        for cond in conditions:
            if cond not in by_condition:
                raise ValueError(f"Missing condition '{cond}' in {section_name}.by_condition")


def build_first_study_aggregate_export(
    summary: dict, *, deterministic_timestamp: str = DEFAULT_TIMESTAMP
) -> tuple[dict, dict]:
    _validate_first_study_input(summary)

    source = summary["source"]
    sample = summary["sample"]
    conditions: list[str] = summary["conditions"]
    quality_by_cond = summary["quality"]["by_condition"]
    changes = summary["changes"]
    changes_by_cond = changes["by_condition"]
    requests_by_cond = summary["requests"]["by_condition"]
    usage_by_cond = summary["provider_usage"]["by_condition"]
    cost_by_cond = summary["calculated_cost"]["by_condition"]

    base_ns = parse_utc_timestamp_ns(deterministic_timestamp)
    trace_id = make_trace_id("first-study-aggregate", source["sha256"], conditions)
    root_span_id = make_span_id(trace_id, "root")

    total_cost_decimal = Decimal("0")
    cursor_ns = base_ns + STEP_NS
    condition_spans: list[dict] = []
    langfuse_events: list[dict] = []

    for cond in conditions:
        q = quality_by_cond[cond]
        ch = changes_by_cond[cond]
        req = requests_by_cond[cond]
        usage = usage_by_cond[cond]
        cost_usd = _require_finite_number(cost_by_cond[cond], f"calculated_cost.{cond}", minimum=0.0)
        total_cost_decimal += Decimal(str(cost_by_cond[cond]))

        input_tokens = _require_int(usage.get("input_tokens"), f"provider_usage.{cond}.input_tokens", minimum=0)
        cached_tokens = _require_int(
            usage.get("cached_input_tokens"), f"provider_usage.{cond}.cached_input_tokens", minimum=0
        )
        output_tokens = _require_int(usage.get("output_tokens"), f"provider_usage.{cond}.output_tokens", minimum=0)
        passes = _require_int(q.get("pass"), f"quality.{cond}.pass", minimum=0)
        wrong_answers = _require_int(q.get("wrong_answer"), f"quality.{cond}.wrong_answer", minimum=0)
        changed_conditions = _require_int(
            ch.get("changed_conditions"), f"changes.{cond}.changed_conditions", minimum=0
        )
        unchanged_conditions = _require_int(
            ch.get("unchanged_conditions"), f"changes.{cond}.unchanged_conditions", minimum=0
        )
        changed_spans = _require_int(ch.get("changed_spans"), f"changes.{cond}.changed_spans", minimum=0)
        logical_calls = _require_int(
            req.get("logical_model_calls"), f"requests.{cond}.logical_model_calls", minimum=0
        )
        http_attempts = _require_int(
            req.get("provider_http_attempts"), f"requests.{cond}.provider_http_attempts", minimum=0
        )
        http_success = _require_int(
            req.get("successful_http_responses"), f"requests.{cond}.successful_http_responses", minimum=0
        )
        delivered = _require_int(
            req.get("delivered_responses"), f"requests.{cond}.delivered_responses", minimum=0
        )

        cond_span_id = make_span_id(trace_id, "condition", cond)
        cond_start_ns = cursor_ns
        cond_end_ns = cursor_ns + STEP_NS
        cursor_ns = cond_end_ns

        cond_attrs_map: dict[str, object] = {
            "bench.condition": cond,
            "bench.evidence.kind": "measured_first_study_aggregate",
            "bench.billing.measured": True,
            "bench.cost.invoice_reconciled": False,
            "bench.sample.tasks": sample["tasks"],
            "bench.sample.repetitions": sample["repetitions_per_condition"],
            "gen_ai.usage.input_tokens": input_tokens,
            "gen_ai.usage.cache_read.input_tokens": cached_tokens,
            "gen_ai.usage.output_tokens": output_tokens,
            "bench.calculated_cost_usd": cost_usd,
            "bench.grader.passes": passes,
            "bench.grader.wrong_answers": wrong_answers,
            "bench.changed_conditions": changed_conditions,
            "bench.unchanged_conditions": unchanged_conditions,
            "bench.changed_spans": changed_spans,
            "bench.requests.logical_model_calls": logical_calls,
            "bench.requests.provider_http_attempts": http_attempts,
            "bench.requests.successful_http_responses": http_success,
            "bench.requests.delivered_responses": delivered,
        }
        condition_spans.append({
            "traceId": trace_id,
            "spanId": cond_span_id,
            "parentSpanId": root_span_id,
            "name": f"condition.{cond}",
            "kind": SPAN_KIND_INTERNAL,
            "startTimeUnixNano": str(cond_start_ns),
            "endTimeUnixNano": str(cond_end_ns),
            "attributes": _otlp_attributes(cond_attrs_map),
            "status": {"code": STATUS_CODE_OK},
        })

        langfuse_events.append({
            "id": make_langfuse_id(trace_id, "generation-create", cond),
            "type": "generation-create",
            "timestamp": format_utc_from_ns(cond_end_ns),
            "body": {
                "id": cond_span_id,
                "traceId": trace_id,
                "name": f"condition.{cond}",
                "startTime": format_utc_from_ns(cond_start_ns),
                "endTime": format_utc_from_ns(cond_end_ns),
                "usageDetails": {
                    "input": input_tokens,
                    "cache_read_input_tokens": cached_tokens,
                    "output": output_tokens,
                },
                "costDetails": {
                    "calculated_usd": cost_usd,
                },
                "level": "DEFAULT",
                "metadata": cond_attrs_map,
            },
        })

        for score_name, score_value, comment in (
            (
                "grader_passes",
                passes,
                f"passes out of {sample['tasks']} tasks (repetitions={sample['repetitions_per_condition']})",
            ),
            (
                "changed_conditions",
                changed_conditions,
                f"conditions with at least one changed span out of {sample['tasks']}",
            ),
            (
                "changed_spans",
                changed_spans,
                "changed log spans across the condition aggregate",
            ),
            (
                "calculated_cost_usd",
                cost_usd,
                "provider-reported usage times fixed rates; invoice_reconciled=false",
            ),
        ):
            langfuse_events.append({
                "id": make_langfuse_id(trace_id, "score-create", cond, score_name),
                "type": "score-create",
                "timestamp": format_utc_from_ns(cond_end_ns),
                "body": {
                    "id": make_langfuse_id(trace_id, "score", cond, score_name),
                    "traceId": trace_id,
                    "observationId": cond_span_id,
                    "name": score_name,
                    "value": score_value,
                    "dataType": "NUMERIC",
                    "comment": comment,
                    "metadata": {
                        "bench.condition": cond,
                        "bench.evidence.kind": "measured_first_study_aggregate",
                        "bench.billing.measured": True,
                        "bench.cost.invoice_reconciled": False,
                    },
                },
            })

    root_end_ns = cursor_ns + STEP_NS
    root_attrs_map: dict[str, object] = {
        "bench.evidence.kind": "measured_first_study_aggregate",
        "bench.source.kind": "first-study-aggregate",
        "bench.source.path": source["path"],
        "bench.source.sha256": source["sha256"],
        "bench.billing.measured": True,
        "bench.cost.invoice_reconciled": False,
        "bench.sample.tasks": sample["tasks"],
        "bench.sample.conditions_per_task": sample["conditions_per_task"],
        "bench.sample.conditions": sample["conditions"],
        "bench.sample.repetitions": sample["repetitions_per_condition"],
        "bench.calculated_cost_total_usd": float(total_cost_decimal),
        "bench.changes.measurable_pairs": (
            _require_int(changes["measurable_pairs"], "changes.measurable_pairs", minimum=0)
            if "measurable_pairs" in changes
            else None
        ),
        "bench.changes.unchanged_pairs": (
            _require_int(changes["unchanged_pairs"], "changes.unchanged_pairs", minimum=0)
            if "unchanged_pairs" in changes
            else None
        ),
        "bench.changes.missing_pairs": (
            _require_int(changes["missing_pairs"], "changes.missing_pairs", minimum=0)
            if "missing_pairs" in changes
            else None
        ),
        "bench.changes.span_tokens_before": (
            _require_int(changes["changed_span_tokens_before"], "changes.changed_span_tokens_before", minimum=0)
            if "changed_span_tokens_before" in changes
            else None
        ),
        "bench.changes.span_tokens_after": (
            _require_int(changes["changed_span_tokens_after"], "changes.changed_span_tokens_after", minimum=0)
            if "changed_span_tokens_after" in changes
            else None
        ),
    }
    root_span = {
        "traceId": trace_id,
        "spanId": root_span_id,
        "name": "benchmark.first_study_aggregate",
        "kind": SPAN_KIND_INTERNAL,
        "startTimeUnixNano": str(base_ns),
        "endTimeUnixNano": str(root_end_ns),
        "attributes": _otlp_attributes(root_attrs_map),
        "status": {"code": STATUS_CODE_OK},
    }

    resource_attrs = _otlp_attributes({
        "service.name": SERVICE_NAME,
        "bench.evidence.kind": "measured_first_study_aggregate",
        "bench.billing.measured": True,
        "bench.cost.invoice_reconciled": False,
        "bench.source.kind": "first-study-aggregate",
        "bench.synthetic": False,
        "bench.telemetry.contains_raw_prompts": False,
    })
    otel_payload = {
        "resourceSpans": [
            {
                "resource": {"attributes": resource_attrs},
                "scopeSpans": [
                    {
                        "scope": {"name": SCOPE_NAME, "version": SCOPE_VERSION},
                        "spans": [root_span, *condition_spans],
                    }
                ],
            }
        ]
    }

    trace_event = {
        "id": make_langfuse_id(trace_id, "trace-create"),
        "type": "trace-create",
        "timestamp": format_utc_from_ns(base_ns),
        "body": {
            "id": trace_id,
            "name": "benchmark.first_study_aggregate",
            "timestamp": format_utc_from_ns(base_ns),
            "metadata": {k: v for k, v in root_attrs_map.items() if v is not None},
            "tags": [
                "source:first-study-aggregate",
                "evidence:measured_first_study_aggregate",
                "measured_aggregate",
                "invoice_reconciled:false",
            ],
        },
    }
    langfuse_payload = {
        "schema_version": 1,
        "export_format": "langfuse_batch_v1",
        "metadata": {
            "source_kind": "first-study-aggregate",
            "measured_billed": True,
            "invoice_reconciled": False,
            "synthetic": False,
            "contains_raw_prompts": False,
        },
        "batch": [trace_event, *langfuse_events],
    }
    return otel_payload, langfuse_payload


def export_payloads(
    input_data: dict, source_kind: str, *, deterministic_timestamp: str = DEFAULT_TIMESTAMP
) -> tuple[dict, dict]:
    if source_kind == "offline-eval":
        return build_offline_eval_export(
            input_data, deterministic_timestamp=deterministic_timestamp
        )
    if source_kind == "first-study-aggregate":
        return build_first_study_aggregate_export(
            input_data, deterministic_timestamp=deterministic_timestamp
        )
    raise ValueError(f"Unsupported source_kind: {source_kind}")


def _scan_object_for_leaks_and_forbidden_keys(
    value: object, source: str, *, in_usage_details: bool = False
) -> None:
    if isinstance(value, str):
        scan_public_text(value, source)
        return
    if isinstance(value, list):
        for item in value:
            _scan_object_for_leaks_and_forbidden_keys(item, source, in_usage_details=False)
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError(f"{source}: JSON object keys must be strings")
            scan_public_text(key, source)
            lowered = key.lower()
            if lowered in FORBIDDEN_PROMPT_KEYS:
                raise ValueError(f"{source}: forbidden prompt/response key '{key}'")
            if lowered in ("input", "output"):
                if not (in_usage_details and type(item) is int and item >= 0):
                    raise ValueError(f"{source}: forbidden prompt/response key '{key}'")
            _scan_object_for_leaks_and_forbidden_keys(
                item, source, in_usage_details=(key == "usageDetails")
            )


def _check_otlp_attribute_keys(
    attributes: dict[str, object], source: str, *, evidence_kind: str
) -> None:
    for key in attributes:
        scan_public_text(key, source)
        lowered = key.lower()
        final_segment = lowered.rsplit(".", 1)[-1]
        if (
            lowered in FORBIDDEN_PROMPT_KEYS
            or final_segment in FORBIDDEN_PROMPT_KEYS
            or final_segment in ("input", "output")
            or any(lowered.startswith(prefix) for prefix in FORBIDDEN_OTLP_PREFIXES)
        ):
            raise ValueError(f"{source}: forbidden prompt/response attribute '{key}'")
        if evidence_kind == "synthetic_offline_local":
            if (
                key in SYNTHETIC_FORBIDDEN_BILLING_KEYS
                or any(lowered.startswith(prefix) for prefix in SYNTHETIC_FORBIDDEN_BILLING_PREFIXES)
                or "calculated_cost" in lowered
                or "billed_cost" in lowered
            ):
                raise ValueError(
                    f"{source}: synthetic offline export must not contain billed usage/cost attribute '{key}'"
                )


def _check_synthetic_metadata_clean(metadata: dict, source: str) -> None:
    for key, value in metadata.items():
        lowered = key.lower()
        if (
            key in SYNTHETIC_FORBIDDEN_BILLING_KEYS
            or any(lowered.startswith(prefix) for prefix in SYNTHETIC_FORBIDDEN_BILLING_PREFIXES)
            or "calculated_cost" in lowered
            or "billed_cost" in lowered
        ):
            raise ValueError(
                f"{source}: synthetic offline export must not contain billed usage/cost field '{key}'"
            )
        if key == "bench.billing.measured" and value is not False:
            raise ValueError(f"{source}: synthetic offline export cannot set bench.billing.measured=true")
        if key == "bench.cost.invoice_reconciled" and value is not False:
            raise ValueError(f"{source}: invoice_reconciled must be false")
        if key == "bench.model_calls" and value != 0:
            raise ValueError(f"{source}: synthetic offline export must have bench.model_calls=0")
        if isinstance(value, dict):
            _check_synthetic_metadata_clean(value, source)


def verify_otel(payload: dict) -> dict:
    if not isinstance(payload, dict) or "resourceSpans" not in payload:
        raise ValueError("OTLP export must be a JSON object containing 'resourceSpans'")
    serialized = json.dumps(payload, ensure_ascii=False, allow_nan=False)
    scan_public_text(serialized, "otel_export")
    _scan_object_for_leaks_and_forbidden_keys(payload, "otel_export")
    validate(payload, SCHEMA_NAME)

    trace_ids: set[str] = set()
    total_spans = 0
    observed_evidence_kinds: set[str] = set()

    for rs_index, resource_span in enumerate(payload["resourceSpans"]):
        res_context = f"otel.resourceSpans[{rs_index}].resource"
        res_attrs = otlp_attributes_to_dict(resource_span["resource"]["attributes"], context=res_context)
        if res_attrs.get("service.name") != SERVICE_NAME:
            raise ValueError(f"{res_context}: service.name must be '{SERVICE_NAME}'")
        evidence_kind = res_attrs.get("bench.evidence.kind")
        if evidence_kind not in EVIDENCE_EXPECTATIONS:
            raise ValueError(f"{res_context}: unknown bench.evidence.kind '{evidence_kind}'")
        expected = EVIDENCE_EXPECTATIONS[evidence_kind]
        observed_evidence_kinds.add(evidence_kind)

        if res_attrs.get("bench.billing.measured") is not expected["billing_measured"]:
            raise ValueError(
                f"{res_context}: bench.billing.measured={res_attrs.get('bench.billing.measured')} "
                f"mismatches evidence kind '{evidence_kind}'"
            )
        if res_attrs.get("bench.cost.invoice_reconciled") is not False:
            raise ValueError(f"{res_context}: bench.cost.invoice_reconciled must be false")
        if "bench.telemetry.contains_raw_prompts" in res_attrs and res_attrs["bench.telemetry.contains_raw_prompts"] is not False:
            raise ValueError(f"{res_context}: bench.telemetry.contains_raw_prompts must be false")
        if "bench.source.kind" in res_attrs and res_attrs["bench.source.kind"] != expected["source_kind"]:
            raise ValueError(f"{res_context}: bench.source.kind mismatches evidence kind")
        if "bench.synthetic" in res_attrs and res_attrs["bench.synthetic"] is not expected["synthetic"]:
            raise ValueError(f"{res_context}: bench.synthetic mismatches evidence kind")
        if evidence_kind == "synthetic_offline_local" and "bench.model_calls" in res_attrs and res_attrs["bench.model_calls"] != 0:
            raise ValueError(f"{res_context}: synthetic offline export must have bench.model_calls=0")
        _check_otlp_attribute_keys(res_attrs, res_context, evidence_kind=evidence_kind)

        rs_span_ids_by_trace: dict[str, set[str]] = {}
        rs_spans: list[tuple[str, dict, dict[str, object]]] = []

        for ss_index, scope_span in enumerate(resource_span["scopeSpans"]):
            for sp_index, span in enumerate(scope_span["spans"]):
                sp_context = f"otel.resourceSpans[{rs_index}].scopeSpans[{ss_index}].spans[{sp_index}]"
                tid = span["traceId"]
                sid = span["spanId"]
                if not TRACE_ID_RE.fullmatch(tid) or tid == "0" * 32:
                    raise ValueError(f"{sp_context}: invalid 32-hex traceId")
                if not SPAN_ID_RE.fullmatch(sid) or sid == "0" * 16:
                    raise ValueError(f"{sp_context}: invalid 16-hex spanId")
                trace_ids.add(tid)
                known_in_trace = rs_span_ids_by_trace.setdefault(tid, set())
                if sid in known_in_trace:
                    raise ValueError(f"{sp_context}: duplicate spanId '{sid}' in trace '{tid}'")
                known_in_trace.add(sid)

                start_ns = int(span["startTimeUnixNano"])
                end_ns = int(span["endTimeUnixNano"])
                if end_ns < start_ns:
                    raise ValueError(f"{sp_context}: endTimeUnixNano precedes startTimeUnixNano")

                attrs = otlp_attributes_to_dict(span["attributes"], context=sp_context)
                _check_otlp_attribute_keys(attrs, sp_context, evidence_kind=evidence_kind)

                if "bench.evidence.kind" in attrs and attrs["bench.evidence.kind"] != evidence_kind:
                    raise ValueError(f"{sp_context}: span bench.evidence.kind mismatches resource")
                if "bench.billing.measured" in attrs and attrs["bench.billing.measured"] is not expected["billing_measured"]:
                    raise ValueError(f"{sp_context}: span bench.billing.measured mismatches evidence kind")
                if "bench.cost.invoice_reconciled" in attrs and attrs["bench.cost.invoice_reconciled"] is not False:
                    raise ValueError(f"{sp_context}: span bench.cost.invoice_reconciled must be false")
                if evidence_kind == "synthetic_offline_local" and "bench.model_calls" in attrs and attrs["bench.model_calls"] != 0:
                    raise ValueError(f"{sp_context}: synthetic offline span must have bench.model_calls=0")

                rs_spans.append((sp_context, span, attrs))
                total_spans += 1

        root_count = 0
        for sp_context, span, attrs in rs_spans:
            tid = span["traceId"]
            sid = span["spanId"]
            parent_id = span.get("parentSpanId")
            if parent_id is None:
                root_count += 1
            else:
                if not SPAN_ID_RE.fullmatch(parent_id) or parent_id == "0" * 16:
                    raise ValueError(f"{sp_context}: invalid 16-hex parentSpanId")
                if parent_id == sid or parent_id not in rs_span_ids_by_trace[tid]:
                    raise ValueError(f"{sp_context}: parentSpanId '{parent_id}' not found in trace")
                if evidence_kind == "measured_first_study_aggregate":
                    for required_attr in REQUIRED_FIRST_STUDY_CONDITION_ATTRS:
                        if required_attr not in attrs:
                            raise ValueError(
                                f"{sp_context}: missing required first-study attribute '{required_attr}'"
                            )
        if root_count < 1:
            raise ValueError(f"otel.resourceSpans[{rs_index}]: at least one root span is required")

    if len(observed_evidence_kinds) != 1:
        raise ValueError("OTLP export must have a single consistent bench.evidence.kind")
    evidence_kind = next(iter(observed_evidence_kinds))
    expected = EVIDENCE_EXPECTATIONS[evidence_kind]
    return {
        "evidence_kind": evidence_kind,
        "source_kind": expected["source_kind"],
        "billing_measured": expected["billing_measured"],
        "invoice_reconciled": False,
        "trace_ids": sorted(trace_ids),
        "span_count": total_spans,
    }


def verify_langfuse(payload: dict) -> dict:
    if not isinstance(payload, dict) or payload.get("export_format") != "langfuse_batch_v1":
        raise ValueError("Langfuse export must be a JSON object with export_format='langfuse_batch_v1'")
    serialized = json.dumps(payload, ensure_ascii=False, allow_nan=False)
    scan_public_text(serialized, "langfuse_export")
    _scan_object_for_leaks_and_forbidden_keys(payload, "langfuse_export")
    validate(payload, SCHEMA_NAME)

    metadata = payload["metadata"]
    source_kind = metadata["source_kind"]
    evidence_kind = SOURCE_TO_EVIDENCE[source_kind]
    expected = EVIDENCE_EXPECTATIONS[evidence_kind]

    if metadata["measured_billed"] is not expected["billing_measured"]:
        raise ValueError(
            f"langfuse.metadata.measured_billed={metadata['measured_billed']} mismatches source_kind '{source_kind}'"
        )
    if metadata["invoice_reconciled"] is not False:
        raise ValueError("langfuse.metadata.invoice_reconciled must be false")
    if metadata["synthetic"] is not expected["synthetic"]:
        raise ValueError(
            f"langfuse.metadata.synthetic={metadata['synthetic']} mismatches source_kind '{source_kind}'"
        )
    if metadata["contains_raw_prompts"] is not False:
        raise ValueError("langfuse.metadata.contains_raw_prompts must be false")

    seen_event_ids: set[str] = set()
    trace_ids: set[str] = set()
    observation_ids: set[str] = set()
    generation_count = 0

    for index, event in enumerate(payload["batch"]):
        ctx = f"langfuse.batch[{index}]"
        event_id = event["id"]
        if not LANGFUSE_ID_RE.fullmatch(event_id):
            raise ValueError(f"{ctx}: invalid Langfuse event id '{event_id}'")
        if event_id in seen_event_ids:
            raise ValueError(f"{ctx}: duplicate Langfuse event id '{event_id}'")
        seen_event_ids.add(event_id)
        if not UTC_TIMESTAMP_RE.fullmatch(event["timestamp"]):
            raise ValueError(f"{ctx}: invalid UTC timestamp")
        parse_utc_timestamp_ns(event["timestamp"])

        ev_type = event["type"]
        body = event["body"]
        body_meta = body.get("metadata")
        if isinstance(body_meta, dict):
            if "bench.evidence.kind" in body_meta and body_meta["bench.evidence.kind"] != evidence_kind:
                raise ValueError(f"{ctx}: body metadata bench.evidence.kind mismatches export")
            if "bench.billing.measured" in body_meta and body_meta["bench.billing.measured"] is not expected["billing_measured"]:
                raise ValueError(f"{ctx}: body metadata bench.billing.measured mismatches export")
            if "bench.cost.invoice_reconciled" in body_meta and body_meta["bench.cost.invoice_reconciled"] is not False:
                raise ValueError(f"{ctx}: body metadata bench.cost.invoice_reconciled must be false")
            if source_kind == "offline-eval":
                _check_synthetic_metadata_clean(body_meta, ctx)

        if ev_type == "trace-create":
            tid = body["id"]
            if not TRACE_ID_RE.fullmatch(tid) or tid == "0" * 32:
                raise ValueError(f"{ctx}: invalid 32-hex trace id")
            trace_ids.add(tid)
            parse_utc_timestamp_ns(body["timestamp"])
        elif ev_type in ("span-create", "generation-create"):
            if ev_type == "generation-create":
                if source_kind == "offline-eval":
                    raise ValueError(f"{ctx}: offline-eval must not emit generation-create events")
                generation_count += 1
            oid = body["id"]
            if not SPAN_ID_RE.fullmatch(oid) or oid == "0" * 16:
                raise ValueError(f"{ctx}: invalid 16-hex observation id")
            if oid in observation_ids:
                raise ValueError(f"{ctx}: duplicate observation id '{oid}'")
            observation_ids.add(oid)
            start_ns = parse_utc_timestamp_ns(body["startTime"])
            end_ns = parse_utc_timestamp_ns(body["endTime"])
            if end_ns < start_ns:
                raise ValueError(f"{ctx}: endTime precedes startTime")
        elif ev_type == "score-create":
            sid = body["id"]
            if not LANGFUSE_ID_RE.fullmatch(sid):
                raise ValueError(f"{ctx}: invalid score id '{sid}'")

    if not trace_ids:
        raise ValueError("langfuse.batch must include at least one trace-create event")
    if source_kind == "first-study-aggregate" and generation_count < 1:
        raise ValueError("first-study-aggregate Langfuse export must include generation-create events")

    for index, event in enumerate(payload["batch"]):
        ctx = f"langfuse.batch[{index}]"
        ev_type = event["type"]
        body = event["body"]
        if ev_type in ("span-create", "generation-create"):
            if body["traceId"] not in trace_ids:
                raise ValueError(f"{ctx}: traceId '{body['traceId']}' not found in trace-create events")
            parent_obs = body.get("parentObservationId")
            if parent_obs is not None and (parent_obs == body["id"] or parent_obs not in observation_ids):
                raise ValueError(f"{ctx}: parentObservationId '{parent_obs}' not found")
        elif ev_type == "score-create":
            if body["traceId"] not in trace_ids:
                raise ValueError(f"{ctx}: score traceId '{body['traceId']}' not found")
            obs_id = body.get("observationId")
            if obs_id is not None and obs_id not in observation_ids:
                raise ValueError(f"{ctx}: score observationId '{obs_id}' not found")

    return {
        "evidence_kind": evidence_kind,
        "source_kind": source_kind,
        "measured_billed": metadata["measured_billed"],
        "invoice_reconciled": False,
        "synthetic": metadata["synthetic"],
        "trace_ids": sorted(trace_ids),
        "event_count": len(payload["batch"]),
    }


def verify_payloads(otel_payload: dict, langfuse_payload: dict) -> dict:
    otel_info = verify_otel(otel_payload)
    langfuse_info = verify_langfuse(langfuse_payload)

    if otel_info["evidence_kind"] != langfuse_info["evidence_kind"]:
        raise ValueError(
            f"Evidence kind mismatch between OTLP ('{otel_info['evidence_kind']}') "
            f"and Langfuse ('{langfuse_info['evidence_kind']}')"
        )
    if otel_info["billing_measured"] is not langfuse_info["measured_billed"]:
        raise ValueError("Billing measured flag mismatch between OTLP and Langfuse exports")
    if otel_info["invoice_reconciled"] is not False or langfuse_info["invoice_reconciled"] is not False:
        raise ValueError("invoice_reconciled must be false in both OTLP and Langfuse exports")
    if otel_info["trace_ids"] != langfuse_info["trace_ids"]:
        raise ValueError("Trace IDs do not match between OTLP and Langfuse exports")

    return {
        "status": "verified",
        "source_kind": langfuse_info["source_kind"],
        "evidence_kind": otel_info["evidence_kind"],
        "trace_id": otel_info["trace_ids"][0],
        "otel_spans": otel_info["span_count"],
        "langfuse_events": langfuse_info["event_count"],
        "measured_billed": langfuse_info["measured_billed"],
        "invoice_reconciled": False,
        "synthetic": langfuse_info["synthetic"],
        "contains_raw_prompts": False,
    }


def _load_json_strict(path: Path, label: str) -> dict:
    raw_bytes = path.read_bytes()
    try:
        raw_text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ValueError(f"{label} must be valid UTF-8") from error
    scan_public_text(raw_text, label)
    return parse_request(raw_bytes)


def verify(otel_path: Path, langfuse_path: Path) -> dict:
    otel_payload = _load_json_strict(Path(otel_path), "otel_export")
    langfuse_payload = _load_json_strict(Path(langfuse_path), "langfuse_export")
    return verify_payloads(otel_payload, langfuse_payload)


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    path.write_text(serialized, encoding="utf-8")


def export_files(
    input_path: Path,
    source_kind: str,
    otel_out: Path,
    langfuse_out: Path,
    *,
    deterministic_timestamp: str = DEFAULT_TIMESTAMP,
) -> dict:
    input_data = parse_request(Path(input_path).read_bytes())
    otel_payload, langfuse_payload = export_payloads(
        input_data, source_kind, deterministic_timestamp=deterministic_timestamp
    )
    verify_payloads(otel_payload, langfuse_payload)
    _write_json(Path(otel_out), otel_payload)
    _write_json(Path(langfuse_out), langfuse_payload)
    verified = verify(Path(otel_out), Path(langfuse_out))
    return {**verified, "status": "exported"}


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    export_parser = subparsers.add_parser(
        "export", help="Export offline OTLP/JSON and Langfuse batch telemetry files."
    )
    export_parser.add_argument("--input", type=Path, required=True, help="Input summary JSON path.")
    export_parser.add_argument(
        "--source-kind",
        choices=("offline-eval", "first-study-aggregate"),
        required=True,
        help="Evidence source kind.",
    )
    export_parser.add_argument("--otel-out", type=Path, required=True, help="Output OTLP/JSON file path.")
    export_parser.add_argument(
        "--langfuse-out", type=Path, required=True, help="Output Langfuse batch JSON file path."
    )
    export_parser.add_argument(
        "--deterministic-timestamp",
        default=DEFAULT_TIMESTAMP,
        help="ISO-8601 UTC base timestamp for deterministic telemetry spans and events.",
    )

    verify_parser = subparsers.add_parser(
        "verify", help="Verify exported OTLP/JSON and Langfuse batch telemetry files."
    )
    verify_parser.add_argument("--otel", type=Path, required=True, help="OTLP/JSON file path.")
    verify_parser.add_argument("--langfuse", type=Path, required=True, help="Langfuse batch JSON file path.")
    return parser


def main(arguments: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(arguments)
    try:
        if args.command == "export":
            result = export_files(
                args.input,
                args.source_kind,
                args.otel_out,
                args.langfuse_out,
                deterministic_timestamp=args.deterministic_timestamp,
            )
        else:
            result = verify(args.otel, args.langfuse)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (OSError, ValueError) as error:
        print(f"Telemetry export error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
