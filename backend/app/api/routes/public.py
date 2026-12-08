"""Public, read-only endpoints for residents (no sign-in): area list and the precomputed risk grid."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import area_or_404
from app.api.serialize import clean
from app.db.session import get_db
from app.models import OperationalArea
from app.services.resident import resident_grid

router = APIRouter(prefix="/api/public", tags=["public"])


@router.get("/areas")
def public_areas(db: Session = Depends(get_db)) -> list[dict]:
    return [{"id": a.id, "names": {"kk": a.name_kk, "ru": a.name_ru, "en": a.name_en}, "mode": a.clock_mode,
             "data_profile": (a.config or {}).get("data_profile", "demo"), "center": [a.center.x, a.center.y],
             "bbox": a.bbox}
            for a in db.scalars(select(OperationalArea).order_by(OperationalArea.sort_order))]


@router.get("/areas/{area_id}/resident")
def resident(area: OperationalArea = Depends(area_or_404), db: Session = Depends(get_db)) -> dict:
    """Scenario risk grid for the resident page (aggregated, no personal data)."""
    return clean(resident_grid(db, area))
