"""First-order hydraulic checks for protection and drainage structures.

These are screening checks, not structural or hydrodynamic design. Each answers one plain question from numbers a
specialist can verify on site, and reports NOT_ASSESSED with the missing input when that number is unknown:

* dyke / dam — does the modelled water rise above the crest?  freeboard = crest − water surface;
  overflow over the crest per metre of length from the broad-crested weir law q = C·H^1.5 (C ≈ 1.7 m^0.5/s);
* basin — how much water fits below the spill level, and how long do the available pumps need to empty it;
* culvert — full-pipe capacity from Manning: Q = (1/n)·A·R^(2/3)·S^(1/2), A = πD²/4, R = D/4.

The flood surfaces ARGUS consumes are modelled without the structure, so "water above ground at the dyke line"
is the water the dyke must hold back: a conservative screening assumption, stated in every result.
"""

from __future__ import annotations

import math

import numpy as np

FREEBOARD_WARN_M = 0.3  # below this freeboard the dyke is reported as LOW_FREEBOARD
WEIR_C = 1.7  # broad-crested weir coefficient, SI (m^0.5/s)
MANNING_N = {"CONCRETE": 0.013, "CORRUGATED_METAL": 0.024, "DEFAULT": 0.015}


def overtopping(water_above_ground_m: float | None, height_m: float | None = None, crest_elev_m: float | None = None,
                ground_elev_m: float | None = None, length_m: float | None = None) -> dict:
    """Freeboard of a dyke / dam against the modelled water. ``height_m`` is the crest above the surrounding ground;
    ``crest_elev_m`` + ``ground_elev_m`` are used when only the absolute crest elevation is known."""
    if height_m is None and (crest_elev_m is None or ground_elev_m is None):
        return {"status": "NOT_ASSESSED", "missing": "crest_height"}
    if water_above_ground_m is None or not math.isfinite(water_above_ground_m) or water_above_ground_m <= 0:
        return {"status": "DRY", "water_m": 0.0, "freeboard_m": height_m if height_m is not None else None}
    crest = height_m if height_m is not None else float(crest_elev_m) - float(ground_elev_m)  # type: ignore[arg-type]
    freeboard = crest - water_above_ground_m
    out = {"water_m": round(water_above_ground_m, 2), "crest_m": round(crest, 2), "freeboard_m": round(freeboard, 2)}
    if freeboard < 0:
        head = -freeboard
        q_per_m = WEIR_C * head ** 1.5
        out.update({"status": "OVERTOPPED", "overflow_m3s_per_m": round(q_per_m, 3),
                    "overflow_m3s": round(q_per_m * length_m, 1) if length_m else None})
    elif freeboard < FREEBOARD_WARN_M:
        out["status"] = "LOW_FREEBOARD"
    else:
        out["status"] = "SAFE"
    return out


def basin_volume_from_dem(dem: np.ndarray, cell_area_m2: float, spill_elev_m: float) -> float:
    """Storage below the spill elevation inside a basin footprint: Σ max(0, spill − z)·cell area (NaN cells skipped)."""
    z = np.asarray(dem, dtype=float)
    depth = np.where(np.isfinite(z), np.clip(spill_elev_m - z, 0.0, None), 0.0)
    return float(depth.sum() * cell_area_m2)


def drain_time(volume_m3: float | None, pumps_m3h: float | None) -> dict:
    """Hours the available pumps need to empty ``volume_m3`` (ignores further inflow — stated in the result)."""
    if not volume_m3:
        return {"status": "NOT_ASSESSED", "missing": "storage_volume"}
    if not pumps_m3h:
        return {"status": "NOT_ASSESSED", "missing": "pump_capacity", "volume_m3": round(volume_m3)}
    return {"status": "OK", "volume_m3": round(volume_m3), "pumps_m3h": round(pumps_m3h),
            "hours": round(volume_m3 / pumps_m3h, 1)}


def culvert_capacity(diameter_m: float | None, slope: float | None, material: str = "DEFAULT") -> dict:
    """Full-flow capacity of a circular culvert (Manning)."""
    if not diameter_m or diameter_m <= 0:
        return {"status": "NOT_ASSESSED", "missing": "diameter"}
    if not slope or slope <= 0:
        return {"status": "NOT_ASSESSED", "missing": "slope"}
    n = MANNING_N.get(material, MANNING_N["DEFAULT"])
    area = math.pi * diameter_m ** 2 / 4
    radius = diameter_m / 4
    q = (1 / n) * area * radius ** (2 / 3) * math.sqrt(slope)
    return {"status": "OK", "capacity_m3s": round(q, 3), "capacity_m3h": round(q * 3600), "manning_n": n}
