"""Human display names for the codes the engines use (roads R…, resources C…/V…/P…/EQ…, tasks T…, sectors).

Codes stay the stable identifiers in APIs, audit records and URLs; people read names. Nothing is invented:
* a road with a mapped name keeps it;
* an unnamed road is described by where it is — the named road it joins or the nearest named road within 400 m,
  otherwise its class with direction and distance from the area centre;
* a resource keeps its inventory name when it has one, otherwise type + number within that type + capacity;
* a task is the approved action name + the task site name of the latest plan version that uses the code.
"""

from __future__ import annotations

import math
import re
import threading
from collections import defaultdict

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.models import (
    ApprovedAction,
    CriticalFacility,
    OperationalArea,
    PlanTask,
    PlanVersion,
    Resource,
    RoadSegment,
    TaskSite,
)
from app.realdata.texts import FACILITY_TYPE_LABEL, ROAD_CLASS_LABEL
from app.repositories.context import invalidate_static, load_static

log = get_logger("argus.naming")

NEAR_NAMED_ROAD_M = 400.0
LOCALES = ("kk", "ru", "en")

# (type, subtype) → kk / ru / en; (type, None) is the fallback for a subtype without its own label
RESOURCE_LABEL: dict[tuple[str, str | None], tuple[str, str, str]] = {
    ("CREW", "ENGINEERING"): ("Инженерлік бригада", "Инженерная бригада", "Engineering crew"),
    ("CREW", "GENERAL"): ("Жалпы бригада", "Общая бригада", "General crew"),
    ("CREW", "RESCUE"): ("Құтқару бригадасы", "Спасательная бригада", "Rescue crew"),
    ("CREW", None): ("Бригада", "Бригада", "Crew"),
    ("VEHICLE", "TRUCK"): ("Жүк көлігі", "Грузовик", "Truck"),
    ("VEHICLE", "HIGH_CLEARANCE"): ("Өтімділігі жоғары көлік", "Вездеход", "High-clearance vehicle"),
    ("VEHICLE", "PICKUP"): ("Пикап", "Пикап", "Pickup"),
    ("VEHICLE", None): ("Көлік", "Автомобиль", "Vehicle"),
    ("EQUIPMENT", "EXCAVATOR"): ("Экскаватор", "Экскаватор", "Excavator"),
    ("EQUIPMENT", "SANDBAG_FILLER"): ("Құм қап толтырғыш", "Мешконаполнитель", "Sandbag filler"),
    ("EQUIPMENT", None): ("Техника", "Техника", "Equipment"),
    ("PUMP", "MOBILE_PUMP"): ("Мотопомпа", "Мотопомпа", "Mobile pump"),
    ("PUMP", None): ("Сорғы", "Насос", "Pump"),
    ("OTHER", None): ("Ресурс", "Ресурс", "Resource"),
}
UNIT_LABEL = {  # capacity unit → kk / ru / en formats
    "persons": ("{v} адам", "{v} чел.", "{v} people"),
    "t": ("{v} т", "{v} т", "{v} t"),
    "m3/h": ("{v} м³/сағ", "{v} м³/ч", "{v} m³/h"),
    "bags/h": ("{v} қап/сағ", "{v} мешков/ч", "{v} bags/h"),
}
# 8-point compass, from north clockwise
DIRECTIONS = (
    ("солтүстікке", "к северу", "north"), ("солтүстік-шығысқа", "к северо-востоку", "north-east"),
    ("шығысқа", "к востоку", "east"), ("оңтүстік-шығысқа", "к юго-востоку", "south-east"),
    ("оңтүстікке", "к югу", "south"), ("оңтүстік-батысқа", "к юго-западу", "south-west"),
    ("батысқа", "к западу", "west"), ("солтүстік-батысқа", "к северо-западу", "north-west"),
)

_cache: dict[tuple, dict] = {}
_lock = threading.Lock()


def _natural(code: str) -> tuple:
    return tuple(int(p) if p.isdigit() else p for p in re.split(r"(\d+)", code))


def _fmt_num(v: float, locale: str) -> str:
    s = f"{v:.0f}" if abs(v - round(v)) < 1e-9 else f"{v:.1f}"
    return s if locale == "en" else s.replace(".", ",")


def is_named(names: dict, road_id: str) -> bool:
    """A road is named when the map gives it a name; display labels written by ARGUS never count."""
    orig = (names.get("original") or "").strip()
    return bool(orig) and orig != road_id


def road_refs(bundle_dir: str | None) -> dict[str, str]:
    """road_id → OSM road number (most frequent ``osm_ref`` of its segments) from the area's runtime bundle."""
    if not bundle_dir:
        return {}
    import json
    from pathlib import Path

    p = Path(bundle_dir) / "roads.geojson"
    if not p.exists():
        return {}
    counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for f in json.loads(p.read_text(encoding="utf-8")).get("features", []):
        pr = f.get("properties") or {}
        if pr.get("osm_ref") and pr.get("road_id"):
            counts[pr["road_id"]][pr["osm_ref"]] += 1
    return {rid: latin_ref(max(sorted(c), key=lambda k: c[k])) for rid, c in counts.items()}


_LOOKALIKE = str.maketrans("АВЕКМНОРСТХУ", "ABEKMHOPCTXY")


def latin_ref(ref: str) -> str:
    """Road numbers are Latin (KC-7, KAZ03); OSM sometimes mixes in Cyrillic look-alike letters (KАZ03)."""
    has_latin = any("A" <= ch <= "Z" for ch in ref.upper())
    return ref.translate(_LOOKALIKE) if has_latin else ref


def road_names(static, centre_xy: tuple[float, float] | None = None,  # type: ignore[no-untyped-def]
               refs: dict[str, str] | None = None) -> dict[str, dict]:
    """Display names for every road of the area (see module docstring for the rules); ``centre_xy`` is the area
    centre in the area CRS (default: mean of the road nodes); ``refs`` are OSM road numbers (KC-7…)."""
    refs = refs or {}
    roads = static.roads
    segs = static.segments
    named = {rid for rid, r in roads.items() if is_named(r.names, rid)}
    out: dict[str, dict] = {}
    for rid in named:
        n = roads[rid].names
        out[rid] = {"kk": n.get("kk") or n.get("ru") or n.get("original"), "ru": n.get("ru") or n.get("original"),
                    "en": n.get("en") or n.get("original") or n.get("ru"), "named": True, "how": "map_name"}
    unnamed = [rid for rid in roads if rid not in named]
    if not unnamed:
        return out

    # named roads touching each node, and sample points of all named roads for the distance test
    node_named: dict[str, set[str]] = defaultdict(set)
    px, py, pr = [], [], []
    for rid in named:
        for sid in roads[rid].segment_ids:
            s = segs[sid]
            node_named[s.u].add(rid)
            node_named[s.v].add(rid)
            px.extend(s.sample_x.tolist())
            py.extend(s.sample_y.tolist())
            pr.extend([rid] * len(s.sample_x))
    ax, ay = np.asarray(px, dtype=float), np.asarray(py, dtype=float)
    cx = float(np.mean([n.x for n in static.nodes.values()])) if static.nodes else 0.0
    cy = float(np.mean([n.y for n in static.nodes.values()])) if static.nodes else 0.0
    if centre_xy:
        cx, cy = float(centre_xy[0]), float(centre_xy[1])

    for rid in unnamed:
        r = roads[rid]
        cls = ROAD_CLASS_LABEL.get(r.road_class, ROAD_CLASS_LABEL["other"])
        if refs.get(rid):
            ref = refs[rid]
            out[rid] = {"kk": f"{ref} автожолы", "ru": f"Трасса {ref}", "en": f"Road {ref}", "named": True,
                        "how": "road_number"}
            continue
        touching: dict[str, int] = defaultdict(int)
        xs, ys = [], []
        for sid in r.segment_ids:
            s = segs[sid]
            for nd in (s.u, s.v):
                for other in node_named.get(nd, ()):
                    touching[other] += 1
            xs.extend(s.sample_x.tolist())
            ys.extend(s.sample_y.tolist())
        ref = None
        how = None
        if touching:
            ref = max(sorted(touching), key=lambda k: touching[k])
            how = "joins_named_road"
        elif ax.size and xs:
            mx, my = float(np.mean(xs)), float(np.mean(ys))
            d = np.hypot(ax - mx, ay - my)
            i = int(np.argmin(d))
            if d[i] <= NEAR_NAMED_ROAD_M:
                ref = pr[i]
                how = "near_named_road"
        if ref:
            rn = out[ref]
            out[rid] = {"kk": f"{cls[0]} ({rn['kk']} маңында)", "ru": f"{cls[1]} (рядом: {rn['ru']})",
                        "en": f"{cls[2]} (near {rn['en']})", "named": False, "how": how, "ref_road": ref}
            continue
        mx = float(np.mean(xs)) if xs else cx
        my = float(np.mean(ys)) if ys else cy
        dist_km = math.hypot(mx - cx, my - cy) / 1000
        if dist_km < 0.3:
            out[rid] = {"kk": f"{cls[0]} (орталықта)", "ru": f"{cls[1]} (в центре)", "en": f"{cls[2]} (in the centre)",
                        "named": False, "how": "centre"}
            continue
        bearing = (math.degrees(math.atan2(mx - cx, my - cy)) + 360) % 360
        dkk, dru, den = DIRECTIONS[int((bearing + 22.5) // 45) % 8]
        out[rid] = {
            "kk": f"{cls[0]}, орталықтан {dkk} қарай {_fmt_num(round(dist_km, 1), 'kk')} км",
            "ru": f"{cls[1]}, {_fmt_num(round(dist_km, 1), 'ru')} км {dru} от центра",
            "en": f"{cls[2]}, {_fmt_num(round(dist_km, 1), 'en')} km {den} of the centre",
            "named": False, "how": "direction_from_centre",
        }
    return out


def resource_names(resources: list[Resource]) -> dict[str, dict]:
    groups: dict[tuple[str, str | None], list[Resource]] = defaultdict(list)
    for r in resources:
        key = (r.resource_type, r.subtype) if (r.resource_type, r.subtype) in RESOURCE_LABEL else (r.resource_type, None)
        groups[key].append(r)
    out: dict[str, dict] = {}
    for key, rs in groups.items():
        label = RESOURCE_LABEL.get(key) or RESOURCE_LABEL[("OTHER", None)]
        rs.sort(key=lambda r: _natural(r.id))
        numbered = len(rs) > 1
        for i, r in enumerate(rs, start=1):
            # seed placeholders such as "C1 (engineering)" repeat the code: they are not inventory names
            own = {"kk": r.name_kk, "ru": r.name_ru, "en": r.name_en}
            own = {k: v for k, v in own.items() if v and not v.strip().startswith(r.id)}
            if own:
                own = {loc: own.get(loc) for loc in LOCALES}
                disp = {loc: own[loc] or own["ru"] or own["en"] or own["kk"] for loc in LOCALES}
            else:
                disp = {}
                for j, loc in enumerate(LOCALES):
                    base = f"{label[j]} {i}" if numbered else label[j]
                    unit = UNIT_LABEL.get(r.capacity_unit or "")
                    cap = f" ({unit[j].format(v=_fmt_num(float(r.capacity), loc))})" if unit and r.capacity else ""
                    disp[loc] = base + cap
            out[r.id] = {**disp, "type": r.resource_type, "subtype": r.subtype, "capacity": r.capacity,
                         "unit": r.capacity_unit}
    return out


def task_names(db: Session, area_id: str) -> dict[str, dict]:
    actions = {a.id: a for a in db.scalars(select(ApprovedAction))}
    sites = {s.id: s for s in db.scalars(select(TaskSite).where(TaskSite.area_id == area_id))}
    rows = db.execute(select(PlanTask, PlanVersion.version, PlanVersion.created_at)
                      .join(PlanVersion, PlanVersion.id == PlanTask.plan_version_id)
                      .where(PlanVersion.area_id == area_id)
                      .order_by(PlanVersion.created_at, PlanVersion.version)).all()
    latest: dict[str, PlanTask] = {}
    for task, _v, _c in rows:
        latest[task.code] = task
    out: dict[str, dict] = {}
    for code, t in latest.items():
        a, s = actions.get(t.template_id), sites.get(t.site_id)
        entry: dict = {"action_id": t.template_id, "site_id": t.site_id}
        for loc in LOCALES:
            an = (getattr(a, f"name_{loc}", None) or getattr(a, "name_ru", None) or t.template_id) if a else t.template_id
            sn = (getattr(s, f"name_{loc}", None) or getattr(s, "name_ru", None) or t.site_id) if s else t.site_id
            entry[loc] = an
            entry[f"{loc}_full"] = f"{an} — {sn}"
            entry[f"{loc}_site"] = sn
        out[code] = entry
    return out


def bridge_names(static, roads: dict[str, dict]) -> dict[str, dict]:  # type: ignore[no-untyped-def]
    """Bridge / culvert: its mapped name when it has one, otherwise the road it carries."""
    out: dict[str, dict] = {}
    for bid, b in static.bridges.items():
        culvert = b.get("structure_type") == "CULVERT"
        kind = ("Су өткізгіш", "Водопропускная труба", "Culvert") if culvert else ("Көпір", "Мост", "Bridge")
        nm = None
        for loc_name in (b["names"].get("original"), b["names"].get("ru")):
            if loc_name and " · " in loc_name:
                nm = loc_name.split(" · ", 1)[1].strip()
                break
        road_id = static.segments[b["segment_ids"][0]].road_id if b.get("segment_ids") and b["segment_ids"][0] in static.segments else None
        ref = {loc: (nm or (roads.get(road_id, {}).get(loc) if road_id else None)) for loc in LOCALES}
        out[bid] = {loc: f"{kind[i]}: {ref[loc]}" if ref[loc] else kind[i] for i, loc in enumerate(LOCALES)}
    return out


def sector_names(static) -> dict[str, dict]:  # type: ignore[no-untyped-def]
    return {code: {loc: s.names.get(loc) or s.names.get("ru") or code for loc in LOCALES}
            for code, s in static.sectors.items()}


def area_names(db: Session, area: OperationalArea) -> dict:
    """All display names for one area, cached per (static_version, data_version)."""
    key = (area.id, int((area.config or {}).get("static_version", 1)), area.data_version)
    with _lock:
        hit = _cache.get(key)
    if hit is not None:
        return hit
    static = load_static(db, area)
    from pyproj import Transformer

    tr = Transformer.from_crs("EPSG:4326", f"EPSG:{area.crs_epsg}", always_xy=True)
    centre_xy = tr.transform(area.center.x, area.center.y) if area.center is not None else None
    data = {
        "area_id": area.id,
        "roads": (roads := road_names(static, centre_xy, road_refs((area.config or {}).get("bundle_dir")))),
        "bridges": bridge_names(static, roads),
        "resources": resource_names(list(db.scalars(select(Resource).where(Resource.area_id == area.id)))),
        "tasks": task_names(db, area.id),
        "sectors": sector_names(static),
        "rules": {
            "roads": "Mapped name; unnamed roads are described by the named road they join or the nearest named road "
                     f"within {NEAR_NAMED_ROAD_M:.0f} m, else by class, direction and distance from the area centre.",
            "resources": "Inventory name when present; otherwise type, number within the type and capacity.",
            "tasks": "Approved action name and task site name from the latest plan version using the code.",
        },
    }
    with _lock:
        for k in [k for k in _cache if k[0] == area.id]:
            _cache.pop(k, None)
        _cache[key] = data
    return data


# ------------------------------------------------------------------------------------------- stored names
CODE_IN_ROAD_LABEL = re.compile(r" · [A-Z]*R\d+$")
CODE_IN_FACILITY_LABEL = re.compile(r" · #[A-Z]*F\d+$")


def _place(x: float, y: float, named_xy: tuple[np.ndarray, np.ndarray, list[str]], roads: dict[str, dict],
           cx: float, cy: float, near_m: float = 300.0) -> dict[str, str]:
    """'near <named road>' or 'N km <direction> of the centre' for a projected point, kk / ru / en."""
    ax, ay, ar = named_xy
    if ax.size:
        d = np.hypot(ax - x, ay - y)
        i = int(np.argmin(d))
        if d[i] <= near_m:
            rn = roads[ar[i]]
            return {"kk": f"{rn['kk']} маңында", "ru": f"рядом: {rn['ru']}", "en": f"near {rn['en']}"}
    dist_km = math.hypot(x - cx, y - cy) / 1000
    if dist_km < 0.3:
        return {"kk": "орталықта", "ru": "в центре", "en": "in the centre"}
    bearing = (math.degrees(math.atan2(x - cx, y - cy)) + 360) % 360
    dkk, dru, den = DIRECTIONS[int((bearing + 22.5) // 45) % 8]
    km = {loc: _fmt_num(round(dist_km, 1), loc) for loc in LOCALES}
    return {"kk": f"орталықтан {dkk} қарай {km['kk']} км", "ru": f"{km['ru']} км {dru} от центра",
            "en": f"{km['en']} km {den} of the centre"}


def refresh_stored_names(db: Session, area: OperationalArea) -> dict[str, int]:
    """Replace factual code labels ('Residential street · R228', 'Hospital · #F021') stored by the real-data builder
    with place-based display names, in the database itself, so every screen and report shows them. Idempotent:
    only labels that still carry a code are touched; map names (name_original) are never changed."""
    from pyproj import Transformer

    static = load_static(db, area)
    tr = Transformer.from_crs("EPSG:4326", f"EPSG:{area.crs_epsg}", always_xy=True)
    cx, cy = tr.transform(area.center.x, area.center.y) if area.center is not None else (0.0, 0.0)
    roads = road_names(static, (cx, cy), road_refs((area.config or {}).get("bundle_dir")))
    changed = {"roads": 0, "facilities": 0, "sites": 0}
    for seg in db.scalars(select(RoadSegment).where(RoadSegment.area_id == area.id)):
        if seg.name_original or not CODE_IN_ROAD_LABEL.search(seg.name_ru or ""):
            continue
        n = roads.get(seg.road_id)
        if n:
            seg.name_kk, seg.name_ru, seg.name_en = n["kk"], n["ru"], n["en"]
            changed["roads"] += 1
    named = [rid for rid, r in static.roads.items() if is_named(r.names, rid)]
    px, py, pr = [], [], []
    for rid in named:
        for sid in static.roads[rid].segment_ids:
            sg = static.segments[sid]
            px.extend(sg.sample_x.tolist())
            py.extend(sg.sample_y.tolist())
            pr.extend([rid] * len(sg.sample_x))
    named_xy = (np.asarray(px, dtype=float), np.asarray(py, dtype=float), pr)
    renamed: dict[str, dict[str, str]] = {}  # old ru label → new names
    for f in db.scalars(select(CriticalFacility).where(CriticalFacility.area_id == area.id)):
        if f.name_original or not CODE_IN_FACILITY_LABEL.search(f.name_ru or ""):
            continue
        fx, fy = tr.transform(f.geom.x, f.geom.y)
        place = _place(fx, fy, named_xy, roads, cx, cy)
        label = FACILITY_TYPE_LABEL.get(f.facility_type, (f.facility_type,) * 3)
        new = {loc: f"{label[i]} ({place[loc]})" for i, loc in enumerate(LOCALES)}
        renamed[f.name_ru] = new
        f.name_kk, f.name_ru, f.name_en = new["kk"], new["ru"], new["en"]
        changed["facilities"] += 1
    for site in db.scalars(select(TaskSite).where(TaskSite.area_id == area.id)):
        for old, new in renamed.items():
            if site.name_ru == old:
                site.name_kk, site.name_ru, site.name_en = new["kk"], new["ru"], new["en"]
                changed["sites"] += 1
    if any(changed.values()):
        db.flush()
        invalidate_static(area.id)
        with _lock:
            for k in [k for k in _cache if k[0] == area.id]:
                _cache.pop(k, None)
        log.info("display names refreshed for %s: %s", area.id, changed)
    return changed


def refresh_all_stored_names() -> None:
    """Startup hook: refresh display names of every area (failures are logged, never fatal)."""
    from app.db.session import session_scope

    try:
        with session_scope() as db:
            for area in db.scalars(select(OperationalArea)).all():
                refresh_stored_names(db, area)
    except Exception:
        log.exception("display-name refresh failed (code labels stay visible)")
