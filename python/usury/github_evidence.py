from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from usury import __version__

CACHE_TTL_SECS = 24 * 3600

# GraphQL nos deja bajar 50 PRs con archivos, review threads y estados de review en
# UNA sola request (vs ~100 requests en REST). Si hay GITHUB_TOKEN, vamos por aca.
GRAPHQL_QUERY = """
query($owner: String!, $name: String!, $cursor: String) {
  repository(owner: $owner, name: $name) {
    pullRequests(
      states: MERGED
      first: 50
      after: $cursor
      orderBy: {field: UPDATED_AT, direction: DESC}
    ) {
      pageInfo { hasNextPage endCursor }
      nodes {
        number
        mergedAt
        reviewThreads { totalCount }
        reviews(first: 25) {
          nodes { state }
        }
        files(first: 40) {
          nodes { path }
        }
      }
    }
  }
}
"""


@dataclass(frozen=True)
class PullRequestRecord:
    number: int
    merged_at_ts: int
    review_threads: int
    changes_requested: int
    files: tuple[str, ...]


@dataclass(frozen=True)
class FilePrFriction:
    path: str
    pr_count: int
    changes_requested: int
    review_threads: int
    # Friccion activa promedio por PR: castiga rondas de CHANGES_REQUESTED (x2) +
    # hilos de discusion en el diff. Evita el ruido de "el revisor estaba de vacaciones".
    avg_friction: float


def _parse_iso_ts(iso_str: str | None) -> int:
    if not iso_str:
        return 0
    try:
        return int(datetime.fromisoformat(iso_str).timestamp())
    except ValueError:
        return 0


def _http_json(
    url: str,
    token: str | None,
    payload: dict[str, object] | None = None,
) -> dict[str, object] | list[object]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"usury-cli/{__version__}",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="ignore")[:240]
        raise RuntimeError(f"GitHub API HTTP {exc.code}: {body}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"No se pudo conectar a GitHub API: {exc.reason}") from exc


def _fetch_via_graphql(owner: str, name: str, token: str, max_prs: int) -> list[PullRequestRecord]:
    records: list[PullRequestRecord] = []
    cursor: str | None = None

    while len(records) < max_prs:
        raw = _http_json(
            "https://api.github.com/graphql",
            token=token,
            payload={
                "query": GRAPHQL_QUERY,
                "variables": {"owner": owner, "name": name, "cursor": cursor},
            },
        )
        if not isinstance(raw, dict):
            break
        if raw.get("errors"):
            raise RuntimeError(f"GitHub GraphQL error: {raw['errors']}")

        repo_data = (raw.get("data") or {}).get("repository")
        if not repo_data:
            raise RuntimeError(f"Repositorio {owner}/{name} no encontrado o sin acceso.")
        pr_conn = repo_data.get("pullRequests") or {}
        nodes = pr_conn.get("nodes") or []
        if not nodes:
            break

        for node in nodes:
            if not node:
                continue
            reviews = (node.get("reviews") or {}).get("nodes") or []
            chg_req = sum(1 for r in reviews if r and r.get("state") == "CHANGES_REQUESTED")
            threads = int((node.get("reviewThreads") or {}).get("totalCount") or 0)
            file_nodes = (node.get("files") or {}).get("nodes") or []
            paths = tuple(
                str(f["path"]).replace("\\", "/") for f in file_nodes if f and f.get("path")
            )
            if not paths:
                continue
            records.append(
                PullRequestRecord(
                    number=int(node["number"]),
                    merged_at_ts=_parse_iso_ts(node.get("mergedAt")),
                    review_threads=threads,
                    changes_requested=chg_req,
                    files=paths,
                )
            )
            if len(records) >= max_prs:
                break

        page_info = pr_conn.get("pageInfo") or {}
        if not page_info.get("hasNextPage"):
            break
        cursor = page_info.get("endCursor")

    return records


def _fetch_via_rest_unauthenticated(owner: str, name: str, max_prs: int) -> list[PullRequestRecord]:
    """
    Fallback sin token: GitHub limita a 60 req/hora sin autenticar, asi que cortamos
    en 15 PRs para no reventar el rate-limit del usuario. Para analisis serios conviene
    exportar GITHUB_TOKEN y usar GraphQL.
    """
    capped = min(max_prs, 15)
    url = f"https://api.github.com/repos/{owner}/{name}/pulls?state=closed&sort=updated&direction=desc&per_page={capped}"
    prs_raw = _http_json(url, token=None)
    if not isinstance(prs_raw, list):
        return []

    records: list[PullRequestRecord] = []
    for pr in prs_raw:
        if not isinstance(pr, dict) or not pr.get("merged_at"):
            continue
        num = int(pr["number"])
        files_raw = _http_json(
            f"https://api.github.com/repos/{owner}/{name}/pulls/{num}/files?per_page=40",
            token=None,
        )
        paths = tuple(
            str(f["filename"]).replace("\\", "/")
            for f in (files_raw if isinstance(files_raw, list) else [])
            if isinstance(f, dict) and f.get("filename")
        )
        if not paths:
            continue
        # En el endpoint de listado REST `review_comments` puede no venir; si no esta usamos 0.
        threads = int(pr.get("review_comments") or 0)
        records.append(
            PullRequestRecord(
                number=num,
                merged_at_ts=_parse_iso_ts(pr.get("merged_at")),
                review_threads=threads,
                changes_requested=0,
                files=paths,
            )
        )
    return records


def _cache_file(repo_path: Path, slug: str) -> Path:
    safe_slug = slug.replace("/", "__")
    return repo_path / ".usury_cache" / f"github_{safe_slug}.json"


def load_github_prs(
    repo_path: Path,
    repo_slug: str,
    max_prs: int = 150,
    token: str | None = None,
    use_cache: bool = True,
) -> tuple[list[PullRequestRecord], str]:
    """
    Devuelve (records, source_note). Cachea en `.usury_cache/` por 24h para no quemar API.
    """
    if "/" not in repo_slug:
        raise ValueError(f"Formato invalido '{repo_slug}'. Usa 'owner/repo'.")
    owner, name = repo_slug.split("/", 1)
    if not owner or not name or "/" in name or ".." in owner or ".." in name:
        raise ValueError(f"Slug de repositorio invalido '{repo_slug}'. Usa 'owner/repo'.")

    cfile = _cache_file(repo_path, repo_slug)
    if use_cache and cfile.is_file():
        age = time.time() - cfile.stat().st_mtime
        if age <= CACHE_TTL_SECS:
            raw = json.loads(cfile.read_text(encoding="utf-8"))
            cached = [
                PullRequestRecord(
                    number=int(r["number"]),
                    merged_at_ts=int(r["merged_at_ts"]),
                    review_threads=int(r["review_threads"]),
                    changes_requested=int(r["changes_requested"]),
                    files=tuple(r["files"]),
                )
                for r in raw
            ]
            return cached, "cache"

    resolved_token = token or os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if resolved_token:
        records = _fetch_via_graphql(owner, name, resolved_token, max_prs=max_prs)
        mode = "graphql"
    else:
        records = _fetch_via_rest_unauthenticated(owner, name, max_prs=max_prs)
        mode = "rest-no-token"

    if use_cache:
        cfile.parent.mkdir(parents=True, exist_ok=True)
        cfile.write_text(
            json.dumps([asdict(r) for r in records], ensure_ascii=False),
            encoding="utf-8",
        )

    return records, mode


def aggregate_pr_friction(
    prs: list[PullRequestRecord],
    after_ts: int | None = None,
    before_ts: int | None = None,
) -> dict[str, FilePrFriction]:
    """
    Agrega friccion real de review por archivo. Los limites `(after_ts, before_ts]` permiten
    aislar estrictamente PRs de T2 vs T3 en validacion rolling-origin sin leakage temporal.
    """
    pr_counts: dict[str, int] = defaultdict(int)
    chg_req: dict[str, int] = defaultdict(int)
    threads: dict[str, int] = defaultdict(int)

    for pr in prs:
        if after_ts is not None and pr.merged_at_ts <= after_ts:
            continue
        if before_ts is not None and pr.merged_at_ts > before_ts:
            continue
        # Ignoramos mega-PRs de formateo (>30 archivos) para no ensuciar friccion por archivo
        if len(pr.files) > 30:
            continue
        for path in set(pr.files):
            pr_counts[path] += 1
            chg_req[path] += pr.changes_requested
            threads[path] += pr.review_threads

    result: dict[str, FilePrFriction] = {}
    for path, count in pr_counts.items():
        cr = chg_req[path]
        th = threads[path]
        avg_f = (cr * 2.0 + th) / count
        result[path] = FilePrFriction(
            path=path,
            pr_count=count,
            changes_requested=cr,
            review_threads=th,
            avg_friction=avg_f,
        )
    return result
