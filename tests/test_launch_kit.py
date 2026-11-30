from decimal import Decimal
import json
from pathlib import Path
import re
import unittest

from src.cache_execution_figure import parse_report_record as parse_cache_record
from src.eda_report import PRIVATE_PATTERNS, WORK_ENVIRONMENT_PATTERNS, scan_public_text
from src.swe_protocol_figure import parse_report_record as parse_swe_record


ROOT = Path(__file__).resolve().parents[1]
LAUNCH_KIT_PATH = ROOT / "docs/launch/w1-launch-kit.md"
SUMMARY_PATH = ROOT / "data/experiment/preliminary-comparison-summary.json"
OUTCOME_COST_PATH = ROOT / "data/experiment/outcome-cost-accounting.json"
CHART_DATA_PATH = ROOT / "figures/briefing-en/chart-data.json"
CACHE_REPORT_PATH = ROOT / "docs_en/experiment/02-follow-up/cache-reuse/execution-20260923.md"
SWE_REPORT_PATH = ROOT / "docs_en/experiment/02-follow-up/swe-lancer/fixed-trace-20260923.md"

EXPECTED_TOPICS = (
    "prompt-compression",
    "prompt-caching",
    "llm-finops",
    "llm-cost-optimization",
    "llm-benchmark",
    "token-optimization",
    "context-engineering",
    "ai-agents",
    "opentelemetry",
    "langfuse",
    "terminal-bench",
    "reproducible-research",
)


class LaunchKitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = LAUNCH_KIT_PATH.read_text(encoding="utf-8")
        cls.summary = json.loads(SUMMARY_PATH.read_text(encoding="utf-8"))
        cls.outcome_cost = json.loads(OUTCOME_COST_PATH.read_text(encoding="utf-8"))
        cls.chart_data = json.loads(CHART_DATA_PATH.read_text(encoding="utf-8"))
        cls.cache_record = parse_cache_record(CACHE_REPORT_PATH.read_text(encoding="utf-8"))
        cls.swe_record = parse_swe_record(SWE_REPORT_PATH.read_text(encoding="utf-8"))

    def test_launch_kit_passes_public_text_scan(self):
        scan_public_text(self.text, "docs/launch/w1-launch-kit.md")
        for pattern in PRIVATE_PATTERNS + WORK_ENVIRONMENT_PATTERNS:
            with self.subTest(pattern=pattern):
                self.assertIsNone(re.search(pattern, self.text, re.IGNORECASE))

    def test_preliminary_comparison_numbers_match_source_aggregate(self):
        sample = self.summary["sample"]
        self.assertEqual(sample["tasks"], 26)
        self.assertEqual(sample["conditions_per_task"], 4)
        self.assertEqual(sample["conditions"], 104)
        self.assertEqual(sample["repetitions_per_condition"], 1)

        costs = {
            name: Decimal(str(value))
            for name, value in self.summary["calculated_cost"]["by_condition"].items()
        }
        reference = costs["none"]
        expected_costs = {}
        expected_deltas = {}
        for name, value in costs.items():
            expected_costs[name] = f"${value:.2f}"
            if name != "none":
                pct = ((value / reference) - Decimal("1")) * Decimal("100")
                expected_deltas[name] = f"{pct:+.1f}%"

        self.assertEqual(
            expected_costs,
            {
                "none": "$5.62",
                "squeez": "$6.66",
                "Headroom": "$5.36",
                "LLMLingua-2": "$4.69",
            },
        )
        self.assertEqual(
            expected_deltas,
            {
                "squeez": "+18.6%",
                "Headroom": "-4.6%",
                "LLMLingua-2": "-16.5%",
            },
        )

        changes = self.summary["changes"]
        before = changes["changed_span_tokens_before"]
        after = changes["changed_span_tokens_after"]
        reduction_pct = (Decimal(before - after) / Decimal(before)) * Decimal("100")
        self.assertEqual(before, 97723)
        self.assertEqual(after, 50824)
        self.assertEqual(f"-{reduction_pct:.1f}%", "-48.0%")

        scatter = self.chart_data["07-token-cost-relationship"]
        self.assertEqual(scatter["row_count"], 23)
        self.assertEqual(scatter["cost_lower_count"], 14)
        self.assertEqual(scatter["cost_higher_count"], 9)

        completed_cost = Decimal(self.outcome_cost["completed_cohort"]["api_calculated_cost_usd"])
        incomplete_cost = Decimal(self.outcome_cost["pre_quality"]["api_calculated_cost_known_usd"])
        self.assertEqual(f"${completed_cost:.2f}", "$22.33")
        self.assertEqual(f"${incomplete_cost:.2f}", "$87.77")

        required_literals = (
            "26",
            "104",
            "gpt-5.4",
            "gpt-5.4-2026-03-05",
            "97,723",
            "50,824",
            "-48.0%",
            "209",
            "23",
            "14",
            "9",
            "$5.62",
            "$6.66",
            "$5.36",
            "$4.69",
            "$5.61866",
            "$6.663187",
            "$5.3620835",
            "$4.689458",
            "+18.6%",
            "-4.6%",
            "-16.5%",
            "sqlite-with-gcov",
            "-54.6%",
            "prove-plus-comm",
            "+60.7%",
            "$22.33",
            "$87.77",
            "3,530,471",
            "4,913,043",
            "2,392,382",
            "3,674,861",
        )
        for literal in required_literals:
            with self.subTest(literal=literal):
                self.assertIn(literal, self.text)

        for condition, usage in self.summary["provider_usage"]["by_condition"].items():
            requests = self.summary["requests"]["by_condition"][condition]
            quality = self.summary["quality"]["by_condition"][condition]
            change = self.summary["changes"]["by_condition"][condition]
            for token_value in (
                f"{usage['input_tokens']:,}",
                f"{usage['cached_input_tokens']:,}",
                f"{usage['output_tokens']:,}",
                str(requests["logical_model_calls"]),
                str(quality["pass"]),
                str(change["changed_conditions"]),
                str(change["changed_spans"]),
            ):
                with self.subTest(condition=condition, value=token_value):
                    self.assertIn(token_value, self.text)

        example_rows = {row["task"]: row for row in scatter["rows"] if row["task"] in ("sqlite-with-gcov", "prove-plus-comm")}
        for task, expected_cost_delta in (("sqlite-with-gcov", "-54.6%"), ("prove-plus-comm", "+60.7%")):
            row = example_rows[task]
            computed_delta = f"{Decimal(row['api_cost_change_percent']):+.1f}%"
            self.assertEqual(computed_delta, expected_cost_delta)
            computed_tok_cut = f"-{Decimal(row['token_reduction_percent']):.1f}%"
            with self.subTest(example_task=task):
                self.assertIn(task, self.text)
                self.assertIn(computed_delta, self.text)
                self.assertIn(computed_tok_cut, self.text)

    def test_zero_valid_follow_up_boundaries_are_preserved(self):
        self.assertEqual(self.cache_record["cycles_valid"], 0)
        self.assertEqual(self.cache_record["cycles_attempted"], 1)
        self.assertEqual(self.cache_record["successful_provider_calls"], 18)
        self.assertEqual(self.cache_record["input_tokens"], 65423)
        self.assertEqual(self.cache_record["output_tokens"], 9690)
        self.assertEqual(self.cache_record["total_cost_usd"], "0.3089075")
        self.assertEqual(self.cache_record["invoice_status"], "not_measured")

        cache_literals = (
            "0 valid cycles",
            str(self.cache_record["successful_provider_calls"]),
            f"{self.cache_record['input_tokens']:,}",
            f"{self.cache_record['output_tokens']:,}",
            f"${self.cache_record['total_cost_usd']}",
            self.cache_record["stop_task"],
            self.cache_record["terminal_status"],
            "No cache-effect estimate",
            "cached input 0",
        )
        for literal in cache_literals:
            with self.subTest(cache_literal=literal):
                self.assertIn(literal, self.text)

        self.assertEqual(self.swe_record["valid_protocol_traces"], 0)
        self.assertEqual(self.swe_record["runner_groups"], 2)
        self.assertEqual(self.swe_record["sandbox_startup_timeouts"], 2)
        self.assertEqual(self.swe_record["provider_calls"], 0)
        self.assertEqual(self.swe_record["grader_calls"], 0)
        self.assertEqual(self.swe_record["calculated_api_cost"], "USD 0.000000")
        self.assertEqual(self.swe_record["invoice_status"], "not_measured")

        swe_literals = (
            "0 valid protocol traces",
            self.swe_record["candidate"],
            self.swe_record["runner_group_1_outcome"],
            self.swe_record["network_configured"],
            self.swe_record["network_observed"],
            self.swe_record["terminal_status"],
            "$0.000000",
            "not an invoice",
        )
        for literal in swe_literals:
            with self.subTest(swe_literal=literal):
                self.assertIn(literal, self.text)

    def test_mandatory_caveats_and_evidence_separation(self):
        required_caveats = (
            "not reconciled invoices",
            "1` repetition per task and condition",
            "1 run per condition",
            "r*(h) = 0.90h",
            "Analytical / formula-derived — NEVER measured provider billing",
            "caveman",
            "ast_prune",
            "measured_billed=not_measured",
            "billed_unavailable()",
            'status="not_measured"',
            "cost_usd=None",
            "input_tokens=None",
            'judge.status = "not_run"',
            "model_calls = 0",
            "synthetic = true",
        )
        for caveat in required_caveats:
            with self.subTest(caveat=caveat):
                self.assertIn(caveat, self.text)

    def test_sections_channels_and_show_hn_title_lengths(self):
        for heading in (
            "## Section 1: Evidence Fact Sheet",
            "## Section 2: Show HN Launch Draft (English)",
            "## Section 3: GeekNews Launch Draft (Korean)",
            "## Section 4: Approval Gate A — GitHub Repository Topics & Metadata Proposal",
            "## Section 5: Approval Gate B — Sibling Repository Cross-Link Snippet",
            "## Section 6: Approval Gate C — Release / PR / External Posting Checklist",
        ):
            with self.subTest(heading=heading):
                self.assertIn(heading, self.text)

        hn_titles = re.findall(r"^\d+\.\s+`(Show HN:[^`]+)`\s*\((\d+)\s*chars\)", self.text, re.MULTILINE)
        self.assertGreaterEqual(len(hn_titles), 3)
        for title, stated_len in hn_titles:
            with self.subTest(title=title):
                self.assertEqual(len(title), int(stated_len))
                self.assertLessEqual(len(title), 80)

        for feature in (
            "make eval",
            "OpenTelemetry",
            "Langfuse",
            "hyeonsangjeon/when-reasoning-pays-off",
            "3줄 핵심 요약",
            "Anticipated Skeptical HN Q&A",
        ):
            with self.subTest(feature=feature):
                self.assertIn(feature, self.text)

    def test_all_three_approval_gates_and_twelve_topics_present(self):
        self.assertIn("STATUS: NOT YET EXECUTED — REQUIRES EXPLICIT MAINTAINER APPROVAL", self.text)
        self.assertIn("gh repo edit hyeonsangjeon/prompt-compression-billing-bench", self.text)

        topics_found = re.findall(r"--add-topic\s+([a-z0-9-]+)", self.text)
        self.assertEqual(tuple(topics_found), EXPECTED_TOPICS)
        self.assertEqual(len(topics_found), 12)

        self.assertIn(
            "STATUS: SEPARATE REPOSITORY (`hyeonsangjeon/when-reasoning-pays-off`) — NOT YET APPLIED — REQUIRES EXPLICIT MAINTAINER APPROVAL",
            self.text,
        )
        self.assertIn(
            "STATUS: PENDING — REQUIRES EXPLICIT MAINTAINER APPROVAL BEFORE ANY `git push`, `gh pr create`, RELEASE TAG, `gh repo edit`, OR EXTERNAL POST",
            self.text,
        )


if __name__ == "__main__":
    unittest.main()
