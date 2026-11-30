import copy
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import re
import secrets
import shutil
import unittest

from src.contracts import validate
from src.eda_report import scan_public_text
from src.measurement import billed_unavailable
from src.protection import digest
from src.telemetry_export import (
    SCHEMA_NAME,
    export_payloads,
    main,
    otlp_attributes_to_dict,
    verify,
    verify_langfuse,
    verify_otel,
    verify_payloads,
)


ROOT = Path(__file__).resolve().parents[1]
PRELIMINARY_SUMMARY = ROOT / "data/experiment/preliminary-comparison-summary.json"
UUID_RE = re.compile(r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b", re.IGNORECASE)


def make_synthetic_offline_eval_summary() -> dict:
    return {
        "schema_version": 1,
        "record_type": "offline_comparative_eval_summary",
        "run_id": "offline-eval-synthetic-fixture-0001",
        "input_kind": "synthetic_fixture",
        "labels": {
            "measured": False,
            "synthetic": True,
            "projected": False,
        },
        "measured_billed": billed_unavailable(),
        "judge": {
            "kind": "unavailable",
            "status": "not_run",
            "score": None,
        },
        "model_calls": 0,
        "conditions": [
            {
                "name": "none",
                "protection_passed": True,
                "measured_local": {
                    "kind": "measured",
                    "tokenizer": "o200k_base",
                    "before": {
                        "message_content_utf8_bytes": 4000,
                        "message_content_tokens": 1000,
                        "candidate_utf8_bytes": 2400,
                        "candidate_tokens_separately": 600,
                    },
                    "after": {
                        "message_content_utf8_bytes": 4000,
                        "message_content_tokens": 1000,
                        "candidate_utf8_bytes": 2400,
                        "candidate_tokens_separately": 600,
                    },
                },
                "reductions": {
                    "kind": "calculated",
                    "source": "measured_local.before_minus_after",
                    "saved": {
                        "message_content_utf8_bytes": 0,
                        "message_content_tokens": 0,
                        "candidate_utf8_bytes": 0,
                        "candidate_tokens_separately": 0,
                    },
                    "saved_percent": {
                        "message_content_utf8_bytes": 0.0,
                        "message_content_tokens": 0.0,
                        "candidate_utf8_bytes": 0.0,
                        "candidate_tokens_separately": 0.0,
                    },
                },
                "simulated_cache_analysis": {
                    "kind": "analytical_formula",
                    "prefix_preserved": True,
                    "shared_prefix_tokens": 400,
                    "prefix_invalidated_count": 0,
                },
                "requests": [
                    {
                        "request_id": "syn-req-0001",
                        "task": "synthetic-log-task-a",
                        "protection_passed": True,
                        "prefix_preserved": True,
                        "source_sha256": "a" * 64,
                        "measured_local": {
                            "before": {"message_content_tokens": 500, "message_content_utf8_bytes": 2000},
                            "after": {"message_content_tokens": 500, "message_content_utf8_bytes": 2000},
                        },
                        "reductions": {"saved": {"message_content_tokens": 0}, "saved_percent": {"message_content_tokens": 0.0}},
                    },
                    {
                        "request_id": "syn-req-0002",
                        "task": "synthetic-log-task-b",
                        "protection_passed": True,
                        "prefix_preserved": True,
                        "source_sha256": "b" * 64,
                        "measured_local": {
                            "before": {"message_content_tokens": 500, "message_content_utf8_bytes": 2000},
                            "after": {"message_content_tokens": 500, "message_content_utf8_bytes": 2000},
                        },
                        "reductions": {"saved": {"message_content_tokens": 0}, "saved_percent": {"message_content_tokens": 0.0}},
                    },
                ],
            },
            {
                "name": "caveman",
                "protection_passed": True,
                "measured_local": {
                    "kind": "measured",
                    "tokenizer": "o200k_base",
                    "before": {
                        "message_content_utf8_bytes": 4000,
                        "message_content_tokens": 1000,
                        "candidate_utf8_bytes": 2400,
                        "candidate_tokens_separately": 600,
                    },
                    "after": {
                        "message_content_utf8_bytes": 2880,
                        "message_content_tokens": 720,
                        "candidate_utf8_bytes": 1280,
                        "candidate_tokens_separately": 320,
                    },
                },
                "reductions": {
                    "kind": "calculated",
                    "source": "measured_local.before_minus_after",
                    "saved": {
                        "message_content_utf8_bytes": 1120,
                        "message_content_tokens": 280,
                        "candidate_utf8_bytes": 1120,
                        "candidate_tokens_separately": 280,
                    },
                    "saved_percent": {
                        "message_content_utf8_bytes": 28.0,
                        "message_content_tokens": 28.0,
                        "candidate_utf8_bytes": 46.666667,
                        "candidate_tokens_separately": 46.666667,
                    },
                },
                "simulated_cache_analysis": {
                    "kind": "analytical_formula",
                    "prefix_preserved": False,
                    "shared_prefix_tokens": 210,
                    "prefix_invalidated_count": 1,
                    "break_even_turns": 4.5,
                },
                "requests": [
                    {
                        "request_id": "syn-req-0001",
                        "task": "synthetic-log-task-a",
                        "protection_passed": True,
                        "prefix_preserved": True,
                        "source_sha256": "a" * 64,
                        "measured_local": {
                            "before": {"message_content_tokens": 500, "message_content_utf8_bytes": 2000},
                            "after": {"message_content_tokens": 370, "message_content_utf8_bytes": 1480},
                        },
                        "reductions": {"saved": {"message_content_tokens": 130}, "saved_percent": {"message_content_tokens": 26.0}},
                    },
                    {
                        "request_id": "syn-req-0002",
                        "task": "synthetic-log-task-b",
                        "protection_passed": True,
                        "prefix_preserved": False,
                        "source_sha256": "b" * 64,
                        "measured_local": {
                            "before": {"message_content_tokens": 500, "message_content_utf8_bytes": 2000},
                            "after": {"message_content_tokens": 350, "message_content_utf8_bytes": 1400},
                        },
                        "reductions": {"saved": {"message_content_tokens": 150}, "saved_percent": {"message_content_tokens": 30.0}},
                    },
                ],
            },
            {
                "name": "ast_prune",
                "protection_passed": True,
                "measured_local": {
                    "kind": "measured",
                    "tokenizer": "o200k_base",
                    "before": {
                        "message_content_utf8_bytes": 4000,
                        "message_content_tokens": 1000,
                        "candidate_utf8_bytes": 2400,
                        "candidate_tokens_separately": 600,
                    },
                    "after": {
                        "message_content_utf8_bytes": 3320,
                        "message_content_tokens": 830,
                        "candidate_utf8_bytes": 1720,
                        "candidate_tokens_separately": 430,
                    },
                },
                "reductions": {
                    "kind": "calculated",
                    "source": "measured_local.before_minus_after",
                    "saved": {
                        "message_content_utf8_bytes": 680,
                        "message_content_tokens": 170,
                        "candidate_utf8_bytes": 680,
                        "candidate_tokens_separately": 170,
                    },
                    "saved_percent": {
                        "message_content_utf8_bytes": 17.0,
                        "message_content_tokens": 17.0,
                        "candidate_utf8_bytes": 28.333333,
                        "candidate_tokens_separately": 28.333333,
                    },
                },
                "simulated_cache_analysis": {
                    "kind": "analytical_formula",
                    "prefix_preserved": True,
                    "shared_prefix_tokens": 400,
                    "prefix_invalidated_count": 0,
                    "break_even_turns": 1.0,
                },
                "requests": [
                    {
                        "request_id": "syn-req-0001",
                        "task": "synthetic-log-task-a",
                        "protection_passed": True,
                        "prefix_preserved": True,
                        "source_sha256": "a" * 64,
                        "measured_local": {
                            "before": {"message_content_tokens": 500, "message_content_utf8_bytes": 2000},
                            "after": {"message_content_tokens": 415, "message_content_utf8_bytes": 1660},
                        },
                        "reductions": {"saved": {"message_content_tokens": 85}, "saved_percent": {"message_content_tokens": 17.0}},
                    },
                    {
                        "request_id": "syn-req-0002",
                        "task": "synthetic-log-task-b",
                        "protection_passed": True,
                        "prefix_preserved": True,
                        "source_sha256": "b" * 64,
                        "measured_local": {
                            "before": {"message_content_tokens": 500, "message_content_utf8_bytes": 2000},
                            "after": {"message_content_tokens": 415, "message_content_utf8_bytes": 1660},
                        },
                        "reductions": {"saved": {"message_content_tokens": 85}, "saved_percent": {"message_content_tokens": 17.0}},
                    },
                ],
            },
        ],
    }


class TelemetryExportTests(unittest.TestCase):
    def setUp(self):
        self.cache_root = ROOT / ".cache"
        self.cache_existed = self.cache_root.exists()
        self.workdir = self.cache_root / f"telemetry-export-test-{secrets.token_hex(8)}"
        self.workdir.mkdir(parents=True, exist_ok=False)
        self.addCleanup(self._cleanup_workdir)

    def _cleanup_workdir(self):
        shutil.rmtree(self.workdir, ignore_errors=True)
        if not self.cache_existed and self.cache_root.exists():
            try:
                self.cache_root.rmdir()
            except OSError:
                pass

    def _run_cli(self, args: list[str]) -> tuple[int, str, str]:
        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()
        with redirect_stdout(stdout_buf), redirect_stderr(stderr_buf):
            code = main(args)
        return code, stdout_buf.getvalue(), stderr_buf.getvalue()

    def test_first_study_aggregate_export_verify_and_determinism(self):
        original_sha = digest(PRELIMINARY_SUMMARY.read_bytes())
        otel_out_1 = self.workdir / "first-study-1.otel.json"
        lf_out_1 = self.workdir / "first-study-1.langfuse.json"
        otel_out_2 = self.workdir / "first-study-2.otel.json"
        lf_out_2 = self.workdir / "first-study-2.langfuse.json"

        code, out, err = self._run_cli([
            "export",
            "--input", str(PRELIMINARY_SUMMARY),
            "--source-kind", "first-study-aggregate",
            "--otel-out", str(otel_out_1),
            "--langfuse-out", str(lf_out_1),
            "--deterministic-timestamp", "2026-09-17T00:00:00Z",
        ])
        self.assertEqual(code, 0, err)
        self.assertEqual(digest(PRELIMINARY_SUMMARY.read_bytes()), original_sha)
        export_summary = json.loads(out)
        self.assertEqual(export_summary["status"], "exported")
        self.assertEqual(export_summary["source_kind"], "first-study-aggregate")
        self.assertEqual(export_summary["evidence_kind"], "measured_first_study_aggregate")
        self.assertTrue(export_summary["measured_billed"])
        self.assertFalse(export_summary["invoice_reconciled"])
        self.assertFalse(export_summary["contains_raw_prompts"])

        code_v, out_v, err_v = self._run_cli([
            "verify",
            "--otel", str(otel_out_1),
            "--langfuse", str(lf_out_1),
        ])
        self.assertEqual(code_v, 0, err_v)
        self.assertEqual(json.loads(out_v)["status"], "verified")

        otel_text = otel_out_1.read_text(encoding="utf-8")
        lf_text = lf_out_1.read_text(encoding="utf-8")
        scan_public_text(otel_text, "first_study_otel")
        scan_public_text(lf_text, "first_study_langfuse")
        self.assertIsNone(UUID_RE.search(otel_text))
        self.assertIsNone(UUID_RE.search(lf_text))

        otel = json.loads(otel_text)
        lf = json.loads(lf_text)
        validate(otel, SCHEMA_NAME)
        validate(lf, SCHEMA_NAME)

        res_attrs = otlp_attributes_to_dict(
            otel["resourceSpans"][0]["resource"]["attributes"], context="resource"
        )
        self.assertEqual(res_attrs["service.name"], "prompt-compression-billing-bench")
        self.assertEqual(res_attrs["bench.evidence.kind"], "measured_first_study_aggregate")
        self.assertIs(res_attrs["bench.billing.measured"], True)
        self.assertIs(res_attrs["bench.cost.invoice_reconciled"], False)

        spans = otel["resourceSpans"][0]["scopeSpans"][0]["spans"]
        self.assertEqual(len(spans), 5)
        root_span = spans[0]
        self.assertNotIn("parentSpanId", root_span)
        self.assertRegex(root_span["traceId"], r"^[0-9a-f]{32}$")
        self.assertRegex(root_span["spanId"], r"^[0-9a-f]{16}$")

        expected_conditions = {
            "none": {
                "input": 3530471, "cache": 2276224, "output": 127599,
                "cost": 5.61866, "passes": 11, "changed_conds": 0, "changed_spans": 0,
            },
            "squeez": {
                "input": 4913043, "cache": 3543168, "output": 156847,
                "cost": 6.663187, "passes": 10, "changed_conds": 1, "changed_spans": 2,
            },
            "Headroom": {
                "input": 2392382, "cache": 1117568, "output": 126377,
                "cost": 5.3620835, "passes": 9, "changed_conds": 4, "changed_spans": 53,
            },
            "LLMLingua-2": {
                "input": 3674861, "cache": 2769536, "output": 115584,
                "cost": 4.689458, "passes": 10, "changed_conds": 18, "changed_spans": 154,
            },
        }
        cond_spans_by_name = {}
        for span in spans[1:]:
            self.assertEqual(span["traceId"], root_span["traceId"])
            self.assertEqual(span["parentSpanId"], root_span["spanId"])
            attrs = otlp_attributes_to_dict(span["attributes"], context=span["name"])
            cond_spans_by_name[attrs["bench.condition"]] = attrs

        self.assertEqual(set(cond_spans_by_name), set(expected_conditions))
        for cond, expected in expected_conditions.items():
            with self.subTest(condition=cond):
                attrs = cond_spans_by_name[cond]
                self.assertEqual(attrs["gen_ai.usage.input_tokens"], expected["input"])
                self.assertEqual(attrs["gen_ai.usage.cache_read.input_tokens"], expected["cache"])
                self.assertEqual(attrs["gen_ai.usage.output_tokens"], expected["output"])
                self.assertAlmostEqual(attrs["bench.calculated_cost_usd"], expected["cost"], places=7)
                self.assertIs(attrs["bench.cost.invoice_reconciled"], False)
                self.assertEqual(attrs["bench.sample.tasks"], 26)
                self.assertEqual(attrs["bench.sample.repetitions"], 1)
                self.assertEqual(attrs["bench.evidence.kind"], "measured_first_study_aggregate")
                self.assertEqual(attrs["bench.grader.passes"], expected["passes"])
                self.assertEqual(attrs["bench.changed_conditions"], expected["changed_conds"])
                self.assertEqual(attrs["bench.changed_spans"], expected["changed_spans"])

        self.assertEqual(lf["schema_version"], 1)
        self.assertEqual(lf["export_format"], "langfuse_batch_v1")
        self.assertEqual(lf["metadata"], {
            "source_kind": "first-study-aggregate",
            "measured_billed": True,
            "invoice_reconciled": False,
            "synthetic": False,
            "contains_raw_prompts": False,
        })
        generations = {
            event["body"]["metadata"]["bench.condition"]: event["body"]
            for event in lf["batch"]
            if event["type"] == "generation-create"
        }
        self.assertEqual(set(generations), set(expected_conditions))
        for cond, expected in expected_conditions.items():
            self.assertEqual(generations[cond]["usageDetails"], {
                "input": expected["input"],
                "cache_read_input_tokens": expected["cache"],
                "output": expected["output"],
            })
            self.assertAlmostEqual(
                generations[cond]["costDetails"]["calculated_usd"], expected["cost"], places=7
            )

        code_2, _out_2, err_2 = self._run_cli([
            "export",
            "--input", str(PRELIMINARY_SUMMARY),
            "--source-kind", "first-study-aggregate",
            "--otel-out", str(otel_out_2),
            "--langfuse-out", str(lf_out_2),
            "--deterministic-timestamp", "2026-09-17T00:00:00Z",
        ])
        self.assertEqual(code_2, 0, err_2)
        self.assertEqual(otel_out_1.read_text(encoding="utf-8"), otel_out_2.read_text(encoding="utf-8"))
        self.assertEqual(lf_out_1.read_text(encoding="utf-8"), lf_out_2.read_text(encoding="utf-8"))

    def test_offline_eval_export_verify_no_fake_cost_and_scores(self):
        summary = make_synthetic_offline_eval_summary()
        input_path = self.workdir / "offline-summary.json"
        input_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
        otel_out = self.workdir / "offline.otel.json"
        lf_out = self.workdir / "offline.langfuse.json"

        code, out, err = self._run_cli([
            "export",
            "--input", str(input_path),
            "--source-kind", "offline-eval",
            "--otel-out", str(otel_out),
            "--langfuse-out", str(lf_out),
            "--deterministic-timestamp", "2026-09-17T00:00:00Z",
        ])
        self.assertEqual(code, 0, err)
        exported = json.loads(out)
        self.assertEqual(exported["source_kind"], "offline-eval")
        self.assertEqual(exported["evidence_kind"], "synthetic_offline_local")
        self.assertFalse(exported["measured_billed"])
        self.assertFalse(exported["invoice_reconciled"])
        self.assertTrue(exported["synthetic"])

        verified = verify(otel_out, lf_out)
        self.assertEqual(verified["status"], "verified")
        self.assertEqual(verified["otel_spans"], 10)  # 1 root + 3 conditions + 6 requests

        otel_text = otel_out.read_text(encoding="utf-8")
        lf_text = lf_out.read_text(encoding="utf-8")
        scan_public_text(otel_text, "offline_otel")
        scan_public_text(lf_text, "offline_langfuse")
        self.assertIsNone(UUID_RE.search(otel_text))
        self.assertIsNone(UUID_RE.search(lf_text))
        self.assertNotIn("gen_ai.usage.", otel_text)
        self.assertNotIn("calculated_cost_usd", otel_text)
        self.assertNotIn("costDetails", lf_text)
        self.assertNotIn("generation-create", lf_text)

        otel = json.loads(otel_text)
        lf = json.loads(lf_text)
        res_attrs = otlp_attributes_to_dict(
            otel["resourceSpans"][0]["resource"]["attributes"], context="resource"
        )
        self.assertEqual(res_attrs["bench.evidence.kind"], "synthetic_offline_local")
        self.assertIs(res_attrs["bench.billing.measured"], False)
        self.assertIs(res_attrs["bench.cost.invoice_reconciled"], False)
        self.assertEqual(res_attrs["bench.model_calls"], 0)

        spans = otel["resourceSpans"][0]["scopeSpans"][0]["spans"]
        root_id = spans[0]["spanId"]
        condition_spans = {
            otlp_attributes_to_dict(s["attributes"], context=s["name"])["bench.condition"]: s
            for s in spans[1:]
            if s["parentSpanId"] == root_id
        }
        self.assertEqual(set(condition_spans), {"none", "caveman", "ast_prune"})
        for cond_name, cond_span in condition_spans.items():
            cond_attrs = otlp_attributes_to_dict(cond_span["attributes"], context=cond_name)
            self.assertIs(cond_attrs["bench.billing.measured"], False)
            self.assertIs(cond_attrs["bench.cost.invoice_reconciled"], False)
            self.assertEqual(cond_attrs["bench.model_calls"], 0)
            self.assertEqual(
                cond_attrs["bench.cache_analysis.kind"],
                "analytical_formula_not_measured_billing",
            )
            req_children = [s for s in spans if s.get("parentSpanId") == cond_span["spanId"]]
            self.assertEqual(len(req_children), 2)

        self.assertEqual(lf["metadata"], {
            "source_kind": "offline-eval",
            "measured_billed": False,
            "invoice_reconciled": False,
            "synthetic": True,
            "contains_raw_prompts": False,
        })
        scores_by_cond: dict[str, dict[str, object]] = {}
        for event in lf["batch"]:
            self.assertRegex(event["id"], r"^lf-[0-9a-f]{24}$")
            if event["type"] == "score-create":
                cond = event["body"]["metadata"]["bench.condition"]
                scores_by_cond.setdefault(cond, {})[event["body"]["name"]] = event["body"]["value"]

        self.assertEqual(scores_by_cond["none"], {
            "local_token_reduction_percent": 0.0,
            "prefix_preserved": 1,
            "protection_passed": 1,
        })
        self.assertEqual(scores_by_cond["caveman"], {
            "local_token_reduction_percent": 28.0,
            "prefix_preserved": 0,
            "protection_passed": 1,
        })
        self.assertEqual(scores_by_cond["ast_prune"], {
            "local_token_reduction_percent": 17.0,
            "prefix_preserved": 1,
            "protection_passed": 1,
        })

        otel_2, lf_2 = export_payloads(summary, "offline-eval", deterministic_timestamp="2026-09-17T00:00:00Z")
        self.assertEqual(otel, otel_2)
        self.assertEqual(lf, lf_2)

    def test_offline_eval_accepts_offline_eval_summary_schema_shape(self):
        summary = make_synthetic_offline_eval_summary()
        summary["record_type"] = "offline_eval_summary"
        summary.pop("run_id")
        summary["dataset"] = "offline-eval-synthetic-v1"
        summary["manifest_sha256"] = "c" * 64
        summary["measured_billed"]["invoice_reconciled"] = False
        for cond in summary["conditions"]:
            cond["condition"] = cond.pop("name")
            cond["simulated_cache_analysis"]["turn1_prefix_tokens"] = 400
            cond["simulated_cache_analysis"]["lcp_tokens_before"] = 400
            cond["simulated_cache_analysis"]["lcp_tokens_after"] = (
                400 if cond["simulated_cache_analysis"]["prefix_preserved"] else 210
            )
            cond["simulated_cache_analysis"]["lcp_lost_tokens"] = (
                0 if cond["simulated_cache_analysis"]["prefix_preserved"] else 190
            )

        otel, lf = export_payloads(summary, "offline-eval", deterministic_timestamp="2026-09-17T00:00:00Z")
        verified = verify_payloads(otel, lf)
        self.assertEqual(verified["status"], "verified")
        self.assertEqual(verified["source_kind"], "offline-eval")
        self.assertFalse(verified["measured_billed"])
        self.assertFalse(verified["invoice_reconciled"])
        self.assertTrue(verified["synthetic"])

        spans = otel["resourceSpans"][0]["scopeSpans"][0]["spans"]
        root_attrs = otlp_attributes_to_dict(spans[0]["attributes"], context="root")
        self.assertEqual(root_attrs["bench.run_id"], "offline-eval-synthetic-v1-" + "c" * 12)
        caveman_span = next(s for s in spans if s["name"] == "condition.caveman")
        caveman_attrs = otlp_attributes_to_dict(caveman_span["attributes"], context="caveman")
        self.assertEqual(caveman_attrs["bench.cache_analysis.analytical.lcp_lost_tokens"], 190)
        self.assertIs(caveman_attrs["bench.cache_analysis.prefix_preserved"], False)

    def test_verify_rejects_raw_prompts_private_paths_and_work_environment_terms(self):
        base_otel, base_lf = export_payloads(
            make_synthetic_offline_eval_summary(),
            "offline-eval",
            deterministic_timestamp="2026-09-17T00:00:00Z",
        )
        verify_payloads(base_otel, base_lf)

        # Raw prompt / response attributes in OTLP
        for bad_key in ("gen_ai.prompt", "gen_ai.completion", "raw_prompt", "messages", "request_body"):
            mutated = copy.deepcopy(base_otel)
            mutated["resourceSpans"][0]["scopeSpans"][0]["spans"][1]["attributes"].append({
                "key": bad_key,
                "value": {"stringValue": "synthetic secret text"},
            })
            with self.subTest(otel_key=bad_key), self.assertRaisesRegex(ValueError, "forbidden prompt/response"):
                verify_payloads(mutated, base_lf)

        # Raw prompt / response fields in Langfuse body and metadata
        for body_field in ("input", "output", "raw_prompt"):
            mutated_lf = copy.deepcopy(base_lf)
            mutated_lf["batch"][0]["body"][body_field] = "synthetic prompt body"
            with self.subTest(lf_body_field=body_field), self.assertRaises(ValueError):
                verify_payloads(base_otel, mutated_lf)

        mutated_lf_meta = copy.deepcopy(base_lf)
        mutated_lf_meta["batch"][0]["body"]["metadata"]["raw_prompt"] = "synthetic prompt"
        with self.assertRaisesRegex(ValueError, "forbidden prompt/response"):
            verify_payloads(base_otel, mutated_lf_meta)

        # Private paths, UUIDs, emails, endpoints, credentials
        private_leaks = (
            "/Users/synthetic/private/run.json",
            "/home/synthetic/workspace/log.txt",
            "_work/synthetic-cache/file.json",
            "local-imports/sample.json",
            "analyst@example.invalid",
            "12345678-1234-1234-1234-123456789abc",
            "https://synthetic.openai.azure.com/v1",
            "api_key=synthetic-secret",
        )
        for leak in private_leaks:
            mutated_otel = copy.deepcopy(base_otel)
            mutated_otel["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["attributes"].append({
                "key": "bench.note",
                "value": {"stringValue": leak},
            })
            with self.subTest(otel_leak=leak), self.assertRaisesRegex(ValueError, "private path or identifier"):
                verify_payloads(mutated_otel, base_lf)

            mutated_lf = copy.deepcopy(base_lf)
            mutated_lf["batch"][0]["body"]["metadata"]["bench.note"] = leak
            with self.subTest(lf_leak=leak), self.assertRaisesRegex(ValueError, "private path or identifier"):
                verify_payloads(base_otel, mutated_lf)

        # Forbidden work-environment terms
        for term in ("NAS", "Azure", "Foundry", "VM", "Harbor", "terminus-2"):
            mutated_otel = copy.deepcopy(base_otel)
            mutated_otel["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["attributes"].append({
                "key": "bench.note",
                "value": {"stringValue": f"ran on {term}"},
            })
            with self.subTest(otel_env=term), self.assertRaisesRegex(ValueError, "work environment name"):
                verify_payloads(mutated_otel, base_lf)

            mutated_lf = copy.deepcopy(base_lf)
            mutated_lf["batch"][0]["body"]["tags"].append(f"env:{term}")
            with self.subTest(lf_env=term), self.assertRaisesRegex(ValueError, "work environment name"):
                verify_payloads(base_otel, mutated_lf)

    def test_verify_rejects_billing_and_evidence_mismatches(self):
        syn_otel, syn_lf = export_payloads(
            make_synthetic_offline_eval_summary(),
            "offline-eval",
            deterministic_timestamp="2026-09-17T00:00:00Z",
        )
        first_summary = json.loads(PRELIMINARY_SUMMARY.read_bytes())
        fs_otel, fs_lf = export_payloads(
            first_summary,
            "first-study-aggregate",
            deterministic_timestamp="2026-09-17T00:00:00Z",
        )

        # 1. Synthetic OTLP claiming bench.billing.measured=true
        bad_syn_otel = copy.deepcopy(syn_otel)
        for attr in bad_syn_otel["resourceSpans"][0]["resource"]["attributes"]:
            if attr["key"] == "bench.billing.measured":
                attr["value"] = {"boolValue": True}
        with self.assertRaises(ValueError):
            verify_otel(bad_syn_otel)

        # 2. Synthetic Langfuse claiming measured_billed=true
        bad_syn_lf = copy.deepcopy(syn_lf)
        bad_syn_lf["metadata"]["measured_billed"] = True
        with self.assertRaises(ValueError):
            verify_langfuse(bad_syn_lf)

        # 3. Synthetic OTLP injecting fake $0 billed cost or gen_ai.usage.*
        for fake_attr in (
            {"key": "bench.calculated_cost_usd", "value": {"doubleValue": 0.0}},
            {"key": "gen_ai.usage.input_tokens", "value": {"intValue": "0"}},
        ):
            bad_cost_otel = copy.deepcopy(syn_otel)
            bad_cost_otel["resourceSpans"][0]["scopeSpans"][0]["spans"][1]["attributes"].append(fake_attr)
            with self.subTest(fake_attr=fake_attr["key"]), self.assertRaisesRegex(ValueError, "billed usage/cost"):
                verify_otel(bad_cost_otel)

        # 4. Synthetic input with fake cost_usd=0 or model_calls=1 rejected at export time
        bad_input_cost = make_synthetic_offline_eval_summary()
        bad_input_cost["measured_billed"]["cost_usd"] = 0.0
        with self.assertRaisesRegex(ValueError, "cost_usd"):
            export_payloads(bad_input_cost, "offline-eval")

        bad_input_calls = make_synthetic_offline_eval_summary()
        bad_input_calls["model_calls"] = 1
        with self.assertRaisesRegex(ValueError, "model_calls"):
            export_payloads(bad_input_calls, "offline-eval")

        # 5. First-study claiming invoice_reconciled=true rejected
        bad_fs_input = copy.deepcopy(first_summary)
        bad_fs_input["calculated_cost"]["invoice_reconciled"] = True
        with self.assertRaisesRegex(ValueError, "invoice_reconciled"):
            export_payloads(bad_fs_input, "first-study-aggregate")

        bad_fs_otel = copy.deepcopy(fs_otel)
        for attr in bad_fs_otel["resourceSpans"][0]["resource"]["attributes"]:
            if attr["key"] == "bench.cost.invoice_reconciled":
                attr["value"] = {"boolValue": True}
        with self.assertRaises(ValueError):
            verify_otel(bad_fs_otel)

        bad_fs_lf = copy.deepcopy(fs_lf)
        bad_fs_lf["metadata"]["invoice_reconciled"] = True
        with self.assertRaises(ValueError):
            verify_langfuse(bad_fs_lf)

        # 6. Cross-file mismatch (first-study OTLP paired with offline-eval Langfuse) & swapped files
        with self.assertRaisesRegex(ValueError, "Evidence kind mismatch"):
            verify_payloads(fs_otel, syn_lf)
        with self.assertRaises(ValueError):
            verify_payloads(fs_lf, fs_otel)

    def test_hex_ids_timestamps_and_cli_failure_exit_code(self):
        syn_otel, syn_lf = export_payloads(
            make_synthetic_offline_eval_summary(),
            "offline-eval",
            deterministic_timestamp="2026-09-17T00:00:00Z",
        )

        # Invalid traceId (uppercase, wrong length, all-zeros)
        for bad_tid in ("A" * 32, "a" * 31, "0" * 32):
            mutated = copy.deepcopy(syn_otel)
            mutated["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["traceId"] = bad_tid
            with self.subTest(bad_tid=bad_tid), self.assertRaises(ValueError):
                verify_otel(mutated)

        # Broken parentSpanId reference
        broken_parent = copy.deepcopy(syn_otel)
        broken_parent["resourceSpans"][0]["scopeSpans"][0]["spans"][1]["parentSpanId"] = "f" * 16
        with self.assertRaisesRegex(ValueError, "parentSpanId"):
            verify_otel(broken_parent)

        # Negative span duration
        bad_time = copy.deepcopy(syn_otel)
        span0 = bad_time["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
        span0["endTimeUnixNano"] = str(int(span0["startTimeUnixNano"]) - 1)
        with self.assertRaisesRegex(ValueError, "precedes"):
            verify_otel(bad_time)

        # Invalid Langfuse event ID format (non lf- prefix)
        bad_lf_id = copy.deepcopy(syn_lf)
        bad_lf_id["batch"][0]["id"] = "a" * 24
        with self.assertRaises(ValueError):
            verify_langfuse(bad_lf_id)

        # CLI verify fails with exit code 2 when file contains a private path
        otel_path = self.workdir / "tampered.otel.json"
        lf_path = self.workdir / "clean.langfuse.json"
        tampered = copy.deepcopy(syn_otel)
        tampered["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["attributes"].append({
            "key": "bench.note",
            "value": {"stringValue": "/Users/synthetic/private"},
        })
        otel_path.write_text(json.dumps(tampered), encoding="utf-8")
        lf_path.write_text(json.dumps(syn_lf), encoding="utf-8")

        code, _out, err = self._run_cli([
            "verify", "--otel", str(otel_path), "--langfuse", str(lf_path),
        ])
        self.assertEqual(code, 2)
        self.assertIn("Telemetry export error", err)


if __name__ == "__main__":
    unittest.main()
