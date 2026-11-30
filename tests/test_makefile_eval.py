import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

from src.eda_report import scan_public_text
from src.measurement import TOKENIZER_FILE, billed_unavailable
from src.offline_eval import verify_eval
from src.telemetry_export import verify as verify_telemetry


ROOT = Path(__file__).resolve().parents[1]
MAKEFILE = ROOT / "Makefile"


def _make_temp_dir(test_case: unittest.TestCase, prefix: str) -> Path:
    cache_root = ROOT / ".cache"
    cache_root.mkdir(exist_ok=True)
    temporary = tempfile.TemporaryDirectory(dir=cache_root, prefix=prefix)
    test_case.addCleanup(temporary.cleanup)
    return Path(temporary.name)


def _prepared_tokenizer_dir() -> Path:
    configured = os.environ.get("TIKTOKEN_CACHE_DIR")
    if configured:
        return Path(configured).resolve()
    return ROOT.joinpath("_work", "tokenizer").resolve()


def _offline_env() -> dict[str, str]:
    env = dict(os.environ)
    for key in list(env):
        upper = key.upper()
        if any(token in upper for token in ("API_KEY", "AUTH_TOKEN", "ACCESS_TOKEN", "OPENAI", "ANTHROPIC")):
            env.pop(key, None)
    return env


class MakefileEvalTests(unittest.TestCase):
    def test_makefile_exists_and_declares_required_targets_and_tab_recipes(self):
        self.assertTrue(MAKEFILE.is_file(), "Root Makefile must exist")
        content = MAKEFILE.read_text(encoding="utf-8")

        for target in ("eval", "test", "check", "export-telemetry", "clean", "help", "tokenizer"):
            self.assertRegex(
                content,
                rf"(?m)^{re.escape(target)}:",
                f"Makefile missing target: {target}",
            )

        self.assertRegex(content, r"(?m)^\.PHONY:.*eval")
        self.assertRegex(content, r"(?m)^\.PHONY:.*test")
        self.assertRegex(content, r"(?m)^\.PHONY:.*check")
        self.assertRegex(content, r"(?m)^\.PHONY:.*export-telemetry")
        self.assertRegex(content, r"(?m)^\.PHONY:.*clean")
        self.assertRegex(content, r"(?m)^\.PHONY:.*help")
        self.assertIn("UV_RUN ?= uv run --locked", content)
        self.assertIn("TOKENIZER_DIR ?=", content)
        self.assertIn("EVAL_OUT ?=", content)
        self.assertIn(TOKENIZER_FILE, content)

        # Ensure recipe lines use leading tabs, not spaces.
        recipe_lines = [line for line in content.splitlines() if line.startswith("\t")]
        self.assertGreater(len(recipe_lines), 10)
        for line in content.splitlines():
            self.assertFalse(
                re.match(r"^ {2,}(?:\$\(|@|TIKTOKEN_|rm |for )", line),
                f"Space-indented recipe line detected: {line!r}",
            )

        help_result = subprocess.run(
            ["make", "help"],
            cwd=ROOT,
            env=_offline_env(),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(help_result.returncode, 0, help_result.stderr)
        for target in ("eval", "test", "check", "export-telemetry", "clean"):
            self.assertIn(target, help_result.stdout)

    def test_make_eval_runs_offline_verifies_artifacts_and_clean_is_scoped(self):
        tokenizer_dir = _prepared_tokenizer_dir()
        self.assertTrue(
            (tokenizer_dir / TOKENIZER_FILE).is_file(),
            "Prepared tokenizer cache is required for offline make eval test",
        )

        scratch_root = _make_temp_dir(self, "makefile-eval-")
        eval_out = scratch_root / "eval-out"
        sibling_guard = scratch_root / "keep-sibling"
        sibling_guard.mkdir()
        sibling_marker = sibling_guard / "sentinel.txt"
        sibling_marker.write_text("untouched\n", encoding="utf-8")

        result = subprocess.run(
            [
                "make",
                "eval",
                f"EVAL_OUT={eval_out}",
                f"TOKENIZER_DIR={tokenizer_dir}",
            ],
            cwd=ROOT,
            env=_offline_env(),
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        self.assertEqual(
            result.returncode,
            0,
            f"make eval failed:\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}",
        )

        summary_path = eval_out / "summary.json"
        report_path = eval_out / "report.md"
        otel_path = eval_out / "otel-traces.json"
        langfuse_path = eval_out / "langfuse-export.json"

        for artifact in (summary_path, report_path, otel_path, langfuse_path):
            self.assertTrue(artifact.is_file(), f"Missing artifact: {artifact.name}")
            scan_public_text(artifact.read_text(encoding="utf-8"), artifact.name)
            self.assertIn(artifact.name, result.stdout)

        verified_eval = verify_eval(eval_out, fixtures_dir=ROOT / "fixtures/offline-eval")
        self.assertEqual(verified_eval["model_calls"], 0)
        self.assertEqual(
            verified_eval["measured_billed"],
            {**billed_unavailable(), "invoice_reconciled": False},
        )
        self.assertEqual(verified_eval["judge"]["status"], "not_run")
        self.assertIsNone(verified_eval["judge"]["score"])
        self.assertIs(verified_eval["labels"]["synthetic"], True)
        self.assertIs(verified_eval["labels"]["measured_billed"], False)
        self.assertEqual(
            [cond["condition"] for cond in verified_eval["conditions"]],
            ["none", "caveman", "ast_prune"],
        )
        self.assertTrue(all(cond["protection_passed"] for cond in verified_eval["conditions"]))

        verified_telemetry = verify_telemetry(otel_path, langfuse_path)
        self.assertEqual(verified_telemetry["status"], "verified")
        self.assertEqual(verified_telemetry["source_kind"], "offline-eval")
        self.assertIs(verified_telemetry["measured_billed"], False)
        self.assertIs(verified_telemetry["invoice_reconciled"], False)
        self.assertIs(verified_telemetry["synthetic"], True)
        self.assertIs(verified_telemetry["contains_raw_prompts"], False)

        clean_result = subprocess.run(
            ["make", "clean", f"EVAL_OUT={eval_out}"],
            cwd=ROOT,
            env=_offline_env(),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(clean_result.returncode, 0, clean_result.stderr)
        self.assertFalse(eval_out.exists(), "make clean must remove EVAL_OUT")
        self.assertTrue(sibling_marker.is_file(), "make clean must never touch sibling paths")

    def test_make_export_telemetry_verifies_first_study_aggregate(self):
        eval_out = _make_temp_dir(self, "makefile-telemetry-")

        result = subprocess.run(
            ["make", "export-telemetry", f"EVAL_OUT={eval_out}"],
            cwd=ROOT,
            env=_offline_env(),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(
            result.returncode,
            0,
            f"make export-telemetry failed:\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}",
        )

        otel_path = eval_out / "otel-first-study.json"
        langfuse_path = eval_out / "langfuse-first-study.json"
        for artifact in (otel_path, langfuse_path):
            self.assertTrue(artifact.is_file(), f"Missing telemetry export: {artifact.name}")
            scan_public_text(artifact.read_text(encoding="utf-8"), artifact.name)

        verified = verify_telemetry(otel_path, langfuse_path)
        self.assertEqual(verified["status"], "verified")
        self.assertEqual(verified["source_kind"], "first-study-aggregate")
        self.assertEqual(verified["evidence_kind"], "measured_first_study_aggregate")
        self.assertIs(verified["measured_billed"], True)
        self.assertIs(verified["invoice_reconciled"], False)
        self.assertIs(verified["synthetic"], False)
        self.assertIs(verified["contains_raw_prompts"], False)
        self.assertGreater(verified["otel_spans"], 1)
        self.assertGreater(verified["langfuse_events"], 1)

        otel_data = json.loads(otel_path.read_text(encoding="utf-8"))
        langfuse_data = json.loads(langfuse_path.read_text(encoding="utf-8"))
        self.assertEqual(len(otel_data["resourceSpans"]), 1)
        self.assertEqual(langfuse_data["metadata"]["source_kind"], "first-study-aggregate")
        self.assertIs(langfuse_data["metadata"]["invoice_reconciled"], False)


if __name__ == "__main__":
    unittest.main()
