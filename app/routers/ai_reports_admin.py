"""مسارات خبير الجودة الذكي والتقارير الاحترافية والتنبيهات وسجل الأمان والنسخ الاحتياطي."""
from __future__ import annotations

import csv
import io
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.ai_expert import run_ai_expert
from app.config import BACKUP_DIR, DATABASE_URL, DATA_DIR
from app.database import get_db
from app.models import AIConsultation, ActivityLog, Institution, Notification, User
from app.reports import REPORT_TYPES, build_report_data, render_report_excel_xml, render_report_html
from app.security import (
    ROLE_SUPER_ADMIN,
    get_current_user,
    log_activity,
    require_permissions,
    resolve_institution_scope,
)

router = APIRouter(prefix="/api", tags=["AI, Reports & Admin"])


class AIConsultRequest(BaseModel):
    institution_id: Optional[int] = None
    task_type: str = "qa"
    prompt_text: str = ""
    evidence_id: Optional[int] = None
    survey_data_json: Optional[str] = None


class AIReviewRequest(BaseModel):
    status: str  # معتمد بشرياً / مرفوض


def _get_inst(user: User, db: Session, requested: Optional[int]) -> Institution:
    scoped = resolve_institution_scope(user, requested)
    if scoped is None:
        inst = db.query(Institution).order_by(Institution.id).first()
    else:
        inst = db.query(Institution).filter(Institution.id == scoped).first()
    if not inst:
        raise HTTPException(status_code=404, detail="المؤسسة غير موجودة.")
    return inst


# ----------------- خبير الجودة الذكي -----------------

@router.post("/ai/consult")
def ai_consult(
    payload: AIConsultRequest,
    user: User = Depends(require_permissions("use_ai_expert")),
    db: Session = Depends(get_db),
):
    inst = _get_inst(user, db, payload.institution_id)
    rec = run_ai_expert(
        db=db,
        inst=inst,
        user_id=user.id,
        task_type=payload.task_type,
        prompt_text=payload.prompt_text,
        evidence_id=payload.evidence_id,
        survey_data_json=payload.survey_data_json,
    )
    log_activity(db, user, "استشارة خبير الجودة الذكي", "AIConsultation", rec.id, f"نوع المهمة: {rec.task_type}", inst.id)
    return {
        "id": rec.id,
        "task_type": rec.task_type,
        "official_citations": json.loads(rec.official_citations_json or "[]"),
        "advisory_response": rec.advisory_response,
        "human_review_status": rec.human_review_status,
        "created_at": rec.created_at.strftime("%Y-%m-%d %H:%M") if rec.created_at else "",
    }


@router.get("/ai/history")
def ai_history(
    institution_id: Optional[int] = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    inst = _get_inst(user, db, institution_id)
    rows = db.query(AIConsultation).filter(AIConsultation.institution_id == inst.id).order_by(AIConsultation.id.desc()).limit(25).all()
    return {
        "items": [
            {
                "id": r.id,
                "task_type": r.task_type,
                "prompt_text": r.prompt_text,
                "official_citations": json.loads(r.official_citations_json or "[]"),
                "advisory_response": r.advisory_response,
                "human_review_status": r.human_review_status,
                "reviewed_by_name": r.reviewed_by_name,
                "created_at": r.created_at.strftime("%Y-%m-%d %H:%M") if r.created_at else "",
            }
            for r in rows
        ]
    }


@router.put("/ai/history/{consult_id}/review")
def ai_human_review(
    consult_id: int,
    payload: AIReviewRequest,
    user: User = Depends(require_permissions("approve_ai")),
    db: Session = Depends(get_db),
):
    rec = db.query(AIConsultation).filter(AIConsultation.id == consult_id).first()
    if not rec:
        raise HTTPException(status_code=404, detail="الاستشارة غير موجودة.")
    resolve_institution_scope(user, rec.institution_id)
    if payload.status not in {"معتمد بشرياً", "مرفوض", "بانتظار المراجعة البشرية"}:
        raise HTTPException(status_code=400, detail="حالة مراجعة غير صالحة.")
    rec.human_review_status = payload.status
    rec.reviewed_by_name = user.full_name
    db.commit()
    log_activity(db, user, "اعتماد بشري لمخرج الذكاء الاصطناعي", "AIConsultation", rec.id, payload.status, rec.institution_id)
    return {"ok": True, "human_review_status": rec.human_review_status}


# ----------------- التقارير الاحترافية -----------------

@router.get("/reports/catalog")
def report_catalog(_user: User = Depends(get_current_user)):
    return {"items": [{"code": k, "title": v} for k, v in REPORT_TYPES.items()]}


@router.get("/reports/{report_type}")
def get_report(
    report_type: str,
    institution_id: Optional[int] = None,
    export: str = "json",
    user: User = Depends(require_permissions("export_reports")),
    db: Session = Depends(get_db),
):
    inst = _get_inst(user, db, institution_id)
    data = build_report_data(db, inst, report_type)
    if export == "json":
        return data
    if export == "html" or export == "pdf":
        html_doc = render_report_html(data, for_word=False)
        return HTMLResponse(content=html_doc)
    if export == "word":
        word_doc = render_report_html(data, for_word=True)
        fname = f"{report_type}_{inst.code}.doc"
        return Response(
            content=word_doc.encode("utf-8"),
            media_type="application/msword; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{fname}"'},
        )
    if export == "excel":
        xls_xml = render_report_excel_xml(data)
        fname = f"{report_type}_{inst.code}.xls"
        return Response(
            content=xls_xml.encode("utf-8"),
            media_type="application/vnd.ms-excel; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{fname}"'},
        )
    if export == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(data["columns"])
        for row in data["rows"]:
            writer.writerow(row)
        csv_bytes = ("\ufeff" + buf.getvalue()).encode("utf-8")
        fname = f"{report_type}_{inst.code}.csv"
        return Response(
            content=csv_bytes,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{fname}"'},
        )
    raise HTTPException(status_code=400, detail="صيغة التصدير غير مدعومة.")


# ----------------- التنبيهات وسجل النشاطات والنسخ الاحتياطي -----------------

@router.put("/notifications/{notif_id}/read")
def mark_notification_read(notif_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    n = db.query(Notification).filter(Notification.id == notif_id).first()
    if not n:
        raise HTTPException(status_code=404, detail="التنبيه غير موجود.")
    if n.institution_id:
        resolve_institution_scope(user, n.institution_id)
    n.is_read = True
    db.commit()
    return {"ok": True}


@router.get("/audit-logs")
def list_audit_logs(
    institution_id: Optional[int] = None,
    user: User = Depends(require_permissions("view_audit_logs", "manage_platform")),
    db: Session = Depends(get_db),
):
    q = db.query(ActivityLog)
    if user.role != ROLE_SUPER_ADMIN:
        q = q.filter(ActivityLog.institution_id == user.institution_id)
    elif institution_id is not None:
        q = q.filter(ActivityLog.institution_id == institution_id)
    rows = q.order_by(ActivityLog.id.desc()).limit(100).all()
    return {
        "items": [
            {
                "id": r.id,
                "username": r.username,
                "user_role": r.user_role,
                "institution_id": r.institution_id,
                "action": r.action,
                "entity_type": r.entity_type,
                "entity_id": r.entity_id,
                "details": r.details,
                "created_at": r.created_at.strftime("%Y-%m-%d %H:%M:%S") if r.created_at else "",
            }
            for r in rows
        ]
    }


@router.post("/admin/backup")
def create_backup(
    user: User = Depends(require_permissions("manage_backups", "manage_platform")),
    db: Session = Depends(get_db),
):
    if not DATABASE_URL.startswith("sqlite:///"):
        raise HTTPException(status_code=400, detail="النسخ الاحتياطي المباشر متاح لقواعد SQLite المحلية؛ استخدم pg_dump لـ PostgreSQL.")
    db_file = Path(DATABASE_URL.replace("sqlite:///", "", 1))
    if not db_file.exists():
        raise HTTPException(status_code=404, detail="ملف قاعدة البيانات غير موجود.")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    dest = BACKUP_DIR / f"backup_{stamp}.db"
    with sqlite3.connect(str(db_file)) as src_conn, sqlite3.connect(str(dest)) as dst_conn:
        src_conn.backup(dst_conn)
    log_activity(db, user, "نسخ احتياطي لقاعدة البيانات", "System", dest.name, f"حجم النسخة: {dest.stat().st_size} بايت")
    return {"ok": True, "backup_file": dest.name, "size_bytes": dest.stat().st_size}
