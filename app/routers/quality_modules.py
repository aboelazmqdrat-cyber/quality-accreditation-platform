"""مسارات الشواهد الذكية وخطط التحسين PDCA ونواتج التعلم والمعلمين والمراجعة."""
from __future__ import annotations

import base64
import hashlib
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import MAX_UPLOAD_BYTES, UPLOAD_DIR
from app.database import get_db
from app.models import (
    AuditChecklistItem,
    AuditSession,
    CurriculumMap,
    Domain,
    Evidence,
    EvidenceRevision,
    ImprovementPlan,
    Indicator,
    Institution,
    InstitutionSubscription,
    LearningOutcomeRecord,
    Notification,
    Standard,
    TeacherPerformance,
    User,
)
from app.parsers import extract_text_from_bytes, suggest_evidence_category
from app.security import (
    ROLE_EXTERNAL_AUDITOR,
    ROLE_INTERNAL_AUDITOR,
    ROLE_SUPER_ADMIN,
    ROLE_TEACHER,
    get_current_user,
    log_activity,
    require_permissions,
    resolve_institution_scope,
)

router = APIRouter(prefix="/api", tags=["Quality Modules"])


class EvidenceUploadJSON(BaseModel):
    institution_id: Optional[int] = None
    indicator_id: Optional[int] = None
    title: str = Field(..., min_length=2, max_length=250)
    category: str = ""
    file_name: str
    mime_type: str = "application/octet-stream"
    content_base64: str
    access_level: str = "internal"
    expires_at: Optional[str] = None
    status: str = "مقبول مبدئياً"


class EvidenceUpdate(BaseModel):
    title: Optional[str] = None
    category: Optional[str] = None
    indicator_id: Optional[int] = None
    access_level: Optional[str] = None
    expires_at: Optional[str] = None
    status: Optional[str] = None
    revision_notes: str = "تحديث بيانات الشاهد"


class ImprovementPlanCreate(BaseModel):
    institution_id: Optional[int] = None
    indicator_id: Optional[int] = None
    title: str = Field(..., min_length=3, max_length=250)
    problem_statement: str
    root_cause_analysis: str = ""
    priority: str = "عالية"
    smart_goal: str = ""
    pdca_stage: str = "Plan"
    executive_actions: str = ""
    responsible_person: str = ""
    resources_needed: str = ""
    start_date: str = ""
    due_date: str = ""
    success_kpi: str = ""
    execution_progress: int = Field(0, ge=0, le=100)
    impact_measurement: str = ""
    sustainability_check: str = ""
    status: str = "قيد التنفيذ"


class LearningOutcomeCreate(BaseModel):
    institution_id: Optional[int] = None
    subject_name: str
    grade_level: str
    classroom_name: str
    term_name: str
    exam_type: str = "اختبار فتري"
    total_students: int = Field(..., ge=1)
    average_score: float = Field(..., ge=0.0, le=100.0)
    pass_rate: float = Field(..., ge=0.0, le=100.0)
    struggling_students_count: int = Field(0, ge=0)
    excellent_students_count: int = Field(0, ge=0)
    strengths: str = ""
    weaknesses: str = ""
    remedial_or_enrichment_plan: str = ""
    improvement_follow_up: str = ""


class CurriculumMapCreate(BaseModel):
    institution_id: Optional[int] = None
    subject_name: str
    grade_level: str
    unit_title: str
    learning_objectives: str
    target_outcomes: str
    teaching_strategies: str = ""
    assessment_tools: str
    linked_indicator_code: str = ""


class TeacherPerformanceCreate(BaseModel):
    institution_id: Optional[int] = None
    teacher_name: str
    specialty: str
    professional_license_status: str = "سارية"
    visit_purpose: str = "ملاحظة صفية لأغراض التقويم الذاتي (غير مرتبطة بالأداء الوظيفي)"
    visit_date: str = ""
    observer_name: str = ""
    lesson_planning_score: float = Field(..., ge=0.0, le=100.0)
    lesson_execution_score: float = Field(..., ge=0.0, le=100.0)
    teaching_strategies_score: float = Field(..., ge=0.0, le=100.0)
    classroom_management_score: float = Field(..., ge=0.0, le=100.0)
    assessment_score: float = Field(..., ge=0.0, le=100.0)
    differentiation_score: float = Field(..., ge=0.0, le=100.0)
    student_outcomes_impact_score: float = Field(..., ge=0.0, le=100.0)
    professional_dev_hours: int = Field(0, ge=0)
    feedback_notes: str = ""
    pd_plan: str = ""


class AuditSessionCreate(BaseModel):
    institution_id: Optional[int] = None
    audit_type: str = Field("internal", pattern="^(internal|external_simulation)$")
    title: str
    lead_auditor: str
    audit_date: str
    overall_summary: str = ""


class AuditChecklistUpdate(BaseModel):
    checklist_passed: bool
    evidence_sufficiency: str
    auditor_notes: str = ""
    strengths_found: str = ""
    improvement_opportunities: str = ""
    corrective_action: str = ""
    corrective_status: str = "مفتوح"


def _default_inst_id(user: User, db: Session, requested: Optional[int]) -> int:
    scoped = resolve_institution_scope(user, requested)
    if scoped is not None:
        return scoped
    first = db.query(Institution).order_by(Institution.id).first()
    if not first:
        raise HTTPException(status_code=400, detail="لا توجد مؤسسات مسجلة بعد.")
    return first.id


# ----------------- 1. مكتبة الشواهد الذكية -----------------

@router.get("/evidences")
def list_evidences(
    institution_id: Optional[int] = None,
    search: Optional[str] = None,
    category: Optional[str] = None,
    indicator_id: Optional[int] = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    inst_id = _default_inst_id(user, db, institution_id)
    q = db.query(Evidence).filter(Evidence.institution_id == inst_id)
    if category:
        q = q.filter(Evidence.category == category)
    if indicator_id:
        q = q.filter(Evidence.indicator_id == indicator_id)

    # صلاحيات الاطلاع: غير الإداريين ومنسق الجودة والمراجعين لا يرون الملفات السرية جداً
    if user.role in {ROLE_TEACHER, "viewer"}:
        q = q.filter(Evidence.access_level != "confidential")

    rows = q.order_by(Evidence.id.desc()).all()
    q_txt = (search or "").strip().lower()
    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    soon_str = (datetime.now(timezone.utc) + timedelta(days=30)).strftime("%Y-%m-%d")

    hash_counts: dict[str, int] = {}
    for r in rows:
        hash_counts[r.sha256_hash] = hash_counts.get(r.sha256_hash, 0) + 1

    items = []
    for ev in rows:
        ind = db.query(Indicator).filter(Indicator.id == ev.indicator_id).first() if ev.indicator_id else None
        hay = f"{ev.title} {ev.file_name} {ev.category} {ev.extracted_text[:400]} {ind.code if ind else ''}".lower()
        if q_txt and q_txt not in hay:
            continue
        expiry_state = "valid"
        if ev.expires_at:
            if ev.expires_at < today_str:
                expiry_state = "expired"
            elif ev.expires_at <= soon_str:
                expiry_state = "expiring_soon"
        items.append({
            "id": ev.id,
            "institution_id": ev.institution_id,
            "indicator_id": ev.indicator_id,
            "indicator_code": ind.code if ind else None,
            "indicator_text": ind.text if ind else None,
            "title": ev.title,
            "category": ev.category,
            "suggested_category": ev.suggested_category,
            "file_name": ev.file_name,
            "mime_type": ev.mime_type,
            "file_size_bytes": ev.file_size_bytes,
            "sha256_hash": ev.sha256_hash,
            "is_duplicate": hash_counts.get(ev.sha256_hash, 0) > 1,
            "extracted_preview": (ev.extracted_text or "")[:240],
            "access_level": ev.access_level,
            "expires_at": ev.expires_at,
            "expiry_state": expiry_state,
            "status": ev.status,
            "is_demo": ev.is_demo,
            "uploaded_at": ev.uploaded_at.strftime("%Y-%m-%d %H:%M") if ev.uploaded_at else "",
            "revisions": [
                {
                    "action": rev.action,
                    "notes": rev.notes,
                    "actor_name": rev.actor_name,
                    "created_at": rev.created_at.strftime("%Y-%m-%d %H:%M") if rev.created_at else "",
                }
                for rev in ev.revisions
            ],
        })
    return {"items": items}


@router.post("/evidences", status_code=201)
def upload_evidence(
    payload: EvidenceUploadJSON,
    user: User = Depends(require_permissions("upload_evidence")),
    db: Session = Depends(get_db),
):
    inst_id = _default_inst_id(user, db, payload.institution_id)
    try:
        raw_bytes = base64.b64decode(payload.content_base64)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="محتوى الملف غير صالح.") from exc

    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="يتجاوز حجم الملف الحد الأقصى المسموح به (20 ميجابايت).")

    # التحقق من مساحة الباقة
    sub = db.query(InstitutionSubscription).filter(InstitutionSubscription.institution_id == inst_id).first()
    if sub and sub.plan:
        used = sum(e.file_size_bytes for e in db.query(Evidence).filter(Evidence.institution_id == inst_id).all())
        if (used + len(raw_bytes)) > sub.plan.max_storage_mb * 1024 * 1024:
            raise HTTPException(status_code=400, detail="تم بلوغ الحد الأقصى لمساحة التخزين في الباقة الحالية.")

    sha = hashlib.sha256(raw_bytes).hexdigest()
    duplicate = db.query(Evidence).filter(Evidence.institution_id == inst_id, Evidence.sha256_hash == sha).first()

    safe_name = re.sub(r"[^A-Za-z0-9\u0600-\u06FF._-]", "_", Path(payload.file_name).name) or "evidence.bin"
    dest = UPLOAD_DIR / f"inst{inst_id}_{sha[:12]}_{safe_name}"
    dest.write_bytes(raw_bytes)

    extracted = extract_text_from_bytes(safe_name, raw_bytes)
    suggested_cat = suggest_evidence_category(safe_name, extracted)
    chosen_cat = payload.category.strip() or suggested_cat

    ind = db.query(Indicator).filter(Indicator.id == payload.indicator_id).first() if payload.indicator_id else None

    ev = Evidence(
        institution_id=inst_id,
        domain_id=ind.standard.domain_id if ind else None,
        standard_id=ind.standard_id if ind else None,
        indicator_id=ind.id if ind else None,
        title=payload.title.strip(),
        category=chosen_cat,
        suggested_category=suggested_cat,
        file_name=safe_name,
        stored_path=str(dest),
        mime_type=payload.mime_type,
        file_size_bytes=len(raw_bytes),
        sha256_hash=sha,
        extracted_text=extracted,
        access_level=payload.access_level,
        expires_at=payload.expires_at or None,
        status=payload.status,
        uploaded_by_user_id=user.id,
        is_demo=False,
    )
    db.add(ev)
    db.flush()
    db.add(EvidenceRevision(
        evidence_id=ev.id,
        action="رفع شاهد جديد",
        notes=f"تصنيف مقترح: {suggested_cat}" + (f" | تنبيه: ملف مكرر مطابق لـ '{duplicate.title}'" if duplicate else ""),
        actor_name=user.full_name,
    ))
    if duplicate:
        db.add(Notification(
            institution_id=inst_id,
            severity="warning",
            title="اكتشاف ملف شاهد مكرر",
            message=f"الملف '{payload.title}' مطابق رقمياً (SHA-256) للشاهد '{duplicate.title}'.",
        ))
    db.commit()
    db.refresh(ev)
    log_activity(db, user, "رفع شاهد", "Evidence", ev.id, f"{ev.title} ({ev.file_name})", inst_id)
    return {
        "ok": True,
        "id": ev.id,
        "suggested_category": suggested_cat,
        "duplicate_detected": bool(duplicate),
        "duplicate_of": duplicate.title if duplicate else None,
    }


@router.put("/evidences/{evidence_id}")
def update_evidence(
    evidence_id: int,
    payload: EvidenceUpdate,
    user: User = Depends(require_permissions("upload_evidence")),
    db: Session = Depends(get_db),
):
    ev = db.query(Evidence).filter(Evidence.id == evidence_id).first()
    if not ev:
        raise HTTPException(status_code=404, detail="الشاهد غير موجود.")
    resolve_institution_scope(user, ev.institution_id)

    if payload.title is not None:
        ev.title = payload.title.strip()
    if payload.category is not None:
        ev.category = payload.category.strip()
    if payload.indicator_id is not None:
        ind = db.query(Indicator).filter(Indicator.id == payload.indicator_id).first()
        if ind:
            ev.indicator_id = ind.id
            ev.standard_id = ind.standard_id
            ev.domain_id = ind.standard.domain_id
    if payload.access_level is not None:
        ev.access_level = payload.access_level
    if payload.expires_at is not None:
        ev.expires_at = payload.expires_at or None
    if payload.status is not None:
        ev.status = payload.status

    db.add(EvidenceRevision(
        evidence_id=ev.id,
        action="تعديل بيانات الشاهد",
        notes=payload.revision_notes,
        actor_name=user.full_name,
    ))
    db.commit()
    log_activity(db, user, "تعديل شاهد", "Evidence", ev.id, ev.title, ev.institution_id)
    return {"ok": True}


@router.delete("/evidences/{evidence_id}")
def delete_evidence(
    evidence_id: int,
    user: User = Depends(require_permissions("delete_evidence")),
    db: Session = Depends(get_db),
):
    ev = db.query(Evidence).filter(Evidence.id == evidence_id).first()
    if not ev:
        raise HTTPException(status_code=404, detail="الشاهد غير موجود.")
    resolve_institution_scope(user, ev.institution_id)
    title = ev.title
    inst_id = ev.institution_id
    db.delete(ev)
    db.commit()
    log_activity(db, user, "حذف شاهد", "Evidence", evidence_id, title, inst_id)
    return {"ok": True}


@router.get("/evidences/{evidence_id}/download")
def download_evidence(
    evidence_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ev = db.query(Evidence).filter(Evidence.id == evidence_id).first()
    if not ev:
        raise HTTPException(status_code=404, detail="الشاهد غير موجود.")
    resolve_institution_scope(user, ev.institution_id)
    if ev.access_level == "confidential" and user.role in {ROLE_TEACHER, "viewer"}:
        raise HTTPException(status_code=403, detail="هذا الشاهد مصنف كسري.")
    p = Path(ev.stored_path)
    if not p.exists():
        raise HTTPException(status_code=404, detail="الملف الفعلي غير موجود على الخادم.")
    return FileResponse(path=p, filename=ev.file_name, media_type=ev.mime_type or "application/octet-stream")


# ----------------- 2. خطط التحسين المستمر PDCA -----------------

@router.get("/improvements")
def list_improvements(
    institution_id: Optional[int] = None,
    stage: Optional[str] = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    inst_id = _default_inst_id(user, db, institution_id)
    q = db.query(ImprovementPlan).filter(ImprovementPlan.institution_id == inst_id)
    if stage:
        q = q.filter(ImprovementPlan.pdca_stage == stage)
    items = []
    for p in q.order_by(ImprovementPlan.id.desc()).all():
        ind = db.query(Indicator).filter(Indicator.id == p.indicator_id).first() if p.indicator_id else None
        items.append({
            "id": p.id,
            "institution_id": p.institution_id,
            "indicator_id": p.indicator_id,
            "indicator_code": ind.code if ind else None,
            "title": p.title,
            "problem_statement": p.problem_statement,
            "root_cause_analysis": p.root_cause_analysis,
            "priority": p.priority,
            "smart_goal": p.smart_goal,
            "pdca_stage": p.pdca_stage,
            "executive_actions": p.executive_actions,
            "responsible_person": p.responsible_person,
            "resources_needed": p.resources_needed,
            "start_date": p.start_date,
            "due_date": p.due_date,
            "success_kpi": p.success_kpi,
            "execution_progress": p.execution_progress,
            "impact_measurement": p.impact_measurement,
            "sustainability_check": p.sustainability_check,
            "status": p.status,
            "is_demo": p.is_demo,
        })
    return {"items": items}


@router.post("/improvements", status_code=201)
def create_improvement(
    payload: ImprovementPlanCreate,
    user: User = Depends(require_permissions("manage_improvements")),
    db: Session = Depends(get_db),
):
    inst_id = _default_inst_id(user, db, payload.institution_id)
    plan = ImprovementPlan(
        institution_id=inst_id,
        indicator_id=payload.indicator_id,
        title=payload.title.strip(),
        problem_statement=payload.problem_statement.strip(),
        root_cause_analysis=payload.root_cause_analysis,
        priority=payload.priority,
        smart_goal=payload.smart_goal,
        pdca_stage=payload.pdca_stage,
        executive_actions=payload.executive_actions,
        responsible_person=payload.responsible_person,
        resources_needed=payload.resources_needed,
        start_date=payload.start_date,
        due_date=payload.due_date,
        success_kpi=payload.success_kpi,
        execution_progress=payload.execution_progress,
        impact_measurement=payload.impact_measurement,
        sustainability_check=payload.sustainability_check,
        status=payload.status,
        is_demo=False,
    )
    db.add(plan)
    db.commit()
    db.refresh(plan)
    log_activity(db, user, "إنشاء خطة تحسين PDCA", "ImprovementPlan", plan.id, plan.title, inst_id)
    return {"ok": True, "id": plan.id}


@router.put("/improvements/{plan_id}")
def update_improvement(
    plan_id: int,
    payload: ImprovementPlanCreate,
    user: User = Depends(require_permissions("manage_improvements")),
    db: Session = Depends(get_db),
):
    plan = db.query(ImprovementPlan).filter(ImprovementPlan.id == plan_id).first()
    if not plan:
        raise HTTPException(status_code=404, detail="خطة التحسين غير موجودة.")
    resolve_institution_scope(user, plan.institution_id)
    for field in [
        "indicator_id", "title", "problem_statement", "root_cause_analysis", "priority",
        "smart_goal", "pdca_stage", "executive_actions", "responsible_person",
        "resources_needed", "start_date", "due_date", "success_kpi",
        "execution_progress", "impact_measurement", "sustainability_check", "status",
    ]:
        setattr(plan, field, getattr(payload, field))
    plan.is_demo = False
    db.commit()
    log_activity(db, user, "تحديث خطة تحسين", "ImprovementPlan", plan.id, f"{plan.title} ({plan.pdca_stage})", plan.institution_id)
    return {"ok": True}


class ImprovementQuickUpdate(BaseModel):
    pdca_stage: Optional[str] = Field(None, pattern="^(Plan|Do|Check|Act)$")
    execution_progress: Optional[int] = Field(None, ge=0, le=100)
    status: Optional[str] = None


@router.patch("/improvements/{plan_id}/quick")
def quick_update_improvement(
    plan_id: int,
    payload: ImprovementQuickUpdate,
    user: User = Depends(require_permissions("manage_improvements")),
    db: Session = Depends(get_db),
):
    """تحديث سريع لمرحلة PDCA ونسبة الإنجاز مباشرة من شريط التمرير في البطاقة."""
    plan = db.query(ImprovementPlan).filter(ImprovementPlan.id == plan_id).first()
    if not plan:
        raise HTTPException(status_code=404, detail="خطة التحسين غير موجودة.")
    resolve_institution_scope(user, plan.institution_id)
    if payload.pdca_stage is not None:
        plan.pdca_stage = payload.pdca_stage
    if payload.execution_progress is not None:
        plan.execution_progress = payload.execution_progress
        if payload.execution_progress >= 100 and payload.status is None:
            plan.status = "مكتملة"
        elif payload.execution_progress > 0 and plan.status == "مخططة" and payload.status is None:
            plan.status = "قيد التنفيذ"
    if payload.status is not None:
        plan.status = payload.status
    plan.is_demo = False
    db.commit()
    log_activity(db, user, "تحديث سريع لخطة PDCA", "ImprovementPlan", plan.id, f"{plan.pdca_stage} - {plan.execution_progress}%", plan.institution_id)
    return {"ok": True, "pdca_stage": plan.pdca_stage, "execution_progress": plan.execution_progress, "status": plan.status}


@router.delete("/improvements/{plan_id}")
def delete_improvement(
    plan_id: int,
    user: User = Depends(require_permissions("manage_improvements")),
    db: Session = Depends(get_db),
):
    plan = db.query(ImprovementPlan).filter(ImprovementPlan.id == plan_id).first()
    if not plan:
        raise HTTPException(status_code=404, detail="الخطة غير موجودة.")
    resolve_institution_scope(user, plan.institution_id)
    db.delete(plan)
    db.commit()
    log_activity(db, user, "حذف خطة تحسين", "ImprovementPlan", plan_id, plan.title, plan.institution_id)
    return {"ok": True}


# ----------------- 3. نواتج التعلم وخرائط المنهج -----------------

@router.get("/learning-outcomes")
def list_learning_outcomes(
    institution_id: Optional[int] = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    inst_id = _default_inst_id(user, db, institution_id)
    records = db.query(LearningOutcomeRecord).filter(LearningOutcomeRecord.institution_id == inst_id).order_by(LearningOutcomeRecord.id.desc()).all()
    maps = db.query(CurriculumMap).filter(CurriculumMap.institution_id == inst_id).order_by(CurriculumMap.id.desc()).all()
    return {
        "privacy_notice": "تُخزن وتُعرض بيانات التحصيل على مستوى الفصول والمؤشرات التجميعية لحماية خصوصية بيانات الطلاب.",
        "outcomes": [
            {
                "id": r.id,
                "subject_name": r.subject_name,
                "grade_level": r.grade_level,
                "classroom_name": r.classroom_name,
                "term_name": r.term_name,
                "exam_type": r.exam_type,
                "total_students": r.total_students,
                "average_score": r.average_score,
                "pass_rate": r.pass_rate,
                "struggling_students_count": r.struggling_students_count,
                "excellent_students_count": r.excellent_students_count,
                "strengths": r.strengths,
                "weaknesses": r.weaknesses,
                "remedial_or_enrichment_plan": r.remedial_or_enrichment_plan,
                "improvement_follow_up": r.improvement_follow_up,
                "is_demo": r.is_demo,
            }
            for r in records
        ],
        "curriculum_maps": [
            {
                "id": m.id,
                "subject_name": m.subject_name,
                "grade_level": m.grade_level,
                "unit_title": m.unit_title,
                "learning_objectives": m.learning_objectives,
                "target_outcomes": m.target_outcomes,
                "teaching_strategies": m.teaching_strategies,
                "assessment_tools": m.assessment_tools,
                "linked_indicator_code": m.linked_indicator_code,
                "is_demo": m.is_demo,
            }
            for m in maps
        ],
    }


@router.post("/learning-outcomes", status_code=201)
def create_learning_outcome(
    payload: LearningOutcomeCreate,
    user: User = Depends(require_permissions("manage_learning")),
    db: Session = Depends(get_db),
):
    inst_id = _default_inst_id(user, db, payload.institution_id)
    rec = LearningOutcomeRecord(
        institution_id=inst_id,
        subject_name=payload.subject_name,
        grade_level=payload.grade_level,
        classroom_name=payload.classroom_name,
        term_name=payload.term_name,
        exam_type=payload.exam_type,
        total_students=payload.total_students,
        average_score=payload.average_score,
        pass_rate=payload.pass_rate,
        struggling_students_count=payload.struggling_students_count,
        excellent_students_count=payload.excellent_students_count,
        strengths=payload.strengths,
        weaknesses=payload.weaknesses,
        remedial_or_enrichment_plan=payload.remedial_or_enrichment_plan,
        improvement_follow_up=payload.improvement_follow_up,
        is_demo=False,
    )
    db.add(rec)
    db.commit()
    db.refresh(rec)
    log_activity(db, user, "تسجيل نواتج تعلم", "LearningOutcomeRecord", rec.id, f"{rec.subject_name} - {rec.classroom_name}", inst_id)
    return {"ok": True, "id": rec.id}


@router.post("/curriculum-maps", status_code=201)
def create_curriculum_map(
    payload: CurriculumMapCreate,
    user: User = Depends(require_permissions("manage_learning")),
    db: Session = Depends(get_db),
):
    inst_id = _default_inst_id(user, db, payload.institution_id)
    cm = CurriculumMap(
        institution_id=inst_id,
        subject_name=payload.subject_name,
        grade_level=payload.grade_level,
        unit_title=payload.unit_title,
        learning_objectives=payload.learning_objectives,
        target_outcomes=payload.target_outcomes,
        teaching_strategies=payload.teaching_strategies,
        assessment_tools=payload.assessment_tools,
        linked_indicator_code=payload.linked_indicator_code,
        is_demo=False,
    )
    db.add(cm)
    db.commit()
    db.refresh(cm)
    log_activity(db, user, "إضافة خريطة منهج", "CurriculumMap", cm.id, cm.unit_title, inst_id)
    return {"ok": True, "id": cm.id}


# ----------------- 4. أداء المعلمين والزيارات الصفية -----------------

@router.get("/teachers")
def list_teacher_performances(
    institution_id: Optional[int] = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    inst_id = _default_inst_id(user, db, institution_id)
    rows = db.query(TeacherPerformance).filter(TeacherPerformance.institution_id == inst_id).order_by(TeacherPerformance.id.desc()).all()
    items = []
    for t in rows:
        avg = round((
            t.lesson_planning_score + t.lesson_execution_score + t.teaching_strategies_score
            + t.classroom_management_score + t.assessment_score + t.differentiation_score
            + t.student_outcomes_impact_score
        ) / 7.0, 1)
        items.append({
            "id": t.id,
            "teacher_name": t.teacher_name,
            "specialty": t.specialty,
            "professional_license_status": t.professional_license_status,
            "visit_purpose": t.visit_purpose,
            "visit_date": t.visit_date,
            "observer_name": t.observer_name,
            "lesson_planning_score": t.lesson_planning_score,
            "lesson_execution_score": t.lesson_execution_score,
            "teaching_strategies_score": t.teaching_strategies_score,
            "classroom_management_score": t.classroom_management_score,
            "assessment_score": t.assessment_score,
            "differentiation_score": t.differentiation_score,
            "student_outcomes_impact_score": t.student_outcomes_impact_score,
            "overall_average": avg,
            "professional_dev_hours": t.professional_dev_hours,
            "feedback_notes": t.feedback_notes,
            "pd_plan": t.pd_plan,
            "is_demo": t.is_demo,
        })
    return {"items": items}


@router.post("/teachers", status_code=201)
def create_teacher_performance(
    payload: TeacherPerformanceCreate,
    user: User = Depends(require_permissions("manage_teachers")),
    db: Session = Depends(get_db),
):
    inst_id = _default_inst_id(user, db, payload.institution_id)
    tp = TeacherPerformance(
        institution_id=inst_id,
        teacher_name=payload.teacher_name,
        specialty=payload.specialty,
        professional_license_status=payload.professional_license_status,
        visit_purpose=payload.visit_purpose,
        visit_date=payload.visit_date or datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        observer_name=payload.observer_name or user.full_name,
        lesson_planning_score=payload.lesson_planning_score,
        lesson_execution_score=payload.lesson_execution_score,
        teaching_strategies_score=payload.teaching_strategies_score,
        classroom_management_score=payload.classroom_management_score,
        assessment_score=payload.assessment_score,
        differentiation_score=payload.differentiation_score,
        student_outcomes_impact_score=payload.student_outcomes_impact_score,
        professional_dev_hours=payload.professional_dev_hours,
        feedback_notes=payload.feedback_notes,
        pd_plan=payload.pd_plan,
        is_demo=False,
    )
    db.add(tp)
    db.commit()
    db.refresh(tp)
    log_activity(db, user, "توثيق زيارة صفية", "TeacherPerformance", tp.id, tp.teacher_name, inst_id)
    return {"ok": True, "id": tp.id}


# ----------------- 5. المراجعة الداخلية والخارجية وقوائم التحقق -----------------

@router.get("/audits")
def list_audits(
    institution_id: Optional[int] = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    inst_id = _default_inst_id(user, db, institution_id)
    sessions = db.query(AuditSession).filter(AuditSession.institution_id == inst_id).order_by(AuditSession.id.desc()).all()
    items = []
    for s in sessions:
        checklist = []
        for c in s.items:
            ind = db.query(Indicator).filter(Indicator.id == c.indicator_id).first()
            checklist.append({
                "id": c.id,
                "indicator_id": c.indicator_id,
                "indicator_code": ind.code if ind else "",
                "indicator_text": ind.text if ind else "",
                "checklist_passed": c.checklist_passed,
                "evidence_sufficiency": c.evidence_sufficiency,
                "auditor_notes": c.auditor_notes,
                "strengths_found": c.strengths_found,
                "improvement_opportunities": c.improvement_opportunities,
                "corrective_action": c.corrective_action,
                "corrective_status": c.corrective_status,
            })
        items.append({
            "id": s.id,
            "audit_type": s.audit_type,
            "title": s.title,
            "lead_auditor": s.lead_auditor,
            "audit_date": s.audit_date,
            "status": s.status,
            "overall_summary": s.overall_summary,
            "is_demo": s.is_demo,
            "checklist": checklist,
        })
    return {"items": items}


@router.post("/audits", status_code=201)
def create_audit_session(
    payload: AuditSessionCreate,
    user: User = Depends(require_permissions("conduct_internal_audit", "conduct_external_audit")),
    db: Session = Depends(get_db),
):
    if payload.audit_type == "external_simulation" and user.role not in {ROLE_SUPER_ADMIN, ROLE_EXTERNAL_AUDITOR, "quality_coordinator", "institution_director"}:
        raise HTTPException(status_code=403, detail="غير مصرح بإنشاء مراجعة خارجية بهذا الدور.")

    inst_id = _default_inst_id(user, db, payload.institution_id)
    inst = db.query(Institution).filter(Institution.id == inst_id).first()
    session_obj = AuditSession(
        institution_id=inst_id,
        audit_type=payload.audit_type,
        title=payload.title.strip(),
        lead_auditor=payload.lead_auditor.strip() or user.full_name,
        audit_date=payload.audit_date,
        status="جارية",
        overall_summary=payload.overall_summary,
        is_demo=False,
    )
    db.add(session_obj)
    db.flush()

    # إنشاء قائمة تحقق تلقائية لمؤشرات إطار المؤسسة
    indicators = (
        db.query(Indicator)
        .join(Standard)
        .join(Domain)
        .filter(Domain.framework_id == inst.framework_id)
        .all()
    )
    for ind in indicators:
        db.add(AuditChecklistItem(
            session_id=session_obj.id,
            indicator_id=ind.id,
            checklist_passed=False,
            evidence_sufficiency="غير كافية",
            corrective_status="مفتوح",
        ))
    db.commit()
    db.refresh(session_obj)
    log_activity(db, user, "فتح جلسة مراجعة", "AuditSession", session_obj.id, session_obj.title, inst_id)
    return {"ok": True, "id": session_obj.id, "checklist_items": len(indicators)}


@router.put("/audits/checklist/{item_id}")
def update_audit_checklist_item(
    item_id: int,
    payload: AuditChecklistUpdate,
    user: User = Depends(require_permissions("conduct_internal_audit", "conduct_external_audit")),
    db: Session = Depends(get_db),
):
    item = db.query(AuditChecklistItem).filter(AuditChecklistItem.id == item_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="بند قائمة التحقق غير موجود.")
    resolve_institution_scope(user, item.session.institution_id)
    item.checklist_passed = payload.checklist_passed
    item.evidence_sufficiency = payload.evidence_sufficiency
    item.auditor_notes = payload.auditor_notes
    item.strengths_found = payload.strengths_found
    item.improvement_opportunities = payload.improvement_opportunities
    item.corrective_action = payload.corrective_action
    item.corrective_status = payload.corrective_status
    db.commit()
    log_activity(db, user, "تحديث بند مراجعة", "AuditChecklistItem", item.id, f"كفاية الشاهد: {item.evidence_sufficiency}", item.session.institution_id)
    return {"ok": True}
