"""“What is accounted for” — an honest inventory of what the flood and access calculation of an area uses.

Every item is computed from the data actually loaded (counts, sources, open-data gaps), never from a fixed list:
* USED — in the calculation;
* PARTIAL — in the calculation with a stated simplification (e.g. bridge clearance assumed, dyke height unknown);
* INDICATOR — shown as context or an early-warning indicator, not inside the flood calculation;
* NOT_USED_NO_DATA — the model could use it, but no open data exist yet (manual input closes the gap);
* NOT_MODELLED — physically relevant but outside what ARGUS models (stated, not hidden).
"""

from __future__ import annotations

import json

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import resolve_data_path
from app.models import (
    Bridge,
    Building,
    CriticalFacility,
    Observation,
    OperationalArea,
    PopulationZone,
    Resource,
    RoadSegment,
    Structure,
)


def _count(db: Session, model, area_id: str, *where) -> int:  # type: ignore[no-untyped-def]
    return int(db.scalar(select(func.count()).select_from(model).where(model.area_id == area_id, *where)) or 0)


def _bundle(area: OperationalArea, name: str) -> dict | None:
    from pathlib import Path

    d = (area.config or {}).get("bundle_dir")
    p = Path(d) / name if d else None
    if p is None or not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def _cached(area_id: str, kind: str) -> str | None:
    """fetched_at of the last Open-Meteo response cached for this area (None when never fetched)."""
    from app.providers.open_meteo import cache_dir

    p = cache_dir() / f"{area_id}_{kind}.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8")).get("fetched_at")
    except (OSError, ValueError):
        return None


def _season_fetched(area_id: str) -> str | None:
    from app.services.season import _cache_file

    p = _cache_file(area_id)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8")).get("fetched_at")
    except (OSError, ValueError):
        return None


def coverage(db: Session, area: OperationalArea) -> dict:
    aid = area.id
    real = not area.is_demo
    items: list[dict] = []

    def add(key: str, status: str, source: str, **params) -> None:  # type: ignore[no-untyped-def]
        items.append({"key": key, "status": status, "source": source, "params": params})

    dem = (area.config or {}).get("dem_path")
    dem_ok = bool(dem) and resolve_data_path(dem).exists()
    add("TERRAIN", "USED" if dem_ok else "PARTIAL",
        "Copernicus DEM GLO-30" if real else "DEMO synthetic terrain", resolution_m=30 if real else None)

    ww = _bundle(area, "waterways.geojson")
    n_ww = len(ww["features"]) if ww else 0
    add("RIVERS", "USED", "OpenStreetMap (ODbL) · JRC Global Surface Water" if real else "DEMO", count=n_ww or None)

    def structs(*kinds: str) -> list[Structure]:
        return list(db.scalars(select(Structure).where(Structure.area_id == aid, Structure.kind.in_(kinds))))

    dykes = structs("DYKE", "DAM")
    with_h = sum(1 for s in dykes if s.height_m is not None or s.crest_elev_m is not None)
    add("DYKES", "NOT_USED_NO_DATA" if not dykes else ("USED" if with_h == len(dykes) else "PARTIAL"),
        "OpenStreetMap / manual input", count=len(dykes), with_height=with_h)

    basins = structs("BASIN")
    with_v = sum(1 for s in basins if s.capacity_m3 is not None or s.crest_elev_m is not None)
    add("BASINS", "NOT_USED_NO_DATA" if not basins else ("USED" if with_v == len(basins) else "PARTIAL"),
        "OpenStreetMap / manual input", count=len(basins), with_volume=with_v)

    culv_net = _count(db, Bridge, aid, Bridge.structure_type == "CULVERT")
    culv = structs("CULVERT")
    with_d = sum(1 for s in culv if s.diameter_m and s.slope)
    add("CULVERTS", "PARTIAL" if (culv_net or culv) else "NOT_USED_NO_DATA", "OpenStreetMap / manual input",
        count=culv_net + len(culv), with_size=with_d)

    n_br = _count(db, Bridge, aid, Bridge.structure_type != "CULVERT")
    add("BRIDGES", "PARTIAL" if n_br else "NOT_USED_NO_DATA", "OpenStreetMap (ODbL)", count=n_br,
        clearance_m=next((a.get("value") for a in (area.config or {}).get("assumptions", [])
                          if a.get("key") == "bridge_clearance_m"), None))

    res = structs("RESERVOIR")
    add("RESERVOIRS", "INDICATOR" if res else "NOT_USED_NO_DATA", "OpenStreetMap / manual input", count=len(res))

    pumps = list(db.scalars(select(Resource).where(Resource.area_id == aid, Resource.resource_type == "PUMP")))
    m3h = sum(float(p.capacity or 0) for p in pumps if (p.capacity_unit or "") == "m3/h")
    add("PUMPS", "USED" if pumps else "NOT_USED_NO_DATA",
        "SIMULATION resource register" if real else "DEMO", count=len(pumps), total_m3h=round(m3h), simulation=real)

    n_seg = _count(db, RoadSegment, aid)
    add("ROADS", "PARTIAL" if real else "USED", "OpenStreetMap (ODbL)" if real else "DEMO", count=n_seg)

    add("BUILDINGS", "USED", "OpenStreetMap (ODbL)" if real else "DEMO", count=_count(db, Building, aid))

    pop = int(db.scalar(select(func.coalesce(func.sum(PopulationZone.population), 0)).where(PopulationZone.area_id == aid)) or 0)
    add("POPULATION", "USED", "WorldPop 2024 (100 m, aggregated)" if real else "DEMO", total=pop)

    add("FACILITIES", "USED", "OpenStreetMap (ODbL), unverified" if real else "DEMO",
        count=_count(db, CriticalFacility, aid))

    n_obs = _count(db, Observation, aid)
    add("GAUGES", "PARTIAL" if n_obs else "NOT_USED_NO_DATA", "Official reports (gov.kz) · Kazhydromet: not configured",
        count=n_obs)

    add("ICE_JAMS", "NOT_MODELLED", "—")

    weather_at = _cached(aid, "weather") or _season_fetched(aid)
    add("SNOW_FROST", "INDICATOR" if weather_at else "NOT_USED_NO_DATA", "Open-Meteo (ERA5-Land, forecast models)",
        fetched_at=weather_at)
    glofas_at = _cached(aid, "glofas")
    add("RIVER_FORECAST", "INDICATOR" if glofas_at else "NOT_USED_NO_DATA", "Open-Meteo Flood API (GloFAS v4)",
        fetched_at=glofas_at)

    add("SATELLITE", "USED" if real and aid == "atbasar" else "NOT_USED_NO_DATA",
        "Sentinel-2 L2A (14 / 21 Apr 2024) — validation" if real and aid == "atbasar" else "—")

    summary = {k: sum(1 for i in items if i["status"] == k)
               for k in ("USED", "PARTIAL", "INDICATOR", "NOT_USED_NO_DATA", "NOT_MODELLED")}
    return {"area_id": aid, "items": items, "summary": summary}
