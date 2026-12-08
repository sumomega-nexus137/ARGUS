"""Structures: OSM parsing, manual input with audit, screening checks against the scenario, names API."""

from __future__ import annotations

OVERPASS = {"elements": [
    {"type": "way", "id": 11, "tags": {"man_made": "dyke", "name": "Вал у моста", "height": "1.5"},
     "geometry": [{"lat": 51.80, "lon": 68.35}, {"lat": 51.801, "lon": 68.352}]},
    {"type": "way", "id": 12, "tags": {"tunnel": "culvert", "diameter": "800"},
     "geometry": [{"lat": 51.79, "lon": 68.34}, {"lat": 51.7905, "lon": 68.3405}]},
    {"type": "way", "id": 13, "tags": {"landuse": "basin"},
     "geometry": [{"lat": 51.78, "lon": 68.33}, {"lat": 51.781, "lon": 68.33}, {"lat": 51.781, "lon": 68.332},
                  {"lat": 51.78, "lon": 68.33}]},
    {"type": "node", "id": 14, "lat": 51.77, "lon": 68.32, "tags": {"man_made": "pumping_station"}},
    {"type": "way", "id": 15, "tags": {"highway": "residential"}, "geometry": [{"lat": 1, "lon": 1}, {"lat": 2, "lon": 2}]},
]}


def test_parse_overpass_kinds_and_units():
    from app.services.structures import parse_overpass

    recs = {r["osm_id"]: r for r in parse_overpass(OVERPASS)}
    assert set(recs) == {"way/11", "way/12", "way/13", "node/14"}  # the street is not a structure
    assert recs["way/11"]["kind"] == "DYKE" and recs["way/11"]["height_m"] == 1.5
    assert recs["way/12"]["kind"] == "CULVERT" and recs["way/12"]["diameter_m"] == 0.8  # 800 mm
    assert recs["way/13"]["kind"] == "BASIN" and recs["way/13"]["geom"].geom_type == "Polygon"
    assert recs["node/14"]["kind"] == "PUMP_STATION"


def test_overpass_falls_back_to_mirror(monkeypatch):
    import io
    import json
    import urllib.error

    from app.services import structures as st

    calls = []

    def fake_urlopen(req, timeout=None):
        calls.append(req.full_url)
        if len(calls) == 1:  # main instance overloaded
            raise urllib.error.HTTPError(req.full_url, 502, "Bad Gateway", {}, None)
        return io.BytesIO(json.dumps(OVERPASS).encode())

    monkeypatch.setattr(st.urllib.request, "urlopen", fake_urlopen)
    assert len(st.fetch_overpass([68.3, 51.7, 68.4, 51.9])["elements"]) == 5
    assert calls == list(st.OVERPASS_URLS[:2])


def test_structures_import_manual_and_checks(client, auth):
    r = client.post("/api/areas/atbasar/structures/import-osm", json={"payload": OVERPASS}, headers=auth("planner"))
    assert r.status_code == 403  # import is a data-admin action
    r = client.post("/api/areas/atbasar/structures/import-osm", json={"payload": OVERPASS}, headers=auth("commander"))
    assert r.status_code == 200 and r.json()["added"] == 4
    # re-import keeps numbers entered by specialists
    lst = client.get("/api/areas/atbasar/structures", headers=auth("viewer")).json()
    culvert = next(s for s in lst["structures"] if s["kind"] == "CULVERT")
    assert culvert["checks"]["expected"]["status"] == "NOT_ASSESSED" and "slope" in culvert["missing"]
    assert culvert["names"]["ru"].startswith("Водопропускная труба")  # unnamed in OSM → described by place
    r = client.patch(f"/api/structures/{culvert['id']}", json={"slope": 0.01, "verified": True}, headers=auth("planner"))
    assert r.status_code == 200
    r = client.post("/api/areas/atbasar/structures/import-osm", json={"payload": OVERPASS}, headers=auth("commander"))
    assert r.json()["updated"] == 4
    lst = client.get("/api/areas/atbasar/structures", headers=auth()).json()
    culvert = next(s for s in lst["structures"] if s["id"] == culvert["id"])
    assert culvert["slope"] == 0.01 and culvert["checks"]["expected"]["status"] == "OK"
    assert culvert["checks"]["expected"]["capacity_m3s"] > 0
    # manual dyke without height → NOT_ASSESSED, then with a height → a definite status, audited
    r = client.post("/api/areas/atbasar/structures", headers=auth("planner"), json={
        "kind": "DYKE", "geometry": {"type": "LineString", "coordinates": [[68.35, 51.80], [68.352, 51.801]]}})
    sid = r.json()["id"]
    dyke = next(s for s in client.get("/api/areas/atbasar/structures", headers=auth()).json()["structures"] if s["id"] == sid)
    assert dyke["checks"]["expected"]["status"] in ("NOT_ASSESSED", "DRY")
    client.patch(f"/api/structures/{sid}", json={"height_m": 2.0}, headers=auth("planner"))
    dyke = next(s for s in client.get("/api/areas/atbasar/structures", headers=auth()).json()["structures"] if s["id"] == sid)
    assert dyke["checks"]["worst"]["status"] in ("SAFE", "LOW_FREEBOARD", "OVERTOPPED", "DRY")
    audit = client.get("/api/audit?area_id=atbasar", headers=auth("commander")).json()
    rows = audit if isinstance(audit, list) else audit.get("rows", audit.get("items", []))
    assert any(a["action"] == "STRUCTURE_UPDATED" for a in rows)
    assert client.delete(f"/api/structures/{sid}", headers=auth("planner")).status_code == 403
    assert client.delete(f"/api/structures/{sid}", headers=auth("commander")).status_code == 200


def test_names_api(client, auth):
    d = client.get("/api/areas/atbasar/names", headers=auth()).json()
    assert d["roads"] and d["resources"] and d["tasks"]
    for row in d["resources"].values():
        assert not row["ru"].startswith(tuple(d["resources"]))  # human label, not the code
    t1 = d["tasks"]["T1"]
    assert t1["ru"] and " — " in t1["ru_full"]


def test_coverage_is_computed_from_data(client, auth):
    d = client.get("/api/areas/atbasar/coverage", headers=auth()).json()
    keys = [i["key"] for i in d["items"]]
    for k in ("TERRAIN", "DYKES", "BASINS", "CULVERTS", "PUMPS", "ROADS", "BUILDINGS", "POPULATION", "ICE_JAMS"):
        assert k in keys
    by = {i["key"]: i for i in d["items"]}
    assert by["ICE_JAMS"]["status"] == "NOT_MODELLED"
    assert by["BUILDINGS"]["params"]["count"] > 0 and by["PUMPS"]["params"]["total_m3h"] > 0
    assert sum(d["summary"].values()) == len(d["items"])


def test_public_resident_grid(client):
    areas = client.get("/api/public/areas").json()  # no sign-in
    assert [a["id"] for a in areas] == ["atbasar", "kokshetau"]
    d = client.get("/api/public/areas/atbasar/resident").json()
    assert d["cells"] and d["sectors"] and d["streets"]
    levels = {c[2] for c in d["cells"]}
    assert levels <= {1, 2, 3} and 2 in levels | {3}
    for c in d["cells"][:50]:
        lon, lat, level, on_e, on_w, d_e, d_w = c
        assert d_w >= d_e or level == 1 or abs(d_w - d_e) < 0.11  # worst variant is never drier than expected
        if level >= 2:
            assert on_e is not None and d_e >= 0.1
    assert client.get("/api/public/areas/nowhere/resident").status_code == 404


def test_brief_and_xlsx(client, auth):
    b = client.get("/api/areas/atbasar/brief", headers=auth("viewer")).json()
    assert b["people"]["worst"] >= b["people"]["expected"] >= 0
    assert b["buildings"]["worst"] >= b["buildings"]["expected"]
    assert b["members"]["expected"] and b["members"]["worst"] and len(b["risks"]) <= 3
    r = client.get("/api/areas/atbasar/export/tasks.xlsx?lang=kk", headers=auth("viewer"))
    assert r.status_code == 200 and r.content[:2] == b"PK"  # a zip container (xlsx)
    import io

    from openpyxl import load_workbook

    ws = load_workbook(io.BytesIO(r.content)).active
    assert ws.cell(2, 2).value == "Тапсырма" and ws.max_row >= 3


def test_pack_geojson_extract_parses_structures():
    from app.services.structures import parse_geojson

    fc = {"features": [
        {"properties": {"element": "way", "id": 1, "waterway": "river", "tunnel": "culvert", "name": "Қылшақты"},
         "geometry": {"type": "LineString", "coordinates": [[69.40, 53.28], [69.401, 53.281]]}},
        {"properties": {"element": "way", "id": 2, "landuse": "basin", "water": "reservoir", "name": None},
         "geometry": {"type": "Polygon", "coordinates": [[[69.4, 53.2], [69.41, 53.2], [69.41, 53.21], [69.4, 53.2]]]}},
        {"properties": {"element": "way", "id": 3, "waterway": "drain"},
         "geometry": {"type": "LineString", "coordinates": [[69.4, 53.2], [69.41, 53.2]]}},
        {"properties": {"element": "way", "id": 4, "waterway": "river"},
         "geometry": {"type": "LineString", "coordinates": [[69.4, 53.2], [69.41, 53.2]]}},
    ]}
    recs = {r["osm_id"]: r for r in parse_geojson(fc)}
    assert recs["way/1"]["kind"] == "CULVERT" and recs["way/1"]["original"] == "Қылшақты"
    assert recs["way/2"]["kind"] == "RESERVOIR" and recs["way/3"]["kind"] == "CHANNEL"
    assert "way/4" not in recs  # a river is not a structure
