"""Resident view: a public, plain-language flood risk card for one place.

The backend precomputes, for the current scenario, a grid of cells (100 m) with the modelled water above ground for
the expected and the highest scenario variant over the whole horizon, the time water first reaches 10 cm, and the
time the cell's sector loses road access. The page looks a place up in that grid (street, own location), so it
works offline and in the static online demo. Levels follow the England Environment Agency pattern:

0 — no threat in the scenario;  1 — flooding possible, prepare (only the highest variant floods the place);
2 — flooding expected, act (the expected variant floods it);  3 — danger to life (expected water ≥ 0.7 m).

It is a scenario-based estimate on 30 m terrain, not a forecast for a particular house — the page says so.
"""

from __future__ import annotations

import threading

import numpy as np
from pyproj import Transformer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import OperationalArea, RoadSegment
from app.repositories.context import load_context
from app.services.clock import area_now, to_minutes
from app.services.deadlines.windows import sector_access
from app.services.naming import area_names, is_named
from app.services.routing.access import AccessConfig, build_access_model
from app.services.scenario.runtime import current_scenario, runtime_for

CELL_M = 100.0
WET_M = 0.10  # water above ground that counts as "reaches the place"
DANGER_M = 0.70  # expected water depth reported as danger to life

_cache: dict[tuple, dict] = {}
_lock = threading.Lock()


def _onset(levels: np.ndarray, times: np.ndarray) -> np.ndarray:
    """First time (minutes) each row reaches WET_M; NaN when it never does."""
    wet = np.nan_to_num(levels, nan=-1.0) >= WET_M
    first = np.argmax(wet, axis=1).astype(float)
    out = times[first.astype(int)].astype(float)
    out[~wet.any(axis=1)] = np.nan
    return out


def resident_grid(db: Session, area: OperationalArea) -> dict:
    sc = current_scenario(db, area.id)
    key = (area.id, sc.id, area.data_version)
    with _lock:
        hit = _cache.get(key)
    if hit is not None:
        return hit
    rt = runtime_for(sc)
    worst = rt.members_order[-1]
    grid_crs = rt.provider.grid().crs
    to_grid = Transformer.from_crs("EPSG:4326", grid_crs, always_xy=True)
    to_ll = Transformer.from_crs(grid_crs, "EPSG:4326", always_xy=True)
    minx, miny, maxx, maxy = area.bbox
    xs_c, ys_c = to_grid.transform([minx, maxx, minx, maxx], [miny, miny, maxy, maxy])
    x0, x1, y0, y1 = min(xs_c), max(xs_c), min(ys_c), max(ys_c)
    nx, ny = int((x1 - x0) // CELL_M) + 1, int((y1 - y0) // CELL_M) + 1
    gx, gy = np.meshgrid(x0 + (np.arange(nx) + 0.5) * CELL_M, y0 + (np.arange(ny) + 0.5) * CELL_M)
    px, py = gx.ravel(), gy.ravel()
    times = np.asarray(rt.frame_offsets, dtype=float)
    lv_e = rt.provider.relative_level_points(rt.member, px, py, times)
    lv_w = rt.provider.relative_level_points(worst, px, py, times)
    max_e = np.nan_to_num(np.nanmax(np.where(np.isfinite(lv_e), lv_e, -np.inf), axis=1), neginf=0.0)
    max_w = np.nan_to_num(np.nanmax(np.where(np.isfinite(lv_w), lv_w, -np.inf), axis=1), neginf=0.0)
    on_e, on_w = _onset(lv_e, times), _onset(lv_w, times)

    # when each sector loses road access (expected variant); the page finds the sector by point-in-polygon
    ctx = load_context(db, area.id)
    now_min = to_minutes(rt.reference_time, area_now(area))
    model = build_access_model(ctx, rt, AccessConfig(member=rt.member), now_min=now_min)
    sectors, _loss = sector_access(model, now_min)
    lost = {s["code"]: (s["access_lost_at"], s["isolated_now"]) for s in sectors}

    level = np.zeros(px.size, dtype=int)
    level[max_w >= WET_M] = 1
    level[max_e >= WET_M] = 2
    level[max_e >= DANGER_M] = 3
    idx = np.flatnonzero(level > 0)
    lon, lat = to_ll.transform(px[idx], py[idx])
    cells = [[round(float(lon[k]), 5), round(float(lat[k]), 5), int(level[i]),
              None if np.isnan(on_e[i]) else int(on_e[i]), None if np.isnan(on_w[i]) else int(on_w[i]),
              round(float(max_e[i]), 1), round(float(max_w[i]), 1)] for k, i in enumerate(idx)]

    names = area_names(db, area)
    streets = []
    by_road: dict[str, list] = {}
    for seg in db.scalars(select(RoadSegment).where(RoadSegment.area_id == area.id).order_by(RoadSegment.id)):
        if is_named({"original": seg.name_original}, seg.road_id):
            by_road.setdefault(seg.road_id, []).append(seg)
    for rid, segs in by_road.items():
        # sample points along the whole street (every ~100 m) so a long street is not judged by one point
        pts: list[list[float]] = []
        for seg in segs:
            n = max(1, int(seg.length_m // CELL_M))
            for k in range(n + 1):
                c = seg.geom.interpolate(k / n, normalized=True)
                pts.append([round(c.x, 5), round(c.y, 5)])
        step = max(1, len(pts) // 60)
        row = names["roads"].get(rid) or {}
        mid = pts[len(pts) // 2]
        streets.append({"id": rid, "kk": row.get("kk"), "ru": row.get("ru"), "en": row.get("en"),
                        "lon": mid[0], "lat": mid[1], "points": pts[::step]})
    data = {
        "area_id": area.id, "names": {"kk": area.name_kk, "ru": area.name_ru, "en": area.name_en},
        "mode": area.clock_mode, "scenario_mode": sc.mode, "data_profile": (area.config or {}).get("data_profile", "demo"), "is_demo": area.is_demo,
        "reference_time": rt.reference_time.isoformat(), "now_min": now_min, "utc_offset_min": area.utc_offset_min,
        "scenario": {"id": sc.id, "version": sc.version, "expected": rt.member, "worst": worst},
        "grid": {"cell_m": CELL_M, "match_m": CELL_M * 0.75,
                 "fields": ["lon", "lat", "level", "onset_expected", "onset_worst", "depth_expected", "depth_worst"]},
        "cells": cells,
        "sectors": [{"code": c, "names": sec.names, "access_lost_at": lost.get(c, (None, False))[0],
                     "isolated_now": lost.get(c, (None, False))[1], "polygon": _ring(sec.geom)}
                    for c, sec in ctx.sectors.items()],
        "streets": sorted(streets, key=lambda s: (s["ru"] or "")),
        "shelters": (area.config or {}).get("shelters") or [],
        "thresholds": {"wet_m": WET_M, "danger_m": DANGER_M},
    }
    with _lock:
        for k in [k for k in _cache if k[0] == area.id]:
            _cache.pop(k, None)
        _cache[key] = data
    return data


def _ring(geom) -> list[list[float]]:  # type: ignore[no-untyped-def]
    """Outer ring (lon/lat) of a sector polygon, rounded — sectors are analysis grid cells."""
    g = max(geom.geoms, key=lambda p: p.area) if geom.geom_type == "MultiPolygon" else geom
    return [[round(x, 5), round(y, 5)] for x, y in g.exterior.coords]
