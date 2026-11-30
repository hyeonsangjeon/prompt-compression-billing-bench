"""Generate the analytical cache-invalidation break-even figure as pure SVG."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from html import escape
import json
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET

from .eda_report import scan_public_text
from .protection import digest


ROOT = Path(__file__).resolve().parents[1]
SOURCE_RELPATH = "data/experiment/outcome-cost-accounting.json"
DATA = ROOT / SOURCE_RELPATH
SOURCE_SHA256 = "391fd210229f568130586ab0fb495225234c8729abc8297db6f7561169f63e06"
OUTPUT = ROOT / "figures/cache-invalidation-breakeven.svg"

SVG_WIDTH = 1000
SVG_HEIGHT = 580

PLOT_LEFT = 92
PLOT_TOP = 114
PLOT_WIDTH = 560
PLOT_HEIGHT = 350
PLOT_RIGHT = PLOT_LEFT + PLOT_WIDTH
PLOT_BOTTOM = PLOT_TOP + PLOT_HEIGHT

ZERO = Decimal("0")
ONE = Decimal("1")
HALF = Decimal("0.5")
HUNDRED = Decimal("100")
DEFAULT_EXTRA_OUTPUT_RATIO = Decimal("0.05")
PARTIAL_RETAINED_FRACTION = HALF

SVG_NAMESPACE = "http://www.w3.org/2000/svg"
FORBIDDEN_TAGS = frozenset({
    "script",
    "foreignobject",
    "image",
    "iframe",
    "object",
    "embed",
    "set",
})


@dataclass(frozen=True)
class RateBasis:
    """Fixed historical pricing basis read from outcome-cost-accounting.json."""

    input_per_million_usd: Decimal
    cached_input_per_million_usd: Decimal
    output_per_million_usd: Decimal
    source_path: str
    source_sha256: str
    tasks: int
    repetitions_per_condition: int

    @property
    def cache_discount(self) -> Decimal:
        return ONE - (self.cached_input_per_million_usd / self.input_per_million_usd)

    @property
    def uncached_to_cached_ratio(self) -> Decimal:
        return self.input_per_million_usd / self.cached_input_per_million_usd

    @property
    def output_to_uncached_ratio(self) -> Decimal:
        return self.output_per_million_usd / self.input_per_million_usd

    @property
    def output_to_cached_ratio(self) -> Decimal:
        return self.output_per_million_usd / self.cached_input_per_million_usd


def _parse_positive_decimal(raw: object, field: str) -> Decimal:
    if not isinstance(raw, str):
        raise ValueError(f"Rate basis field must be a decimal string: {field}")
    try:
        value = Decimal(raw)
    except InvalidOperation as error:
        raise ValueError(f"Invalid decimal for {field}") from error
    if not value.is_finite() or value <= ZERO:
        raise ValueError(f"Rate basis field must be finite and positive: {field}")
    return value


def _validate_unit_interval(value: Decimal, name: str) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise ValueError(f"{name} must be a finite Decimal")
    if value < ZERO or value > ONE:
        raise ValueError(f"{name} must be within [0, 1]")
    return value


def load_rate_basis(
    path: Path = DATA,
    *,
    expected_sha256: str | None = SOURCE_SHA256,
) -> RateBasis:
    """Read and validate the fixed pricing basis without modifying the source file."""
    if path.is_symlink():
        raise ValueError("Rate-basis source must not be a symlink")
    raw_bytes = path.read_bytes()
    actual_sha256 = digest(raw_bytes)
    if expected_sha256 is not None and actual_sha256 != expected_sha256:
        raise ValueError("Source rate-basis SHA-256 changed")

    payload = json.loads(raw_bytes.decode("utf-8"))
    if (
        not isinstance(payload, dict)
        or payload.get("schema_version") != 1
        or payload.get("kind") != "sanitized_outcome_cost_accounting"
    ):
        raise ValueError("Unexpected outcome-cost-accounting contract")

    price_basis = payload.get("price_basis")
    if not isinstance(price_basis, dict):
        raise ValueError("Missing price_basis in outcome-cost-accounting")
    if price_basis.get("kind") != "provider_usage_times_fixed_rates_not_invoice_reconciliation":
        raise ValueError("Unexpected price_basis kind")

    input_rate = _parse_positive_decimal(
        price_basis.get("input_per_million_usd"), "input_per_million_usd"
    )
    cached_rate = _parse_positive_decimal(
        price_basis.get("cached_input_per_million_usd"), "cached_input_per_million_usd"
    )
    output_rate = _parse_positive_decimal(
        price_basis.get("output_per_million_usd"), "output_per_million_usd"
    )
    if cached_rate >= input_rate:
        raise ValueError("Cached input rate must be strictly lower than uncached input rate")

    cohort = payload.get("completed_cohort")
    if not isinstance(cohort, dict):
        raise ValueError("Missing completed_cohort metadata")
    tasks = cohort.get("tasks")
    repetitions = cohort.get("repetitions_per_condition")
    if type(tasks) is not int or tasks <= 0 or type(repetitions) is not int or repetitions <= 0:
        raise ValueError("Invalid completed_cohort sample counts")

    return RateBasis(
        input_per_million_usd=input_rate,
        cached_input_per_million_usd=cached_rate,
        output_per_million_usd=output_rate,
        source_path=SOURCE_RELPATH,
        source_sha256=actual_sha256,
        tasks=tasks,
        repetitions_per_condition=repetitions,
    )


def breakeven_input_reduction(
    baseline_cache_hit_rate: Decimal,
    rates: RateBasis,
    *,
    retained_cache_fraction: Decimal = ZERO,
    extra_output_ratio: Decimal = ZERO,
) -> Decimal:
    """Return exact required total input-token reduction r*(h) to break even.

    Model per unit baseline input token:
      Baseline cost:    (1 - h) * p_in + h * p_cached = p_in * (1 - d * h)
      Compressed cost:  (1 - r) * p_in * (1 - d * h') + delta_out * p_out
    where d = 1 - p_cached / p_in, h' = retained_cache_fraction * h,
    and delta_out = extra_output_ratio relative to baseline input volume.
    """
    h = _validate_unit_interval(baseline_cache_hit_rate, "baseline_cache_hit_rate")
    retained = _validate_unit_interval(retained_cache_fraction, "retained_cache_fraction")
    if not isinstance(extra_output_ratio, Decimal) or not extra_output_ratio.is_finite() or extra_output_ratio < ZERO:
        raise ValueError("extra_output_ratio must be a finite non-negative Decimal")

    discount = rates.cache_discount
    h_prime = retained * h
    numerator = discount * (h - h_prime) + extra_output_ratio * rates.output_to_uncached_ratio
    denominator = ONE - discount * h_prime
    return numerator / denominator


def breakeven_full_invalidation(baseline_cache_hit_rate: Decimal, rates: RateBasis) -> Decimal:
    """Full cache invalidation (h -> 0): r*(h) = d * h (= 0.90 * h at 10:1)."""
    return breakeven_input_reduction(
        baseline_cache_hit_rate,
        rates,
        retained_cache_fraction=ZERO,
        extra_output_ratio=ZERO,
    )


def breakeven_partial_degradation(
    baseline_cache_hit_rate: Decimal,
    rates: RateBasis,
    *,
    retained_cache_fraction: Decimal = PARTIAL_RETAINED_FRACTION,
) -> Decimal:
    """Partial cache degradation (half cache lost, h' = 0.5*h): r*(h) = 0.45*h / (1 - 0.45*h)."""
    return breakeven_input_reduction(
        baseline_cache_hit_rate,
        rates,
        retained_cache_fraction=retained_cache_fraction,
        extra_output_ratio=ZERO,
    )


def breakeven_output_penalty(
    baseline_cache_hit_rate: Decimal,
    rates: RateBasis,
    *,
    extra_output_ratio: Decimal = DEFAULT_EXTRA_OUTPUT_RATIO,
) -> Decimal:
    """Full invalidation plus extra output tokens relative to baseline input volume."""
    return breakeven_input_reduction(
        baseline_cache_hit_rate,
        rates,
        retained_cache_fraction=ZERO,
        extra_output_ratio=extra_output_ratio,
    )


def output_penalty_ceiling_hit_rate(
    rates: RateBasis,
    *,
    extra_output_ratio: Decimal = DEFAULT_EXTRA_OUTPUT_RATIO,
) -> Decimal:
    """Exact baseline cache hit rate h where the output-penalty curve reaches r*(h) = 100%."""
    if not isinstance(extra_output_ratio, Decimal) or not extra_output_ratio.is_finite() or extra_output_ratio < ZERO:
        raise ValueError("extra_output_ratio must be a finite non-negative Decimal")
    return (ONE - extra_output_ratio * rates.output_to_uncached_ratio) / rates.cache_discount


def _px(hit_rate: Decimal) -> float:
    return PLOT_LEFT + float(hit_rate) * PLOT_WIDTH


def _py(reduction: Decimal) -> float:
    return PLOT_BOTTOM - float(reduction) * PLOT_HEIGHT


def _fmt_percent(fraction: Decimal, decimals: int = 0) -> str:
    pct = fraction * HUNDRED
    quant = Decimal("1") if decimals == 0 else Decimal("1").scaleb(-decimals)
    rounded = pct.quantize(quant, rounding=ROUND_HALF_UP)
    return f"{rounded}%"


def _fmt_compact_number(value: Decimal) -> str:
    if value == value.to_integral_value():
        return str(int(value))
    return format(value.normalize(), "f")


def _fmt_usd(value: Decimal) -> str:
    return f"${value.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}"


def _polyline_points(points: list[tuple[Decimal, Decimal]]) -> str:
    return " ".join(f"{_px(x):.2f},{_py(y):.2f}" for x, y in points)


def validate_svg_security(
    svg_text: str,
    source: str = "figures/cache-invalidation-breakeven.svg",
) -> ET.Element:
    """Verify XML well-formedness, zero active/external content, geometry, and leak hygiene."""
    scan_public_text(svg_text, source)
    if re.search(
        r"<!DOCTYPE|<!ENTITY|<\?xml-stylesheet|@import|expression\s*\(",
        svg_text,
        re.IGNORECASE,
    ):
        raise ValueError(f"Active or disallowed SVG construct: {source}")

    without_namespace = svg_text.replace(SVG_NAMESPACE, "")
    if re.search(r"https?://", without_namespace, re.IGNORECASE):
        raise ValueError(f"External URL in SVG: {source}")
    for target in re.findall(r"url\s*\(([^)]*)\)", svg_text, re.IGNORECASE):
        if not target.strip(" \t\r\n\"'").startswith("#"):
            raise ValueError(f"External SVG resource reference: {source}")

    try:
        root = ET.fromstring(svg_text.encode("utf-8"))
    except ET.ParseError as error:
        raise ValueError(f"Invalid SVG XML: {source}") from error

    if root.attrib.get("role") != "img" or root.attrib.get("aria-labelledby") != "title desc":
        raise ValueError(f"Missing SVG accessibility role or aria-labelledby: {source}")
    if root.attrib.get("width") != str(SVG_WIDTH) or root.attrib.get("height") != str(SVG_HEIGHT):
        raise ValueError(f"Unexpected SVG dimensions: {source}")
    if root.attrib.get("viewBox") != f"0 0 {SVG_WIDTH} {SVG_HEIGHT}":
        raise ValueError(f"Unexpected SVG viewBox: {source}")

    has_title = False
    has_desc = False
    has_tabular_nums = False
    visible_text: list[str] = []

    for element in root.iter():
        tag = element.tag.rsplit("}", 1)[-1]
        lower_tag = tag.lower()
        if lower_tag.startswith("animate") or lower_tag in FORBIDDEN_TAGS:
            raise ValueError(f"Active or external SVG element <{tag}>: {source}")
        for attr, val in element.attrib.items():
            attr_name = attr.rsplit("}", 1)[-1].lower()
            if attr_name.startswith("on") or (attr_name == "href" and not val.startswith("#")):
                raise ValueError(f"Active or external SVG attribute {attr_name}: {source}")
            scan_public_text(val, source)
        if lower_tag == "title" and element.attrib.get("id") == "title":
            has_title = True
        elif lower_tag == "desc" and element.attrib.get("id") == "desc":
            has_desc = True
        if element.attrib.get("font-variant-numeric") == "tabular-nums":
            has_tabular_nums = True
        if lower_tag == "text":
            visible_text.append("".join(element.itertext()))
            if "x" in element.attrib and "y" in element.attrib:
                x = float(element.attrib["x"])
                y = float(element.attrib["y"])
                if not (0 <= x <= SVG_WIDTH and 0 <= y <= SVG_HEIGHT):
                    raise ValueError(f"SVG text outside canvas bounds: ({x}, {y})")
        elif lower_tag == "rect":
            x = float(element.attrib.get("x", "0"))
            y = float(element.attrib.get("y", "0"))
            width = float(element.attrib["width"])
            height = float(element.attrib["height"])
            if x < 0 or y < 0 or x + width > SVG_WIDTH + 0.01 or y + height > SVG_HEIGHT + 0.01:
                raise ValueError(f"SVG rect outside canvas bounds: {source}")

    if not (has_title and has_desc and has_tabular_nums):
        raise ValueError(f"Missing required title, desc, or tabular-nums in SVG: {source}")

    scan_public_text(" ".join(root.itertext()), source)
    scan_public_text("\n".join(visible_text), source)
    return root


def _text(
    elements: list[str],
    x: float,
    y: float,
    value: str,
    *,
    size: float = 12,
    weight: int = 400,
    fill: str = "#17202a",
    anchor: str | None = None,
    transform: str | None = None,
) -> None:
    attrs = [
        f'x="{x:.2f}"' if isinstance(x, float) and not x.is_integer() else f'x="{int(x)}"',
        f'y="{y:.2f}"' if isinstance(y, float) and not y.is_integer() else f'y="{int(y)}"',
        f'font-size="{size:g}"',
    ]
    if weight != 400:
        attrs.append(f'font-weight="{weight}"')
    attrs.append(f'fill="{fill}"')
    if anchor:
        attrs.append(f'text-anchor="{anchor}"')
    if transform:
        attrs.append(f'transform="{transform}"')
    elements.append(f'<text {" ".join(attrs)}>{escape(value)}</text>')


def render_svg(rates: RateBasis) -> str:
    """Render the publication-grade 1000x580 pure-SVG analytical break-even chart."""
    title = "When Prompt Compression Raises Your Bill: Cache-Invalidation Break-Even"
    in_usd = _fmt_usd(rates.input_per_million_usd)
    cached_usd = _fmt_usd(rates.cached_input_per_million_usd)
    out_usd = _fmt_usd(rates.output_per_million_usd)
    ratio_label = f"{_fmt_compact_number(rates.uncached_to_cached_ratio)}:1"
    out_cached_mult = f"{_fmt_compact_number(rates.output_to_cached_ratio)}x"
    discount_str = f"{rates.cache_discount.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}"
    half_discount_str = f"{(rates.cache_discount * PARTIAL_RETAINED_FRACTION).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}"
    output_shift = DEFAULT_EXTRA_OUTPUT_RATIO * rates.output_to_uncached_ratio
    output_shift_str = f"{output_shift.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}"
    extra_out_pct = _fmt_percent(DEFAULT_EXTRA_OUTPUT_RATIO, 0)

    r_full_50 = breakeven_full_invalidation(Decimal("0.5"), rates)
    r_full_80 = breakeven_full_invalidation(Decimal("0.8"), rates)
    r_full_90 = breakeven_full_invalidation(Decimal("0.9"), rates)
    r_full_100 = breakeven_full_invalidation(ONE, rates)

    r_part_50 = breakeven_partial_degradation(Decimal("0.5"), rates)
    r_part_80 = breakeven_partial_degradation(Decimal("0.8"), rates)
    h_out_ceiling = output_penalty_ceiling_hit_rate(rates)
    r_out_0 = breakeven_output_penalty(ZERO, rates)

    subtitle_line_1 = (
        f"ANALYTICAL MODEL (formula-derived from fixed {ratio_label} rates: "
        f"{in_usd} uncached / {cached_usd} cached / {out_usd} output per 1M)"
    )
    subtitle_line_2 = (
        "NOT measured provider cache behavior or reconciled invoices · "
        "Curves show required TOTAL input-token reduction r*(h) to break even"
    )
    description = (
        f"ANALYTICAL MODEL (formula-derived from fixed {ratio_label} rates: "
        f"{in_usd} uncached / {cached_usd} cached / {out_usd} output per 1M; "
        "NOT measured provider cache behavior). "
        f"Plots required total input-token reduction r*(h) against baseline cache hit rate h: "
        f"full cache invalidation r*(h) = {discount_str}*h "
        f"({_fmt_percent(r_full_50)} at h=50%, {_fmt_percent(r_full_80)} at h=80%, {_fmt_percent(r_full_90)} at h=90%), "
        f"partial degradation keeping half of cache r*(h) = {half_discount_str}*h / (1 - {half_discount_str}*h), "
        f"and full invalidation with +{extra_out_pct} extra output tokens at {out_usd}/1M ({out_cached_mult} cached input). "
        f"Separate verified 1st-study context ({rates.tasks} tasks, {rates.repetitions_per_condition} run): "
        "48.0% changed-span token cut -> 14 lower, 9 higher cost; "
        "Cache-reuse follow-up: 0 valid cycles (no cache effect measured)."
    )

    # Curve 1: Full cache invalidation (0 -> 1)
    full_points = [(ZERO, ZERO), (ONE, min(r_full_100, ONE))]

    # Curve 2: Partial cache degradation (sampled at 2% steps in exact Decimal)
    partial_points = [
        (Decimal(step) / HUNDRED, min(breakeven_partial_degradation(Decimal(step) / HUNDRED, rates), ONE))
        for step in range(0, 101, 2)
    ]

    # Curve 3: Output penalty clipped cleanly to the [0, 1] x [0, 1] plot window
    output_points: list[tuple[Decimal, Decimal]] = []
    if r_out_0 < ONE:
        end_h = min(ONE, h_out_ceiling)
        end_r = min(ONE, breakeven_output_penalty(end_h, rates))
        output_points = [(ZERO, r_out_0), (end_h, end_r)]

    # Shaded regions split by the primary full-invalidation frontier
    r_end_clamped = min(r_full_100, ONE)
    green_poly = _polyline_points([(ZERO, ZERO), (ONE, r_end_clamped), (ONE, ONE), (ZERO, ONE)])
    red_poly = _polyline_points([(ZERO, ZERO), (ONE, r_end_clamped), (ONE, ZERO)])

    elements: list[str] = [
        (
            f'<svg xmlns="{SVG_NAMESPACE}" width="{SVG_WIDTH}" height="{SVG_HEIGHT}" '
            f'viewBox="0 0 {SVG_WIDTH} {SVG_HEIGHT}" role="img" aria-labelledby="title desc">'
        ),
        f'<title id="title">{escape(title)}</title>',
        f'<desc id="desc">{escape(description)}</desc>',
        (
            f"<metadata>source-rate-basis:{escape(rates.source_path)};"
            f"source-sha256:{escape(rates.source_sha256)};"
            "model-kind:analytical-formula-derived-not-measured</metadata>"
        ),
        f'<rect width="{SVG_WIDTH}" height="{SVG_HEIGHT}" fill="#ffffff"/>',
        '<g font-family="Arial, Helvetica, sans-serif" font-variant-numeric="tabular-nums" fill="#0f172a">',
    ]

    # Header & prominent analytical-model banner
    _text(elements, 32, 34, title, size=22, weight=700, fill="#0f172a")
    elements.append(
        '<rect x="32" y="46" width="936" height="44" rx="6" fill="#fef3c7" stroke="#b45309" stroke-width="1.2"/>'
    )
    elements.append('<rect x="32" y="46" width="6" height="44" rx="2" fill="#b45309"/>')
    _text(elements, 48, 64, subtitle_line_1, size=12, weight=700, fill="#78350f")
    _text(elements, 48, 81, subtitle_line_2, size=11.3, weight=600, fill="#92400e")

    # Plot background & shaded danger / savings zones
    elements.append(f'<polygon points="{green_poly}" fill="#e6f7ec"/>')
    elements.append(f'<polygon points="{red_poly}" fill="#fdecec"/>')

    # Gridlines & axis ticks (0%, 20%, 40%, 60%, 80%, 100%)
    for pct in range(0, 101, 20):
        frac = Decimal(pct) / HUNDRED
        gx = _px(frac)
        gy = _py(frac)
        if 0 < pct < 100:
            elements.append(
                f'<line x1="{gx:.2f}" y1="{PLOT_TOP}" x2="{gx:.2f}" y2="{PLOT_BOTTOM}" '
                'stroke="#cbd5e1" stroke-width="1"/>'
            )
            elements.append(
                f'<line x1="{PLOT_LEFT}" y1="{gy:.2f}" x2="{PLOT_RIGHT}" y2="{gy:.2f}" '
                'stroke="#cbd5e1" stroke-width="1"/>'
            )
        elements.append(
            f'<line x1="{gx:.2f}" y1="{PLOT_BOTTOM}" x2="{gx:.2f}" y2="{PLOT_BOTTOM + 5}" '
            'stroke="#334155" stroke-width="1.2"/>'
        )
        elements.append(
            f'<line x1="{PLOT_LEFT - 5}" y1="{gy:.2f}" x2="{PLOT_LEFT}" y2="{gy:.2f}" '
            'stroke="#334155" stroke-width="1.2"/>'
        )
        _text(elements, gx, PLOT_BOTTOM + 20, f"{pct}%", size=11.5, fill="#334155", anchor="middle")
        _text(elements, PLOT_LEFT - 10, gy + 4, f"{pct}%", size=11.5, fill="#334155", anchor="end")

    # Plot frame
    elements.append(
        f'<rect x="{PLOT_LEFT}" y="{PLOT_TOP}" width="{PLOT_WIDTH}" height="{PLOT_HEIGHT}" '
        'fill="none" stroke="#94a3b8" stroke-width="1"/>'
    )
    elements.append(
        f'<path d="M{PLOT_LEFT},{PLOT_TOP} V{PLOT_BOTTOM} H{PLOT_RIGHT}" '
        'fill="none" stroke="#334155" stroke-width="1.6"/>'
    )

    # Axis titles
    _text(
        elements,
        PLOT_LEFT + PLOT_WIDTH / 2,
        PLOT_BOTTOM + 44,
        "Baseline prompt-cache hit rate h (% of input tokens cached before compression)",
        size=12,
        weight=600,
        fill="#1e293b",
        anchor="middle",
    )
    y_mid = PLOT_TOP + PLOT_HEIGHT / 2
    _text(
        elements,
        28,
        y_mid,
        "Required total input-token reduction r (%)",
        size=12,
        weight=600,
        fill="#1e293b",
        anchor="middle",
        transform=f"rotate(-90 28 {y_mid:.0f})",
    )

    # Shaded zone labels (positioned in verified curve-free regions)
    _text(elements, 108, 138, "NET INPUT COST SAVED", size=13, weight=700, fill="#14532d")
    _text(elements, 108, 154, "Above full-invalidation frontier", size=10.8, weight=600, fill="#166534")

    _text(elements, 636, 412, "BILL INCREASES", size=13, weight=700, fill="#991b1b", anchor="end")
    _text(
        elements,
        636,
        429,
        "despite fewer input tokens",
        size=11.5,
        weight=600,
        fill="#991b1b",
        anchor="end",
    )
    _text(
        elements,
        636,
        445,
        "(below full-invalidation frontier)",
        size=10.3,
        fill="#7f1d1d",
        anchor="end",
    )

    # Faint vertical reference guides at h=50% and h=80%
    r_out_50 = breakeven_output_penalty(Decimal("0.5"), rates)
    x50, y50 = _px(Decimal("0.5")), _py(min(r_full_50, ONE))
    x80, y80 = _px(Decimal("0.8")), _py(min(r_full_80, ONE))
    elements.append(
        f'<line x1="{x50:.2f}" y1="{PLOT_BOTTOM}" x2="{x50:.2f}" y2="{y50:.2f}" '
        'stroke="#b91c1c" stroke-width="1" stroke-dasharray="3 3" stroke-opacity="0.45"/>'
    )
    if r_out_50 <= ONE:
        y50_out = _py(r_out_50)
        elements.append(
            f'<line x1="{x50:.2f}" y1="{y50:.2f}" x2="{x50:.2f}" y2="{y50_out:.2f}" '
            'stroke="#6d28d9" stroke-width="1" stroke-dasharray="3 3" stroke-opacity="0.4"/>'
        )
    elements.append(
        f'<line x1="{x80:.2f}" y1="{PLOT_BOTTOM}" x2="{x80:.2f}" y2="{y80:.2f}" '
        'stroke="#b91c1c" stroke-width="1" stroke-dasharray="3 3" stroke-opacity="0.45"/>'
    )

    # Curves (drawn cleanly over gridlines)
    elements.append(
        f'<polyline points="{_polyline_points(partial_points)}" '
        'fill="none" stroke="#1d4ed8" stroke-width="2.5" stroke-dasharray="8 4"/>'
    )
    elements.append(
        f'<polyline points="{_polyline_points(full_points)}" '
        'fill="none" stroke="#b91c1c" stroke-width="3"/>'
    )
    if output_points:
        elements.append(
            f'<polyline points="{_polyline_points(output_points)}" '
            'fill="none" stroke="#6d28d9" stroke-width="2.5" stroke-dasharray="4 3"/>'
        )

    # Annotated callout markers on Curve 1 (h=50%, h=80%, h=90%)
    elements.append(
        f'<circle cx="{x50:.2f}" cy="{y50:.2f}" r="5" fill="#b91c1c" stroke="#ffffff" stroke-width="2"/>'
    )
    elements.append(
        f'<line x1="362" y1="302" x2="{x50 - 5:.2f}" y2="{y50 - 2.3:.2f}" stroke="#b91c1c" stroke-width="1"/>'
    )
    elements.append(
        '<rect x="254" y="272" width="108" height="30" rx="5" fill="#ffffff" stroke="#b91c1c" stroke-width="1.1"/>'
    )
    _text(elements, 262, 285, "h = 50%", size=10.2, weight=700, fill="#991b1b")
    _text(elements, 262, 297, f"needs >{_fmt_percent(r_full_50)} cut", size=10.2, weight=600, fill="#1e293b")

    elements.append(
        f'<circle cx="{x80:.2f}" cy="{y80:.2f}" r="5" fill="#b91c1c" stroke="#ffffff" stroke-width="2"/>'
    )
    elements.append(
        f'<line x1="532" y1="204" x2="{x80 - 4.2:.2f}" y2="{y80 - 4.2:.2f}" stroke="#b91c1c" stroke-width="1"/>'
    )
    elements.append(
        '<rect x="430" y="174" width="102" height="30" rx="5" fill="#ffffff" stroke="#b91c1c" stroke-width="1.1"/>'
    )
    _text(elements, 438, 187, "h = 80%", size=10.2, weight=700, fill="#991b1b")
    _text(elements, 438, 199, f"needs >{_fmt_percent(r_full_80)} cut", size=10.2, weight=600, fill="#1e293b")

    x90, y90 = _px(Decimal("0.9")), _py(min(r_full_90, ONE))
    elements.append(
        f'<circle cx="{x90:.2f}" cy="{y90:.2f}" r="4" fill="#b91c1c" stroke="#ffffff" stroke-width="1.6"/>'
    )
    elements.append(
        f'<line x1="{x90:.2f}" y1="149" x2="{x90:.2f}" y2="{y90 - 4.5:.2f}" stroke="#b91c1c" stroke-width="1"/>'
    )
    elements.append(
        '<rect x="542" y="120" width="100" height="29" rx="5" fill="#ffffff" stroke="#b91c1c" stroke-width="1"/>'
    )
    _text(elements, 550, 132, "h = 90%", size=9.8, weight=700, fill="#991b1b")
    _text(elements, 550, 144, f"needs >{_fmt_percent(r_full_90)} cut", size=9.8, weight=600, fill="#1e293b")

    # Partial degradation marker at h=80%
    xp80, yp80 = _px(Decimal("0.8")), _py(min(r_part_80, ONE))
    elements.append(
        f'<circle cx="{xp80:.2f}" cy="{yp80:.2f}" r="4" fill="#1d4ed8" stroke="#ffffff" stroke-width="1.6"/>'
    )
    elements.append(
        f'<line x1="548" y1="276" x2="{xp80 + 3.5:.2f}" y2="{yp80 + 3.8:.2f}" stroke="#1d4ed8" stroke-width="1"/>'
    )
    elements.append(
        '<rect x="548" y="276" width="98" height="29" rx="5" fill="#ffffff" stroke="#1d4ed8" stroke-width="1"/>'
    )
    _text(elements, 555, 288, "h=80%, h'=0.5h", size=9.6, weight=700, fill="#1e40af")
    _text(elements, 555, 300, f"needs >{_fmt_percent(r_part_80, 1)}", size=9.6, weight=600, fill="#1e293b")

    # Output-penalty callout at h=50% and ceiling marker where r*(h) reaches 100%
    if r_out_50 <= ONE:
        y50_out = _py(r_out_50)
        elements.append(
            f'<circle cx="{x50:.2f}" cy="{y50_out:.2f}" r="4.2" fill="#6d28d9" stroke="#ffffff" stroke-width="1.6"/>'
        )
        elements.append(
            f'<line x1="358" y1="196" x2="{x50 - 4.2:.2f}" y2="{y50_out - 1.5:.2f}" stroke="#6d28d9" stroke-width="1"/>'
        )
        elements.append(
            '<rect x="248" y="172" width="110" height="29" rx="5" fill="#ffffff" stroke="#6d28d9" stroke-width="1"/>'
        )
        _text(elements, 255, 184, f"h = 50% (+{extra_out_pct} out)", size=9.6, weight=700, fill="#5b21b6")
        _text(elements, 255, 196, f"needs >{_fmt_percent(r_out_50)} cut", size=9.6, weight=600, fill="#1e293b")

    if ZERO < h_out_ceiling <= ONE:
        xc = _px(h_out_ceiling)
        elements.append(
            f'<circle cx="{xc:.2f}" cy="{PLOT_TOP}" r="4.5" fill="#6d28d9" stroke="#ffffff" stroke-width="1.8"/>'
        )
        elements.append(
            f'<line x1="474" y1="128" x2="{xc - 5:.2f}" y2="{PLOT_TOP + 2}" stroke="#6d28d9" stroke-width="1"/>'
        )
        _text(
            elements,
            470,
            132,
            f"+{extra_out_pct} output hits 100% at h={_fmt_percent(h_out_ceiling, 1)}",
            size=9.8,
            weight=700,
            fill="#5b21b6",
            anchor="end",
        )

    # Top-right panel: Legend & exact analytical formulas
    elements.append(
        '<rect x="674" y="114" width="294" height="206" rx="8" fill="#f8fafc" stroke="#cbd5e1" stroke-width="1.2"/>'
    )
    _text(elements, 688, 136, "Analytical Break-Even Frontiers", size=12.5, weight=700, fill="#0f172a")
    elements.append('<line x1="688" y1="145" x2="954" y2="145" stroke="#e2e8f0" stroke-width="1"/>')

    # Legend item 1: Output penalty
    elements.append(
        '<line x1="688" y1="164" x2="716" y2="164" stroke="#6d28d9" stroke-width="2.5" stroke-dasharray="4 3"/>'
    )
    _text(elements, 724, 168, f"Full loss + {extra_out_pct} extra output", size=11.3, weight=700, fill="#5b21b6")
    _text(elements, 724, 183, f"r*(h) = {discount_str}h + {output_shift_str}", size=10.3, fill="#334155")
    _text(
        elements,
        724,
        197,
        f"{out_usd}/1M output = {out_cached_mult} cached input",
        size=9.8,
        fill="#475569",
    )

    # Legend item 2: Full cache invalidation
    elements.append('<line x1="688" y1="220" x2="716" y2="220" stroke="#b91c1c" stroke-width="3"/>')
    _text(elements, 724, 224, "Full cache invalidation (h' = 0)", size=11.3, weight=700, fill="#991b1b")
    _text(elements, 724, 239, f"r*(h) = {discount_str}h  ({ratio_label} rate ratio)", size=10.3, fill="#334155")
    _text(
        elements,
        724,
        253,
        f"50% → {_fmt_percent(r_full_50)} | 80% → {_fmt_percent(r_full_80)} | 90% → {_fmt_percent(r_full_90)}",
        size=9.8,
        fill="#475569",
    )

    # Legend item 3: Partial cache degradation
    elements.append(
        '<line x1="688" y1="276" x2="716" y2="276" stroke="#1d4ed8" stroke-width="2.5" stroke-dasharray="8 4"/>'
    )
    _text(elements, 724, 280, "Partial loss (half kept, h' = 0.5h)", size=11.3, weight=700, fill="#1e40af")
    _text(
        elements,
        724,
        295,
        f"r*(h) = {half_discount_str}h / (1 - {half_discount_str}h)",
        size=10.3,
        fill="#334155",
    )
    _text(
        elements,
        724,
        309,
        f"50% → {_fmt_percent(r_part_50, 1)} | 80% → {_fmt_percent(r_part_80, 1)}",
        size=9.8,
        fill="#475569",
    )

    # Bottom-right panel: Clearly separated empirical context box
    elements.append(
        '<rect x="674" y="334" width="294" height="184" rx="8" fill="#f1f5f9" stroke="#64748b" stroke-width="1.4"/>'
    )
    elements.append('<rect x="674" y="334" width="5" height="184" rx="2" fill="#334155"/>')
    _text(elements, 690, 355, "Empirical Context (Separate From Curves)", size=11.8, weight=700, fill="#0f172a")
    elements.append('<line x1="690" y1="364" x2="954" y2="364" stroke="#cbd5e1" stroke-width="1"/>')

    _text(
        elements,
        690,
        382,
        f"Verified 1st-study context ({rates.tasks} tasks, {rates.repetitions_per_condition} run):",
        size=10.5,
        weight=700,
        fill="#1e293b",
    )
    _text(elements, 690, 398, "• 48.0% changed-span token cut (97,723 → 50,824)", size=10.1, fill="#334155")
    _text(elements, 690, 414, "• 23 changed runs: 14 lower, 9 higher cost", size=10.1, fill="#334155")
    _text(elements, 690, 430, "• Not a 48% total-input cut; cache not controlled", size=9.8, fill="#475569")

    elements.append('<line x1="690" y1="441" x2="954" y2="441" stroke="#cbd5e1" stroke-width="1"/>')
    _text(elements, 690, 459, "Cache-reuse follow-up: 0 valid cycles", size=10.5, weight=700, fill="#7c2d12")
    _text(elements, 690, 475, "• 1 attempted, 18 provider calls, 0 cached input", size=10.1, fill="#7c2d12")
    _text(elements, 690, 491, "• No cache effect measured ($0.3089075 calc.)", size=10.1, fill="#7c2d12")
    _text(
        elements,
        690,
        507,
        f"Fixed rates: {in_usd} / {cached_usd} / {out_usd} per 1M (not invoice)",
        size=9.5,
        fill="#475569",
    )

    # Footer with source SHA-256 provenance
    elements.append('<line x1="32" y1="532" x2="968" y2="532" stroke="#e2e8f0" stroke-width="1"/>')
    _text(
        elements,
        32,
        550,
        f"Rate-basis source: {rates.source_path} (SHA-256: {rates.source_sha256})",
        size=10.4,
        fill="#475569",
    )
    _text(
        elements,
        32,
        567,
        "Analytical curves show exact formula break-even frontiers under fixed rates, not measured provider cache behavior or reconciled invoices.",
        size=9.8,
        fill="#64748b",
    )

    elements.append("</g></svg>")
    svg_text = "\n".join(elements) + "\n"
    validate_svg_security(svg_text)
    return svg_text


def write_figure(
    output_path: Path = OUTPUT,
    *,
    data_path: Path = DATA,
    expected_sha256: str | None = SOURCE_SHA256,
) -> dict:
    """Generate, validate, and write the SVG figure."""
    rates = load_rate_basis(data_path, expected_sha256=expected_sha256)
    svg_text = render_svg(rates)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(svg_text, encoding="utf-8")
    return {
        "action": "write",
        "output": output_path.name,
        "source": rates.source_path,
        "source_sha256": rates.source_sha256,
        "svg_sha256": digest(svg_text.encode("utf-8")),
    }


def verify_figure(
    output_path: Path = OUTPUT,
    *,
    data_path: Path = DATA,
    expected_sha256: str | None = SOURCE_SHA256,
) -> dict:
    """Verify byte-exact match, source SHA-256 binding, and SVG safety."""
    rates = load_rate_basis(data_path, expected_sha256=expected_sha256)
    expected_svg = render_svg(rates)
    if output_path.is_symlink() or not output_path.is_file():
        raise ValueError(f"Missing or invalid SVG output: {output_path.name}")
    actual_bytes = output_path.read_bytes()
    expected_bytes = expected_svg.encode("utf-8")
    actual_text = actual_bytes.decode("utf-8")
    validate_svg_security(actual_text, output_path.name)
    if f"source-sha256:{rates.source_sha256}" not in actual_text or f"SHA-256: {rates.source_sha256}" not in actual_text:
        raise ValueError("Committed SVG is missing the bound source SHA-256")
    if actual_bytes != expected_bytes:
        raise ValueError(f"Generated cache break-even figure differs: {output_path.name}")
    return {
        "action": "check",
        "status": "ok",
        "output": output_path.name,
        "source": rates.source_path,
        "source_sha256": rates.source_sha256,
        "svg_sha256": digest(actual_bytes),
    }


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true", help="Generate and write the SVG figure.")
    mode.add_argument("--check", action="store_true", help="Verify committed SVG matches source and generator.")
    parser.add_argument("--output", type=Path, default=OUTPUT, help=argparse.SUPPRESS)
    parser.add_argument("--source", type=Path, default=DATA, help=argparse.SUPPRESS)
    args = parser.parse_args(arguments)

    try:
        if args.write:
            result = write_figure(args.output, data_path=args.source)
        else:
            result = verify_figure(args.output, data_path=args.source)
    except (ValueError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
