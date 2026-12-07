"""مسارات لوحة التحكم والمؤسسات والاشتراكات والمعايير والتقويم الذاتي."""
from __future__ import annotations

import base64
import json
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import (
    AccreditationFramework,
    Domain,
    Evidence,
    ImprovementPlan,
    Indicator,
    Institution,
    InstitutionSubscription,
    InstitutionWorkflowState,
    Notification,
    PerformanceLevel,
    SelfEvaluation,
    Standard,
    SubscriptionPlan,
    User,
)
from app.parsers import parse_official_framework_payload
from app.security import (
    ROLE_DOMAIN_LEAD,
    ROLE_SUPER_ADMIN,
    get_current_user,
    log_activity,
    require_permissions,
    resolve_institution_scope,
)

router = APIRouter(prefix="/api", tags=["Core Operations"])


class InstitutionCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=200)
    code: str = Field(..., min_length=2, max_length=50)
    country_code: str = Field(..., pattern="^(SA|EG)$")
    framework_id: int
    institution_type: str
    stage: str
    education_admin: str = ""
    city: str = ""
    students_count: int = 0
    teachers_count: int = 0
    classrooms_count: int = 0
    labs_count: int = 0
    plan_id: Optional[int] = None


class FrameworkImportRequest(BaseModel):
    framework_id: int
    file_name: str
    content_base64: str
    source_document: str
    source_version: str


class SelfEvalUpsert(BaseModel):
    institution_id: Optional[int] = None
    indicator_id: int
    cycle_name: str = "الدورة الحالية 1447هـ / 2026م"
    achievement_score: float = Field(..., ge=0.0, le=100.0)
    achievement_status: str = "متحقق جزئياً"
    available_evidence: str = ""
    missing_evidence: str = ""
    strengths: str = ""
    weaknesses: str = ""
    challenges: str = ""
    improvement_suggestions: str = ""
    responsible_person: str = ""
    evaluation_date: str = ""


class SubscriptionAssignRequest(BaseModel):
    plan_id: int
    billing_cycle: str = Field("trial", pattern="^(trial|monthly|annual)$")
    status: str = Field("trialing", pattern="^(trialing|active|suspended|expired)$")


class SchoolTypeSwitchRequest(BaseModel):
    institution_type: str = Field(..., pattern="^(حكومية|أهلية|عالمية)$")


class WorkflowUpdateRequest(BaseModel):
    institution_id: Optional[int] = None
    students_count: Optional[int] = Field(None, ge=0)
    teachers_count: Optional[int] = Field(None, ge=0)
    families_count: Optional[int] = Field(None, ge=0)
    independence_status: Optional[str] = Field(None, pattern="^(independent|shared_base|annex_1|annex_2)$")
    stages_checklist: Optional[dict[str, bool]] = None


@router.get("/dashboard")
def get_dashboard(
    institution_id: Optional[int] = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """لوحة التحكم الرئيسية ومؤشر جاهزية المؤسسة للاعتماد."""
    scoped_inst_id = resolve_institution_scope(user, institution_id)
    if scoped_inst_id is None:
        first_inst = db.query(Institution).order_by(Institution.id).first()
        scoped_inst_id = first_inst.id if first_inst else None

    total_institutions = db.query(Institution).count() if user.role == ROLE_SUPER_ADMIN else 1
    if not scoped_inst_id:
        return {"institutions_count": 0, "selected_institution": None}

    inst = db.query(Institution).filter(Institution.id == scoped_inst_id).first()
    if not inst:
        raise HTTPException(status_code=404, detail="المؤسسة غير موجودة.")

    fw = inst.framework
    domains = db.query(Domain).filter(Domain.framework_id == fw.id).order_by(Domain.sort_order).all()
    all_indicators = (
        db.query(Indicator)
        .join(Standard)
        .join(Domain)
        .filter(Domain.framework_id == fw.id)
        .all()
    )
    evals = db.query(SelfEvaluation).filter(SelfEvaluation.institution_id == inst.id).all()
    eval_map = {e.indicator_id: e for e in evals}

    evidences = db.query(Evidence).filter(Evidence.institution_id == inst.id).all()
    plans = db.query(ImprovementPlan).filter(ImprovementPlan.institution_id == inst.id).all()
    notifications = db.query(Notification).filter(
        (Notification.institution_id == inst.id) | (Notification.institution_id == None)  # noqa: E711
    ).order_by(Notification.id.desc()).limit(10).all()

    applicable_indicators = [
        i for i in all_indicators
        if not (inst.institution_type == "حكومية" and i.applies_to_school_types == "الأهلية والعالمية فقط")
    ]
    evaluated_count = sum(1 for i in applicable_indicators if i.id in eval_map)
    readiness_index = (
        round(sum(eval_map[i.id].achievement_score for i in applicable_indicators if i.id in eval_map) / evaluated_count, 1)
        if evaluated_count > 0 else 0.0
    )

    levels = db.query(PerformanceLevel).filter(PerformanceLevel.framework_id == fw.id).all()
    current_level = "غير مصنف"
    current_level_color = "#64748B"
    for lv in levels:
        if lv.min_percent <= readiness_index <= lv.max_percent:
            current_level = lv.name
            current_level_color = lv.color_hex
            break

    domain_stats = []
    for d in domains:
        d_inds = [i for s in d.standards for i in s.indicators if i in applicable_indicators]
        d_evals = [eval_map[i.id].achievement_score for i in d_inds if i.id in eval_map]
        d_avg = round(sum(d_evals) / len(d_evals), 1) if d_evals else 0.0
        domain_stats.append({
            "domain_id": d.id,
            "code": d.code,
            "name": d.name,
            "indicators_total": len(d_inds),
            "indicators_evaluated": len(d_evals),
            "average_score": d_avg,
        })

    # تصنيف الشواهد التي تحتاج استكمالاً + المهام المكتملة والمتأخرة
    evidence_needing_completion = sum(1 for ev in evidences if ev.status == "يحتاج استكمال")
    missing_evidence_indicators = sum(
        1 for i in applicable_indicators
        if (i.id in eval_map and eval_map[i.id].missing_evidence.strip()) or (i.id not in eval_map)
    )
    completed_plans = sum(1 for p in plans if p.status == "مكتملة")
    overdue_plans = sum(1 for p in plans if p.status == "متأخرة")
    active_plans = sum(1 for p in plans if p.status in {"قيد التنفيذ", "مخططة"})

    # توزيع مستويات المؤشرات والمؤشرات الحرجة (<75%)
    dist = {"التميز (≥90%)": 0, "التقدم (75-89%)": 0, "الانطالق (50-74%)": 0, "التهيئة (<50%)": 0, "غير مقيم": 0}
    critical_indicators = []
    for i in applicable_indicators:
        if i.id not in eval_map:
            dist["غير مقيم"] += 1
        else:
            ev_obj = eval_map[i.id]
            sc = ev_obj.achievement_score
            if sc >= 90:
                dist["التميز (≥90%)"] += 1
            elif sc >= 75:
                dist["التقدم (75-89%)"] += 1
            elif sc >= 50:
                dist["الانطالق (50-74%)"] += 1
                critical_indicators.append({
                    "indicator_id": i.id,
                    "indicator_code": i.code,
                    "indicator_text": i.text,
                    "domain_name": i.standard.domain.name,
                    "standard_name": i.standard.name,
                    "score": sc,
                    "level_name": "الانطالق",
                    "missing_evidence": ev_obj.missing_evidence,
                })
            else:
                dist["التهيئة (<50%)"] += 1
                critical_indicators.append({
                    "indicator_id": i.id,
                    "indicator_code": i.code,
                    "indicator_text": i.text,
                    "domain_name": i.standard.domain.name,
                    "standard_name": i.standard.name,
                    "score": sc,
                    "level_name": "التهيئة",
                    "missing_evidence": ev_obj.missing_evidence,
                })
    critical_indicators.sort(key=lambda x: x["score"])

    return {
        "institutions_count": total_institutions,
        "selected_institution": {
            "id": inst.id,
            "name": inst.name,
            "country_code": inst.country_code,
            "institution_type": inst.institution_type,
            "stage": inst.stage,
            "is_demo": inst.is_demo,
            "framework_title": fw.title,
            "authority_name": fw.authority_name,
            "is_official_loaded": fw.is_official_loaded,
        },
        "kpis": {
            "readiness_index": readiness_index,
            "gap_to_excellence": round(max(0.0, 90.0 - readiness_index), 1),
            "performance_level": current_level,
            "performance_level_color": current_level_color,
            "evaluated_indicators": evaluated_count,
            "total_indicators": len(applicable_indicators),
            "completion_percent": round((evaluated_count / len(applicable_indicators)) * 100, 1) if applicable_indicators else 0.0,
            "evidences_count": len(evidences),
            "evidences_needing_completion": evidence_needing_completion,
            "missing_evidence_indicators": missing_evidence_indicators,
            "plans_active": active_plans,
            "plans_completed": completed_plans,
            "plans_overdue": overdue_plans,
            "notifications_unread": sum(1 for n in notifications if not n.is_read),
            "critical_count": len(critical_indicators),
        },
        "domain_stats": domain_stats,
        "indicator_distribution": dist,
        "critical_indicators": critical_indicators,
        "notifications": [
            {
                "id": n.id,
                "severity": n.severity,
                "title": n.title,
                "message": n.message,
                "is_read": n.is_read,
            }
            for n in notifications
        ],
    }


@router.get("/institutions")
def list_institutions(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    q = db.query(Institution)
    if user.role != ROLE_SUPER_ADMIN:
        q = q.filter(Institution.id == user.institution_id)
    items = []
    for inst in q.order_by(Institution.id).all():
        sub = inst.subscription
        items.append({
            "id": inst.id,
            "name": inst.name,
            "code": inst.code,
            "country_code": inst.country_code,
            "framework_id": inst.framework_id,
            "framework_title": inst.framework.title if inst.framework else "",
            "authority_name": inst.framework.authority_name if inst.framework else "",
            "institution_type": inst.institution_type,
            "stage": inst.stage,
            "education_admin": inst.education_admin,
            "city": inst.city,
            "students_count": inst.students_count,
            "teachers_count": inst.teachers_count,
            "classrooms_count": inst.classrooms_count,
            "labs_count": inst.labs_count,
            "is_demo": inst.is_demo,
            "subscription_plan": sub.plan.name if sub and sub.plan else "بدون باقة",
            "subscription_status": sub.status if sub else "none",
        })
    return {"items": items}


@router.post("/institutions", status_code=201)
def create_institution(
    payload: InstitutionCreate,
    user: User = Depends(require_permissions("manage_institutions", "manage_platform")),
    db: Session = Depends(get_db),
):
    fw = db.query(AccreditationFramework).filter(AccreditationFramework.id == payload.framework_id).first()
    if not fw:
        raise HTTPException(status_code=404, detail="الإطار المحدد غير موجود.")
    if fw.country_code != payload.country_code:
        raise HTTPException(
            status_code=400,
            detail="ممنوع دمج الأطر: يجب أن يطابق رمز دولة المؤسسة (SA/EG) دولة إطار الاعتماد المختار.",
        )
    if db.query(Institution).filter(Institution.code == payload.code.strip()).first():
        raise HTTPException(status_code=409, detail="رمز المؤسسة مسجل مسبقاً.")

    inst = Institution(
        name=payload.name.strip(),
        code=payload.code.strip(),
        country_code=payload.country_code,
        framework_id=payload.framework_id,
        institution_type=payload.institution_type.strip(),
        stage=payload.stage.strip(),
        education_admin=payload.education_admin.strip(),
        city=payload.city.strip(),
        students_count=payload.students_count,
        teachers_count=payload.teachers_count,
        classrooms_count=payload.classrooms_count,
        labs_count=payload.labs_count,
        is_demo=False,
    )
    db.add(inst)
    db.flush()

    plan = (
        db.query(SubscriptionPlan).filter(SubscriptionPlan.id == payload.plan_id).first()
        if payload.plan_id
        else db.query(SubscriptionPlan).filter(SubscriptionPlan.code == "INST-PRO").first()
    )
    if plan:
        now = datetime.now(timezone.utc)
        db.add(InstitutionSubscription(
            institution_id=inst.id,
            plan_id=plan.id,
            billing_cycle="trial",
            status="trialing",
            started_at=now,
            expires_at=now + timedelta(days=plan.trial_days),
        ))

    db.add(InstitutionWorkflowState(institution_id=inst.id))
    db.commit()
    db.refresh(inst)
    log_activity(db, user, "إنشاء مؤسسة", "Institution", inst.id, f"تسجيل {inst.name} ضمن إطار {fw.code}", inst.id)
    return {"id": inst.id, "name": inst.name, "country_code": inst.country_code}


@router.patch("/institutions/{institution_id}/school-type")
def switch_school_type(
    institution_id: int,
    payload: SchoolTypeSwitchRequest,
    user: User = Depends(require_permissions("manage_institutions", "edit_evaluations", "manage_platform")),
    db: Session = Depends(get_db),
):
    """تبديل تصنيف المدرسة بين (حكومية: 49 مؤشراً) و(أهلية/عالمية: 52 مؤشراً)."""
    scoped_id = resolve_institution_scope(user, institution_id)
    inst = db.query(Institution).filter(Institution.id == scoped_id).first()
    if not inst:
        raise HTTPException(status_code=404, detail="المؤسسة غير موجودة.")
    inst.institution_type = payload.institution_type
    db.commit()
    total_inds = 49 if inst.institution_type == "حكومية" else 52
    log_activity(db, user, "تبديل تصنيف المدرسة", "Institution", inst.id, f"{inst.institution_type} ({total_inds} مؤشراً)", inst.id)
    return {"ok": True, "institution_type": inst.institution_type, "total_indicators": total_inds}


def _compute_etec_samples(students: int, teachers: int, families: int, independence: str) -> dict:
    st_rate = 0.50 if students < 100 else (0.40 if students <= 300 else 0.30)
    tc_rate = 0.70 if teachers < 100 else (0.60 if teachers <= 300 else 0.50)
    fm_rate = 0.25 if families < 100 else (0.15 if families <= 300 else 0.10)
    import math
    table2 = {
        "independent": {"label": "مستقلة", "total": 17, "math": 3, "science": 3, "arabic": 3, "islamic": 3, "elective": 3, "english": 2},
        "shared_base": {"label": "مشترك أساس", "total": 17, "math": 3, "science": 3, "arabic": 3, "islamic": 3, "elective": 3, "english": 2},
        "annex_1": {"label": "ملحقة 1", "total": 14, "math": 3, "science": 2, "arabic": 3, "islamic": 2, "elective": 2, "english": 2},
        "annex_2": {"label": "ملحقة 2", "total": 14, "math": 3, "science": 2, "arabic": 3, "islamic": 2, "elective": 2, "english": 2},
    }
    return {
        "survey_samples": [
            {"tool": "استبانة المتعلم", "total": students, "rate_percent": int(st_rate * 100), "min_sample": math.ceil(students * st_rate)},
            {"tool": "استبانة المعلم", "total": teachers, "rate_percent": int(tc_rate * 100), "min_sample": math.ceil(teachers * tc_rate)},
            {"tool": "استبانة الأسرة", "total": families, "rate_percent": int(fm_rate * 100), "min_sample": math.ceil(families * fm_rate)},
        ],
        "observation_samples": table2.get(independence, table2["independent"]),
    }


@router.get("/tools/workflow")
def get_workflow_tools(
    institution_id: Optional[int] = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """جلب إعدادات حاسبة العينات الرسمية وقائمة مراحل التقويم الذاتي الثلاث."""
    scoped_id = resolve_institution_scope(user, institution_id)
    if scoped_id is None:
        first_inst = db.query(Institution).order_by(Institution.id).first()
        scoped_id = first_inst.id if first_inst else None
    if not scoped_id:
        raise HTTPException(status_code=404, detail="لا توجد مؤسسة مسجلة.")
    inst = db.query(Institution).filter(Institution.id == scoped_id).first()
    if not inst:
        raise HTTPException(status_code=404, detail="المؤسسة غير موجودة.")
    wf = inst.workflow_state
    if not wf:
        wf = InstitutionWorkflowState(institution_id=inst.id)
        db.add(wf)
        db.commit()
        db.refresh(wf)
    checklist = json.loads(wf.stages_checklist_json or "{}")
    return {
        "institution_id": inst.id,
        "students_count": inst.students_count,
        "teachers_count": inst.teachers_count,
        "families_count": wf.families_count,
        "independence_status": wf.independence_status,
        "stages_checklist": checklist,
        "samples": _compute_etec_samples(inst.students_count, inst.teachers_count, wf.families_count, wf.independence_status),
    }


@router.put("/tools/workflow")
def update_workflow_tools(
    payload: WorkflowUpdateRequest,
    user: User = Depends(require_permissions("edit_evaluations", "manage_institutions", "manage_platform")),
    db: Session = Depends(get_db),
):
    """حفظ أعداد المدرسة وحالة الاستقلال وقائمة مراحل التقويم الذاتي الثلاث في قاعدة البيانات."""
    scoped_id = resolve_institution_scope(user, payload.institution_id)
    if scoped_id is None:
        first_inst = db.query(Institution).order_by(Institution.id).first()
        scoped_id = first_inst.id if first_inst else None
    inst = db.query(Institution).filter(Institution.id == scoped_id).first()
    if not inst:
        raise HTTPException(status_code=404, detail="المؤسسة غير موجودة.")
    wf = inst.workflow_state
    if not wf:
        wf = InstitutionWorkflowState(institution_id=inst.id)
        db.add(wf)
    if payload.students_count is not None:
        inst.students_count = payload.students_count
    if payload.teachers_count is not None:
        inst.teachers_count = payload.teachers_count
    if payload.families_count is not None:
        wf.families_count = payload.families_count
    if payload.independence_status is not None:
        wf.independence_status = payload.independence_status
    if payload.stages_checklist is not None:
        wf.stages_checklist_json = json.dumps(payload.stages_checklist)
    db.commit()
    db.refresh(wf)
    log_activity(db, user, "تحديث أدوات التقويم ومراحل التنفيذ", "InstitutionWorkflowState", inst.id, f"استقلال: {wf.independence_status}", inst.id)
    return {
        "ok": True,
        "students_count": inst.students_count,
        "teachers_count": inst.teachers_count,
        "families_count": wf.families_count,
        "independence_status": wf.independence_status,
        "stages_checklist": json.loads(wf.stages_checklist_json or "{}"),
        "samples": _compute_etec_samples(inst.students_count, inst.teachers_count, wf.families_count, wf.independence_status),
    }


@router.get("/subscriptions")
def list_subscriptions(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    plans = db.query(SubscriptionPlan).order_by(SubscriptionPlan.id).all()
    q = db.query(InstitutionSubscription).join(Institution)
    if user.role != ROLE_SUPER_ADMIN:
        q = q.filter(InstitutionSubscription.institution_id == user.institution_id)
    subs = []
    for s in q.all():
        used_users = db.query(User).filter(User.institution_id == s.institution_id, User.is_active == True).count()  # noqa: E712
        used_bytes = sum(ev.file_size_bytes for ev in db.query(Evidence).filter(Evidence.institution_id == s.institution_id).all())
        subs.append({
            "institution_id": s.institution_id,
            "institution_name": s.institution.name,
            "plan_id": s.plan_id,
            "plan_name": s.plan.name,
            "tier_type": s.plan.tier_type,
            "billing_cycle": s.billing_cycle,
            "status": s.status,
            "used_users": used_users,
            "max_users": s.plan.max_users,
            "used_storage_mb": round(used_bytes / (1024 * 1024), 2),
            "max_storage_mb": s.plan.max_storage_mb,
            "expires_at": s.expires_at.strftime("%Y-%m-%d") if s.expires_at else None,
            "payment_gateway_status": s.payment_gateway_status,
        })
    return {
        "plans": [
            {
                "id": p.id,
                "code": p.code,
                "name": p.name,
                "tier_type": p.tier_type,
                "monthly_price_sar": p.monthly_price_sar,
                "annual_price_sar": p.annual_price_sar,
                "max_users": p.max_users,
                "max_storage_mb": p.max_storage_mb,
                "max_institutions": p.max_institutions,
                "trial_days": p.trial_days,
                "features": json.loads(p.features_json or "[]"),
            }
            for p in plans
        ],
        "subscriptions": subs,
    }


@router.put("/subscriptions/{institution_id}")
def assign_subscription(
    institution_id: int,
    payload: SubscriptionAssignRequest,
    user: User = Depends(require_permissions("manage_subscriptions", "manage_platform")),
    db: Session = Depends(get_db),
):
    plan = db.query(SubscriptionPlan).filter(SubscriptionPlan.id == payload.plan_id).first()
    if not plan:
        raise HTTPException(status_code=404, detail="الباقة غير موجودة.")
    sub = db.query(InstitutionSubscription).filter(InstitutionSubscription.institution_id == institution_id).first()
    if not sub:
        raise HTTPException(status_code=404, detail="اشتراك المؤسسة غير موجود.")
    sub.plan_id = plan.id
    sub.billing_cycle = payload.billing_cycle
    sub.status = payload.status
    days = plan.trial_days if payload.billing_cycle == "trial" else (30 if payload.billing_cycle == "monthly" else 365)
    sub.expires_at = datetime.now(timezone.utc) + timedelta(days=days)
    db.commit()
    log_activity(db, user, "تحديث باقة اشتراك", "InstitutionSubscription", institution_id, f"الباقة: {plan.name} / {payload.billing_cycle}", institution_id)
    return {"ok": True, "plan_name": plan.name, "status": sub.status}


@router.get("/frameworks")
def list_frameworks(country_code: Optional[str] = None, db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    q = db.query(AccreditationFramework)
    if country_code:
        q = q.filter(AccreditationFramework.country_code == country_code)
    items = []
    for fw in q.order_by(AccreditationFramework.id).all():
        d_count = db.query(Domain).filter(Domain.framework_id == fw.id).count()
        s_count = db.query(Standard).join(Domain).filter(Domain.framework_id == fw.id).count()
        i_count = db.query(Indicator).join(Standard).join(Domain).filter(Domain.framework_id == fw.id).count()
        items.append({
            "id": fw.id,
            "code": fw.code,
            "country_code": fw.country_code,
            "country_name": fw.country_name,
            "authority_name": fw.authority_name,
            "title": fw.title,
            "version": fw.version,
            "source_document": fw.source_document,
            "is_official_loaded": fw.is_official_loaded,
            "notes": fw.notes,
            "domains_count": d_count,
            "standards_count": s_count,
            "indicators_count": i_count,
            "performance_levels": [
                {
                    "name": lv.name,
                    "min_percent": lv.min_percent,
                    "max_percent": lv.max_percent,
                    "description": lv.description,
                    "color_hex": lv.color_hex,
                    "source_page": lv.source_page,
                }
                for lv in fw.performance_levels
            ],
        })
    return {"items": items}


@router.get("/frameworks/{framework_id}/tree")
def get_framework_tree(
    framework_id: int,
    search: Optional[str] = None,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    fw = db.query(AccreditationFramework).filter(AccreditationFramework.id == framework_id).first()
    if not fw:
        raise HTTPException(status_code=404, detail="الإطار غير موجود.")
    domains = db.query(Domain).filter(Domain.framework_id == fw.id).order_by(Domain.sort_order).all()
    q_text = (search or "").strip().lower()
    tree = []
    for d in domains:
        stds = []
        for s in sorted(d.standards, key=lambda x: x.sort_order):
            inds = []
            for ind in s.indicators:
                if q_text and q_text not in f"{ind.code} {ind.text} {s.name} {d.name}".lower():
                    continue
                inds.append({
                    "id": ind.id,
                    "code": ind.code,
                    "text": ind.text,
                    "practices": ind.practices,
                    "verification_requirements": ind.verification_requirements,
                    "suggested_evidence": ind.suggested_evidence,
                    "measurement_tools": ind.measurement_tools,
                    "applies_to_school_types": ind.applies_to_school_types,
                    "official_weight": ind.official_weight,
                    "source_document": ind.source_document,
                    "source_version": ind.source_version,
                    "source_page": ind.source_page,
                })
            if inds or not q_text:
                stds.append({
                    "id": s.id,
                    "code": s.code,
                    "name": s.name,
                    "source_page": s.source_page,
                    "indicators": inds,
                })
        if stds or not q_text:
            tree.append({
                "id": d.id,
                "code": d.code,
                "name": d.name,
                "description": d.description,
                "source_page": d.source_page,
                "standards": stds,
            })
    return {
        "framework": {
            "id": fw.id,
            "code": fw.code,
            "country_code": fw.country_code,
            "country_name": fw.country_name,
            "authority_name": fw.authority_name,
            "title": fw.title,
            "version": fw.version,
            "source_document": fw.source_document,
            "is_official_loaded": fw.is_official_loaded,
            "notes": fw.notes,
        },
        "domains": tree,
    }


@router.post("/frameworks/import")
def import_official_framework(
    payload: FrameworkImportRequest,
    user: User = Depends(require_permissions("import_frameworks", "manage_platform")),
    db: Session = Depends(get_db),
):
    """استيراد المعايير والمؤشرات من دليل رسمي يرفعه المستخدم (JSON/CSV/TXT/PDF) مع حفظ المصدر والصفحة والإصدار."""
    fw = db.query(AccreditationFramework).filter(AccreditationFramework.id == payload.framework_id).first()
    if not fw:
        raise HTTPException(status_code=404, detail="الإطار المستهدف غير موجود.")
    try:
        raw = base64.b64decode(payload.content_base64)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="صيغة الملف المرفوع غير صالحة.") from exc

    parsed_rows = parse_official_framework_payload(
        payload.file_name, raw, payload.source_document.strip(), payload.source_version.strip()
    )
    if not parsed_rows:
        raise HTTPException(
            status_code=400,
            detail="لم يُعثر على مؤشرات منظمة في الملف. يُنصح باستخدام صيغة JSON أو CSV أو نص منظم يحتوي رمز المؤشر ونصه.",
        )

    domain_cache: dict[str, Domain] = {
        d.code: d for d in db.query(Domain).filter(Domain.framework_id == fw.id).all()
    }
    std_cache: dict[str, Standard] = {
        s.code: s for s in db.query(Standard).join(Domain).filter(Domain.framework_id == fw.id).all()
    }
    added_count = 0
    for r in parsed_rows:
        d_obj = domain_cache.get(r["domain_code"])
        if not d_obj:
            d_obj = Domain(
                framework_id=fw.id,
                code=r["domain_code"],
                name=r["domain_name"],
                sort_order=len(domain_cache) + 1,
                source_document=r["source_document"],
                source_version=r["source_version"],
                source_page=r.get("source_page"),
            )
            db.add(d_obj)
            db.flush()
            domain_cache[d_obj.code] = d_obj

        s_obj = std_cache.get(r["standard_code"])
        if not s_obj:
            s_obj = Standard(
                domain_id=d_obj.id,
                code=r["standard_code"],
                name=r["standard_name"],
                sort_order=len(std_cache) + 1,
                source_document=r["source_document"],
                source_version=r["source_version"],
                source_page=r.get("source_page"),
            )
            db.add(s_obj)
            db.flush()
            std_cache[s_obj.code] = s_obj

        exists = db.query(Indicator).filter(Indicator.standard_id == s_obj.id, Indicator.code == r["indicator_code"]).first()
        if not exists:
            db.add(Indicator(
                standard_id=s_obj.id,
                code=r["indicator_code"],
                text=r["indicator_text"],
                practices=r["practices"],
                verification_requirements=r["verification_requirements"],
                measurement_tools=r["measurement_tools"],
                applies_to_school_types=r["applies_to_school_types"],
                source_document=r["source_document"],
                source_version=r["source_version"],
                source_page=r.get("source_page"),
            ))
            added_count += 1

    fw.source_document = payload.source_document.strip()
    fw.version = payload.source_version.strip()
    fw.is_official_loaded = True
    db.commit()
    log_activity(db, user, "استيراد دليل رسمي", "AccreditationFramework", fw.id, f"استيراد {added_count} مؤشر من {payload.file_name}")
    return {"ok": True, "imported_indicators": added_count, "framework_code": fw.code}


@router.get("/evaluations")
def list_self_evaluations(
    institution_id: Optional[int] = None,
    domain_id: Optional[int] = None,
    search: Optional[str] = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    scoped_inst_id = resolve_institution_scope(user, institution_id)
    if scoped_inst_id is None:
        first_inst = db.query(Institution).order_by(Institution.id).first()
        scoped_inst_id = first_inst.id if first_inst else None
    if not scoped_inst_id:
        return {"items": [], "gaps_summary": {}}

    inst = db.query(Institution).filter(Institution.id == scoped_inst_id).first()
    if not inst:
        raise HTTPException(status_code=404, detail="المؤسسة غير موجودة.")

    q = (
        db.query(Indicator)
        .join(Standard)
        .join(Domain)
        .filter(Domain.framework_id == inst.framework_id)
    )
    if domain_id:
        q = q.filter(Domain.id == domain_id)
    elif user.role == ROLE_DOMAIN_LEAD and user.assigned_domain_id:
        q = q.filter(Domain.id == user.assigned_domain_id)

    indicators = [
        i for i in q.all()
        if not (inst.institution_type == "حكومية" and i.applies_to_school_types == "الأهلية والعالمية فقط")
    ]
    evals = {e.indicator_id: e for e in db.query(SelfEvaluation).filter(SelfEvaluation.institution_id == inst.id).all()}
    ev_counts: dict[int, int] = {}
    for ev in db.query(Evidence).filter(Evidence.institution_id == inst.id).all():
        if ev.indicator_id:
            ev_counts[ev.indicator_id] = ev_counts.get(ev.indicator_id, 0) + 1

    q_txt = (search or "").strip().lower()
    items = []
    gaps = []
    for ind in indicators:
        if q_txt and q_txt not in f"{ind.code} {ind.text} {ind.standard.name}".lower():
            continue
        se = evals.get(ind.id)
        score = se.achievement_score if se else 0.0
        row = {
            "indicator_id": ind.id,
            "indicator_code": ind.code,
            "indicator_text": ind.text,
            "domain_id": ind.standard.domain_id,
            "domain_name": ind.standard.domain.name,
            "standard_name": ind.standard.name,
            "source_document": ind.source_document,
            "source_page": ind.source_page,
            "applies_to_school_types": ind.applies_to_school_types,
            "evidence_files_count": ev_counts.get(ind.id, 0),
            "evaluation_id": se.id if se else None,
            "cycle_name": se.cycle_name if se else "الدورة الحالية",
            "achievement_score": score,
            "achievement_status": se.achievement_status if se else "غير مقيم",
            "available_evidence": se.available_evidence if se else "",
            "missing_evidence": se.missing_evidence if se else "",
            "strengths": se.strengths if se else "",
            "weaknesses": se.weaknesses if se else "",
            "challenges": se.challenges if se else "",
            "improvement_suggestions": se.improvement_suggestions if se else "",
            "responsible_person": se.responsible_person if se else "",
            "evaluation_date": se.evaluation_date if se else "",
            "is_demo": se.is_demo if se else False,
        }
        items.append(row)
        if not se or score < 75.0:
            gaps.append({
                "indicator_code": ind.code,
                "indicator_text": ind.text,
                "score": score,
                "gap_to_target": round(max(0.0, 90.0 - score), 1),
                "missing_evidence": se.missing_evidence if se else "لم يتم تقييم المؤشر بعد",
            })

    return {
        "institution_id": inst.id,
        "institution_name": inst.name,
        "items": items,
        "gaps_report": {
            "total_items": len(items),
            "gaps_count": len(gaps),
            "top_gaps": sorted(gaps, key=lambda g: g["score"])[:15],
        },
    }


@router.post("/evaluations")
def upsert_self_evaluation(
    payload: SelfEvalUpsert,
    user: User = Depends(require_permissions("edit_evaluations")),
    db: Session = Depends(get_db),
):
    scoped_inst_id = resolve_institution_scope(user, payload.institution_id)
    if scoped_inst_id is None:
        raise HTTPException(status_code=400, detail="يجب تحديد المؤسسة التعليمية.")

    ind = db.query(Indicator).filter(Indicator.id == payload.indicator_id).first()
    if not ind:
        raise HTTPException(status_code=404, detail="المؤشر غير موجود.")

    if user.role == ROLE_DOMAIN_LEAD and user.assigned_domain_id and ind.standard.domain_id != user.assigned_domain_id:
        raise HTTPException(status_code=403, detail="غير مصرح بتقييم مؤشر خارج المجال المسند إليك.")

    se = db.query(SelfEvaluation).filter(
        SelfEvaluation.institution_id == scoped_inst_id,
        SelfEvaluation.indicator_id == payload.indicator_id,
    ).first()

    if not se:
        se = SelfEvaluation(institution_id=scoped_inst_id, indicator_id=payload.indicator_id)
        db.add(se)

    se.cycle_name = payload.cycle_name
    se.achievement_score = payload.achievement_score
    se.achievement_status = payload.achievement_status
    se.available_evidence = payload.available_evidence
    se.missing_evidence = payload.missing_evidence
    se.strengths = payload.strengths
    se.weaknesses = payload.weaknesses
    se.challenges = payload.challenges
    se.improvement_suggestions = payload.improvement_suggestions
    se.responsible_person = payload.responsible_person
    se.evaluation_date = payload.evaluation_date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    se.updated_by_user_id = user.id
    se.is_demo = False

    db.commit()
    db.refresh(se)
    log_activity(db, user, "تحديث تقويم ذاتي", "SelfEvaluation", se.id, f"المؤشر {ind.code}: {se.achievement_score}%", scoped_inst_id)
    return {"ok": True, "evaluation_id": se.id, "achievement_score": se.achievement_score}
