"""ARGUS command-line utilities.

    python -m app.cli generate-demo      # (re)generate DEMO fixtures into data/demo
    python -m app.cli init-db            # create tables (SQLite) / ensure PostGIS
    python -m app.cli seed               # seed DEMO data if the database is empty
    python -m app.cli reset-demo         # drop the SQLite demo DB and re-seed
    python -m app.cli export-scenario <area> <out_dir>   # export precomputed rasters + manifest (raster contract example)
    python -m app.cli install-realdata [--area A] [--archive F.tar.gz] [--offline] [--force]
                                         # download ONCE → verify SHA-256 → install real-data packs
    python -m app.cli realdata-status [--verify]         # show installed packs (re-hash every file with --verify)
    python -m app.cli import-structures --area A [--file overpass.json]   # dykes, culverts, basins… from OpenStreetMap
    python -m app.cli s1-water-mask --vv VV.tif --out mask.tif [--linear] [--threshold -16]
                                         # fallback flood mask from a Sentinel-1 VV GeoTIFF (flagged REQUIRES_QC)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from app.core.config import get_settings
from app.core.logging import configure_logging


def main(argv: list[str]) -> int:
    configure_logging()
    if not argv:
        print(__doc__)
        return 1
    cmd = argv[0]
    s = get_settings()
    if cmd == "generate-demo":
        from app.demo.generator import generate_all

        print(json.dumps(generate_all(s.demo_dir), indent=2))
        return 0
    if cmd == "init-db":
        from app.db.init import init_db

        init_db()
        return 0
    if cmd == "seed":
        from app.db.init import init_and_seed

        print("seeded" if init_and_seed() else "database already contains data")
        return 0
    if cmd == "reset-demo":
        if not s.is_sqlite:
            print("reset-demo only supports the SQLite demo database; drop the PostgreSQL schema manually")
            return 2
        db_path = Path(s.database_url.replace("sqlite:///", ""))
        for suffix in ("", "-wal", "-shm"):
            p = Path(str(db_path) + suffix)
            if p.exists():
                p.unlink()
        from app.db.init import init_and_seed

        init_and_seed()
        print("demo database reset")
        return 0
    if cmd in ("install-realdata", "realdata-status"):
        from app.realdata import install as rd

        opts = argv[1:]
        areas = [opts[opts.index("--area") + 1]] if "--area" in opts else list(rd.AREAS)
        rc = 0
        for area in areas:
            try:
                if cmd == "install-realdata":
                    archive = Path(opts[opts.index("--archive") + 1]) if "--archive" in opts else None
                    st = rd.install(area, archive=archive, force="--force" in opts, offline="--offline" in opts)
                else:
                    st = rd.verify_installed(area) if "--verify" in opts else rd.status(area)
                print(json.dumps(st.as_dict()))
                rc = rc or (0 if st.installed else 3)
            except rd.PackError as exc:
                print(json.dumps({"area": area, "installed": False, "error": str(exc)}))
                rc = 2
        return rc
    if cmd == "import-structures":
        from sqlalchemy import select

        from app.db.session import session_scope
        from app.models import OperationalArea
        from app.services import structures as st

        opts = argv[1:]
        area_id = opts[opts.index("--area") + 1]
        with session_scope() as db:
            area = db.scalar(select(OperationalArea).where(OperationalArea.id == area_id))
            if area is None:
                print(json.dumps({"error": f"unknown area {area_id}"}))
                return 2
            if "--file" in opts:
                payload = json.loads(Path(opts[opts.index("--file") + 1]).read_text(encoding="utf-8"))
                source = "OpenStreetMap (ODbL) · Overpass extract file"
            else:
                try:
                    payload = st.fetch_overpass(area.bbox)
                except Exception as exc:  # offline → say so, change nothing
                    print(json.dumps({"area": area_id, "error": f"Overpass unavailable: {type(exc).__name__}"}))
                    return 3
                source = "OpenStreetMap (ODbL) · Overpass"
            print(json.dumps({"area": area_id, **st.import_records(db, area, st.parse_overpass(payload), source)}))
        return 0
    if cmd == "s1-water-mask":
        import numpy as np
        import rasterio

        from app.services.eo import S1_THRESHOLD_DB, s1_water_mask

        opts = argv[1:]
        src_path, out = Path(opts[opts.index("--vv") + 1]), Path(opts[opts.index("--out") + 1])
        thr = float(opts[opts.index("--threshold") + 1]) if "--threshold" in opts else S1_THRESHOLD_DB
        with rasterio.open(src_path) as src:
            vv = src.read(1, masked=True).filled(np.nan).astype(float)
            prof = src.profile
            res = s1_water_mask(vv, threshold_db=thr, linear="--linear" in opts)
            cell = abs(src.transform.a * src.transform.e)
        prof.update(dtype="uint8", count=1, nodata=255, compress="deflate")
        with rasterio.open(out, "w", **prof) as dst:
            dst.write(np.where(np.isfinite(vv), res["water"].astype("uint8"), 255).astype("uint8"), 1)
        print(json.dumps({"out": str(out), "quality": res["quality"], "threshold_db": thr, **res["counts"],
                          "water_km2": round(res["counts"]["water"] * cell / 1e6, 3) if prof.get("crs") and prof["crs"].is_projected else None}))
        return 0
    if cmd == "export-scenario":
        from app.db.session import session_scope
        from app.services.scenario.export import export_raster_manifest

        area, out = argv[1], Path(argv[2])
        with session_scope() as db:
            print(export_raster_manifest(db, area, out))
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
