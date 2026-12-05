from __future__ import annotations

from dataclasses import dataclass

from usury._core import PyAstDelta, PyCouplingPair
from usury.calibration import CalibrationReport, ScoredHotspot
from usury.config import UsuryConfig
from usury.coverage import FileCoverage


@dataclass(frozen=True)
class TouchedFileImpact:
    path: str
    hotspot: ScoredHotspot | None
    rank: int | None
    is_essential: bool
    ast_delta: PyAstDelta | None
    is_interface: bool = False
    coverage: float | None = None
    is_blind_hotspot: bool = False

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
    changed_is_interface: bool = False
    partner_is_interface: bool = False


@dataclass(frozen=True)
class DiffImpactReport:
    base_ref: str
    head_ref: str | None
    touched_files: list[TouchedFileImpact]
    missing_partners: list[MissingPartnerWarning]
    critical_hotspot_hits: int
    complexity_regressions: int
    contract_changes: int = 0
    blind_hotspot_hits: int = 0


def classify_coupling_kind(
    file_a: str,
    file_b: str,
    interface_paths: set[str],
) -> str:
    a_iface = file_a in interface_paths
    b_iface = file_b in interface_paths
    if a_iface and b_iface:
        return "interface-interface"
    if a_iface or b_iface:
        return "interface-src"
    return "src-src"


def evaluate_diff_impact(
    base_ref: str,
    head_ref: str | None,
    changed_files: list[str],
    ast_deltas: list[PyAstDelta],
    ranked_hotspots: list[ScoredHotspot],
    coupling_pairs: list[PyCouplingPair],
    config: UsuryConfig,
    coverage_by_file: dict[str, FileCoverage] | None = None,
) -> DiffImpactReport:
    hotspot_by_path: dict[str, tuple[int, ScoredHotspot]] = {
        item.snapshot.path: (idx + 1, item) for idx, item in enumerate(ranked_hotspots)
    }
    delta_by_path: dict[str, PyAstDelta] = {d.path: d for d in ast_deltas}
    cov_map = coverage_by_file or {}
    changed_set = set(changed_files)
    interface_paths: set[str] = {
        item.snapshot.path
        for item in ranked_hotspots
        if item.is_interface or config.is_interface(item.snapshot.path, getattr(item.snapshot, "is_interface", False))
    }
    for d in ast_deltas:
        if config.is_interface(d.path, bool(getattr(d, "is_interface", False))):
            interface_paths.add(d.path)

    touched: list[TouchedFileImpact] = []
    critical_hits = 0
    regressions = 0
    contract_changes = 0
    blind_hits = 0

    for path in changed_files:
        if config.is_ignored(path):
            continue
        rank_item = hotspot_by_path.get(path)
        rank = rank_item[0] if rank_item else None
        hs = rank_item[1] if rank_item else None
        delta = delta_by_path.get(path)
        essential = config.is_essential(path)
        is_iface = path in interface_paths or config.is_interface(path)
        fcov = cov_map.get(path)
        cov_rate = fcov.line_rate if fcov is not None else None
        is_blind = bool(
            hs is not None
            and not is_iface
            and not essential
            and hs.score >= config.hotspot_score_threshold
            and cov_rate is not None
            and cov_rate < config.low_coverage_threshold
        )

        # Solo incluimos en el reporte de impacto archivos con historia o delta AST soportado
        if hs is None and delta is None:
            continue

        impact = TouchedFileImpact(
            path=path,
            hotspot=hs,
            rank=rank,
            is_essential=essential,
            ast_delta=delta,
            is_interface=is_iface,
            coverage=cov_rate,
            is_blind_hotspot=is_blind,
        )
        touched.append(impact)

        if is_iface:
            contract_changes += 1
        if is_blind:
            blind_hits += 1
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
                        changed_is_interface=pair.file_a in interface_paths,
                        partner_is_interface=pair.file_b in interface_paths,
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
                        changed_is_interface=pair.file_b in interface_paths,
                        partner_is_interface=pair.file_a in interface_paths,
                    )
                )

    missing.sort(
        key=lambda m: (1 if m.changed_is_interface else 0, m.confidence * m.co_changes),
        reverse=True,
    )

    return DiffImpactReport(
        base_ref=base_ref,
        head_ref=head_ref,
        touched_files=touched,
        missing_partners=missing,
        critical_hotspot_hits=critical_hits,
        complexity_regressions=regressions,
        contract_changes=contract_changes,
        blind_hotspot_hits=blind_hits,
    )


def render_diff_markdown(report: DiffImpactReport, cal: CalibrationReport) -> str:
    """Genera Markdown limpio listo para comentar automaticamente en un PR de GitHub."""
    ref_label = f"`{report.base_ref}..{report.head_ref}`" if report.head_ref else f"`{report.base_ref}` -> working tree"
    mode_tag = "Rolling OOS `T2->T3`" if cal.validation_mode == "rolling-oos" else "`T1->T2`"
    lines = [
        f"## Usury PR Impact ({ref_label})",
        "",
        (
            f"> Calibrated on this repo ({mode_tag} Spearman `rho={cal.backtest_rho:+.2f}`, "
            f"Top 20% captures **{cal.top20_bug_capture*100:.0f}%** of future fixes, "
            f"confidence: **{cal.confidence.upper()}**)."
        ),
        "",
    ]

    if not report.touched_files:
        lines.append("No tracked source files with hotspot history or AST changes in this diff.")
        return "\n".join(lines)

    has_cov = any(t.coverage is not None for t in report.touched_files)
    if has_cov:
        lines.extend(
            [
                "### Touched Files & Complexity Delta",
                "",
                "| File | Score (Rank) | MaxFnCog Delta | SLOC Delta | Coverage | Hist. Fixes | Notes |",
                "|---|---:|---:|---:|---:|---:|---|",
            ]
        )
    else:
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
        if t.is_interface:
            cog_str = "contract"
        elif t.ast_delta and t.ast_delta.after_max_func_cog is not None:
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
        if t.is_blind_hotspot:
            notes.append("`blind-hotspot`")
        if t.is_interface:
            notes.append("`interface` (contract changed)")
        if t.is_essential:
            notes.append("`essential`")
        if t.hotspot:
            notes.append(t.hotspot.dominant_pillar)
        if has_cov:
            cov_str = f"{t.coverage*100:.0f}%" if t.coverage is not None else "-"
            lines.append(
                f"| `{t.path}` | {score_str} | {cog_str} | {sloc_str} | {cov_str} | {fixes_str} | {', '.join(notes) or '-'} |"
            )
        else:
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
            prefix = "[Contract change] " if m.changed_is_interface else ""
            lines.append(
                f"- {prefix}You changed `{m.changed_file}`, which co-changed with **`{m.missing_partner}`** "
                f"in **{m.confidence*100:.0f}%** of past commits ({m.co_changes}x)."
            )

    return "\n".join(lines)
