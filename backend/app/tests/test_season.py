"""Pre-season index on synthetic weather: the math, the honesty labels, the skill check."""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np

from app.services.season import category, compute, season_features, spearman


def _weather(years: range, wet: dict[int, float], cold: dict[int, float]) -> tuple[dict, dict]:
    days = [date(years.start - 1, 9, 1) + timedelta(days=i) for i in range((date(years.stop, 5, 31) - date(years.start - 1, 9, 1)).days + 1)]
    rng = np.random.default_rng(7)
    # every season gets its own winter wetness / coldness (given ones override), so the skill check is meaningful
    seasons = range(years.start - 1, years.stop + 2)
    wet = {**{y: float(rng.uniform(0.6, 1.4)) for y in seasons}, **wet}
    cold = {**{y: float(rng.uniform(0.7, 1.3)) for y in seasons}, **cold}
    t, p, q = [], [], []
    for d in days:
        season = d.year + 1 if d.month >= 9 else d.year
        winter = d.month in (11, 12, 1, 2, 3)
        t.append(round(-12.0 * cold.get(season, 1.0) + rng.normal(0, 2), 1) if winter else 12.0)
        p.append(round(1.0 * wet.get(season, 1.0) + rng.normal(0, 0.1), 2) if winter else 0.5)
        # spring discharge grows with winter water and cold (what the index is meant to anticipate)
        q.append(round(50 + 200 * wet.get(d.year, 1.0) * cold.get(d.year, 1.0) + rng.normal(0, 5), 1)
                 if (d.month == 4) else 30.0)
    iso = [d.isoformat() for d in days]
    return ({"daily": {"time": iso, "temperature_2m_mean": t, "precipitation_sum": p}},
            {"daily": {"time": iso, "river_discharge": q}})


def test_features_and_category():
    w, _ = _weather(range(1991, 1993), {}, {})
    d = w["daily"]
    f = season_features(np.array(d["time"], dtype="datetime64[D]"), np.array(d["temperature_2m_mean"]),
                        np.array(d["precipitation_sum"]), 1992)
    assert f and 80 < f["winter_mm"] < 230 and f["frost_cdd"] > 1000 and 25 < f["autumn_mm"] < 35
    assert category(1.2) == "MUCH_ABOVE" and category(0.6) == "ABOVE" and category(0.0) == "NEAR" and category(-1) == "BELOW"
    assert spearman([1, 2, 3, 4, 5, 6, 7, 8], [2, 4, 6, 8, 10, 12, 14, 16]) == 1.0
    assert spearman([1, 2, 3], [1, 2, 3]) is None  # too few seasons → no claim


def test_index_tracks_heavy_seasons_and_reports_skill():
    wet = {2017: 1.6, 2024: 1.9, 2012: 0.5}
    cold = {2017: 1.3, 2024: 1.4, 2012: 0.8}
    w, f = _weather(range(1991, 2026), wet, cold)
    r = compute(w, f, date(2025, 7, 1))
    assert r["status"] == "OK"
    by = {s["year"]: s for s in r["seasons"]}
    assert by[2024]["index"] > 1.0 and by[2017]["index"] > 0.5 and by[2012]["index"] < -0.5
    assert r["skill"]["n"] >= 30 and r["skill"]["spearman_index_vs_spring_peak"] > 0.3
    assert r["current"]["category"] == "OFF_SEASON"


def test_season_in_progress_compares_to_same_date_and_finds_analogues():
    wet = {2024: 1.9, 2017: 1.8, 2026: 1.85}
    cold = {2024: 1.4, 2017: 1.35, 2026: 1.4}
    w, f = _weather(range(1991, 2026), wet, cold)
    # weather up to 20 Feb 2026 only (season in progress)
    d = w["daily"]
    cut = d["time"].index("2026-02-20") + 1 if "2026-02-20" in d["time"] else None
    if cut is None:  # extend synthetic series into the 2026 winter
        w, f = _weather(range(1991, 2027), wet, cold)
        d = w["daily"]
        cut = d["time"].index("2026-02-20") + 1
    w2 = {"daily": {k: v[:cut] for k, v in d.items()}}
    r = compute(w2, f, date(2026, 2, 20))
    cur = r["current"]
    assert cur["season"] == 2026 and cur["days_into_season"] == (date(2026, 2, 20) - date(2025, 11, 1)).days + 1
    assert cur["category"] in ("ABOVE", "MUCH_ABOVE")
    assert {a["year"] for a in cur["analogues"]} & {2017, 2024}


def test_early_season_uses_last_day_with_data():
    """8 December with reanalysis ending 6 days earlier: the season in progress is still computed (to 2 Dec)."""
    w, f = _weather(range(1991, 2026), {}, {})  # daily series to 31 May 2026
    extra = [date(2026, 6, 1) + timedelta(days=i) for i in range((date(2026, 12, 2) - date(2026, 6, 1)).days + 1)]
    d = w["daily"]
    w2 = {"daily": {"time": d["time"] + [x.isoformat() for x in extra],
                    "temperature_2m_mean": d["temperature_2m_mean"] + [-10.0 if x.month >= 11 else 12.0 for x in extra],
                    "precipitation_sum": d["precipitation_sum"] + [1.0 if x.month >= 11 else 0.5 for x in extra]}}
    cur = compute(w2, f, date(2026, 12, 8))["current"]
    assert cur["season"] == 2027 and cur["as_of"] == "2026-12-02" and cur["days_into_season"] == 32
    assert cur["index"] is not None and cur["category"] in ("BELOW", "NEAR", "ABOVE", "MUCH_ABOVE")


def test_insufficient_data_is_reported():
    w, f = _weather(range(2015, 2020), {}, {})
    assert compute(w, f, date(2020, 7, 1))["status"] == "INSUFFICIENT_DATA"
