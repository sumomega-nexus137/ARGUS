"""Satellite catalogue parsing and the fallback radar water mask (synthetic, no network)."""

import numpy as np

from app.services.eo import parse_stac, s1_water_mask

STAC = {"type": "FeatureCollection", "features": [
    {"id": "S1C_IW_GRDH_20260405", "properties": {"datetime": "2026-04-05T01:02:03Z", "platform": "sentinel-1c",
     "sat:orbit_state": "ascending", "sar:instrument_mode": "IW"}, "assets": {}},
    {"id": "S1D_IW_GRDH_20260411", "properties": {"datetime": "2026-04-11T01:02:03Z", "platform": "sentinel-1d",
     "sat:orbit_state": "descending", "sar:instrument_mode": "IW"}, "assets": {}},
]}
GFM = {"features": [{"id": "GFM_20260411", "properties": {"datetime": "2026-04-11T01:02:03Z"},
                     "assets": {"ensemble_flood_extent": {"href": "https://example.org/flood.tif"}, "exclusion_mask": {"href": "x"}}}]}


def test_parse_stac_sorted_newest_first():
    rows = parse_stac(STAC, "S1")
    assert [r["platform"] for r in rows] == ["sentinel-1d", "sentinel-1c"] and rows[0]["orbit"] == "descending"
    g = parse_stac(GFM, "GFM")
    assert g[0]["flood_extent_href"].endswith("flood.tif")


def test_s1_mask_threshold_permanent_and_slope():
    vv = np.array([[-20.0, -10.0], [-18.0, np.nan]])
    perm = np.array([[True, False], [False, False]])
    slope = np.array([[0.0, 0.0], [8.0, 0.0]])
    m = s1_water_mask(vv, perm, slope)
    assert m["quality"] == "REQUIRES_QC"
    assert m["water"].tolist() == [[True, False], [True, False]]
    assert not m["flood"].any()  # one cell is permanent water, the other is on a steep slope
    assert m["counts"]["valid"] == 3
    lin = s1_water_mask(np.array([[0.01, 1.0]]), linear=True)  # 0.01 → −20 dB, 1.0 → 0 dB
    assert lin["water"].tolist() == [[True, False]]


def test_events_journal_keeps_sources(client, auth):
    d = client.get("/api/events/journal?area_id=atbasar", headers=auth()).json()
    assert d["verification"].startswith("SOURCES_CHECKED") and len(d["events"]) >= 10
    for e in d["events"]:
        assert e["source"] and e["source_date"] and e["text"]["kk"] and e["text"]["ru"] and e["text"]["en"]
        assert e["verification"] in ("LINKED", "PARTIAL", "CORRECTED", "NO_LINK", "DISPUTED")
        assert all(lk["url"].startswith("https://") for lk in e["links"])  # a claimed link is a real https URL
        assert e["verification"] == "NO_LINK" or e["links"]  # every status except NO_LINK carries a link
        assert e["note"] is None or (e["note"]["kk"] and e["note"]["ru"] and e["note"]["en"])
    assert not any(e["place"] == "kokshetau" for e in d["events"])
