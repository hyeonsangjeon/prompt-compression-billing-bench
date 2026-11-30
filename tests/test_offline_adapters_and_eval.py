import ast
from contextlib import redirect_stderr, redirect_stdout
import copy
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from src.compressors import (
    AstPruningCompressor,
    CavemanProtocolCompressor,
    CompressorError,
    NoOpCompressor,
    check_compressor_artifacts,
    make_compressor,
)
from src.contracts import validate
from src.eda_report import scan_public_text
from src.measurement import billed_unavailable
from src.offline_eval import main as offline_eval_main, run_eval, verify_eval
from src.pipeline import ObservationPipeline
from src.protection import FrozenRequestGuard, ProtectionViolation, digest


ROOT = Path(__file__).resolve().parents[1]
FIXTURES_DIR = ROOT / "fixtures/offline-eval"


def _make_temp_dir(test_case: unittest.TestCase, prefix: str) -> Path:
    cache_root = ROOT / ".cache"
    cache_root.mkdir(exist_ok=True)
    temporary = tempfile.TemporaryDirectory(dir=cache_root, prefix=prefix)
    test_case.addCleanup(temporary.cleanup)
    return Path(temporary.name)


class CavemanProtocolCompressorTests(unittest.TestCase):
    def test_determinism_log_collapse_filler_stripping_and_audit(self):
        sample = (
            "[2026-03-10T08:15:01Z] INFO: Please note that we are currently basically checking the build_worker_pool.\n"
            "[2026-03-10T08:15:02Z] INFO: Compiling unit link_stage_v2 for src/service/builder.py\n"
            "[2026-03-10T08:15:03Z] INFO: Compiling unit link_stage_v2 for src/service/builder.py\n"
            "[2026-03-10T08:15:04Z] INFO: Compiling unit link_stage_v2 for src/service/builder.py\n"
            "[2026-03-10T08:15:05Z] ERROR: ERR_LINK_502 failed at src/service/builder.py:142 (exit=1)\n"
        )
        compressor = CavemanProtocolCompressor()
        first = compressor.compress(sample)
        second = compressor.compress(sample)
        compressor.close()

        self.assertEqual(first.text, second.text)
        self.assertEqual(first.tool_reported, second.tool_reported)
        self.assertEqual(first.audit, second.audit)

        self.assertIn(
            "INFO: Compiling unit link_stage_v2 for src/service/builder.py (x3)",
            first.text,
        )
        self.assertNotIn("2026-03-10T08:15:02Z", first.text)
        self.assertNotIn("Please note that", first.text)
        self.assertNotIn("basically", first.text)

        report = first.tool_reported
        self.assertEqual(report["kind"], "adapter_observation")
        self.assertEqual(report["status"], "recorded")
        self.assertTrue(report["not_provider_usage"])
        self.assertEqual(report["mode"], "telegraphic_log_v1")
        self.assertEqual(report["collapsed_lines"], 2)
        self.assertGreater(report["stripped_filler_count"], 0)
        self.assertEqual(report["stripped_timestamp_count"], 5)
        self.assertIn("collapse_repeats", report["rules_applied"])
        self.assertIn("strip_filler_words", report["rules_applied"])
        self.assertIn("strip_repeated_timestamps", report["rules_applied"])

        self.assertEqual(first.telemetry["serialization_wait_seconds"], 0.0)
        self.assertGreaterEqual(first.telemetry["adapter_execution_seconds"], 0.0)
        self.assertIsNone(first.telemetry["worker_inference_seconds"])
        self.assertEqual(first.audit["source"]["utf8_bytes"], len(sample.encode("utf-8")))
        self.assertEqual(first.audit["output"]["utf8_bytes"], len(first.text.encode("utf-8")))

    def test_preserves_identifiers_paths_error_codes_numbers_and_code_syntax(self):
        sample = (
            "WARN: It appears that `the_inline_var` in src/the/really_fast.py:42 "
            "returned ERR_TIMEOUT_408 after 312ms (checksum=0x9f12, status=\"Please keep the text\").\n"
            "def validate_the_cache(a: int, b: int) -> bool:\n"
            "    return a == b and a > 0\n"
        )
        result = CavemanProtocolCompressor().compress(sample)
        for token in (
            "`the_inline_var`",
            "src/the/really_fast.py:42",
            "ERR_TIMEOUT_408",
            "312ms",
            "checksum=0x9f12",
            'status="Please keep the text"',
            "def validate_the_cache(a: int, b: int) -> bool:",
            "    return a == b and a > 0",
        ):
            self.assertIn(token, result.text)
        self.assertNotIn("It appears that", result.text)

    def test_single_timestamp_is_not_treated_as_repeated(self):
        sample = "[2026-03-10T08:15:01Z] ERROR: ERR_SINGLE_500\n"
        result = CavemanProtocolCompressor().compress(sample)
        self.assertIn("[2026-03-10T08:15:01Z]", result.text)
        self.assertEqual(result.tool_reported["stripped_timestamp_count"], 0)

    def test_never_hides_expansion(self):
        sample = "x\nx\n"
        result = CavemanProtocolCompressor().compress(sample)
        self.assertEqual(result.text, "x (x2)\n")
        self.assertGreater(len(result.text.encode("utf-8")), len(sample.encode("utf-8")))
        self.assertEqual(result.tool_reported["collapsed_lines"], 1)

    def test_factory_artifact_check_and_invalid_options(self):
        config = {
            "name": "caveman",
            "tools": {
                "caveman": {
                    "version": "stdlib-1.0.0",
                    "options": {
                        "mode": "telegraphic_log_v1",
                        "collapse_repeats": True,
                        "strip_filler_words": True,
                        "strip_repeated_timestamps": True,
                    },
                }
            },
        }
        check_compressor_artifacts(config, "caveman")
        compressor = make_compressor(config, None)
        self.assertIsInstance(compressor, CavemanProtocolCompressor)
        self.assertEqual(compressor.metadata["name"], "caveman")

        for bad_options in (
            {"mode": "unknown_mode"},
            {"collapse_repeats": "yes"},
            {"extra_flag": True},
        ):
            with self.subTest(bad_options=bad_options), self.assertRaises(CompressorError):
                CavemanProtocolCompressor({"options": bad_options})


class AstPruningCompressorTests(unittest.TestCase):
    PYTHON_SAMPLE = '''"""Module docstring that should be stripped."""

from dataclasses import dataclass
from typing import Sequence

# Top-level comment to strip.
LIMIT: int = 100


@dataclass(frozen=True)
class WorkerSpec:
    """Class docstring to strip."""

    name: str
    retries: int = 3

    def run_step(self, items: Sequence[int]) -> int:
        """Method docstring to strip."""
        assert self.retries > 0, "retries must be positive"
        if not items:
            raise ValueError("ERR_EMPTY_ITEMS")
        # Long helper computation to prune.
        total = 0
        for idx, value in enumerate(items, start=1):
            total += value * idx
        return total
'''

    def test_python_ast_pruning_determinism_and_preservation(self):
        compressor = AstPruningCompressor()
        first = compressor.compress(self.PYTHON_SAMPLE)
        second = compressor.compress(self.PYTHON_SAMPLE)
        compressor.close()

        self.assertEqual(first.text, second.text)
        self.assertEqual(first.tool_reported, second.tool_reported)
        self.assertEqual(first.audit, second.audit)

        # Output must remain syntactically valid Python
        ast.parse(first.text)

        # Docstrings, comments, and loop implementation stripped
        self.assertNotIn("Module docstring", first.text)
        self.assertNotIn("Class docstring", first.text)
        self.assertNotIn("Method docstring", first.text)
        self.assertNotIn("# Top-level comment", first.text)
        self.assertNotIn("# Long helper computation", first.text)
        self.assertNotIn("enumerate(items", first.text)

        # Imports, decorators, signatures, type annotations, raise/assert, ellipsis kept
        for expected in (
            "from dataclasses import dataclass",
            "from typing import Sequence",
            "@dataclass(frozen=True)",
            "class WorkerSpec:",
            "name: str",
            "def run_step(self, items: Sequence[int]) -> int:",
            "assert self.retries > 0",
            "raise ValueError('ERR_EMPTY_ITEMS')",
            "...",
        ):
            self.assertIn(expected, first.text)

        report = first.tool_reported
        self.assertEqual(report["kind"], "adapter_observation")
        self.assertEqual(report["status"], "recorded")
        self.assertTrue(report["not_provider_usage"])
        self.assertEqual(report["parse_status"], "parsed_python_ast")
        self.assertEqual(report["docstrings_stripped"], 3)
        self.assertEqual(report["functions_pruned"], 1)
        self.assertEqual(report["preserved_imports"], 2)
        self.assertEqual(report["preserved_raises"], 1)
        self.assertEqual(report["preserved_asserts"], 1)

    def test_strip_comments_docstrings_mode_preserves_bodies(self):
        compressor = AstPruningCompressor(
            {"options": {"mode": "strip_comments_docstrings"}}
        )
        result = compressor.compress(self.PYTHON_SAMPLE)
        ast.parse(result.text)
        self.assertNotIn("Module docstring", result.text)
        self.assertNotIn("# Long helper computation", result.text)
        self.assertIn("enumerate(items", result.text)
        self.assertEqual(result.tool_reported["functions_pruned"], 0)
        self.assertEqual(result.tool_reported["docstrings_stripped"], 3)

    def test_keep_docstrings_option_preserves_docstrings_while_pruning_bodies(self):
        compressor = AstPruningCompressor(
            {"options": {"mode": "signatures_and_errors", "keep_docstrings": True, "prune_bodies": True}}
        )
        result = compressor.compress(self.PYTHON_SAMPLE)
        ast.parse(result.text)
        self.assertIn("Method docstring to strip.", result.text)
        self.assertNotIn("enumerate(items", result.text)
        self.assertEqual(result.tool_reported["docstrings_stripped"], 0)
        self.assertEqual(result.tool_reported["functions_pruned"], 1)

    def test_honest_non_python_fallback_on_logs(self):
        clean_log = (
            "[2026-03-10T08:15:01Z] INFO build started\n"
            "[2026-03-10T08:15:02Z] ERROR ERR_LINK_502\n"
        )
        noisy_log = (
            "# checkpoint\n"
            "# checkpoint\n"
            "\n"
            "\n"
            "[2026-03-10T08:15:01Z] INFO build started\n"
        )
        compressor = AstPruningCompressor()
        clean_res = compressor.compress(clean_log)
        noisy_res = compressor.compress(noisy_log)

        self.assertEqual(clean_res.text, clean_log)
        self.assertEqual(clean_res.tool_reported["parse_status"], "non_python_fallback")
        self.assertTrue(clean_res.tool_reported["not_provider_usage"])
        self.assertEqual(clean_res.tool_reported["docstrings_stripped"], 0)
        self.assertEqual(clean_res.tool_reported["functions_pruned"], 0)
        self.assertEqual(clean_res.tool_reported["fallback_removed_lines"], 0)

        self.assertEqual(
            noisy_res.text,
            "# checkpoint\n\n[2026-03-10T08:15:01Z] INFO build started\n",
        )
        self.assertEqual(noisy_res.tool_reported["parse_status"], "non_python_fallback")
        self.assertEqual(noisy_res.tool_reported["fallback_removed_lines"], 2)

    def test_factory_artifact_check_and_invalid_options(self):
        config = {
            "name": "ast_prune",
            "tools": {
                "ast_prune": {
                    "version": "stdlib-1.0.0",
                    "options": {
                        "mode": "signatures_and_errors",
                        "keep_docstrings": False,
                        "prune_bodies": True,
                    },
                }
            },
        }
        check_compressor_artifacts(config, "ast_prune")
        compressor = make_compressor(config, None)
        self.assertIsInstance(compressor, AstPruningCompressor)
        self.assertEqual(compressor.metadata["name"], "ast_prune")

        for bad_options in (
            {"mode": "bogus"},
            {"keep_docstrings": "false"},
            {"prune_bodies": 1},
            {"unknown": True},
        ):
            with self.subTest(bad_options=bad_options), self.assertRaises(CompressorError):
                AstPruningCompressor({"options": bad_options})


class ObservationPipelineProtectionTests(unittest.TestCase):
    def test_protected_spans_remain_byte_identical_under_caveman_and_ast_prune(self):
        manifest = json.loads((FIXTURES_DIR / "manifest.json").read_bytes())
        validate(manifest, "frozen-input.schema.json")

        for name, compressor in (
            ("none", NoOpCompressor({"options": {}}, None)),
            ("caveman", CavemanProtocolCompressor()),
            ("ast_prune", AstPruningCompressor()),
        ):
            pipeline = ObservationPipeline(compressor)
            for entry in manifest["requests"]:
                source = (FIXTURES_DIR / entry["path"]).read_bytes()
                original = json.loads(source)
                transformed, checked, _originals, _compressed = pipeline.transform(
                    source, entry["sha256"], entry["segments"]
                )
                self.assertEqual(checked["source_sha256"], entry["sha256"])

                # Verify every non-candidate span stays byte-for-byte identical
                for segment in entry["segments"]:
                    if segment["candidate"]:
                        continue
                    msg_idx = segment["message_index"]
                    orig_slice = original["messages"][msg_idx]["content"][
                        segment["char_start"] : segment["char_end"]
                    ]
                    # For full-message protected spans, compare entire message;
                    # for leading protected prefix in mixed messages, check exact prefix.
                    if segment["char_start"] == 0 and segment["char_end"] == len(
                        original["messages"][msg_idx]["content"]
                    ):
                        self.assertEqual(
                            transformed["messages"][msg_idx]["content"],
                            orig_slice,
                            f"{name} mutated protected message {msg_idx} in {entry['record_id']}",
                        )
                    else:
                        self.assertTrue(
                            transformed["messages"][msg_idx]["content"].startswith(orig_slice),
                            f"{name} mutated protected prefix in {entry['record_id']}",
                        )

    def test_guard_rejects_tampered_protected_content(self):
        manifest = json.loads((FIXTURES_DIR / "manifest.json").read_bytes())
        entry = manifest["requests"][0]
        source = (FIXTURES_DIR / entry["path"]).read_bytes()
        guard = FrozenRequestGuard(source, entry["sha256"], entry["segments"])
        transformed = guard.prepare(["compressed log\n"])
        transformed["messages"][1]["content"] += "# tampered\n"
        with self.assertRaises(ProtectionViolation):
            guard.verify(transformed)


class OfflineEvalEndToEndTests(unittest.TestCase):
    def test_run_and_verify_end_to_end_and_evidence_boundaries(self):
        temp_root = _make_temp_dir(self, "offline-eval-e2e-")
        out_a = temp_root / "run-a"
        out_b = temp_root / "run-b"

        stdout_run = io.StringIO()
        stderr_run = io.StringIO()
        with redirect_stdout(stdout_run), redirect_stderr(stderr_run):
            rc_run = offline_eval_main(
                ["run", "--fixtures", str(FIXTURES_DIR), "--output", str(out_a)]
            )
        self.assertEqual(rc_run, 0, stderr_run.getvalue())
        cli_run_payload = json.loads(stdout_run.getvalue())
        self.assertEqual(cli_run_payload["status"], "completed")
        self.assertTrue(cli_run_payload["verified"])
        self.assertEqual(cli_run_payload["model_calls"], 0)
        self.assertEqual(cli_run_payload["measured_billed_status"], "not_measured")

        stdout_verify = io.StringIO()
        stderr_verify = io.StringIO()
        with redirect_stdout(stdout_verify), redirect_stderr(stderr_verify):
            rc_verify = offline_eval_main(["verify", str(out_a)])
        self.assertEqual(rc_verify, 0, stderr_verify.getvalue())
        cli_verify_payload = json.loads(stdout_verify.getvalue())
        self.assertEqual(cli_verify_payload["status"], "verified")

        # Repeatability: second run is byte-for-byte identical
        run_eval(FIXTURES_DIR, out_b)
        self.assertEqual(
            (out_a / "summary.json").read_bytes(),
            (out_b / "summary.json").read_bytes(),
        )
        self.assertEqual(
            (out_a / "report.md").read_bytes(),
            (out_b / "report.md").read_bytes(),
        )

        # Leak-prevention check on generated outputs and all fixtures
        summary_text = (out_a / "summary.json").read_text(encoding="utf-8")
        report_text = (out_a / "report.md").read_text(encoding="utf-8")
        scan_public_text(summary_text, "summary.json")
        scan_public_text(report_text, "report.md")
        scan_public_text(stdout_run.getvalue(), "cli-run-stdout")
        scan_public_text(stdout_verify.getvalue(), "cli-verify-stdout")

        summary = json.loads(summary_text)
        validate(summary, "offline-eval-result.schema.json")

        # Strict evidence boundary assertions
        self.assertEqual(summary["input_kind"], "synthetic_fixture")
        self.assertEqual(summary["model_calls"], 0)
        self.assertEqual(
            summary["labels"],
            {
                "measured_local": True,
                "measured_billed": False,
                "synthetic": True,
                "projected_cache_model": True,
            },
        )
        for key, value in billed_unavailable().items():
            self.assertEqual(summary["measured_billed"][key], value)
        self.assertEqual(summary["measured_billed"]["status"], "not_measured")
        self.assertIsNone(summary["measured_billed"]["cost_usd"])
        self.assertIsNone(summary["measured_billed"]["input_tokens"])
        self.assertIsNone(summary["measured_billed"]["cached_input_tokens"])
        self.assertIsNone(summary["measured_billed"]["output_tokens"])
        self.assertIs(summary["measured_billed"]["invoice_reconciled"], False)
        self.assertEqual(
            summary["judge"],
            {"kind": "unavailable", "status": "not_run", "score": None},
        )

        by_cond = {cond["condition"]: cond for cond in summary["conditions"]}
        self.assertEqual(list(by_cond.keys()), ["none", "caveman", "ast_prune"])
        for cond in by_cond.values():
            self.assertTrue(cond["protection_passed"])
            sim = cond["simulated_cache_analysis"]
            self.assertEqual(sim["kind"], "analytical_simulation_not_provider_billing")
            self.assertIs(sim["invoice_reconciled"], False)
            self.assertEqual(sim["price_basis"]["input_per_million_usd"], "2.5")
            self.assertEqual(sim["price_basis"]["cached_input_per_million_usd"], "0.25")
            self.assertEqual(sim["price_basis"]["output_per_million_usd"], "15")

        # none preserves prefix and saves 0 tokens
        self.assertTrue(by_cond["none"]["simulated_cache_analysis"]["prefix_preserved"])
        self.assertEqual(by_cond["none"]["simulated_cache_analysis"]["lcp_lost_tokens"], 0)
        self.assertEqual(
            by_cond["none"]["simulated_cache_analysis"]["analytical_turn2_input_cost_delta_usd"],
            "0",
        )
        self.assertTrue(
            all(v == 0 for v in by_cond["none"]["reductions"]["saved"].values())
        )

        # caveman and ast_prune break Turn-1 mid-prefix LCP
        for name in ("caveman", "ast_prune"):
            sim = by_cond[name]["simulated_cache_analysis"]
            self.assertFalse(sim["prefix_preserved"])
            self.assertLess(sim["lcp_tokens_after"], sim["lcp_tokens_before"])
            self.assertGreater(sim["lcp_lost_tokens"], 0)

        # ast_prune's tiny fallback edit early in Turn 1 spikes analytical Turn-2 cost
        self.assertGreater(
            by_cond["ast_prune"]["simulated_cache_analysis"]["analytical_turn2_input_cost_delta_percent"],
            0.0,
        )

        # Domain-specific local token reductions and honest fallback
        caveman_reqs = {r["record_id"]: r for r in by_cond["caveman"]["requests"]}
        ast_reqs = {r["record_id"]: r for r in by_cond["ast_prune"]["requests"]}
        self.assertGreater(
            caveman_reqs["offline-0000-build-log"]["reductions"]["saved"]["candidate_tokens_separately"],
            0,
        )
        self.assertGreater(
            ast_reqs["offline-0001-python-context"]["reductions"]["saved"]["candidate_tokens_separately"],
            0,
        )
        self.assertEqual(
            ast_reqs["offline-0000-build-log"]["span_observations"][0]["tool_reported"]["parse_status"],
            "non_python_fallback",
        )
        self.assertEqual(
            ast_reqs["offline-0001-python-context"]["span_observations"][0]["tool_reported"]["parse_status"],
            "parsed_python_ast",
        )

    def test_verify_rejects_bidirectional_tampering_and_schema_violations(self):
        temp_root = _make_temp_dir(self, "offline-eval-tamper-")
        base_out = temp_root / "baseline"
        run_eval(FIXTURES_DIR, base_out)
        original_summary = json.loads((base_out / "summary.json").read_bytes())

        # 1. Bidirectional (+1 / -1) numeric drift in summary.json
        for delta in (-1, 1):
            case_dir = temp_root / f"drift-tokens-{delta:+d}"
            shutil.copytree(base_out, case_dir)
            tampered = copy.deepcopy(original_summary)
            tampered["conditions"][1]["measured_local"]["after"]["message_content_tokens"] += delta
            (case_dir / "summary.json").write_text(json.dumps(tampered, indent=2) + "\n", encoding="utf-8")
            with self.subTest(case="token_drift", delta=delta), self.assertRaises(ValueError):
                verify_eval(case_dir)

        for delta in (-1, 1):
            case_dir = temp_root / f"drift-lcp-{delta:+d}"
            shutil.copytree(base_out, case_dir)
            tampered = copy.deepcopy(original_summary)
            tampered["conditions"][1]["simulated_cache_analysis"]["lcp_tokens_after"] += delta
            (case_dir / "summary.json").write_text(json.dumps(tampered, indent=2) + "\n", encoding="utf-8")
            with self.subTest(case="lcp_drift", delta=delta), self.assertRaises(ValueError):
                verify_eval(case_dir)

        # 2. Schema boundary violations (fabricating billing / model calls / extra keys)
        schema_mutations = [
            ("billed_cost_zero", lambda s: s["measured_billed"].update(cost_usd=0)),
            ("model_calls_nonzero", lambda s: s.update(model_calls=1)),
            ("synthetic_false", lambda s: s["labels"].update(synthetic=False)),
            ("invoice_reconciled_true", lambda s: s["conditions"][0]["simulated_cache_analysis"].update(invoice_reconciled=True)),
            ("extra_field", lambda s: s.update(extra_unlisted_field="nope")),
        ]
        for label, mutate in schema_mutations:
            case_dir = temp_root / f"schema-{label}"
            shutil.copytree(base_out, case_dir)
            tampered = copy.deepcopy(original_summary)
            mutate(tampered)
            (case_dir / "summary.json").write_text(json.dumps(tampered, indent=2) + "\n", encoding="utf-8")
            with self.subTest(case=label), self.assertRaises(ValueError):
                verify_eval(case_dir)

        # 3. Tampered report.md fails closed (including via CLI exit code 2)
        report_tamper = temp_root / "tamper-report"
        shutil.copytree(base_out, report_tamper)
        (report_tamper / "report.md").write_text(
            (report_tamper / "report.md").read_text(encoding="utf-8") + "\nExtra line\n",
            encoding="utf-8",
        )
        stderr_buf = io.StringIO()
        with redirect_stderr(stderr_buf):
            rc = offline_eval_main(["verify", str(report_tamper)])
        self.assertEqual(rc, 2)
        self.assertIn("report.md", stderr_buf.getvalue())

        # 4. Tampered fixture inside output_dir fails closed
        fixture_tamper = temp_root / "tamper-fixture"
        shutil.copytree(base_out, fixture_tamper)
        target_req = fixture_tamper / "requests/0000-build-log.json"
        target_req.write_bytes(target_req.read_bytes() + b" ")
        with self.assertRaises(ValueError):
            verify_eval(fixture_tamper)

        # 5. Tampered manifest inside output_dir fails closed
        manifest_tamper = temp_root / "tamper-manifest"
        shutil.copytree(base_out, manifest_tamper)
        manifest_file = manifest_tamper / "manifest.json"
        manifest_file.write_bytes(manifest_file.read_bytes() + b"\n")
        with self.assertRaises(ValueError):
            verify_eval(manifest_tamper)

        # 6. Cross-check against tampered external fixtures directory fails closed
        ext_fixtures = temp_root / "tampered-external-fixtures"
        shutil.copytree(FIXTURES_DIR, ext_fixtures)
        ext_req = ext_fixtures / "requests/0000-build-log.json"
        ext_req.write_bytes(ext_req.read_bytes() + b" ")
        with self.assertRaises(ValueError):
            verify_eval(base_out, fixtures_dir=ext_fixtures)


if __name__ == "__main__":
    unittest.main()
