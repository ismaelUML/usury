from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

DEFAULT_COVERAGE_CANDIDATES = (
    "coverage/lcov.info",
    "lcov.info",
    "coverage.xml",
    "coverage/coverage.xml",
    "cobertura.xml",
)


@dataclass(frozen=True)
class FileCoverage:
    path: str
    lines_found: int
    lines_hit: int
    line_rate: float  # [0.0 .. 1.0]


def _norm_path(raw: str) -> str:
    cleaned = raw.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned


def discover_coverage_file(repo_path: Path) -> Path | None:
    """Auto-detecta reportes LCOV o Cobertura en ubicaciones estandar del repo."""
    for rel in DEFAULT_COVERAGE_CANDIDATES:
        candidate = repo_path / rel
        if candidate.is_file():
            return candidate
    return None


def parse_lcov_text(text: str) -> dict[str, FileCoverage]:
    """
    Parsea LCOV (lcov.info). Soporta registros duplicados para el mismo archivo
    (combinando hits por linea `DA:` con max) y fallback a `LF:`/`LH:` cuando no hay `DA:`.
    """
    per_file_da: dict[str, dict[int, int]] = {}
    per_file_summary: dict[str, tuple[int, int]] = {}

    current_sf: str | None = None
    cur_lf: int | None = None
    cur_lh: int | None = None

    def flush() -> None:
        nonlocal current_sf, cur_lf, cur_lh
        if current_sf is not None and cur_lf is not None and cur_lh is not None:
            prev_f, prev_h = per_file_summary.get(current_sf, (0, 0))
            if cur_lf >= prev_f:
                per_file_summary[current_sf] = (cur_lf, min(cur_lf, max(prev_h, cur_lh)))
        current_sf = None
        cur_lf = None
        cur_lh = None

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("SF:"):
            current_sf = _norm_path(line[3:])
            cur_lf = None
            cur_lh = None
        elif line.startswith("DA:") and current_sf is not None:
            parts = line[3:].split(",")
            if len(parts) >= 2:
                try:
                    lineno = int(parts[0])
                    hits = int(parts[1])
                except ValueError:
                    continue
                bucket = per_file_da.setdefault(current_sf, {})
                bucket[lineno] = max(bucket.get(lineno, 0), hits)
        elif line.startswith("LF:") and current_sf is not None:
            try:
                cur_lf = int(line[3:])
            except ValueError:
                cur_lf = None
        elif line.startswith("LH:") and current_sf is not None:
            try:
                cur_lh = int(line[3:])
            except ValueError:
                cur_lh = None
        elif line == "end_of_record":
            flush()
    flush()

    all_paths = set(per_file_da) | set(per_file_summary)
    result: dict[str, FileCoverage] = {}
    for path in all_paths:
        da = per_file_da.get(path)
        if da:
            found = len(da)
            hit = sum(1 for h in da.values() if h > 0)
        else:
            found, hit = per_file_summary.get(path, (0, 0))
        rate = (hit / found) if found > 0 else 0.0
        result[path] = FileCoverage(
            path=path,
            lines_found=found,
            lines_hit=hit,
            line_rate=max(0.0, min(1.0, rate)),
        )
    return result


def parse_cobertura_text(text: str) -> dict[str, FileCoverage]:
    """
    Parsea Cobertura XML (pytest-cov, cargo-tarpaulin, vitest, gocov-xml).
    Agrupa multiples `<class>` del mismo `filename` fusionando hits por linea.
    """
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise ValueError(f"XML de cobertura invalido: {exc}") from exc

    per_file_lines: dict[str, dict[int, int]] = {}
    per_file_rate_fallback: dict[str, float] = {}

    for cls in root.iter("class"):
        filename = cls.attrib.get("filename")
        if not filename:
            continue
        norm = _norm_path(filename)
        lines_el = cls.find("lines")
        found_any = False
        if lines_el is not None:
            bucket = per_file_lines.setdefault(norm, {})
            for line_el in lines_el.findall("line"):
                num_s = line_el.attrib.get("number")
                hits_s = line_el.attrib.get("hits")
                if num_s is None or hits_s is None:
                    continue
                try:
                    lineno = int(num_s)
                    hits = int(float(hits_s))
                except ValueError:
                    continue
                bucket[lineno] = max(bucket.get(lineno, 0), hits)
                found_any = True
        if not found_any and "line-rate" in cls.attrib:
            try:
                rate = float(cls.attrib["line-rate"])
                per_file_rate_fallback[norm] = max(0.0, min(1.0, rate))
            except ValueError:
                pass

    all_paths = set(per_file_lines) | set(per_file_rate_fallback)
    result: dict[str, FileCoverage] = {}
    for path in all_paths:
        lines = per_file_lines.get(path)
        if lines:
            found = len(lines)
            hit = sum(1 for h in lines.values() if h > 0)
            rate = hit / found if found > 0 else 0.0
            result[path] = FileCoverage(
                path=path,
                lines_found=found,
                lines_hit=hit,
                line_rate=max(0.0, min(1.0, rate)),
            )
        elif path in per_file_rate_fallback:
            rate = per_file_rate_fallback[path]
            result[path] = FileCoverage(
                path=path,
                lines_found=0,
                lines_hit=0,
                line_rate=rate,
            )
    return result


def load_coverage_file(
    coverage_path: Path,
    repo_path: Path | None = None,
    known_paths: list[str] | None = None,
) -> dict[str, FileCoverage]:
    """
    Detecta automaticamente LCOV vs Cobertura XML por contenido/extension y
    resuelve paths absolutos o relativos de CI contra las rutas reales del repo.
    """
    if not coverage_path.is_file():
        raise FileNotFoundError(f"Archivo de cobertura no encontrado: {coverage_path}")

    raw_text = coverage_path.read_text(encoding="utf-8", errors="replace")
    stripped = raw_text.lstrip()
    if stripped.startswith("<") or coverage_path.suffix.lower() == ".xml":
        raw_map = parse_cobertura_text(raw_text)
    else:
        raw_map = parse_lcov_text(raw_text)

    if not known_paths:
        return raw_map

    return align_coverage_paths(raw_map, known_paths=known_paths, repo_path=repo_path)


def align_coverage_paths(
    raw_map: dict[str, FileCoverage],
    known_paths: list[str],
    repo_path: Path | None = None,
) -> dict[str, FileCoverage]:
    """
    Mapea rutas provenientes de CI/LCOV/XML (ej. `/github/workspace/src/app.py` o
    `app.py` relativo a `src/`) contra los paths relativos de Git en el repo.
    Solo acepta suffix-match si es univoco para no mezclar archivos homonimos.
    """
    known_set = {_norm_path(p) for p in known_paths}
    repo_prefix = (_norm_path(str(repo_path.resolve())).rstrip("/") + "/") if repo_path else ""

    aligned: dict[str, FileCoverage] = {}
    unmatched: list[tuple[str, FileCoverage]] = []

    for raw_p, cov in raw_map.items():
        norm = _norm_path(raw_p)
        if repo_prefix and norm.lower().startswith(repo_prefix.lower()):
            norm = norm[len(repo_prefix) :]
        if norm in known_set:
            aligned[norm] = FileCoverage(
                path=norm,
                lines_found=cov.lines_found,
                lines_hit=cov.lines_hit,
                line_rate=cov.line_rate,
            )
        else:
            unmatched.append((norm, cov))

    # Fallback: suffix match seguro por frontera de segmento (`/`) solo si hay match unico
    for norm, cov in unmatched:
        matches = [
            kp
            for kp in known_set
            if kp not in aligned
            and (
                norm.endswith("/" + kp)
                or kp.endswith("/" + norm)
            )
        ]
        if len(matches) == 1:
            target = matches[0]
            aligned[target] = FileCoverage(
                path=target,
                lines_found=cov.lines_found,
                lines_hit=cov.lines_hit,
                line_rate=cov.line_rate,
            )

    return aligned
