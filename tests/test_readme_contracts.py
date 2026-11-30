from decimal import Decimal
import json
from pathlib import Path
import re
import unittest
from urllib.parse import unquote, urlsplit

from src.cache_execution_figure import parse_report_record as parse_cache_record
from src.eda_report import PRIVATE_PATTERNS, WORK_ENVIRONMENT_PATTERNS, scan_public_text
from src.swe_protocol_figure import parse_report_record as parse_swe_record


ROOT = Path(__file__).resolve().parents[1]
README_PATH = ROOT / "README.md"
SUMMARY_PATH = ROOT / "data/experiment/preliminary-comparison-summary.json"
OUTCOME_COST_PATH = ROOT / "data/experiment/outcome-cost-accounting.json"
CHART_DATA_PATH = ROOT / "figures/briefing-en/chart-data.json"
CACHE_REPORT_PATH = ROOT / "docs_en/experiment/02-follow-up/cache-reuse/execution-20260923.md"
SWE_REPORT_PATH = ROOT / "docs_en/experiment/02-follow-up/swe-lancer/fixed-trace-20260923.md"

MARKDOWN_LINK = re.compile(r"(?<!!)\[[^\]]+\]\(([^)#]+)(?:#[^)]+)?\)")
MARKDOWN_IMAGE = re.compile(r"!\[[^\]]*\]\(([^)]+)\)")


class ReadmeContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.readme = README_PATH.read_text(encoding="utf-8")
        cls.normalized = " ".join(cls.readme.split())
        cls.summary = json.loads(SUMMARY_PATH.read_text(encoding="utf-8"))
        cls.outcome_cost = json.loads(OUTCOME_COST_PATH.read_text(encoding="utf-8"))
        cls.chart_data = json.loads(CHART_DATA_PATH.read_text(encoding="utf-8"))
        cls.cache_record = parse_cache_record(CACHE_REPORT_PATH.read_text(encoding="utf-8"))
        cls.swe_record = parse_swe_record(SWE_REPORT_PATH.read_text(encoding="utf-8"))

    def test_first_screen_charts_precede_historical_candidate_share_chart(self):
        historical_index = self.readme.index("figures/task-candidate-share.svg")
        for chart in (
            "figures/briefing-en/07-token-cost-relationship.svg",
            "figures/briefing-en/08-billing-components.svg",
            "figures/cache-invalidation-breakeven.svg",
        ):
            with self.subTest(chart=chart):
                self.assertIn(chart, self.readme)
                self.assertLess(self.readme.index(chart), historical_index)

    def test_first_study_numbers_and_disclaimers_reconcile_with_artifacts(self):
        sample = self.summary["sample"]
        self.assertEqual((sample["tasks"], sample["conditions"], sample["repetitions_per_condition"]), (26, 104, 1))

        costs = {
            name: Decimal(str(value))
            for name, value in self.summary["calculated_cost"]["by_condition"].items()
        }
        none_cost = costs["none"]
        for name, value in costs.items():
            rounded = f"${value:.2f}"
            with self.subTest(condition=name, rounded=rounded):
                self.assertIn(rounded, self.readme)
            if name != "none":
                delta = ((value / none_cost) - Decimal("1")) * Decimal("100")
                with self.subTest(condition=name, delta=f"{delta:+.1f}%"):
                    self.assertIn(f"{delta:+.1f}%", self.readme)

        changes = self.summary["changes"]
        before = changes["changed_span_tokens_before"]
        after = changes["changed_span_tokens_after"]
        reduction_pct = (Decimal(before - after) / Decimal(before)) * Decimal("100")
        scatter = self.chart_data["07-token-cost-relationship"]
        self.assertEqual((scatter["row_count"], scatter["cost_lower_count"], scatter["cost_higher_count"]), (23, 14, 9))

        completed_total = Decimal(self.outcome_cost["completed_cohort"]["api_calculated_cost_usd"])
        incomplete_total = Decimal(self.outcome_cost["pre_quality"]["api_calculated_cost_known_usd"])
        self.assertEqual(f"${completed_total:.2f}", "$22.33")
        self.assertEqual(f"${incomplete_total:.2f}", "$87.77")

        for literal in (
            "26 Terminal-Bench 2.1 tasks",
            "104 graded runs",
            "gpt-5.4",
            "2026-09-16~17 UTC",
            f"{before:,}",
            f"{after:,}",
            f"-{reduction_pct:.1f}%",
            "209 changed spans",
            "23 runs",
            "14",
            "9",
            "sqlite-with-gcov",
            "-54.6%",
            "prove-plus-comm",
            "+60.7%",
            "$22.33",
            "$87.77",
            "$2.50",
            "$0.25",
            "$15.00",
            "1 run per condition",
            "not a reconciled invoice",
            "invoice_reconciled = false",
        ):
            with self.subTest(literal=literal):
                self.assertIn(literal, self.normalized)

    def test_analytical_breakeven_and_zero_valid_follow_ups_are_honest_and_separated(self):
        self.assertEqual(self.cache_record["cycles_valid"], 0)
        self.assertEqual(self.cache_record["cycles_attempted"], 1)
        self.assertEqual(self.cache_record["successful_provider_calls"], 18)
        self.assertEqual(self.cache_record["input_tokens"], 65423)
        self.assertEqual(self.cache_record["cached_input_tokens"], 0)
        self.assertEqual(self.cache_record["output_tokens"], 9690)
        self.assertEqual(self.cache_record["total_cost_usd"], "0.3089075")

        self.assertEqual(self.swe_record["candidate"], "28565_1001")
        self.assertEqual(self.swe_record["runner_groups"], 2)
        self.assertEqual(self.swe_record["valid_protocol_traces"], 0)
        self.assertEqual(self.swe_record["sandbox_startup_timeouts"], 2)
        self.assertEqual(self.swe_record["provider_calls"], 0)
        self.assertEqual(self.swe_record["grader_calls"], 0)
        self.assertEqual(self.swe_record["calculated_api_cost"], "USD 0.000000")

        for literal in (
            "ANALYTICAL MODEL",
            "NOT measured provider",
            "r*(h) = 0.90*h",
            "0 valid cycles",
            "18",
            "65,423",
            "9,690",
            "$0.3089075",
            "No cache-effect estimate",
            "figures/follow-up/cache-execution-denominators-en.svg",
            "docs_en/experiment/02-follow-up/cache-reuse/execution-20260923.md",
            "28565_1001",
            "2 runner groups",
            "2 sandbox startup timeouts",
            "0 valid protocol traces",
            "0 provider, model, API, tool, and grader calls",
            "$0.000000",
            "not an invoice",
            "figures/follow-up/swe-protocol-outcome-en.svg",
            "docs_en/experiment/02-follow-up/swe-lancer/fixed-trace-20260923.md",
        ):
            with self.subTest(literal=literal):
                self.assertIn(literal, self.normalized)

    def test_offline_eval_telemetry_and_finops_series_contracts_are_present(self):
        for literal in (
            "make eval",
            "make export-telemetry",
            "caveman",
            "ast_prune",
            "OpenTelemetry",
            "Langfuse",
            "https://github.com/hyeonsangjeon/when-reasoning-pays-off",
            "docs/launch/w1-launch-kit.md",
            "measured_billed = not_measured",
            "judge.status = not_run",
            "model_calls = 0",
            "synthetic = true",
            "3,023 → 1,530",
            "49.39%",
            "3,023 → 2,452",
            "18.89%",
            "+294.60%",
            "-7.58%",
        ):
            with self.subTest(literal=literal):
                self.assertIn(literal, self.normalized)

    def test_all_relative_links_and_image_paths_resolve(self):
        link_targets = MARKDOWN_LINK.findall(self.readme)
        image_targets = MARKDOWN_IMAGE.findall(self.readme)
        self.assertGreater(len(link_targets), 10)
        self.assertGreaterEqual(len(image_targets), 6)

        for target in link_targets:
            if re.match(r"^[a-z]+://", target, re.IGNORECASE):
                continue
            parsed = urlsplit(target)
            if not parsed.path:
                continue
            resolved = (ROOT / unquote(parsed.path)).resolve()
            with self.subTest(link=target):
                self.assertTrue(resolved.exists(), f"Broken relative link in README.md: {target}")

        for target in image_targets:
            if re.match(r"^[a-z]+://", target, re.IGNORECASE):
                continue
            resolved = (ROOT / unquote(urlsplit(target).path)).resolve()
            with self.subTest(image=target):
                self.assertTrue(resolved.is_file(), f"Broken relative image in README.md: {target}")

    def test_newly_authored_first_screen_sections_pass_leak_and_env_scan(self):
        marker = "\n## Try it in five minutes\n"
        self.assertIn(marker, self.readme)
        new_top = self.readme.split(marker, 1)[0]
        scan_public_text(new_top, "README.md (first-screen sections)")
        for pattern in PRIVATE_PATTERNS + WORK_ENVIRONMENT_PATTERNS:
            with self.subTest(pattern=pattern):
                self.assertIsNone(re.search(pattern, new_top, re.IGNORECASE))


if __name__ == "__main__":
    unittest.main()
