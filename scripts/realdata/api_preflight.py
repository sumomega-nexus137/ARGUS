#!/usr/bin/env python3
"""Probe ARGUS upstream public data/API dependencies without inventing live feeds."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import requests

ROOT = Path(__file__).resolve().parents[2]
OVERPASS_PROBE = quote("[out:json][timeout:20];node(51.80,68.35,51.81,68.36);out ids 1;")

PUBLIC = {
    "open_meteo_flood": "https://flood-api.open-meteo.com/v1/flood?latitude=51.80854&longitude=68.35823&daily=river_discharge&forecast_days=3",
    "open_meteo_weather": "https://api.open-meteo.com/v1/forecast?latitude=51.80854&longitude=68.35823&hourly=temperature_2m,precipitation,snowfall,snow_depth&forecast_days=2&timezone=Asia%2FAlmaty",
    "earth_search_sentinel2": "https://earth-search.aws.element84.com/v1/collections/sentinel-2-l2a",
    "earth_search_landsat": "https://earth-search.aws.element84.com/v1/collections/landsat-c2-l2",
    "planetary_computer_jrc": "https://planetarycomputer.microsoft.com/api/stac/v1/collections/jrc-gsw",
    "planetary_computer_sentinel1_rtc": "https://planetarycomputer.microsoft.com/api/stac/v1/collections/sentinel-1-rtc",
    # A tiny real query (what ARGUS sends), not /api/status, which not every public instance serves.
    "openstreetmap_overpass": tuple(
        f"https://{host}/api/interpreter?data={OVERPASS_PROBE}"
        for host in ("overpass-api.de", "overpass.kumi.systems", "overpass.private.coffee")
    ),
    "copernicus_dem": "https://copernicus-dem-30m.s3.amazonaws.com/Copernicus_DSM_COG_10_N51_00_E068_00_DEM/Copernicus_DSM_COG_10_N51_00_E068_00_DEM.tif",
    "worldpop_2024": "https://worldpop-public-data.soton.ac.uk/GIS/Population/Global_2015_2030/R2025A/2024/KAZ/v1/100m/constrained/kaz_pop_2024_CN_100m_R2025A_v1.tif",
}

OPTIONAL = {"openstreetmap_overpass"}

CONFIGURED_LATER = {
    "kazhydromet": {
        "state": "AUTHORIZED_ENDPOINT_REQUIRED",
        "reason": "ARGUS does not assume an undocumented stable public hydropost REST API.",
        "fallback": "official bulletin/report + manual/CSV/XLSX import with provenance",
        "env": "ARGUS_KAZHYDROMET_URL",
    },
    "tasqyn": {
        "state": "AUTHORIZED_ENDPOINT_REQUIRED",
        "reason": "No public ARGUS-compatible Tasqyn endpoint is assumed.",
        "fallback": "official forecast/manual import; future agency integration",
        "env": None,
    },
    "direct_copernicus_glofas": {
        "state": "OPTIONAL_DIRECT_INTEGRATION",
        "reason": "ARGUS can use Open-Meteo's public GloFAS v4 API immediately; direct CDS/EWDS integration is optional.",
        "fallback": "Open-Meteo Flood API or cached forecast",
        "env": "ARGUS_GLOFAS_URL",
    },
    "nasa_imerg": {
        "state": "ENDPOINT_OR_EARTHDATA_CONFIGURATION_REQUIRED",
        "reason": "IMERG delivery depends on selected NASA endpoint/product and may require Earthdata authentication.",
        "fallback": "cached precipitation context or omit with explicit degraded status",
        "env": "ARGUS_IMERG_URL",
    },
}


def probe(url: str) -> dict:
    headers = {"User-Agent": "ARGUS-FloodOps/1.0"}
    try:
        # Stream and consume only a small prefix so large rasters are not downloaded.
        with requests.get(url, stream=True, timeout=45, headers=headers) as r:
            prefix = next(r.iter_content(1024), b"")
            return {
                "ok": 200 <= r.status_code < 400,
                "status": r.status_code,
                "content_type": r.headers.get("content-type"),
                "content_length": r.headers.get("content-length"),
                "received_probe_bytes": len(prefix),
                "url": url,
            }
    except Exception as exc:
        return {"ok": False, "error": repr(exc), "url": url}


def probe_any(urls: str | tuple[str, ...]) -> dict:
    """One URL, or interchangeable public mirrors of one service: reachable when any mirror answers."""
    if isinstance(urls, str):
        return probe(urls)
    tried = []
    for url in urls:
        res = probe(url)
        if res.get("ok") and "json" not in (res.get("content_type") or ""):
            # Overpass reports "server too busy" as an HTML page with status 200: that is not an answer
            res = {**res, "ok": False, "error": "non-JSON answer (server busy or error page)"}
        tried.append(res)
        if res.get("ok"):
            return {**res, "mirrors_tried": tried}
    return {"ok": False, "url": urls[0], "mirrors_tried": tried}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", type=Path, default=ROOT / "data" / "realdata" / "api_readiness.json")
    args = ap.parse_args()

    public = {key: probe_any(url) for key, url in PUBLIC.items()}
    result = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "public_sources": public,
        "configured_or_authorized_sources": CONFIGURED_LATER,
        "rules": [
            "A reachable catalogue does not imply a scene exists for a specific event/AOI.",
            "Unavailable/closed providers remain NOT_CONFIGURED; no simulated value may be labelled LIVE.",
            "Historical competition datasets are cached/precomputed and are not downloaded on normal app startup.",
        ],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    # Live Overpass is optional: ARGUS loads OSM structures from the extract in each real-data pack and only uses
    # Overpass for an on-demand refresh. Its state is reported above, but its outages do not fail the check.
    if not all(x.get("ok") for k, x in public.items() if k not in OPTIONAL):
        raise SystemExit("One or more required public source probes failed.")


if __name__ == "__main__":
    main()
