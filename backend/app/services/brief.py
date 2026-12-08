"""One-page brief for the akim / commander: five numbers, three risks, the decisions that are due — and an XLSX
task sheet for the headquarters. Built from the same engines and data as the console (no separate numbers)."""

from __future__ import annotations

import io
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import OperationalArea, PlanVersion
from app.repositories.context import load_context
from app.services.impact.engine import frame_impact
from app.services.naming import area_names
from app.services.reports.builder import build_report
from app.services.scenario.runtime import current_scenario, runtime_for


def _peak(ctx, rt, member: str, now_min: float) -> dict:  # type: ignore[no-untyped-def]
    best = None
    for off in rt.frame_offsets:
        if off < now_min:
            continue
        imp = frame_impact(ctx, rt, member, float(off), None)
        if best is None or imp["population"]["exposed"] > best["population"]["exposed"]:
            best = {**imp, "t_min": off}
    return best or {"population": {"exposed": 0}, "buildings": {"affected": 0}, "t_min": None}


def brief(db: Session, area: OperationalArea) -> dict:
    rep = build_report(db, area)
    ctx = load_context(db, area.id)
    rt = runtime_for(current_scenario(db, area.id))
    worst_member = rt.members_order[-1]
    exp = rep["impact_peak"]
    worst = _peak(ctx, rt, worst_member, rep["now_min"])
    cut = [s for s in rep["sectors"] if s.get("isolated_now") or s.get("access_lost_at") is not None]
    closing = [r for r in rep["critical_roads"] if r["state"] in ("CLOSED", "CLOSES_IN", "RESTRICTED")]
    plan = rep["plan"]
    names = area_names(db, area)
    pending = list(db.scalars(select(PlanVersion).where(PlanVersion.area_id == area.id,
                                                       PlanVersion.status.in_(("DRAFT", "REVIEWED", "APPROVED")))
                              .order_by(PlanVersion.created_at.desc())))
    risks = []
    for c in (plan or {}).get("chains", [])[:2]:
        risks.append({"kind": "TASK", "task": c["task"], "nodes": [n["type"] for n in c["nodes"]]})
    for r in closing[:3]:
        risks.append({"kind": "ROAD", "road": r["road_id"], "state": r["state"], "closes_at": r.get("closes_at")})
    for f in [f for f in rep["facilities"] if f.get("flood_in_min") is not None or f.get("flooded_now")][:2]:
        risks.append({"kind": "FACILITY", "names": f.get("names"), "flood_in_min": f.get("flood_in_min"),
                      "flooded_now": f.get("flooded_now")})
    return {
        "area": rep["area"], "op_time": rep["op_time"], "clock_mode": rep["clock_mode"], "reference_time": rep["reference_time"],
        "generated_at": datetime.now(UTC).isoformat(), "status": rep["status"],
        "members": {"expected": rt.member, "worst": worst_member},
        "people": {"expected": exp["population"]["exposed"], "worst": worst["population"]["exposed"]},
        "buildings": {"expected": exp["buildings"]["affected"], "worst": worst["buildings"]["affected"]},
        "peak_t": {"expected": exp.get("t_min"), "worst": worst.get("t_min")},
        "cut_off": {"count": len(cut), "population": sum(int(s.get("population") or 0) for s in cut),
                    "earliest": min((s["access_lost_at"] for s in cut if s.get("access_lost_at") is not None), default=None),
                    "now": sum(1 for s in cut if s.get("isolated_now")),
                    "sectors": [{"code": s["code"], "names": s["names"], "isolated_now": s.get("isolated_now"),
                                 "access_lost_at": s.get("access_lost_at"), "population": s.get("population")} for s in cut[:6]]},
        "roads": {"count": len(closing), "list": closing[:5]},
        "plan": None if plan is None else {"name": plan["name"], "version": plan["version"], "health": plan["health"],
                                           "next": plan["next_critical_decision"]},
        "stress": rep["stress_test"],
        "decisions": [{"id": v.id, "version": v.version, "status": v.status, "origin": v.origin} for v in pending[:3]],
        "risks": risks[:3],
        "names": names,
    }


def tasks_xlsx(db: Session, area: OperationalArea, lang: str = "ru") -> bytes:
    """Active plan tasks with names, crews, latest safe departure and status — for the headquarters' spreadsheet."""
    from openpyxl import Workbook
    from openpyxl.styles import Font

    rep = build_report(db, area)
    names = area_names(db, area)
    ref = datetime.fromisoformat(rep["reference_time"])
    off = timedelta(minutes=area.utc_offset_min or 0)

    def clock(m: float | None) -> str:
        return "" if m is None else (ref + timedelta(minutes=float(m)) + off).strftime("%d.%m.%Y %H:%M")

    head = {"ru": ["Код", "Задача", "Место", "Ресурсы", "Плановый выезд", "Начать не позже", "Крайний срок", "Статус"],
            "kk": ["Код", "Тапсырма", "Орын", "Ресурстар", "Жоспарлы шығу", "Ең кеш бастау", "Соңғы мерзім", "Күйі"],
            "en": ["Code", "Task", "Site", "Resources", "Planned departure", "Start no later than", "Deadline", "Status"]}
    lang = lang if lang in head else "ru"
    wb = Workbook()
    ws = wb.active
    ws.title = "ARGUS"
    ws.append([f"ARGUS FloodOps · {rep['area']['names'].get(lang) or rep['area']['names'].get('ru')} · "
               f"{rep['clock_mode']} · {rep['op_time'][:16].replace('T', ' ')} UTC"])
    ws.append(head[lang])
    for c in ws[2]:
        c.font = Font(bold=True)
    tasks = (rep["plan"] or {}).get("tasks", [])
    for t in tasks:
        tn = names["tasks"].get(t["code"], {})
        res = ", ".join((names["resources"].get(r) or {}).get(lang) or r for r in t.get("resource_ids") or [])
        ws.append([t["code"], tn.get(lang) or t.get("template_id"), tn.get(f"{lang}_site") or t.get("site_id"), res,
                   clock(t.get("planned_departure")), clock(t.get("latest_departure")), clock(t.get("deadline")), t.get("status")])
    for col, w in zip("ABCDEFGH", (8, 34, 34, 40, 18, 18, 18, 14), strict=True):
        ws.column_dimensions[col].width = w
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
