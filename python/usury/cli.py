from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from usury import __version__
from usury._core import backtest_repo
from usury.agent_output import (
    FocusMode,
    build_context_pack,
    format_analysis_jsonl,
    format_diff_jsonl,
    query_target,
    serialize_analysis_agent,
    verify_diff_change,
)
from usury.calibration import (
    PILLAR_NAMES,
    CalibrationReport,
    ScoredHotspot,
    calibrate_from_backtest,
    score_hotspots,
)
from usury.config import load_config
from usury.diff import classify_coupling_kind, render_diff_markdown
from usury.mcp_server import UsuryMCPServer
from usury.pipeline import AnalysisOptions, run_analysis, run_diff
from usury.report_html import generate_html_report

app = typer.Typer(
    name="usury",
    help="Motor de deuda tecnica calibrado por evidencia historica del propio repositorio.",
    no_args_is_help=True,
)
console = Console()

PILLAR_LABELS = {
    "movement": "Movimiento (churn/commits)",
    "complexity_peak": "Pico estructural (max fn cog)",
    "social_friction": "Friccion social (autores)",
    "blast_radius": "Radio de explosion (coupling)",
}


def _validate_repo(repo: Path) -> Path:
    resolved = repo.resolve()
    if not (resolved / ".git").exists():
        console.print(f"[bold red]Error:[/bold red] {resolved} no es un repositorio git.")
        raise typer.Exit(code=1)
    return resolved


def _render_calibration_panel(
    cal: CalibrationReport,
    total_ms: float,
    total_commits: int,
    pr_status: str | None = None,
    cov_status: str | None = None,
) -> None:
    conf_color = {"high": "green", "medium": "yellow", "low": "red"}[cal.confidence]
    weights_line = " | ".join(
        f"{p}: [bold]{cal.weights[p]*100:.0f}%[/bold] (rho={cal.pillar_rhos[p]:+.2f})"
        for p in PILLAR_NAMES
    )
    b = cal.baselines
    mode_tag = (
        f"Rolling OOS ({cal.t1_commits}->{cal.t2_commits} fit, {cal.t3_commits} held-out T3)"
        if cal.validation_mode == "rolling-oos"
        else f"In-sample 2-window ({cal.t1_commits}->{cal.t2_commits})"
    )
    baselines_line = (
        f"Baselines Top 20% capture (random=20%): "
        f"Usury [bold]{b.usury_capture*100:.0f}%[/bold] ({cal.lift_vs_random:.1f}x, "
        f"95% CI {cal.capture_ci_low*100:.0f}%-{cal.capture_ci_high*100:.0f}%) | "
        f"Fixed prior {b.fixed_prior_capture*100:.0f}% | "
        f"Churn {b.churn_only_capture*100:.0f}% | "
        f"Static AST {b.static_ast_capture*100:.0f}% | "
        f"LOC {b.loc_only_capture*100:.0f}%"
    )
    social_line = f"\n[dim]{cal.social_note}[/dim]" if cal.social_note else ""
    pr_line = f"\nEvidencia GitHub PRs: {pr_status}" if pr_status else ""
    cov_line = f"\nCobertura HEAD (overlay, fuera de T1->T2): {cov_status}" if cov_status else ""

    console.print(
        Panel(
            f"[bold]Usury v{__version__}[/bold] -- {mode_tag}  "
            f"[dim](Rust core: {total_ms:.1f} ms | {total_commits} commits)[/dim]\n"
            f"Self-Audit (N={cal.eval_sample_size} files, {cal.t2_total_fixes} keyword-labeled fixes): "
            f"Spearman rho=[bold]{cal.backtest_rho:+.2f}[/bold] "
            f"[dim](95% CI {cal.rho_ci_low:+.2f}..{cal.rho_ci_high:+.2f})[/dim] | "
            f"Confianza: [{conf_color}]{cal.confidence.upper()}[/{conf_color}] ({cal.confidence_reason})\n"
            f"{baselines_line}\n"
            f"Pesos calibrados (lambda={cal.shrinkage_lambda:.2f}): {weights_line}"
            f"{social_line}"
            f"{pr_line}"
            f"{cov_line}",
            border_style="cyan",
        )
    )


def _format_driver_evidence(item: ScoredHotspot) -> str:
    f = item.snapshot
    p = item.dominant_pillar
    if item.is_interface and p in ("blast_radius", "movement"):
        cross = getattr(f, "cross_boundary_cochanges", 0)
        extra = f", {cross} cross" if cross else ""
        return f"contrato inestable ({f.commits} commits, {f.coupling_cochanges} co-cambios{extra})"
    if p == "blast_radius":
        cross = getattr(f, "cross_boundary_cochanges", 0)
        extra = f", {cross} cross" if cross else ""
        return f"coupling ({f.in_coupled_partners} hubs, {f.coupling_cochanges} co-cambios{extra})"
    if p == "complexity_peak":
        fn_name = getattr(f, "worst_func_name", "")
        fn_line = getattr(f, "worst_func_line", 0)
        if fn_name and fn_line:
            return f"complejidad ({fn_name}:{fn_line}, cog={f.max_func_cognitive})"
        return f"complejidad (max_fn={f.max_func_cognitive}, {f.max_func_lines}L)"
    if p == "social_friction":
        return f"autores ({f.authors} devs distintos)"
    return f"churn ({f.commits} commits, {f.churn_lines}L)"


def _format_cov_cell(line_rate: float | None, low_threshold: float) -> str:
    if line_rate is None:
        return "[dim]-[/dim]"
    pct = line_rate * 100.0
    if line_rate < low_threshold:
        return f"[bold red]{pct:.0f}%[/bold red]"
    if line_rate >= 0.80:
        return f"[green]{pct:.0f}%[/green]"
    return f"[yellow]{pct:.0f}%[/yellow]"


@app.command()
def analyze(
    repo: Annotated[
        Path, typer.Argument(help="Ruta del repositorio git a analizar.")
    ] = Path("."),
    max_commits: Annotated[int, typer.Option("--max-commits", "-n", help="Ventana de commits.")] = 2500,
    min_commits: Annotated[int, typer.Option("--min-commits", help="Minimo de commits por archivo.")] = 3,
    rework_days: Annotated[int, typer.Option("--rework-days", help="Ventana en dias para rework temprano.")] = 14,
    half_life_days: Annotated[
        float,
        typer.Option("--half-life-days", help="Vida media en dias para decaimiento temporal (0 desactiva)."),
    ] = 180.0,
    top: Annotated[int, typer.Option("--top", "-k", help="Cantidad de hotspots a mostrar.")] = 10,
    include_tests: Annotated[bool, typer.Option("--include-tests", help="Incluir archivos de tests.")] = False,
    html_out: Annotated[
        Path | None,
        typer.Option("--html", help="Exporta un reporte HTML estatico autocontenido a esta ruta."),
    ] = None,
    output_format: Annotated[
        str,
        typer.Option("--format", "-f", help="Formato de salida: rich | agent | jsonl"),
    ] = "rich",
    focus: Annotated[
        str,
        typer.Option("--focus", help="Enfoque de ranking para salidas de agente: all | hotspots | coupling | rework"),
    ] = "all",
    coverage: Annotated[
        Path | None,
        typer.Option("--coverage", help="Ruta a reporte LCOV (lcov.info) o Cobertura XML (coverage.xml)."),
    ] = None,
    no_coverage: Annotated[
        bool,
        typer.Option("--no-coverage", help="Desactiva la auto-deteccion de archivos de cobertura locales."),
    ] = False,
    github: Annotated[
        str | None,
        typer.Option("--github", help="Slug 'owner/repo' para sumar friccion real de PR reviews."),
    ] = None,
    max_prs: Annotated[int, typer.Option("--max-prs", help="Cantidad maxima de PRs mergeados a ingerir.")] = 150,
    no_cache: Annotated[bool, typer.Option("--no-cache", help="Ignorar cache local de PRs de GitHub.")] = False,
) -> None:
    """Analiza el repo, calibra pesos por backtest T1->T2 y rankea los hotspots reales."""
    repo_path = _validate_repo(repo)
    res = run_analysis(
        repo_path,
        AnalysisOptions(
            max_commits=max_commits,
            min_commits=min_commits,
            rework_days=rework_days,
            half_life_days=half_life_days,
            include_tests=include_tests,
            github_slug=github,
            max_prs=max_prs,
            use_pr_cache=not no_cache,
            coverage_path=coverage,
            auto_coverage=not no_coverage,
        ),
    )

    fmt = output_format.lower()
    if fmt in ("agent", "jsonl"):
        focus_val: FocusMode = (
            focus.lower() if focus.lower() in ("all", "hotspots", "coupling", "rework") else "all"  # type: ignore[assignment]
        )
        payload = serialize_analysis_agent(res, top=top, focus=focus_val)
        if fmt == "jsonl":
            typer.echo(format_analysis_jsonl(payload))
        else:
            typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
        if html_out is not None:
            generate_html_report(
                repo_name=repo_path.name,
                total_commits=res.total_commits,
                elapsed_ms=res.elapsed_ms,
                cal=res.calibration,
                hotspots=res.hotspots,
                coupling_pairs=res.coupling_pairs,
                config=res.config,
                output_path=html_out,
                coverage_by_file=res.coverage_by_file,
                coverage_source=res.coverage_source,
            )
        return

    if res.pr_warning:
        console.print(f"[yellow]Aviso GitHub PRs omitidos:[/yellow] {res.pr_warning}")
    if res.coverage_warning:
        console.print(f"[yellow]Aviso cobertura omitida:[/yellow] {res.coverage_warning}")

    cov_status: str | None = None
    if res.coverage_by_file and res.coverage_source:
        cov_status = (
            f"{res.coverage_source} ({len(res.coverage_by_file)} archivos) | "
            f"[bold red]{len(res.blind_hotspots)}[/bold red] blind hotspots "
            f"(score >= {res.config.hotspot_score_threshold*100:.0f} y cov < {res.config.low_coverage_threshold*100:.0f}%)"
        )

    _render_calibration_panel(
        res.calibration,
        res.elapsed_ms,
        res.total_commits,
        pr_status=res.pr_status,
        cov_status=cov_status,
    )

    if not res.hotspots:
        console.print("[yellow]No se encontraron archivos soportados elegibles en la ventana.[/yellow]")
        return

    has_cov = bool(res.coverage_by_file)
    blind_paths = {b.snapshot.path for b in res.blind_hotspots}

    hot_table = Table(title=f"Top {min(top, len(res.hotspots))} Hotspots calibrados (evidencia verificable)")
    hot_table.add_column("Archivo", style="cyan", overflow="fold")
    hot_table.add_column("Score", justify="right", style="bold")
    hot_table.add_column("Commits", justify="right")
    hot_table.add_column("Fixes", justify="right")
    hot_table.add_column("Rework", justify="right")
    hot_table.add_column("MaxFnCog", justify="right")
    hot_table.add_column("InHub", justify="right")
    if has_cov:
        hot_table.add_column("Cov", justify="right")
    if res.pr_all:
        hot_table.add_column("PR Friction", justify="right")
    hot_table.add_column("Driver dominante", style="magenta")

    for item in res.hotspots[:top]:
        f = item.snapshot
        tags: list[str] = []
        if f.path in blind_paths:
            tags.append("[bold red][blind][/bold red]")
        if item.is_interface:
            tags.append("[cyan][interface][/cyan]")
        if res.config.is_essential(f.path):
            tags.append("[dim][essential][/dim]")
        label = f"{f.path} {' '.join(tags)}" if tags else f.path
        row_cells = [
            label,
            f"{item.score*100:.0f}",
            str(f.commits),
            f"{f.fix_commits} ({f.fix_ratio*100:.0f}%)",
            f"{f.early_rework_rate*100:.0f}%",
            "-" if item.is_interface else str(f.max_func_cognitive),
            f"{f.in_coupled_partners} ({f.coupling_cochanges})",
        ]
        if has_cov:
            fcov = res.coverage_by_file.get(f.path)
            row_cells.append(
                _format_cov_cell(fcov.line_rate if fcov else None, res.config.low_coverage_threshold)
            )
        if res.pr_all:
            prf = res.pr_all.get(f.path)
            row_cells.append(f"{prf.avg_friction:.1f} ({prf.pr_count} PRs)" if prf else "-")
        row_cells.append(_format_driver_evidence(item))
        hot_table.add_row(*row_cells)
    console.print(hot_table)

    if res.coupling_pairs:
        console.print()
        cp_table = Table(title="Top Acoplamiento Temporal (archivos que cambian juntos)")
        cp_table.add_column("Archivo A", style="cyan", overflow="fold")
        cp_table.add_column("Archivo B", style="cyan", overflow="fold")
        cp_table.add_column("Tipo", justify="center")
        cp_table.add_column("Co-cambios", justify="right")
        cp_table.add_column("P(B|A)", justify="right")
        cp_table.add_column("P(A|B)", justify="right")
        for pair in res.coupling_pairs[:8]:
            scope = "[yellow]cross[/yellow]" if getattr(pair, "cross_boundary", False) else "[dim]local[/dim]"
            kind = classify_coupling_kind(pair.file_a, pair.file_b, res.interface_paths)
            kind_suffix = " [cyan]iface[/cyan]" if kind != "src-src" else ""
            cp_table.add_row(
                pair.file_a,
                pair.file_b,
                f"{scope}{kind_suffix}",
                str(pair.co_changes),
                f"{pair.confidence_a_to_b*100:.0f}%",
                f"{pair.confidence_b_to_a*100:.0f}%",
            )
        console.print(cp_table)

    if html_out is not None:
        written = generate_html_report(
            repo_name=repo_path.name,
            total_commits=res.total_commits,
            elapsed_ms=res.elapsed_ms,
            cal=res.calibration,
            hotspots=res.hotspots,
            coupling_pairs=res.coupling_pairs,
            config=res.config,
            output_path=html_out,
            coverage_by_file=res.coverage_by_file,
            coverage_source=res.coverage_source,
        )
        console.print(f"\n[green]Reporte HTML generado en:[/green] {written.resolve()}")


@app.command()
def diff(
    repo: Annotated[Path, typer.Argument(help="Ruta del repositorio git.")] = Path("."),
    base: Annotated[str, typer.Option("--base", "-b", help="Ref base para comparar (ej. main, HEAD~5).")] = "HEAD~1",
    head: Annotated[
        str | None,
        typer.Option("--head", help="Ref destino (si se omite, analiza el working tree actual)."),
    ] = None,
    max_commits: Annotated[int, typer.Option("--max-commits", "-n")] = 2500,
    min_commits: Annotated[int, typer.Option("--min-commits")] = 3,
    rework_days: Annotated[int, typer.Option("--rework-days")] = 14,
    half_life_days: Annotated[float, typer.Option("--half-life-days")] = 180.0,
    include_tests: Annotated[bool, typer.Option("--include-tests")] = False,
    coverage: Annotated[
        Path | None,
        typer.Option("--coverage", help="Ruta a reporte LCOV o Cobertura XML para cruzar cobertura en el diff."),
    ] = None,
    no_coverage: Annotated[bool, typer.Option("--no-coverage")] = False,
    output_format: Annotated[
        str,
        typer.Option("--format", "-f", help="Formato de salida: rich | markdown | agent | jsonl"),
    ] = "rich",
    fail_on_regression: Annotated[
        bool,
        typer.Option("--fail-on-regression", help="Retorna exit code 2 si aumenta complejidad en un hotspot critico."),
    ] = False,
) -> None:
    """Analiza el impacto de un PR o working tree: hotspots tocados, delta AST y co-cambios olvidados."""
    repo_path = _validate_repo(repo)
    pipe = run_diff(
        repo_path,
        base_ref=base,
        head_ref=head,
        options=AnalysisOptions(
            max_commits=max_commits,
            min_commits=min_commits,
            rework_days=rework_days,
            half_life_days=half_life_days,
            include_tests=include_tests,
            coverage_path=coverage,
            auto_coverage=not no_coverage,
        ),
    )
    report = pipe.diff_report
    cal = pipe.analysis.calibration
    cfg = pipe.analysis.config

    fmt = output_format.lower()
    if fmt == "markdown":
        typer.echo(render_diff_markdown(report, cal))
    elif fmt in ("agent", "jsonl"):
        verified = verify_diff_change(pipe)
        if fmt == "jsonl":
            typer.echo(format_diff_jsonl(verified))
        else:
            typer.echo(json.dumps(verified, ensure_ascii=False, indent=2))
    else:
        ref_label = f"{base}..{head}" if head else f"{base} -> working tree"
        contract_seg = (
            f" | Contratos tocados: [bold cyan]{report.contract_changes}[/bold cyan]"
            if report.contract_changes
            else ""
        )
        blind_seg = (
            f" | Blind hotspots: [bold red]{report.blind_hotspot_hits}[/bold red]"
            if report.blind_hotspot_hits
            else ""
        )
        console.print(
            Panel(
                f"[bold]Usury Diff[/bold] ({ref_label})  "
                f"[dim](Rust core: {pipe.analysis.elapsed_ms + pipe.diff_elapsed_ms:.1f} ms)[/dim]\n"
                f"Archivos modificados en diff: [bold]{pipe.changed_count}[/bold] | "
                f"Hotspots criticos tocados: [bold]{report.critical_hotspot_hits}[/bold] | "
                f"Regresiones de MaxFnCog: [bold]{report.complexity_regressions}[/bold] | "
                f"Posibles co-cambios olvidados: [bold]{len(report.missing_partners)}[/bold]"
                f"{contract_seg}{blind_seg}",
                border_style="yellow"
                if (
                    report.critical_hotspot_hits
                    or report.missing_partners
                    or report.contract_changes
                    or report.blind_hotspot_hits
                )
                else "green",
            )
        )

        if report.touched_files:
            has_cov = any(t.coverage is not None for t in report.touched_files)
            t_table = Table(title="Impacto en archivos modificados")
            t_table.add_column("Archivo", style="cyan", overflow="fold")
            t_table.add_column("Score (Rank)", justify="right", style="bold")
            t_table.add_column("MaxFnCog Delta", justify="right")
            t_table.add_column("SLOC Delta", justify="right")
            if has_cov:
                t_table.add_column("Cov", justify="right")
            t_table.add_column("Fixes hist.", justify="right")
            t_table.add_column("Driver / Nota", style="magenta")

            for t in report.touched_files:
                score_s = f"{t.hotspot.score*100:.0f} (#{t.rank})" if t.hotspot and t.rank else "nuevo"
                if t.is_interface:
                    cog_s = "[cyan]contract[/cyan]"
                elif t.ast_delta and t.ast_delta.after_max_func_cog is not None:
                    b_c = t.ast_delta.before_max_func_cog
                    a_c = t.ast_delta.after_max_func_cog
                    if b_c is None:
                        cog_s = f"nuevo ({a_c})"
                    else:
                        d_c = a_c - b_c
                        color = "red" if d_c > 0 else ("green" if d_c < 0 else "dim")
                        cog_s = f"[{color}]{b_c} -> {a_c} ({d_c:+d})[/{color}]"
                else:
                    cog_s = "-"
                sloc_s = f"{t.sloc_delta:+d}" if t.sloc_delta is not None else "-"
                fix_s = (
                    f"{t.hotspot.snapshot.fix_commits} ({t.hotspot.snapshot.fix_ratio*100:.0f}%)"
                    if t.hotspot
                    else "-"
                )
                note = _format_driver_evidence(t.hotspot) if t.hotspot else "sin historial"
                if t.is_blind_hotspot:
                    note = f"[blind] {note}"
                if t.is_interface:
                    note = f"[interface] {note}"
                if t.is_essential:
                    note = f"[essential] {note}"
                cells = [t.path, score_s, cog_s, sloc_s]
                if has_cov:
                    cells.append(_format_cov_cell(t.coverage, cfg.low_coverage_threshold))
                cells.extend([fix_s, note])
                t_table.add_row(*cells)
            console.print(t_table)
        else:
            console.print("[dim]No se modificaron archivos soportados trackeados en este diff.[/dim]")

        if report.missing_partners:
            console.print()
            m_table = Table(title="Posibles co-cambios olvidados (acoplamiento temporal)")
            m_table.add_column("Tocaste", style="cyan", overflow="fold")
            m_table.add_column("Suele cambiar con (ausente en diff)", style="yellow", overflow="fold")
            m_table.add_column("Confianza", justify="right", style="bold")
            m_table.add_column("Co-cambios", justify="right")
            for m in report.missing_partners[:8]:
                m_table.add_row(
                    m.changed_file,
                    m.missing_partner,
                    f"{m.confidence*100:.0f}%",
                    str(m.co_changes),
                )
            console.print(m_table)

    if fail_on_regression:
        has_hotspot_regression = any(
            t.hotspot is not None
            and not t.is_essential
            and t.hotspot.score >= cfg.hotspot_score_threshold
            and (t.max_func_cog_delta or 0) > 0
            for t in report.touched_files
        )
        if has_hotspot_regression:
            raise typer.Exit(code=2)


@app.command()
def backtest(
    repo: Annotated[Path, typer.Argument(help="Ruta del repositorio git.")] = Path("."),
    max_commits: Annotated[int, typer.Option("--max-commits", "-n")] = 2500,
    min_commits: Annotated[int, typer.Option("--min-commits")] = 3,
    rework_days: Annotated[int, typer.Option("--rework-days")] = 14,
    half_life_days: Annotated[float, typer.Option("--half-life-days")] = 180.0,
    split_ratio: Annotated[float, typer.Option("--split-ratio", help="Fraccion del historial usada como T1.")] = 0.55,
    include_tests: Annotated[bool, typer.Option("--include-tests")] = False,
) -> None:
    """Audita si las metricas medidas en T1 predicen realmente los bugs y rework futuros en T2."""
    repo_path = _validate_repo(repo)
    cfg = load_config(repo_path)
    bt = backtest_repo(
        str(repo_path),
        max_commits=max_commits,
        min_commits=min_commits,
        rework_days=rework_days,
        split_ratio=split_ratio,
        half_life_days=half_life_days,
        include_tests=include_tests,
    )
    cal = calibrate_from_backtest(bt, config=cfg)
    _render_calibration_panel(cal, bt.elapsed_ms, bt.total_commits)

    audit_rows = [
        r
        for r in (bt.eval_rows if cal.validation_mode == "rolling-oos" else bt.rows)
        if not cfg.is_ignored(r.t1.path)
    ]
    if not audit_rows:
        console.print("[yellow]No hay suficientes archivos para correr el backtest.[/yellow]")
        return

    p_table = Table(title="Calibracion por pilar (fit T1 -> T2)")
    p_table.add_column("Pilar", style="cyan")
    p_table.add_column("Spearman rho (T1->T2)", justify="right")
    p_table.add_column("Peso calibrado", justify="right", style="bold")
    for p in PILLAR_NAMES:
        p_table.add_row(
            PILLAR_LABELS[p],
            f"{cal.pillar_rhos[p]:+.2f}",
            f"{cal.weights[p]*100:.1f}%",
        )
    console.print(p_table)

    scored_eval = score_hotspots([r.t1 for r in audit_rows], cal.weights, config=cfg)
    row_by_path = {r.t1.path: r for r in audit_rows}
    win_label = "T1+T2 -> held-out T3" if cal.validation_mode == "rolling-oos" else "T1 -> T2 (in-sample)"

    console.print()
    bt_table = Table(title=f"Backtest ({win_label}): Top 10 alertados vs realidad futura")
    bt_table.add_column("Archivo", style="cyan", overflow="fold")
    bt_table.add_column("Score", justify="right")
    bt_table.add_column("Hist. Fixes", justify="right")
    bt_table.add_column("MaxFnCog", justify="right")
    bt_table.add_column("CoChanges", justify="right")
    bt_table.add_column("-> Future Fixes", justify="right", style="bold")
    bt_table.add_column("-> Future Rework", justify="right")

    for item in scored_eval[:10]:
        r = row_by_path[item.snapshot.path]
        bt_table.add_row(
            r.t1.path,
            f"{item.score*100:.0f}",
            str(r.t1.fix_commits),
            "-" if item.is_interface else str(r.t1.max_func_cognitive),
            str(r.t1.coupling_cochanges),
            str(r.t2_fix_commits),
            str(r.t2_rework_lines),
        )
    console.print(bt_table)


@app.command()
def query(
    repo: Annotated[Path, typer.Argument(help="Ruta del repositorio git.")] = Path("."),
    target: Annotated[str, typer.Argument(help="Ruta de archivo (exacta o sufijo) o nombre de funcion.")] = "",
    coverage: Annotated[Path | None, typer.Option("--coverage")] = None,
    no_coverage: Annotated[bool, typer.Option("--no-coverage")] = False,
    output_format: Annotated[
        str, typer.Option("--format", "-f", help="Formato de salida: agent | rich")
    ] = "agent",
) -> None:
    """Consulta el desglose exacto de 4 pilares e historial de un archivo o funcion."""
    if not target.strip():
        console.print("[bold red]Error:[/bold red] indica un archivo o funcion para consultar.")
        raise typer.Exit(code=1)
    repo_path = _validate_repo(repo)
    res = run_analysis(
        repo_path,
        AnalysisOptions(coverage_path=coverage, auto_coverage=not no_coverage),
    )
    payload = query_target(res, target)
    if output_format.lower() == "rich" and payload["results"]:
        for item in payload["results"]:  # type: ignore[union-attr]
            console.print(
                Panel(
                    f"[bold]#{item['rank']} {item['path']}[/bold] ({item['role']})  Score: [bold]{item['score']}[/bold]/100\n"
                    f"Driver: {item['diagnosis']} | Action: {item['recommended_action']}\n"
                    f"Contributions: {item['contributions']} | Coverage: {item['coverage']}",
                    border_style="cyan",
                )
            )
    else:
        typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))


@app.command()
def context(
    repo: Annotated[Path, typer.Argument(help="Ruta del repositorio git.")] = Path("."),
    top: Annotated[int, typer.Option("--top", "-k", help="Cantidad de hotspots a incluir.")] = 5,
    output_format: Annotated[
        str, typer.Option("--format", "-f", help="Formato: markdown | canon")
    ] = "markdown",
    coverage: Annotated[Path | None, typer.Option("--coverage")] = None,
    no_coverage: Annotated[bool, typer.Option("--no-coverage")] = False,
) -> None:
    """Genera un Debt Context Pack compacto para system prompts o memoria Canon."""
    repo_path = _validate_repo(repo)
    res = run_analysis(
        repo_path,
        AnalysisOptions(coverage_path=coverage, auto_coverage=not no_coverage),
    )
    mode = "canon" if output_format.lower() == "canon" else "markdown"
    pack = build_context_pack(res, top=top, mode=mode)
    if isinstance(pack, str):
        typer.echo(pack)
    else:
        typer.echo(json.dumps(pack, ensure_ascii=False, indent=2))


@app.command()
def mcp() -> None:
    """Inicia el servidor MCP nativo (stdio JSON-RPC 2.0) para agentes de codigo."""
    UsuryMCPServer().serve_stdio()


if __name__ == "__main__":
    app()
