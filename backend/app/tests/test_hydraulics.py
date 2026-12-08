"""Hand-checked examples for the screening hydraulic checks."""

import math

import numpy as np

from app.services.hydraulics.checks import basin_volume_from_dem, culvert_capacity, drain_time, overtopping


def test_overtopping_states():
    assert overtopping(0.8, height_m=1.5)["status"] == "SAFE"  # 0.7 m freeboard
    low = overtopping(1.35, height_m=1.5)
    assert low["status"] == "LOW_FREEBOARD" and math.isclose(low["freeboard_m"], 0.15)
    over = overtopping(1.9, height_m=1.5, length_m=100)
    assert over["status"] == "OVERTOPPED"
    # q = 1.7 · 0.4^1.5 = 0.430 m³/s per metre → 43.0 m³/s over 100 m
    assert math.isclose(over["overflow_m3s_per_m"], 0.43, abs_tol=0.001)
    assert math.isclose(over["overflow_m3s"], 43.0, abs_tol=0.1)
    assert overtopping(None, height_m=1.5)["status"] == "DRY"
    assert overtopping(0.0, height_m=1.5)["status"] == "DRY"


def test_overtopping_absolute_crest_and_missing_data():
    r = overtopping(1.0, crest_elev_m=286.2, ground_elev_m=285.0)  # crest 1.2 m above ground
    assert r["status"] == "LOW_FREEBOARD" and math.isclose(r["freeboard_m"], 0.2)
    assert overtopping(1.0)["status"] == "NOT_ASSESSED"
    assert overtopping(1.0, crest_elev_m=286.2)["missing"] == "crest_height"


def test_basin_volume_and_drain_time():
    dem = np.array([[100.0, 100.5], [101.0, np.nan]])
    # spill at 101.0 m: depths 1.0 + 0.5 + 0 (+ NaN skipped) = 1.5 m × 25 m² cells
    assert math.isclose(basin_volume_from_dem(dem, 25.0, 101.0), 37.5)
    r = drain_time(12000, 700)
    assert r["status"] == "OK" and math.isclose(r["hours"], 17.1)
    assert drain_time(None, 700)["missing"] == "storage_volume"
    assert drain_time(12000, 0)["missing"] == "pump_capacity"


def test_culvert_capacity_manning():
    r = culvert_capacity(1.0, 0.01, "CONCRETE")
    # Q = (1/0.013)·0.7854·0.25^(2/3)·0.1 = 2.398 m³/s
    assert r["status"] == "OK" and math.isclose(r["capacity_m3s"], 2.398, abs_tol=0.002)
    assert culvert_capacity(None, 0.01)["missing"] == "diameter"
    assert culvert_capacity(1.0, 0)["missing"] == "slope"
