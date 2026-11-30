from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from decimal import Decimal
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from src.cache_breakeven_figure import (
    DATA,
    DEFAULT_EXTRA_OUTPUT_RATIO,
    OUTPUT,
    SOURCE_RELPATH,
    SOURCE_SHA256,
    SVG_HEIGHT,
    SVG_WIDTH,
    breakeven_full_invalidation,
    breakeven_input_reduction,
    breakeven_output_penalty,
    breakeven_partial_degradation,
    load_rate_basis,
    main,
    output_penalty_ceiling_hit_rate,
    render_svg,
    validate_svg_security,
    verify_figure,
)
from src.eda_report import scan_public_text


ROOT = Path(__file__).resolve().parents[1]


class CacheBreakevenFormulaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rates = load_rate_basis()

    def test_rate_basis_binds_read_only_accounting_source(self):
        actual_sha = hashlib.sha256(DATA.read_bytes()).hexdigest()
        self.assertEqual(actual_sha, SOURCE_SHA256)
        self.assertEqual(self.rates.source_sha256, SOURCE_SHA256)
        self.assertEqual(self.rates.source_path, SOURCE_RELPATH)
        self.assertEqual(self.rates.input_per_million_usd, Decimal("2.5"))
        self.assertEqual(self.rates.cached_input_per_million_usd, Decimal("0.25"))
        self.assertEqual(self.rates.output_per_million_usd, Decimal("15"))
        self.assertEqual(self.rates.cache_discount, Decimal("0.9"))
        self.assertEqual(self.rates.uncached_to_cached_ratio, Decimal("10"))
        self.assertEqual(self.rates.output_to_uncached_ratio, Decimal("6"))
        self.assertEqual(self.rates.output_to_cached_ratio, Decimal("60"))
        self.assertEqual(self.rates.tasks, 26)
        self.assertEqual(self.rates.repetitions_per_condition, 1)

    def test_exact_full_invalidation_breakeven_points(self):
        expected = {
            Decimal("0"): Decimal("0"),
            Decimal("0.5"): Decimal("0.45"),
            Decimal("0.8"): Decimal("0.72"),
            Decimal("0.9"): Decimal("0.81"),
            Decimal("1.0"): Decimal("0.90"),
        }
        for hit_rate, required_cut in expected.items():
            with self.subTest(h=str(hit_rate)):
                self.assertEqual(breakeven_full_invalidation(hit_rate, self.rates), required_cut)

    def test_exact_partial_degradation_breakeven_points(self):
        expected = {
            Decimal("0"): Decimal("0"),
            Decimal("0.5"): Decimal("0.225") / Decimal("0.775"),
            Decimal("0.8"): Decimal("0.5625"),
            Decimal("0.9"): Decimal("0.405") / Decimal("0.595"),
            Decimal("1.0"): Decimal("0.45") / Decimal("0.55"),
        }
        for hit_rate, required_cut in expected.items():
            with self.subTest(h=str(hit_rate)):
                actual = breakeven_partial_degradation(hit_rate, self.rates)
                self.assertEqual(actual, required_cut)

    def test_exact_output_penalty_breakeven_points(self):
        expected = {
            Decimal("0"): Decimal("0.30"),
            Decimal("0.5"): Decimal("0.75"),
            Decimal("0.8"): Decimal("1.02"),
            Decimal("0.9"): Decimal("1.11"),
            Decimal("1.0"): Decimal("1.20"),
        }
        for hit_rate, required_cut in expected.items():
            with self.subTest(h=str(hit_rate)):
                actual = breakeven_output_penalty(hit_rate, self.rates)
                self.assertEqual(actual, required_cut)

        ceiling_h = output_penalty_ceiling_hit_rate(self.rates)
        self.assertEqual(ceiling_h, Decimal("7") / Decimal("9"))
        self.assertEqual(
            breakeven_output_penalty(ceiling_h, self.rates).quantize(Decimal("0.000000000001")),
            Decimal("1.000000000000"),
        )

    def test_usd_billing_identity_holds_at_breakeven_and_flips_sign_across_frontier(self):
        p_in = self.rates.input_per_million_usd
        p_cache = self.rates.cached_input_per_million_usd
        p_out = self.rates.output_per_million_usd
        epsilon = Decimal("0.001")

        scenarios = (
            ("full", Decimal("0"), Decimal("0")),
            ("partial_half", Decimal("0.5"), Decimal("0")),
            ("output_penalty", Decimal("0"), DEFAULT_EXTRA_OUTPUT_RATIO),
        )
        for name, retained, delta_out in scenarios:
            for hit_rate in (Decimal("0"), Decimal("0.5"), Decimal("0.8"), Decimal("0.9"), Decimal("1.0")):
                with self.subTest(scenario=name, h=str(hit_rate)):
                    r_star = breakeven_input_reduction(
                        hit_rate,
                        self.rates,
                        retained_cache_fraction=retained,
                        extra_output_ratio=delta_out,
                    )
                    h_prime = retained * hit_rate
                    baseline_usd = (Decimal("1") - hit_rate) * p_in + hit_rate * p_cache
                    comp_rate = (Decimal("1") - h_prime) * p_in + h_prime * p_cache
                    breakeven_usd = (Decimal("1") - r_star) * comp_rate + delta_out * p_out
                    self.assertAlmostEqual(float(breakeven_usd), float(baseline_usd), places=12)

                    below_usd = (Decimal("1") - (r_star - epsilon)) * comp_rate + delta_out * p_out
                    above_usd = (Decimal("1") - (r_star + epsilon)) * comp_rate + delta_out * p_out
                    self.assertGreater(below_usd, baseline_usd)
                    self.assertLess(above_usd, baseline_usd)

    def test_invalid_formula_inputs_fail_closed(self):
        for bad_h in (Decimal("-0.01"), Decimal("1.01"), Decimal("NaN"), Decimal("Infinity")):
            with self.subTest(bad_h=str(bad_h)):
                with self.assertRaises(ValueError):
                    breakeven_full_invalidation(bad_h, self.rates)
        with self.assertRaises(ValueError):
            breakeven_output_penalty(Decimal("0.5"), self.rates, extra_output_ratio=Decimal("-0.01"))


class CacheBreakevenFigureArtifactTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rates = load_rate_basis()
        cls.committed_bytes = OUTPUT.read_bytes()
        cls.committed_text = cls.committed_bytes.decode("utf-8")

    def test_byte_exact_deterministic_match_and_check_cli_pass(self):
        first = render_svg(self.rates)
        second = render_svg(load_rate_basis())
        self.assertEqual(first, second)
        self.assertEqual(self.committed_bytes, first.encode("utf-8"))

        verified = verify_figure()
        self.assertEqual(verified["status"], "ok")
        self.assertEqual(verified["source_sha256"], SOURCE_SHA256)
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            self.assertEqual(main(["--check"]), 0)
        cli_payload = json.loads(stdout.getvalue())
        self.assertEqual(cli_payload["status"], "ok")
        self.assertEqual(cli_payload["source_sha256"], SOURCE_SHA256)

        completed = subprocess.run(
            [sys.executable, "-m", "src.cache_breakeven_figure", "--check"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, msg=completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["source_sha256"], SOURCE_SHA256)

    def test_required_disclaimers_accessibility_and_empirical_caveats_present(self):
        svg = self.committed_text
        for required in (
            "When Prompt Compression Raises Your Bill: Cache-Invalidation Break-Even",
            "ANALYTICAL MODEL",
            "formula-derived from fixed 10:1 rates: $2.50 uncached / $0.25 cached / $15.00 output per 1M",
            "NOT measured provider cache behavior",
            "BILL INCREASES",
            "despite fewer input tokens",
            "NET INPUT COST SAVED",
            "h = 50%",
            "&gt;45% cut",
            "h = 80%",
            "&gt;72% cut",
            "h = 90%",
            "&gt;81% cut",
            "Verified 1st-study context (26 tasks, 1 run):",
            "48.0% changed-span token cut",
            "14 lower, 9 higher cost",
            "Cache-reuse follow-up: 0 valid cycles",
            "1 attempted, 18 provider calls, 0 cached input",
            "No cache effect measured ($0.3089075 calc.)",
            f"source-sha256:{SOURCE_SHA256}",
            f"SHA-256: {SOURCE_SHA256}",
            'role="img"',
            'aria-labelledby="title desc"',
            'font-variant-numeric="tabular-nums"',
        ):
            with self.subTest(required=required):
                self.assertIn(required, svg)

    def test_security_xml_bounds_and_public_leak_hygiene(self):
        root = validate_svg_security(self.committed_text, OUTPUT.name)
        self.assertIsInstance(root, ET.Element)
        self.assertEqual(root.attrib["width"], str(SVG_WIDTH))
        self.assertEqual(root.attrib["height"], str(SVG_HEIGHT))
        self.assertEqual(root.attrib["viewBox"], f"0 0 {SVG_WIDTH} {SVG_HEIGHT}")
        scan_public_text(self.committed_text, OUTPUT.name)

        without_ns = self.committed_text.replace("http://www.w3.org/2000/svg", "")
        for forbidden in (
            "<script",
            "<foreignObject",
            "<animate",
            "<set",
            "<image",
            "<iframe",
            "<object",
            "<embed",
            "href=",
            "url(",
            "http://",
            "https://",
            "<!DOCTYPE",
            "<!ENTITY",
            "onclick=",
            "onload=",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, without_ns)

    def test_adversarial_active_content_and_leak_payloads_rejected(self):
        private_probe = "/" + "Users" + "/example/secret"
        env_probe = " ".join(("Azu" + "re", "Foun" + "dry", "V" + "M"))
        injections = (
            ("script", "<script>alert(1)</script></svg>"),
            ("foreignObject", "<foreignObject><div/></foreignObject></svg>"),
            ("animate", '<animate attributeName="x" from="0" to="10" dur="1s"/></svg>'),
            ("external_href", '<a href="https://example.invalid/x">x</a></svg>'),
            ("external_url", '<rect x="0" y="0" width="10" height="10" fill="url(https://example.invalid/p)"/></svg>'),
            ("private_path", f'<text x="10" y="10">{private_probe}</text></svg>'),
            ("work_env_term", f'<text x="10" y="10">{env_probe}</text></svg>'),
        )
        for label, snippet in injections:
            with self.subTest(injection=label):
                tampered = self.committed_text.replace("</svg>", snippet, 1)
                with self.assertRaises(ValueError):
                    validate_svg_security(tampered, f"tampered-{label}.svg")

    def test_adversarial_rate_basis_tampering_fails_verification(self):
        original_json = DATA.read_bytes()
        tampered_payload = json.loads(original_json.decode("utf-8"))
        tampered_payload["price_basis"]["input_per_million_usd"] = "5.0"
        tampered_json = json.dumps(tampered_payload).encode("utf-8")

        real_read_bytes = Path.read_bytes

        def read_tampered_source(path: Path) -> bytes:
            if path.resolve() == DATA.resolve():
                return tampered_json
            return real_read_bytes(path)

        with patch.object(Path, "read_bytes", autospec=True, side_effect=read_tampered_source):
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                load_rate_basis()
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                verify_figure()
            with self.assertRaisesRegex(ValueError, "missing the bound source SHA-256"):
                verify_figure(expected_sha256=None)
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                exit_code = main(["--check"])
            self.assertEqual(exit_code, 1)
            self.assertIn("SHA-256", stderr.getvalue())

        # Invalid rate relationship (cached >= uncached) rejected even without pinned SHA-256
        inverted_payload = json.loads(original_json.decode("utf-8"))
        inverted_payload["price_basis"]["cached_input_per_million_usd"] = "2.5"
        inverted_json = json.dumps(inverted_payload).encode("utf-8")

        def read_inverted_source(path: Path) -> bytes:
            if path.resolve() == DATA.resolve():
                return inverted_json
            return real_read_bytes(path)

        with patch.object(Path, "read_bytes", autospec=True, side_effect=read_inverted_source):
            with self.assertRaisesRegex(ValueError, "strictly lower"):
                load_rate_basis(expected_sha256=None)

        # In-memory rate change alters generated SVG deterministically
        altered_rates = replace(self.rates, input_per_million_usd=Decimal("5.0"))
        self.assertNotEqual(render_svg(altered_rates), self.committed_text)

    def test_adversarial_output_svg_tampering_fails_verification(self):
        real_read_bytes = Path.read_bytes
        mutations = (
            ("changed_number", self.committed_text.replace("needs &gt;45% cut", "needs &gt;44% cut", 1)),
            ("trailing_space", self.committed_text + " "),
            ("corrupted_sha", self.committed_text.replace(SOURCE_SHA256, "0" * 64)),
        )
        for name, mutated_svg in mutations:
            mutated_bytes = mutated_svg.encode("utf-8")

            def read_tampered_output(path: Path, payload: bytes = mutated_bytes) -> bytes:
                if path.resolve() == OUTPUT.resolve():
                    return payload
                return real_read_bytes(path)

            with self.subTest(mutation=name):
                with patch.object(Path, "read_bytes", autospec=True, side_effect=read_tampered_output):
                    with self.assertRaises(ValueError):
                        verify_figure()
                    stderr = io.StringIO()
                    with redirect_stderr(stderr):
                        exit_code = main(["--check"])
                    self.assertEqual(exit_code, 1)
                    self.assertTrue(stderr.getvalue().strip())

        missing = ROOT / "figures/does-not-exist-breakeven.svg"
        with self.assertRaises(ValueError):
            verify_figure(output_path=missing)
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            self.assertEqual(main(["--check", "--output", str(missing)]), 1)


if __name__ == "__main__":
    unittest.main()
