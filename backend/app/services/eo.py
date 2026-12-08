"""Earth observation: which satellite passes and ready-made flood maps exist for an area, and a fallback water mask.

* Scene search — Copernicus Data Space STAC (Sentinel-1 GRD radar: sees through cloud and at night; Sentinel-2 L2A
  optical: cloud-limited). Search needs no account; downloading the imagery does (free CDSE account).
* Copernicus Global Flood Monitoring (GFM) — automatic 20 m flood maps from every Sentinel-1 pass (EODC STAC).
* Fallback — water from a Sentinel-1 VV backscatter raster by threshold, minus permanent water (JRC) and steep slopes.
  Wet snow and ice also look dark on radar in early spring, so the mask is always flagged REQUIRES_QC.

Everything degrades honestly: a failed catalogue reads "catalogue unavailable", never "no images".
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np

from app.core.config import get_settings
from app.core.logging import get_logger

log = get_logger("argus.eo")

CDSE_STAC = "https://stac.dataspace.copernicus.eu/v1/search"
GFM_STAC = "https://stac.eodc.eu/api/v1/search"
TTL_MIN = 6 * 60
S1_THRESHOLD_DB = -16.0  # typical open-water VV threshold; calibrate against JRC permanent water per scene
MAX_SLOPE_DEG = 5.0


# ------------------------------------------------------------------------------------------- catalogue parsing
def parse_stac(payload: dict, kind: str) -> list[dict]:
    """STAC ItemCollection → compact rows (no network)."""
    rows = []
    for f in payload.get("features", []):
        p = f.get("properties") or {}
        assets = f.get("assets") or {}
        row = {"id": f.get("id"), "datetime": p.get("datetime") or p.get("start_datetime"), "kind": kind,
               "platform": p.get("platform"), "orbit": p.get("sat:orbit_state"), "mode": p.get("sar:instrument_mode"),
               "cloud_cover": p.get("eo:cloud_cover")}
        if kind == "GFM":
            key = next((k for k in assets if "flood" in k.lower() and "extent" in k.lower()), None)
            row["flood_extent_href"] = assets[key]["href"] if key else None
        rows.append(row)
    rows.sort(key=lambda r: r["datetime"] or "", reverse=True)
    return rows


def _get(url: str, timeout: float = 40.0) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "ARGUS-FloodOps/0.2 (decision support)"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (fixed public HTTPS endpoints)
        return json.loads(resp.read().decode("utf-8"))


def _search_url(base: str, collection: str, bbox: list[float], start: datetime, end: datetime, extra: dict | None = None) -> str:
    q = {"collections": collection, "bbox": ",".join(f"{v:.5f}" for v in bbox),
         "datetime": f"{start.strftime('%Y-%m-%dT%H:%M:%SZ')}/{end.strftime('%Y-%m-%dT%H:%M:%SZ')}", "limit": 100, **(extra or {})}
    return f"{base}?{urllib.parse.urlencode(q)}"


def _cache(area_id: str) -> Path:
    d = get_settings().data_dir / "runtime" / "cache" / "eo"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{area_id}.json"


def scenes(area_id: str, bbox: list[float], start: datetime, end: datetime, refresh: bool = False,
           offline: bool = False) -> dict:
    """Sentinel-1 / Sentinel-2 passes and GFM flood maps over the area in [start, end]. Never raises."""
    s = get_settings()
    base = {"area_id": area_id, "window": {"from": start.isoformat(), "to": end.isoformat()},
            "sources": ["Copernicus Data Space STAC", "Copernicus GFM (EODC STAC)"]}
    if not s.open_meteo_enabled:  # one switch for all public internet sources (offline installations)
        return {**base, "mode": "NOT_CONFIGURED", "catalogues": {}}
    cf = _cache(area_id)
    key = f"{start.date()}_{end.date()}"
    cached = None
    if cf.exists():
        try:
            cached = json.loads(cf.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cached = None
    now = datetime.now(UTC)
    if cached and cached.get("key") == key and not refresh:
        age = (now - datetime.fromisoformat(cached["fetched_at"])).total_seconds() / 60
        if age <= TTL_MIN:
            return {**base, "mode": "LIVE", "fetched_at": cached["fetched_at"], "catalogues": cached["catalogues"]}
    cats: dict[str, dict] = {}
    for name, url_base, coll, extra in (
        ("S1", CDSE_STAC, "sentinel-1-grd", None),
        ("S2", CDSE_STAC, "sentinel-2-l2a", None),
        ("GFM", GFM_STAC, "GFM", None),
    ):
        if offline:
            cats[name] = {"status": "UNAVAILABLE", "error": "offline mode", "items": []}
            continue
        url = _search_url(url_base, coll, bbox, start, end, extra)
        try:
            cats[name] = {"status": "OK", "url": url, "items": parse_stac(_get(url), name)}
        except Exception as exc:  # network / HTTP / JSON → the catalogue is unavailable, not empty
            cats[name] = {"status": "UNAVAILABLE", "url": url, "error": type(exc).__name__, "items": []}
            log.warning("eo catalogue %s failed for %s: %s", name, area_id, exc)
    if any(c["status"] == "OK" for c in cats.values()):
        cf.write_text(json.dumps({"key": key, "fetched_at": now.isoformat(), "catalogues": cats}), encoding="utf-8")
        return {**base, "mode": "LIVE", "fetched_at": now.isoformat(), "catalogues": cats}
    if cached and cached.get("key") == key:
        return {**base, "mode": "CACHED", "fetched_at": cached["fetched_at"], "catalogues": cached["catalogues"]}
    return {**base, "mode": "OFFLINE", "catalogues": cats}


def default_window(reference: datetime, live: bool) -> tuple[datetime, datetime]:
    """Live areas: the last 30 days. Historical replays: ±15 days around the replayed event."""
    if live:
        end = datetime.now(UTC)
        return end - timedelta(days=30), end
    return reference - timedelta(days=15), reference + timedelta(days=15)


# ------------------------------------------------------------------------------------------- fallback water mask
def s1_water_mask(vv: np.ndarray, permanent: np.ndarray | None = None, slope_deg: np.ndarray | None = None,
                  threshold_db: float = S1_THRESHOLD_DB, linear: bool = False) -> dict:
    """Flood water from Sentinel-1 VV backscatter: VV < threshold, minus permanent water and slopes > 5°.

    Returns the boolean masks and counts; always flagged REQUIRES_QC (wet snow / ice / radar shadow look dark too)."""
    v = np.asarray(vv, dtype=float)
    if linear:
        with np.errstate(divide="ignore", invalid="ignore"):
            v = 10 * np.log10(np.where(v > 0, v, np.nan))
    water = np.isfinite(v) & (v < threshold_db)
    excluded = np.zeros_like(water)
    if slope_deg is not None:
        excluded |= np.asarray(slope_deg, dtype=float) > MAX_SLOPE_DEG
    flood = water & ~excluded
    perm = np.zeros_like(water) if permanent is None else np.asarray(permanent, dtype=bool)
    flood &= ~perm
    return {"water": water, "flood": flood, "excluded": excluded, "quality": "REQUIRES_QC",
            "counts": {"water": int(water.sum()), "flood": int(flood.sum()), "permanent": int((water & perm).sum()),
                       "excluded": int(excluded.sum()), "valid": int(np.isfinite(v).sum())},
            "threshold_db": threshold_db}
