"""Protection and drainage structures: OSM import, manual input and screening checks against the flood scenario.

Open data give positions (OpenStreetMap: man_made=dyke, embankment=dyke, waterway=dam/weir, tunnel=culvert,
landuse/water=basin|reservoir, man_made=pumping_station) but almost never the numbers a check needs — crest height,
storage, culvert diameter and slope. Those come from specialists (manual input); until then a check reports
NOT_ASSESSED with the missing input instead of guessing.
"""

from __future__ import annotations

import json
import math
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from typing import Any

import numpy as np
from pyproj import Transformer
from shapely.geometry import LineString, Point, Polygon, mapping, shape
from shapely.ops import transform as shp_transform
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import resolve_data_path
from app.core.logging import get_logger
from app.models import OperationalArea, Resource, Structure
from app.services.hydraulics.checks import basin_volume_from_dem, culvert_capacity, drain_time, overtopping
from app.services.scenario.runtime import current_scenario, runtime_for

log = get_logger("argus.structures")

KINDS = ("DYKE", "DAM", "CULVERT", "BASIN", "RESERVOIR", "CHANNEL", "PUMP_STATION")
KIND_LABEL = {  # kk / ru / en
    "DYKE": ("Бөгет (вал)", "Дамба (вал)", "Dyke"),
    "DAM": ("Плотина", "Плотина", "Dam"),
    "CULVERT": ("Су өткізу құбыры", "Водопропускная труба", "Culvert"),
    "BASIN": ("Су жинайтын шұңқыр", "Котлован-накопитель", "Retention basin"),
    "RESERVOIR": ("Су қоймасы", "Водохранилище", "Reservoir"),
    "CHANNEL": ("Су бұру арнасы", "Отводной канал", "Drainage channel"),
    "PUMP_STATION": ("Сорғы станциясы", "Насосная станция", "Pump station"),
}
# Public Overpass instances, tried in order: the main instance is often overloaded (502 / timeouts).
OVERPASS_URLS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
)
OVERPASS_QUERY = """[out:json][timeout:90];
(
  way["man_made"="dyke"]({bbox});
  way["embankment"="dyke"]({bbox});
  way["waterway"~"^(dam|weir)$"]({bbox});
  way["tunnel"="culvert"]({bbox});
  way["man_made"="culvert"]({bbox});
  node["man_made"="culvert"]({bbox});
  way["landuse"~"^(basin|reservoir)$"]({bbox});
  way["water"~"^(reservoir|basin|retention_basin)$"]({bbox});
  way["waterway"~"^(canal|drain|ditch)$"]({bbox});
  way["man_made"="pumping_station"]({bbox});
  node["man_made"="pumping_station"]({bbox});
);
out tags geom;"""


# ------------------------------------------------------------------------------------------- OSM import
def classify(tags: dict[str, str]) -> str | None:
    if tags.get("man_made") == "dyke" or tags.get("embankment") == "dyke":
        return "DYKE"
    if tags.get("waterway") in ("dam", "weir"):
        return "DAM"
    if tags.get("tunnel") == "culvert" or tags.get("man_made") == "culvert":
        return "CULVERT"
    if tags.get("man_made") == "pumping_station":
        return "PUMP_STATION"
    if tags.get("landuse") == "reservoir" or tags.get("water") == "reservoir":
        return "RESERVOIR"
    if tags.get("landuse") == "basin" or tags.get("water") in ("basin", "retention_basin"):
        return "BASIN"
    if tags.get("waterway") in ("canal", "drain", "ditch"):
        return "CHANNEL"
    return None


def _number(v: str | None) -> float | None:
    if v is None:
        return None
    try:
        return float(str(v).replace(",", ".").split()[0].rstrip("m"))
    except (ValueError, IndexError):
        return None


def _geometry(el: dict) -> Any:
    if el.get("type") == "node":
        return Point(el["lon"], el["lat"])
    pts = [(p["lon"], p["lat"]) for p in el.get("geometry") or [] if p]
    if len(pts) < 2:
        return None
    if len(pts) >= 4 and pts[0] == pts[-1]:
        return Polygon(pts)
    return LineString(pts)


def _record(osm_id: str, tags: dict, geom: Any) -> dict | None:
    kind = classify(tags)
    if not kind or geom is None or geom.is_empty:
        return None
    if kind in ("DYKE", "DAM", "CULVERT", "CHANNEL") and isinstance(geom, Polygon):
        geom = LineString(geom.exterior.coords)
    diameter = _number(tags.get("diameter"))
    if diameter and diameter > 10:  # OSM convention: millimetres
        diameter = diameter / 1000
    names = {k: tags.get(f"name:{k}") or tags.get("name") for k in ("kk", "ru", "en")}
    if tags.get("name") and kind in ("CULVERT", "CHANNEL") and tags.get("waterway") not in (None, "canal", "drain", "ditch"):
        # a culvert on a river carries the river's name: say what it is and where
        names = {k: f"{KIND_LABEL[kind][i]} ({names[k]})" for i, k in enumerate(("kk", "ru", "en"))}
    return {
        "osm_id": osm_id, "kind": kind, "geom": geom,
        "names": names,
        "original": tags.get("name"),
        "height_m": _number(tags.get("height")), "diameter_m": diameter,
        "capacity_m3": _number(tags.get("volume")),
    }


def parse_overpass(payload: dict) -> list[dict]:
    """Overpass JSON (``out tags geom``) → structure records (no database access)."""
    out = []
    for el in payload.get("elements", []):
        r = _record(f"{el['type']}/{el['id']}", el.get("tags") or {}, _geometry(el))
        if r:
            out.append(r)
    return out


def parse_geojson(fc: dict) -> list[dict]:
    """OSM GeoJSON (OSMnx export: properties = tags + element/id) → structure records."""
    out = []
    for f in fc.get("features", []):
        props = {k: v for k, v in (f.get("properties") or {}).items() if v not in (None, "", "nan")}
        props = {k: str(v) if not isinstance(v, str) else v for k, v in props.items()}
        try:
            geom = shape(f["geometry"])
        except Exception:  # malformed geometry → skip the feature
            continue
        r = _record(f"{props.get('element', 'way')}/{props.get('id')}", props, geom)
        if r:
            out.append(r)
    return out


def pack_extract(area: OperationalArea) -> tuple[list[dict], str] | None:
    """Structures from the OSM extract shipped in the area's installed real-data pack (offline), with its date."""
    if (area.config or {}).get("data_profile", "demo") == "demo":
        return None
    from app.core.config import get_settings

    root = get_settings().realdata_root / area.id / "generated"
    f = root / "processed" / "osm_waterways.geojson"
    if not f.exists():
        return None
    try:
        recs = parse_geojson(json.loads(f.read_text(encoding="utf-8")))
        when = json.loads((root / "metadata" / "dataset_manifest.json").read_text(encoding="utf-8"))["generated_at_utc"][:10]
    except (OSError, ValueError, KeyError):
        return None
    return recs, f"OpenStreetMap (ODbL) · extract in the real-data pack, {when}"


def seed_from_packs() -> None:
    """At startup: areas with an installed pack and no OSM structures yet get them from the pack extract."""
    from app.db.session import session_scope

    try:
        with session_scope() as db:
            for area in db.scalars(select(OperationalArea)):
                has = db.scalar(select(Structure.id).where(Structure.area_id == area.id, Structure.osm_id.is_not(None)).limit(1))
                got = None if has else pack_extract(area)
                if got and got[0]:
                    log.info("structures from pack for %s: %s", area.id, import_records(db, area, got[0], got[1]))
    except Exception:
        log.exception("seeding structures from real-data packs failed")


def fetch_overpass(bbox: list[float], timeout: float = 120.0) -> dict:
    """Live Overpass query for the area bbox [minx, miny, maxx, maxy] (lon/lat)."""
    q = OVERPASS_QUERY.replace("{bbox}", f"{bbox[1]},{bbox[0]},{bbox[3]},{bbox[2]}")
    body = urllib.parse.urlencode({"data": q}).encode()
    last: Exception | None = None
    for url in OVERPASS_URLS:
        req = urllib.request.Request(url, data=body, headers={"User-Agent": "ARGUS-FloodOps/0.2 (decision support)"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (fixed public endpoints)
                payload = json.loads(resp.read().decode("utf-8"))
            if isinstance(payload, dict) and "elements" in payload:
                return payload
            last = ValueError(f"{url}: no elements in response")
        except Exception as exc:  # overloaded / unreachable instance → try the next mirror
            last = exc
            log.warning("overpass %s failed: %s", url, exc)
    raise last or RuntimeError("no Overpass instance configured")


def import_records(db: Session, area: OperationalArea, records: list[dict], source: str) -> dict[str, int]:
    """Upsert OSM records. Positions and map names are refreshed; numbers entered by specialists are kept."""
    from app.services.naming import area_names

    existing = {s.osm_id: s for s in db.scalars(select(Structure).where(Structure.area_id == area.id,
                                                                         Structure.osm_id.is_not(None)))}
    roads = area_names(db, area)["roads"]
    added = updated = 0
    for r in records:
        names = r["names"] if r["original"] else _place_name(db, area, r["kind"], r["geom"], roads)
        s = existing.get(r["osm_id"])
        if s is None:
            s = Structure(id=f"{area.id}-OSM-{r['osm_id'].replace('/', '-')}", area_id=area.id, osm_id=r["osm_id"],
                          kind=r["kind"], geom=r["geom"], source=source, verified=False)
            db.add(s)
            added += 1
        else:
            s.geom, s.kind = r["geom"], r["kind"]
            updated += 1
        s.name_kk, s.name_ru, s.name_en = names["kk"], names["ru"], names["en"]
        s.name_original = r["original"]
        for k in ("height_m", "diameter_m", "capacity_m3"):
            if getattr(s, k) is None and r.get(k) is not None:
                setattr(s, k, r[k])
        s.updated_at = datetime.now(UTC)
    db.flush()
    return {"added": added, "updated": updated, "total": len(records)}


def _place_name(db: Session, area: OperationalArea, kind: str, geom: Any, roads: dict) -> dict[str, str]:
    """'<kind> (near <named road>)' for a structure without a map name."""
    from app.repositories.context import load_static
    from app.services.naming import LOCALES, _place, is_named

    static = load_static(db, area)
    tr = Transformer.from_crs("EPSG:4326", f"EPSG:{area.crs_epsg}", always_xy=True)
    c = geom.representative_point() if not isinstance(geom, Point) else geom
    x, y = tr.transform(c.x, c.y)
    cx, cy = tr.transform(area.center.x, area.center.y)
    px, py, pr = [], [], []
    for rid, r in static.roads.items():
        if not is_named(r.names, rid):
            continue
        for sid in r.segment_ids:
            sg = static.segments[sid]
            px.extend(sg.sample_x.tolist())
            py.extend(sg.sample_y.tolist())
            pr.extend([rid] * len(sg.sample_x))
    place = _place(x, y, (np.asarray(px), np.asarray(py), pr), roads, cx, cy, near_m=500.0)
    label = KIND_LABEL[kind]
    # OSM joins alternative street names with ";" — keep the first one
    return {loc: f"{label[i]} ({place[loc].split(';')[0].strip()})" for i, loc in enumerate(LOCALES)}


# ------------------------------------------------------------------------------------------- checks
def _dem(area: OperationalArea) -> tuple[np.ndarray, Any, str] | None:
    p = (area.config or {}).get("dem_path")
    if not p:
        return None
    path = resolve_data_path(p)
    if not path.exists():
        return None
    from app.providers.terrain import _load_dem

    arr, t, crs = _load_dem(str(path))
    from affine import Affine

    return arr, Affine(*t), crs


def _samples(geom_proj: Any, step: float = 20.0) -> np.ndarray:
    if isinstance(geom_proj, Point):
        return np.array([[geom_proj.x, geom_proj.y]])
    line = geom_proj.exterior if isinstance(geom_proj, Polygon) else geom_proj
    n = max(2, int(line.length / step) + 1)
    return np.array([[p.x, p.y] for p in (line.interpolate(d) for d in np.linspace(0, line.length, n))])


def _max_water(rt, member: str, pts: np.ndarray) -> float | None:  # type: ignore[no-untyped-def]
    if not len(pts):
        return None
    lv = rt.provider.relative_level_points(member, pts[:, 0], pts[:, 1], np.asarray(rt.frame_offsets, dtype=float))
    v = np.nanmax(lv) if np.isfinite(lv).any() else np.nan
    return float(v) if np.isfinite(v) else None


def evaluate(db: Session, area: OperationalArea) -> dict:
    """Every structure of the area with its screening check for the expected and the highest scenario variant."""
    rows = list(db.scalars(select(Structure).where(Structure.area_id == area.id).order_by(Structure.kind, Structure.id)))
    sc = current_scenario(db, area.id)
    rt = runtime_for(sc)
    worst = rt.members_order[-1]
    grid_crs = rt.provider.grid().crs
    to_grid = Transformer.from_crs("EPSG:4326", grid_crs, always_xy=True)
    dem = _dem(area)
    pumps_m3h = sum(float(r.capacity or 0) for r in db.scalars(select(Resource).where(
        Resource.area_id == area.id, Resource.resource_type == "PUMP")) if (r.capacity_unit or "") == "m3/h")
    out = []
    for s in rows:
        g_proj = shp_transform(to_grid.transform, s.geom)
        pts = _samples(g_proj)
        length = float(g_proj.length) if isinstance(g_proj, LineString) else None
        ground = None
        if dem is not None and len(pts):
            arr, tf, dem_crs = dem
            dx, dy = pts[:, 0], pts[:, 1]
            if dem_crs != grid_crs:
                dx, dy = Transformer.from_crs(grid_crs, dem_crs, always_xy=True).transform(dx, dy)
            inv = ~tf
            cols, rows_ = inv * (np.asarray(dx), np.asarray(dy))
            r_, c_ = np.floor(rows_).astype(int), np.floor(cols).astype(int)
            ok = (r_ >= 0) & (r_ < arr.shape[0]) & (c_ >= 0) & (c_ < arr.shape[1])
            if ok.any():
                vals = arr[r_[ok], c_[ok]]
                ground = float(np.nanmin(vals)) if np.isfinite(vals).any() else None
        checks = {}
        for label, member in (("expected", rt.member), ("worst", worst)):
            water = _max_water(rt, member, pts)
            if s.kind in ("DYKE", "DAM"):
                checks[label] = overtopping(water, s.height_m, s.crest_elev_m, ground, length)
            elif s.kind == "BASIN":
                vol = s.capacity_m3
                if vol is None and s.crest_elev_m is not None and dem is not None and isinstance(g_proj, Polygon):
                    vol = _basin_volume(dem, g_proj, s.crest_elev_m)
                checks[label] = {**drain_time(vol, pumps_m3h), "water_m": round(water, 2) if water else 0.0}
            elif s.kind == "CULVERT":
                checks[label] = {**culvert_capacity(s.diameter_m, s.slope), "water_m": round(water, 2) if water else 0.0}
            else:
                checks[label] = {"status": "NOT_ASSESSED", "missing": "release_schedule" if s.kind == "RESERVOIR" else "model",
                                 "water_m": round(water, 2) if water else 0.0}
        missing = sorted({c.get("missing") for c in checks.values() if c.get("missing")})
        out.append({
            "id": s.id, "kind": s.kind, "names": {"kk": s.name_kk, "ru": s.name_ru, "en": s.name_en, "original": s.name_original},
            "geometry": mapping(s.geom), "height_m": s.height_m, "crest_elev_m": s.crest_elev_m,
            "capacity_m3": s.capacity_m3, "diameter_m": s.diameter_m, "slope": s.slope, "capacity_m3h": s.capacity_m3h,
            "length_m": round(length) if length else None, "ground_m": round(ground, 2) if ground is not None else None,
            "source": s.source, "osm_id": s.osm_id, "verified": s.verified, "notes": s.notes,
            "checks": checks, "missing": missing,
        })
    return {"area_id": area.id, "scenario_id": sc.id, "members": {"expected": rt.member, "worst": worst},
            "pumps_m3h": round(pumps_m3h), "structures": out,
            "assumption": "Flood surfaces are modelled without the structure: water above ground at the structure is "
                          "the water it must hold back (screening check, not structural design)."}


def _basin_volume(dem: tuple, poly_proj: Polygon, spill_elev: float) -> float | None:
    arr, tf, _crs = dem
    from rasterio.features import geometry_mask

    try:
        mask = geometry_mask([mapping(poly_proj)], out_shape=arr.shape, transform=tf, invert=True)
    except ValueError:
        return None
    cell = abs(tf.a * tf.e)
    return basin_volume_from_dem(np.where(mask, arr, np.nan), cell, spill_elev)


def structure_geometry(body: dict) -> Any:
    """GeoJSON geometry or {lon, lat} from an API body."""
    if body.get("geometry"):
        return shape(body["geometry"])
    if body.get("lon") is not None and body.get("lat") is not None:
        return Point(float(body["lon"]), float(body["lat"]))
    raise ValueError("geometry or lon/lat required")


def finite(v: Any) -> float | None:
    if v is None or v == "":
        return None
    f = float(v)
    return f if math.isfinite(f) else None
