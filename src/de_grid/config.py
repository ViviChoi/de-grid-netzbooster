"""Typed YAML configuration loader and path resolution for de_grid."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any
import yaml


REPO_ROOT: Path = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class StressWeekConfig:
    """Configuration for the 168-hour congestion stress week and regional split."""

    hours: int
    start_step: int
    start_hour: int
    peak_hour_idx: int
    peak_hour_global: int
    resolution_min: int
    split_lat: float = 51.0


@dataclass(frozen=True)
class ScalingConfig:
    """Transparent scaling multipliers applied to wind and load profiles."""

    wind_scale: float
    load_scale: float


@dataclass(frozen=True)
class CostsConfig:
    """Market marginal costs and Redispatch 2.0 adjustment costs in EUR/MWh."""

    marginal_eur_mwh: dict[str, float]
    redispatch_up_eur_mwh: float
    redispatch_down_eur_mwh: float
    wind_curtailment_eur_mwh: float


@dataclass(frozen=True)
class PSTConfig:
    """Phase-shifting transformer portfolio parameters."""

    count: int
    min_deg: float
    max_deg: float
    names: tuple[str, ...]


@dataclass(frozen=True)
class NetzboosterConfig:
    """Grid-side BESS (Netzbooster) sizing and degradation parameters."""

    p_nom_mw: float
    durations_h: tuple[float, ...]
    rte: float
    c_deg_eur_mwh: float


@dataclass(frozen=True)
class MarginsConfig:
    """Thermal, voltage, and N-1 contingency screening thresholds."""

    default_s_max_pu: float
    tight_s_max_pu: float
    v_min_pu: float
    v_max_pu: float
    top_n_contingencies: int


@dataclass(frozen=True)
class ProjectConfig:
    """Root typed configuration object for the DE EHV simulation pipeline."""

    seed: int
    simbench_code: str
    stress_week: StressWeekConfig
    scaling: ScalingConfig
    costs: CostsConfig
    pst: PSTConfig
    netzbooster: NetzboosterConfig
    margins: MarginsConfig
    root_dir: Path

    @property
    def processed_dir(self) -> Path:
        """Return directory for lightweight processed parquet/JSON artifacts."""
        return self.root_dir / "data" / "processed"

    @property
    def reports_dir(self) -> Path:
        """Return directory for phase verification reports."""
        return self.root_dir / "reports"


def resolve_path(path: str | Path, root: Path = REPO_ROOT) -> Path:
    """Resolve a relative path against the repository root."""
    candidate = Path(path)
    return candidate if candidate.is_absolute() else (root / candidate).resolve()


def _validate_raw(raw: dict[str, Any]) -> None:
    required = {
        "seed",
        "simbench_code",
        "stress_week",
        "scaling",
        "costs",
        "pst",
        "netzbooster",
        "margins",
    }
    missing = required - set(raw.keys())
    if missing:
        raise ValueError(f"Missing required config sections: {sorted(missing)}")


def load_config(path: str | Path | None = None) -> ProjectConfig:
    """Load and validate config.yaml into a typed ProjectConfig dataclass."""
    cfg_path = resolve_path(path or "config.yaml")
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Expected mapping in config file {cfg_path}")
    _validate_raw(raw)

    sw_raw = raw["stress_week"]
    start_hour = int(sw_raw.get("start_hour", sw_raw["start_step"] // (60 // int(sw_raw["resolution_min"]))))
    peak_idx = int(sw_raw["peak_hour_idx"])
    hours = int(sw_raw["hours"])
    if hours <= 0:
        raise ValueError(f"stress_week.hours must be positive, got {hours}")
    if not (0 <= peak_idx < hours):
        raise ValueError(f"stress_week.peak_hour_idx={peak_idx} outside [0, {hours})")

    sw = StressWeekConfig(
        hours=hours,
        start_step=int(sw_raw["start_step"]),
        start_hour=start_hour,
        peak_hour_idx=peak_idx,
        peak_hour_global=int(sw_raw.get("peak_hour_global", start_hour + peak_idx)),
        resolution_min=int(sw_raw["resolution_min"]),
        split_lat=float(sw_raw.get("split_lat", 51.0)),
    )

    sc_raw = raw["scaling"]
    scaling = ScalingConfig(
        wind_scale=float(sc_raw["wind_scale"]),
        load_scale=float(sc_raw["load_scale"]),
    )
    if scaling.wind_scale <= 0 or scaling.load_scale <= 0:
        raise ValueError("scaling multipliers must be positive")

    c_raw = raw["costs"]
    costs = CostsConfig(
        marginal_eur_mwh={str(k): float(v) for k, v in c_raw["marginal_eur_mwh"].items()},
        redispatch_up_eur_mwh=float(c_raw["redispatch_up_eur_mwh"]),
        redispatch_down_eur_mwh=float(c_raw["redispatch_down_eur_mwh"]),
        wind_curtailment_eur_mwh=float(c_raw["wind_curtailment_eur_mwh"]),
    )

    pst_raw = raw["pst"]
    pst = PSTConfig(
        count=int(pst_raw["count"]),
        min_deg=float(pst_raw["min_deg"]),
        max_deg=float(pst_raw["max_deg"]),
        names=tuple(str(x) for x in pst_raw.get("names", ())),
    )
    if not (pst.min_deg < 0.0 < pst.max_deg):
        raise ValueError(f"Invalid PST angle bounds: [{pst.min_deg}, {pst.max_deg}]")
    if pst.names and len(pst.names) != pst.count:
        raise ValueError(f"pst.count={pst.count} does not match len(pst.names)={len(pst.names)}")

    nb_raw = raw["netzbooster"]
    nb = NetzboosterConfig(
        p_nom_mw=float(nb_raw["p_nom_mw"]),
        durations_h=tuple(float(d) for d in nb_raw["durations_h"]),
        rte=float(nb_raw["rte"]),
        c_deg_eur_mwh=float(nb_raw["c_deg_eur_mwh"]),
    )
    if not (0.0 < nb.rte <= 1.0):
        raise ValueError(f"netzbooster.rte must be in (0, 1], got {nb.rte}")

    m_raw = raw["margins"]
    margins = MarginsConfig(
        default_s_max_pu=float(m_raw["default_s_max_pu"]),
        tight_s_max_pu=float(m_raw["tight_s_max_pu"]),
        v_min_pu=float(m_raw["v_min_pu"]),
        v_max_pu=float(m_raw["v_max_pu"]),
        top_n_contingencies=int(m_raw["top_n_contingencies"]),
    )
    if not (0.0 < margins.tight_s_max_pu <= margins.default_s_max_pu):
        raise ValueError("Invalid thermal safety margins")

    return ProjectConfig(
        seed=int(raw["seed"]),
        simbench_code=str(raw["simbench_code"]),
        stress_week=sw,
        scaling=scaling,
        costs=costs,
        pst=pst,
        netzbooster=nb,
        margins=margins,
        root_dir=cfg_path.parent.resolve(),
    )
