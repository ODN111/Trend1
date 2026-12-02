from __future__ import annotations

"""Portable strategy-profile packages for TechnoInvest Trading Lab v8.

A .tialgo file is deliberately declarative JSON.  It does NOT execute arbitrary
Python code.  A package selects one of the built-in audited engines and supplies
strategy parameters / recommended research metadata.  Auto-trading permissions,
REAL arming, credentials, broker endpoints and global hard-risk caps can never be
changed by a package.

This gives Herman a simple "load algorithm file -> monitor/trade that algorithm"
workflow without turning the application into an arbitrary-code loader.
"""

import json
import os
import shutil
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

SCHEMA_VERSION = 1
VALID_BASES = ("SMART_MONEY", "OLD_MONEY", "GRID_MARTINGALE", "HERMAN_RECOVERY", "LUIZA")

APP_DIR = Path(os.getenv("APPDATA", Path.home())) / "TechnoInvestSMC"
LIBRARY_DIR = APP_DIR / "algorithms"
REGISTRY_FILE = LIBRARY_DIR / "registry.json"

# Strategy files may tune only their engine and selected analysis defaults.
# They cannot silently enable REAL trading or raise hard portfolio risk limits.
COMMON_ALLOWED = {
    "macro_period", "context_period", "execution_period", "mtf_enabled", "adaptive_regime",
    "swing_left", "swing_right", "atr_period", "displacement_atr", "stop_buffer_atr",
    "max_retrace_bars", "min_rr", "min_quality_score", "probability_min_sample",
    "backtest_horizon_bars", "max_signal_age_bars", "notification_min_quality",
    "autotrade_min_quality", "autotrade_min_rr", "autotrade_require_history",
    "autotrade_min_history_rate", "autotrade_min_history_sample",
}

PREFIX_ALLOWED = {
    "SMART_MONEY": ("smc_",),  # reserved for future namespaced Smart Money parameters
    "OLD_MONEY": ("old_",),
    "GRID_MARTINGALE": ("grid_",),
    "HERMAN_RECOVERY": ("hare_",),
    "LUIZA": ("luiza_",),
}

# Existing Smart Money settings are historically un-prefixed.
SMART_MONEY_ALLOWED = {
    "swing_left", "swing_right", "atr_period", "displacement_atr", "stop_buffer_atr",
    "max_retrace_bars", "min_rr", "min_quality_score", "probability_min_sample",
    "backtest_horizon_bars", "max_signal_age_bars",
}

# Never package these.  A profile must not arm trading or alter credentials / endpoints / hard caps.
FORBIDDEN_KEYS = {
    "mode", "demo_url", "real_url", "autotrade_enabled", "multi_strategy_enabled",
    "enabled_strategies", "active_strategy", "watchlist", "notification_symbols", "autotrade_symbols",
    "reference_deposit", "portfolio_risk_pct", "portfolio_risk_hard_cap_pct", "risk_allocation_mode",
    "strategy_risk_weights", "max_risk_per_trade_pct", "max_open_trades", "max_open_per_symbol",
    "max_open_per_symbol_per_strategy", "max_daily_trades", "max_margin_use_pct",
    "trade_status_timeout_sec",
}


@dataclass
class AlgorithmPackage:
    package_id: str
    name: str
    version: str
    author: str
    base_strategy: str
    description: str = ""
    parameters: Dict[str, Any] = field(default_factory=dict)
    research: Dict[str, Any] = field(default_factory=dict)
    routing: Dict[str, Any] = field(default_factory=dict)
    tags: List[str] = field(default_factory=list)
    created_utc: str = ""
    source_path: str = ""
    active: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "package_id": self.package_id,
            "name": self.name,
            "version": self.version,
            "author": self.author,
            "base_strategy": self.base_strategy,
            "description": self.description,
            "parameters": self.parameters,
            "research": self.research,
            "routing": self.routing,
            "tags": self.tags,
            "created_utc": self.created_utc or datetime.now(timezone.utc).isoformat(),
        }


def _safe_id(value: str) -> str:
    cleaned = "".join(ch.lower() if ch.isalnum() else "." for ch in str(value)).strip(".")
    while ".." in cleaned:
        cleaned = cleaned.replace("..", ".")
    return cleaned[:96] or f"algo.{uuid.uuid4().hex[:12]}"


def _allowed_parameter(base: str, key: str) -> bool:
    if key in FORBIDDEN_KEYS:
        return False
    if key in COMMON_ALLOWED:
        return True
    if base == "SMART_MONEY" and key in SMART_MONEY_ALLOWED:
        return True
    return any(key.startswith(prefix) for prefix in PREFIX_ALLOWED.get(base, ()))


def validate_package(data: Mapping[str, Any]) -> Tuple[AlgorithmPackage, List[str]]:
    if int(data.get("schema_version", 0)) != SCHEMA_VERSION:
        raise ValueError(f"Unsupported .tialgo schema_version={data.get('schema_version')}; expected {SCHEMA_VERSION}")
    base = str(data.get("base_strategy", "")).upper()
    if base not in VALID_BASES:
        raise ValueError(f"Unsupported base_strategy: {base}")
    name = str(data.get("name", "")).strip()
    if not name:
        raise ValueError("Algorithm package must have a name")
    params = data.get("parameters") or {}
    if not isinstance(params, dict):
        raise ValueError("parameters must be an object")
    accepted: Dict[str, Any] = {}
    ignored: List[str] = []
    for k, v in params.items():
        key = str(k)
        if _allowed_parameter(base, key):
            accepted[key] = v
        else:
            ignored.append(key)
    research = data.get("research") or {}
    if not isinstance(research, dict):
        research = {}
    routing = data.get("routing") or {}
    if not isinstance(routing, dict):
        routing = {}
    tags = data.get("tags") or []
    if isinstance(tags, str):
        tags = [x.strip() for x in tags.split(",") if x.strip()]
    pkg = AlgorithmPackage(
        package_id=_safe_id(data.get("package_id") or f"herman.{base.lower()}.{name}"),
        name=name,
        version=str(data.get("version", "1.0")),
        author=str(data.get("author", "Herman Batts")),
        base_strategy=base,
        description=str(data.get("description", "")),
        parameters=accepted,
        research=dict(research),
        routing=dict(routing),
        tags=[str(x) for x in tags],
        created_utc=str(data.get("created_utc", "")),
    )
    return pkg, ignored


def load_package(path: str | Path) -> Tuple[AlgorithmPackage, List[str]]:
    p = Path(path)
    if p.suffix.lower() != ".tialgo":
        raise ValueError("Algorithm file must use .tialgo extension")
    data = json.loads(p.read_text(encoding="utf-8"))
    pkg, ignored = validate_package(data)
    pkg.source_path = str(p)
    return pkg, ignored


def save_package(pkg: AlgorithmPackage, path: str | Path) -> Path:
    p = Path(path)
    if p.suffix.lower() != ".tialgo":
        p = p.with_suffix(".tialgo")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(pkg.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def package_from_settings(base_strategy: str, settings: Mapping[str, Any], *, name: str,
                          version: str = "1.0", author: str = "Herman Batts",
                          description: str = "", research: Optional[Dict[str, Any]] = None,
                          routing: Optional[Dict[str, Any]] = None) -> AlgorithmPackage:
    base = str(base_strategy).upper()
    params = {k: v for k, v in settings.items() if _allowed_parameter(base, str(k))}
    return AlgorithmPackage(
        package_id=_safe_id(f"herman.{base.lower()}.{name}.{version}"),
        name=name,
        version=version,
        author=author,
        base_strategy=base,
        description=description,
        parameters=params,
        research=dict(research or {}),
        routing=dict(routing or {}),
        tags=["TechnoInvest", "Herman Batts", base],
        created_utc=datetime.now(timezone.utc).isoformat(),
    )


class AlgorithmLibrary:
    """Persistent algorithm library with at most one active profile per built-in base engine."""

    def __init__(self, library_dir: str | Path = LIBRARY_DIR):
        self.library_dir = Path(library_dir)
        self.registry_file = self.library_dir / "registry.json"
        self.library_dir.mkdir(parents=True, exist_ok=True)
        self.registry = self._load_registry()

    def _load_registry(self) -> Dict[str, Any]:
        try:
            data = json.loads(self.registry_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("active_by_base", {})
                data.setdefault("installed", {})
                return data
        except Exception:
            pass
        return {"active_by_base": {}, "installed": {}}

    def _save_registry(self) -> None:
        self.library_dir.mkdir(parents=True, exist_ok=True)
        self.registry_file.write_text(json.dumps(self.registry, ensure_ascii=False, indent=2), encoding="utf-8")

    def install(self, source: str | Path) -> Tuple[AlgorithmPackage, List[str]]:
        pkg, ignored = load_package(source)
        target = self.library_dir / f"{pkg.package_id}.tialgo"
        shutil.copy2(str(source), str(target))
        pkg.source_path = str(target)
        self.registry["installed"][pkg.package_id] = str(target)
        self._save_registry()
        return pkg, ignored

    def uninstall(self, package_id: str) -> None:
        package_id = str(package_id)
        for base, active_id in list(self.registry.get("active_by_base", {}).items()):
            if active_id == package_id:
                self.registry["active_by_base"].pop(base, None)
        path = self.registry.get("installed", {}).pop(package_id, None)
        if path:
            try:
                Path(path).unlink(missing_ok=True)
            except Exception:
                pass
        self._save_registry()

    def list(self) -> List[AlgorithmPackage]:
        out: List[AlgorithmPackage] = []
        active = self.registry.get("active_by_base", {})
        dirty = False
        for pid, path in list(self.registry.get("installed", {}).items()):
            try:
                pkg, _ = load_package(path)
                pkg.source_path = str(path)
                pkg.active = active.get(pkg.base_strategy) == pkg.package_id
                out.append(pkg)
            except Exception:
                self.registry["installed"].pop(pid, None)
                dirty = True
        if dirty:
            self._save_registry()
        return sorted(out, key=lambda x: (x.base_strategy, x.name.lower(), x.version))

    def get(self, package_id: str) -> AlgorithmPackage:
        path = self.registry.get("installed", {}).get(str(package_id))
        if not path:
            raise KeyError(f"Algorithm package not installed: {package_id}")
        pkg, _ = load_package(path)
        pkg.source_path = str(path)
        pkg.active = self.registry.get("active_by_base", {}).get(pkg.base_strategy) == pkg.package_id
        return pkg

    def activate(self, package_id: str) -> AlgorithmPackage:
        pkg = self.get(package_id)
        self.registry.setdefault("active_by_base", {})[pkg.base_strategy] = pkg.package_id
        self._save_registry()
        pkg.active = True
        return pkg

    def deactivate(self, package_id: str) -> AlgorithmPackage:
        pkg = self.get(package_id)
        active = self.registry.setdefault("active_by_base", {})
        if active.get(pkg.base_strategy) == pkg.package_id:
            active.pop(pkg.base_strategy, None)
            self._save_registry()
        pkg.active = False
        return pkg

    def active_packages(self) -> Dict[str, AlgorithmPackage]:
        out: Dict[str, AlgorithmPackage] = {}
        for base, pid in self.registry.get("active_by_base", {}).items():
            try:
                pkg = self.get(pid)
                out[base] = pkg
            except Exception:
                continue
        return out

    def apply_active(self, settings: Mapping[str, Any]) -> Dict[str, Any]:
        out = dict(settings)
        for base, pkg in self.active_packages().items():
            for key, value in pkg.parameters.items():
                if _allowed_parameter(base, key):
                    out[key] = value
        return out

    def status_text(self) -> str:
        active = self.active_packages()
        if not active:
            return "Встроенные настройки"
        return " | ".join(f"{base}: {pkg.name} v{pkg.version}" for base, pkg in active.items())

def bootstrap_bundled(library: AlgorithmLibrary, bundled_dir: str | Path) -> List[str]:
    """Install bundled .tialgo examples if the package_id is not already present."""
    installed_ids = set(library.registry.get("installed", {}).keys())
    added: List[str] = []
    root = Path(bundled_dir)
    if not root.exists():
        return added
    for p in root.glob("*.tialgo"):
        try:
            pkg, _ = load_package(p)
            if pkg.package_id in installed_ids:
                continue
            library.install(p)
            installed_ids.add(pkg.package_id)
            added.append(pkg.package_id)
        except Exception:
            continue
    return added
