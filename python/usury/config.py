from __future__ import annotations

import fnmatch
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class UsuryConfig:
    """
    Configuracion opcional por repo via `.usury.toml`.
    `essential_modules` existe por una leccion dura de la industria: modulos criticos
    (pagos, auth, crypto) siempre tienen churn y cuidado extra por negocio, no por deuda.
    Etiquetarlos evita falsos positivos sin esconderlos del mapa.
    """

    ignore: tuple[str, ...] = field(default_factory=tuple)
    essential_modules: tuple[str, ...] = field(default_factory=tuple)
    interfaces: tuple[str, ...] = field(default_factory=tuple)
    hotspot_score_threshold: float = 0.75
    min_missing_coupling_conf: float = 0.45
    low_coverage_threshold: float = 0.50

    def is_ignored(self, rel_path: str) -> bool:
        norm = rel_path.replace("\\", "/")
        return any(fnmatch.fnmatch(norm, pat) for pat in self.ignore)

    def is_essential(self, rel_path: str) -> bool:
        norm = rel_path.replace("\\", "/")
        return any(fnmatch.fnmatch(norm, pat) for pat in self.essential_modules)

    def is_interface(self, rel_path: str, ast_is_interface: bool = False) -> bool:
        if ast_is_interface:
            return True
        if not self.interfaces:
            return False
        norm = rel_path.replace("\\", "/")
        return any(fnmatch.fnmatch(norm, pat) for pat in self.interfaces)


def load_config(repo_path: Path) -> UsuryConfig:
    cfg_file = repo_path / ".usury.toml"
    if not cfg_file.is_file():
        return UsuryConfig()

    with cfg_file.open("rb") as f:
        raw = tomllib.load(f)

    return UsuryConfig(
        ignore=tuple(str(p) for p in raw.get("ignore", [])),
        essential_modules=tuple(str(p) for p in raw.get("essential_modules", [])),
        interfaces=tuple(str(p) for p in raw.get("interfaces", [])),
        hotspot_score_threshold=float(raw.get("hotspot_score_threshold", 0.75)),
        min_missing_coupling_conf=float(raw.get("min_missing_coupling_conf", 0.45)),
        low_coverage_threshold=float(raw.get("low_coverage_threshold", 0.50)),
    )
