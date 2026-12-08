"""Pre-season flood severity indicator — "is this spring shaping up like 2024?"

An early-warning INDICATOR, not a forecast. From free Open-Meteo data at the area centre:
* winter water — precipitation 1 Nov → 31 Mar (mm), the water stored in the snowpack (ERA5-Land reanalysis);
* frost — freezing index Σ max(0, −T_mean) over the same months (°C·days): deeper frozen soil, less infiltration;
* autumn wetness — precipitation in September–October before the winter (mm): wet soil takes less meltwater.
Each is a z-score against the 1991–2020 seasons; the index is their mean (equal weights, stated). For the season in
progress the sums run to today and are compared with past seasons summed to the same day.

The index is checked against what happened: the spring peak river discharge (15 Mar – 31 May) of GloFAS v4 at the
area's river cell, year by year (Spearman rank correlation, reported with n). Nearest past seasons by the three
z-scores are shown as analogues. GloFAS and ERA5 are global models (~5 km / ~9 km): context, never a local gauge.
"""

from __future__ import annotations

import hashlib
import json
import urllib.parse
import urllib.request
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np

from app.core.config import get_settings
from app.core.logging import get_logger

log = get_logger("argus.season")

ARCHIVE = "https://archive-api.open-meteo.com/v1/archive"
FLOOD = "https://flood-api.open-meteo.com/v1/flood"
CLIM = (1991, 2020)
TTL_MIN = 12 * 60  # the inputs change daily at most
STALE_MIN = 7 * 24 * 60


# ------------------------------------------------------------------------------------------- pure computation
def _season_mask(dates: np.ndarray, year: int, months_from: tuple[int, int], months_to: tuple[int, int],
                 until_doy: int | None = None) -> np.ndarray:
    """Boolean mask for [months_from (year-1 when > months_to)… months_to] of the season ending in ``year``."""
    m0, d0 = months_from
    m1, d1 = months_to
    start = date(year - 1 if (m0, d0) > (m1, d1) else year, m0, d0)
    end = date(year, m1, d1)
    if until_doy is not None:
        end = min(end, start + timedelta(days=until_doy))
    return (dates >= np.datetime64(start)) & (dates <= np.datetime64(end))


def season_features(dates: np.ndarray, tmean: np.ndarray, precip: np.ndarray, year: int,
                    until_doy: int | None = None) -> dict | None:
    """Winter water, freezing index and autumn wetness of the season ending in ``year`` (None if data are short)."""
    w = _season_mask(dates, year, (11, 1), (3, 31), until_doy)
    a = _season_mask(dates, year - 1, (9, 1), (10, 31))  # the autumn before the winter
    if w.sum() < (until_doy if until_doy is not None else 140) * 0.9 or a.sum() < 55:
        return None
    tw = tmean[w]
    return {"winter_mm": float(np.nansum(precip[w])), "frost_cdd": float(np.nansum(np.clip(-tw, 0, None))),
            "autumn_mm": float(np.nansum(precip[a]))}


def spring_peak(dates: np.ndarray, q: np.ndarray, year: int) -> float | None:
    m = (dates >= np.datetime64(date(year, 3, 15))) & (dates <= np.datetime64(date(year, 5, 31)))
    vals = q[m]
    return float(np.nanmax(vals)) if m.sum() >= 60 and np.isfinite(vals).any() else None


def _rank(x: np.ndarray) -> np.ndarray:
    order = np.argsort(x, kind="mergesort")
    r = np.empty(len(x))
    r[order] = np.arange(len(x), dtype=float)
    for v in np.unique(x):  # average ranks for ties
        idx = np.flatnonzero(x == v)
        if len(idx) > 1:
            r[idx] = r[idx].mean()
    return r


def spearman(x: list[float], y: list[float]) -> float | None:
    if len(x) < 8:
        return None
    rx, ry = _rank(np.asarray(x, dtype=float)), _rank(np.asarray(y, dtype=float))
    c = np.corrcoef(rx, ry)[0, 1]
    return float(c) if np.isfinite(c) else None


def category(index: float) -> str:
    if index >= 1.0:
        return "MUCH_ABOVE"
    if index >= 0.5:
        return "ABOVE"
    if index > -0.5:
        return "NEAR"
    return "BELOW"


def compute(weather: dict, flood: dict | None, today: date) -> dict:
    """Index for every season with data + the season in progress, checked against GloFAS spring peaks."""
    d = weather.get("daily") or {}
    dates = np.array(d.get("time") or [], dtype="datetime64[D]")
    tmean = np.array([np.nan if v is None else v for v in d.get("temperature_2m_mean") or []], dtype=float)
    precip = np.array([np.nan if v is None else v for v in d.get("precipitation_sum") or []], dtype=float)
    fq_dates, fq = np.array([], dtype="datetime64[D]"), np.array([])
    if flood:
        f = flood.get("daily") or {}
        fq_dates = np.array(f.get("time") or [], dtype="datetime64[D]")
        fq = np.array([np.nan if v is None else v for v in f.get("river_discharge") or []], dtype=float)

    # the season in progress: ends 31 Mar of this year (Jan–Oct) or of next year (Nov–Dec)
    cur_year = today.year + 1 if today.month >= 11 else today.year
    cur_start = date(cur_year - 1, 11, 1)
    in_season = cur_start <= today <= date(cur_year, 3, 31)
    # reanalysis runs ~5 days behind real time: compare seasons up to the last day that has data, not up to today
    valid = np.isfinite(tmean) & np.isfinite(precip) if tmean.size == dates.size == precip.size else np.zeros(0, bool)
    last = date.fromisoformat(str(dates[valid].max())) if valid.any() else today
    as_of = min(today, last)
    until = max(0, (as_of - cur_start).days) if in_season else None
    years = range(int(str(dates.min())[:4]) + 1, cur_year + 1) if dates.size else range(0)

    full: dict[int, dict] = {}
    to_date: dict[int, dict] = {}
    for y in years:
        if y < cur_year or not in_season:
            fs = season_features(dates, tmean, precip, y)
            if fs:
                full[y] = fs
        if in_season:
            fs = season_features(dates, tmean, precip, y, until)
            if fs:
                to_date[y] = fs
    clim_src = to_date if in_season else full
    clim = [clim_src[y] for y in clim_src if CLIM[0] <= y <= CLIM[1]]
    if len(clim) < 20:
        return {"status": "INSUFFICIENT_DATA", "climatology_years": len(clim)}
    stats = {k: (float(np.mean([c[k] for c in clim])), float(np.std([c[k] for c in clim]) or 1.0))
             for k in ("winter_mm", "frost_cdd", "autumn_mm")}

    def zs(fs: dict) -> dict:
        return {k: (fs[k] - stats[k][0]) / stats[k][1] for k in stats}

    def index(z: dict) -> float:
        return float(np.mean(list(z.values())))

    seasons = []
    fstats = _full_stats(full) if full else stats  # completed seasons are compared over whole seasons
    for y, fs in sorted(full.items()):
        z = {k: (fs[k] - fstats[k][0]) / fstats[k][1] for k in stats}
        peak = spring_peak(fq_dates, fq, y) if fq.size else None
        seasons.append({"year": y, **{k: round(v, 1) for k, v in fs.items()}, "z": {k: round(v, 2) for k, v in z.items()},
                        "index": round(index(z), 2), "spring_peak_m3s": None if peak is None else round(peak, 1)})
    pairs = [(s["index"], s["spring_peak_m3s"]) for s in seasons if s["spring_peak_m3s"] is not None]
    skill = spearman([p[0] for p in pairs], [p[1] for p in pairs])

    current = None
    if in_season and cur_year in to_date:
        z = zs(to_date[cur_year])
        idx = index(z)
        # analogues: past seasons to the same date, nearest in the three z-scores
        dist = []
        for y, fs in to_date.items():
            if y == cur_year:
                continue
            zy = zs(fs)
            dist.append((float(np.sqrt(sum((zy[k] - z[k]) ** 2 for k in z))), y))
        analog_years = [y for _, y in sorted(dist)[:3]]
        peaks = {s["year"]: s["spring_peak_m3s"] for s in seasons}
        current = {"season": cur_year, "as_of": as_of.isoformat(), "days_into_season": until + 1,
                   **{k: round(v, 1) for k, v in to_date[cur_year].items()}, "z": {k: round(v, 2) for k, v in z.items()},
                   "index": round(idx, 2), "category": category(idx),
                   "analogues": [{"year": y, "spring_peak_m3s": peaks.get(y)} for y in analog_years]}
    elif not in_season:
        nxt = date(cur_year if today.month < 11 else cur_year, 11, 1)
        current = {"season": cur_year + (0 if today.month >= 11 else 1), "as_of": today.isoformat(),
                   "starts": nxt.isoformat(), "index": None, "category": "OFF_SEASON"}
    return {"status": "OK", "climatology": f"{CLIM[0]}–{CLIM[1]}", "weights": "equal (winter water, frost, autumn wetness)",
            "seasons": seasons, "current": current,
            "skill": {"spearman_index_vs_spring_peak": None if skill is None else round(skill, 2), "n": len(pairs),
                      "target": "GloFAS v4 spring peak discharge (15 Mar – 31 May)"},
            "climatology_stats": {k: {"mean": round(v[0], 1), "sd": round(v[1], 1)} for k, v in stats.items()}}


def _full_stats(full: dict[int, dict]) -> dict:
    clim = [full[y] for y in full if CLIM[0] <= y <= CLIM[1]]
    return {k: (float(np.mean([c[k] for c in clim])), float(np.std([c[k] for c in clim]) or 1.0))
            for k in ("winter_mm", "frost_cdd", "autumn_mm")}


# ------------------------------------------------------------------------------------------- fetch + cache
def _cache_file(area_id: str) -> Path:
    d = get_settings().data_dir / "runtime" / "cache" / "season"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{area_id}.json"


def _get(url: str, timeout: float = 60.0) -> tuple[dict, str]:
    req = urllib.request.Request(url, headers={"User-Agent": "ARGUS-FloodOps/0.2 (decision support)"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (fixed public HTTPS endpoints)
        raw = resp.read()
    return json.loads(raw.decode("utf-8")), hashlib.sha256(raw).hexdigest()


def urls(lat: float, lon: float, river_lat: float, river_lon: float, today: date) -> dict[str, str]:
    end = today - timedelta(days=6)  # ERA5-Land reaches ~5 days behind real time
    w = {"latitude": lat, "longitude": lon, "start_date": "1990-09-01", "end_date": end.isoformat(),
         "daily": "temperature_2m_mean,precipitation_sum", "timezone": "Asia/Almaty"}
    f = {"latitude": river_lat, "longitude": river_lon, "start_date": "1990-09-01", "end_date": today.isoformat(),
         "daily": "river_discharge", "cell_selection": "nearest"}
    return {"weather": f"{ARCHIVE}?{urllib.parse.urlencode(w)}", "flood": f"{FLOOD}?{urllib.parse.urlencode(f)}"}


def season_index(area_id: str, lat: float, lon: float, river: tuple[float, float] | None = None,
                 refresh: bool = False, offline: bool = False) -> dict:
    """Index with an honest mode label (LIVE / CACHED / STALE / OFFLINE / NOT_CONFIGURED). Never raises."""
    s = get_settings()
    base = {"area_id": area_id, "kind": "season_index", "authority": "GLOBAL_MODEL",
            "sources": ["Open-Meteo Historical Weather API (ERA5-Land)", "Open-Meteo Flood API (GloFAS v4)"],
            "requested_coordinate": {"lat": lat, "lon": lon}}
    if not s.open_meteo_enabled:
        return {**base, "mode": "NOT_CONFIGURED", "data": None, "message": "ARGUS_OPEN_METEO_ENABLED=false"}
    cf = _cache_file(area_id)
    cached = None
    if cf.exists():
        try:
            cached = json.loads(cf.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cached = None
    now = datetime.now(UTC)
    age = (now - datetime.fromisoformat(cached["fetched_at"])).total_seconds() / 60 if cached else None
    if cached and not refresh and age is not None and age <= TTL_MIN:
        return {**base, "mode": "LIVE", "data": cached["data"], "fetched_at": cached["fetched_at"], "age_min": round(age),
                "inputs": cached.get("inputs")}
    error = "offline mode" if offline else None
    if not offline:
        try:
            today = now.date()
            rl, rn = river or (lat, lon)
            u = urls(lat, lon, rl, rn, today)
            weather, wsha = _get(u["weather"])
            try:
                flood, fsha = _get(u["flood"])
            except Exception as exc:  # the index still works without the GloFAS check
                flood, fsha = None, None
                log.warning("season: GloFAS fetch failed for %s: %s", area_id, exc)
            data = compute(weather, flood, today)
            inputs = [{"url": u["weather"], "sha256": wsha}] + ([{"url": u["flood"], "sha256": fsha}] if fsha else [])
            entry = {"fetched_at": now.isoformat(), "data": data, "inputs": inputs}
            cf.write_text(json.dumps(entry), encoding="utf-8")
            return {**base, "mode": "LIVE", "data": data, "fetched_at": entry["fetched_at"], "age_min": 0, "inputs": inputs}
        except Exception as exc:  # network / HTTP / JSON / computation → degrade honestly
            error = f"{type(exc).__name__}: {exc}"
            log.warning("season index fetch failed for %s: %s", area_id, error)
    if cached:
        return {**base, "mode": "STALE" if (age or 0) > STALE_MIN else "CACHED", "data": cached["data"],
                "fetched_at": cached["fetched_at"], "age_min": round(age or 0), "inputs": cached.get("inputs"),
                "message": f"Last fetch failed — {error}"}
    return {**base, "mode": "OFFLINE", "data": None, "fetched_at": None, "message": f"No cached data — {error}"}
