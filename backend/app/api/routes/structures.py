from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import area_or_404, current_user, require
from app.api.serialize import clean
from app.core.errors import ArgusError, NotFound
from app.core.security import Permission
from app.db.session import get_db
from app.models import OperationalArea, Structure, User
from app.schemas.common import StructureCreate, StructureImport, StructureUpdate
from app.services import structures as st
from app.services.audit import Actor, record

router = APIRouter(tags=["structures"])
NUMBERS = ("height_m", "crest_elev_m", "capacity_m3", "diameter_m", "slope", "capacity_m3h")


@router.get("/api/areas/{area_id}/structures")
def list_structures(area: OperationalArea = Depends(area_or_404), db: Session = Depends(get_db),
                    _: User = Depends(current_user)) -> dict:
    """Protection / drainage structures with screening checks (expected and highest scenario variant)."""
    return clean(st.evaluate(db, area))


@router.post("/api/areas/{area_id}/structures")
def create_structure(body: StructureCreate, area: OperationalArea = Depends(area_or_404), db: Session = Depends(get_db),
                     actor: Actor = Depends(require(Permission.PLAN_EDIT))) -> dict:
    try:
        geom = st.structure_geometry(body.model_dump())
    except (ValueError, KeyError, TypeError) as exc:
        raise ArgusError("invalid_geometry", str(exc)) from exc
    if not geom.is_valid or geom.is_empty:
        raise ArgusError("invalid_geometry", "Geometry is empty or invalid")
    s = Structure(id=f"{area.id}-ST-{uuid.uuid4().hex[:8]}", area_id=area.id, kind=body.kind, geom=geom,
                  name_kk=body.name_kk, name_ru=body.name_ru, name_en=body.name_en,
                  name_original=body.name_ru or body.name_kk or body.name_en, source="MANUAL", verified=body.verified,
                  notes=body.notes, created_by=actor.username, created_at=datetime.now(UTC),
                  **{k: getattr(body, k) for k in NUMBERS})
    if not (s.name_kk or s.name_ru or s.name_en):
        from app.services.naming import area_names

        n = st._place_name(db, area, body.kind, geom, area_names(db, area)["roads"])
        s.name_kk, s.name_ru, s.name_en = n["kk"], n["ru"], n["en"]
    db.add(s)
    record(db, actor, "STRUCTURE_ADDED", "structure", s.id, f"{body.kind} added manually", area_id=area.id,
           details={k: getattr(body, k) for k in NUMBERS})
    db.commit()
    return {"id": s.id}


@router.patch("/api/structures/{structure_id}")
def update_structure(structure_id: str, body: StructureUpdate, db: Session = Depends(get_db),
                     actor: Actor = Depends(require(Permission.PLAN_EDIT))) -> dict:
    s = db.get(Structure, structure_id)
    if s is None:
        raise NotFound("structure", structure_id)
    changes = body.model_dump(exclude_unset=True)
    before = {k: getattr(s, k) for k in changes}
    for k, v in changes.items():
        setattr(s, k, v)
    s.updated_at = datetime.now(UTC)
    record(db, actor, "STRUCTURE_UPDATED", "structure", s.id, f"{s.kind} updated: {', '.join(sorted(changes))}",
           area_id=s.area_id, details={"before": before, "after": changes})
    db.commit()
    return {"id": s.id}


@router.delete("/api/structures/{structure_id}")
def delete_structure(structure_id: str, db: Session = Depends(get_db),
                     actor: Actor = Depends(require(Permission.DATA_ADMIN))) -> dict:
    s = db.get(Structure, structure_id)
    if s is None:
        raise NotFound("structure", structure_id)
    area_id, kind = s.area_id, s.kind
    db.delete(s)
    record(db, actor, "STRUCTURE_DELETED", "structure", structure_id, f"{kind} deleted", area_id=area_id)
    db.commit()
    return {"deleted": structure_id}


@router.post("/api/areas/{area_id}/structures/import-osm")
def import_osm(body: StructureImport, area: OperationalArea = Depends(area_or_404), db: Session = Depends(get_db),
               actor: Actor = Depends(require(Permission.DATA_ADMIN))) -> dict:
    """Import dykes, dams, culverts, basins, reservoirs and pump stations from OpenStreetMap (uploaded Overpass
    JSON, or a live Overpass query). Numbers already entered by specialists are kept."""
    if body.payload is not None:
        payload, source = body.payload, "OpenStreetMap (ODbL) · uploaded Overpass extract"
    else:
        try:
            payload = st.fetch_overpass(area.bbox)
        except Exception as exc:  # network / HTTP / JSON → honest error, nothing changed
            raise ArgusError("osm_unavailable", f"Overpass query failed: {type(exc).__name__}") from exc
        source = f"OpenStreetMap (ODbL) · Overpass {datetime.now(UTC).date().isoformat()}"
    res = st.import_records(db, area, st.parse_overpass(payload), source)
    record(db, actor, "STRUCTURES_IMPORTED", "area", area.id, f"OSM structures: {res}", area_id=area.id, details=res)
    db.commit()
    return res
