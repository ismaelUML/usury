from __future__ import annotations

from dataclasses import dataclass

from usury._core import PyAstDelta, PyCouplingPair
from usury.calibration import CalibrationReport, ScoredHotspot
from usury.config import UsuryConfig


@dataclass(frozen=True)
class TouchedFileImpact:
    path: str
    hotspot: ScoredHotspot | None
    rank: int | None
    is_essential: bool
    ast_delta: PyAstDelta | None

    @property
    def max_func_cog_delta(self) -> int | None:
        if self.ast_delta is None:
            return None
        if self.ast_delta.before_max_func_cog is None or self.ast_delta.after_max_func_cog is None:
            return None
        return self.ast_delta.after_max_func_cog - self.ast_delta.before_max_func_cog

    @property
    def sloc_delta(self) -> int | None:
        if self.ast_delta is None:
            return None
        if self.ast_delta.before_sloc is None or self.ast_delta.after_sloc is None:
            return None
        return self.ast_delta.after_sloc - self.ast_delta.before_sloc


@dataclass(frozen=True)
class MissingPartnerWarning:
    changed_file: str
    missing_partner: str
    co_changes: int
    confidence: float


@dataclass(frozen=True)
class DiffImpactReport:
    base_ref: str
    head_ref: str | None
    touched_files: list[TouchedFileImpact]
    missing_partners: list[MissingPartnerWarning]
    critical_hotspot_hits: int
    complexity_regressions: int


def evaluate_diff_impact(
    base_ref: str,
    head_ref: str | None,
    changed_files: list[str],
    ast_deltas: list[PyAstDelta],
    ranked_hotspots: list[ScoredHotspot],
    coupling_pairs: list[PyCouplingPair],
    config: UsuryConfig,
) -> DiffImpactReport:
    hotspot_by_path: dict[str, tuple[int, ScoredHotspot]] = {
        item.snapshot.path: (idx + 1, item) for idx, item in enumerate(ranked_hotspots)
    }
    delta_by_path: dict[str, PyAstDelta] = {d.path: d for d in ast_deltas}
    changed_set = set(changed_files)

    touched: list[TouchedFileImpact] = []
    critical_hits = 0
    regressions = 0

    for path in changed_files:
        if config.is_ignored(path):
            continue
        rank_item = hotspot_by_path.get(path)
        rank = rank_item[0] if rank_item else None
        hs = rank_item[1] if rank_item else None
        delta = delta_by_path.get(path)
        essential = config.is_essential(path)

        # Solo incluimos en el reporte de impacto archivos con historia o delta AST soportado
        if hs is None and delta is None:
            continue

        impact = TouchedFileImpact(
            path=path,
            hotspot=hs,
            rank=rank,
            is_essential=essential,
            ast_delta=delta,
        )
        touched.append(impact)

        if hs is not None and not essential and hs.score >= config.hotspot_score_threshold:
            critical_hits += 1
        if impact.max_func_cog_delta is not None and impact.max_func_cog_delta > 0:
            regressions += 1

    touched.sort(
        key=lambda t: (
            t.hotspot.score if t.hotspot else -1.0,
            t.max_func_cog_delta or 0,
        ),
        reverse=True,
    )

    # Detecta "olvidos" de acoplamiento temporal: si tocaste A y P(B|A) es alta,
    # pero B no aparece en el diff, vale avisar antes del merge.
    missing: list[MissingPartnerWarning] = []
    seen_warnings: set[tuple[str, str]] = set()
    min_conf = config.min_missing_coupling_conf

    for pair in coupling_pairs:
        a_in = pair.file_a in changed_set
        b_in = pair.file_b in changed_set
        if a_in and not b_in and pair.confidence_a_to_b >= min_conf:
            key = (pair.file_a, pair.file_b)
            if key not in seen_warnings and not config.is_ignored(pair.file_b):
                seen_warnings.add(key)
                missing.append(
                    MissingPartnerWarning(
                        changed_file=pair.file_a,
                        missing_partner=pair.file_b,
                        co_changes=pair.co_changes,
                        confidence=pair.confidence_a_to_b,
                    )
                )
        elif b_in and not a_in and pair.confidence_b_to_a >= min_conf:
            key = (pair.file_b, pair.file_a)
            if key not in seen_warnings and not config.is_ignored(pair.file_a):
                seen_warnings.add(key)
                missing.append(
                    MissingPartnerWarning(
                        changed_file=pair.file_b,
                        missing_partner=pair.file_a,
                        co_changes=pair.co_changes,
                        confidence=pair.confidence_b_to_a,
                    )
                )

    missing.sort(key=lambda m: (m.confidence * m.co_changes), reverse=True)

    return DiffImpactReport(
        base_ref=base_ref,
        head_ref=head_ref,
        touched_files=touched,
        missing_partners=missing,
        critical_hotspot_hits=critical_hits,
        complexity_regressions=regressions,
    )


def render_diff_markdown(report: DiffImpactReport, cal: CalibrationReport) -> str:
    """Genera Markdown limpio listo para comentar automaticamente en un PR de GitHub."""
    ref_label = f"`{report.base_ref}..{report.head_ref}`" if report.head_ref else f"`{report.base_ref}` -> working tree"
    lines = [
        f"## Usury PR Impact ({ref_label})",
        "",
        (
            f"> Calibrated on this repo (`T1->T2` Spearman `ρ={cal.backtest_rho:+.2f}`, "
            f"Top 20% captures **{cal.top20_bug_capture*100:.0f}%** of future fixes, "
            f"confidence: **{cal.confidence.upper()}**)."
        ),
        "",
    ]

    if not report.touched_files:
        lines.append("No tracked Python/Rust files with hotspot history or AST changes in this diff.")
        return "\n".join(lines)

    lines.extend(
        [
            "### Touched Files & Complexity Delta",
            "",
            "| File | Score (Rank) | MaxFnCog Delta | SLOC Delta | Hist. Fixes | Notes |",
            "|---|---:|---:|---:|---:|---|",
        ]
    )

    for t in report.touched_files:
        score_str = f"{t.hotspot.score*100:.0f} (#{t.rank})" if t.hotspot and t.rank else "new/low"
        if t.ast_delta and t.ast_delta.after_max_func_cog is not None:
            before_c = t.ast_delta.before_max_func_cog
            after_c = t.ast_delta.after_max_func_cog
            if before_c is None:
                cog_str = f"new ({after_c})"
            else:
                diff_c = after_c - before_c
                cog_str = f"{before_c} -> {after_c} ({diff_c:+d})"
        else:
            cog_str = "n/a"

        sloc_str = f"{t.sloc_delta:+d}" if t.sloc_delta is not None else "n/a"
        fixes_str = (
            f"{t.hotspot.snapshot.fix_commits} ({t.hotspot.snapshot.fix_ratio*100:.0f}%)"
            if t.hotspot
            else "-"
        )
        notes = []
        if t.is_essential:
            notes.append("`essential`")
        if t.hotspot:
            notes.append(t.hotspot.dominant_pillar)
        lines.append(
            f"| `{t.path}` | {score_str} | {cog_str} | {sloc_str} | {fixes_str} | {', '.join(notes) or '-'} |"
        )

    if report.missing_partners:
        lines.extend(
            [
                "",
                "### Potential Missing Co-Changes",
                "",
                "Historically, these files frequently changed together with files in your diff:",
                "",
            ]
        )
        for m in report.missing_partners[:8]:
            lines.append(
                f"- You changed `{m.changed_file}`, which co-changed with **`{m.missing_partner}`** "
                f"in **{m.confidence*100:.0f}%** of past commits ({m.co_changes}x)."
            )

    return "\n".join(lines)
