"""نماذج قاعدة البيانات لمنصة جودة واعتماد (SQLAlchemy)."""
from __future__ import annotations

from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import relationship

from app.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class AccreditationFramework(Base):
    """إطار اعتماد مستقل لكل دولة (فصل تام بين السعودية ومصر)."""
    __tablename__ = "accreditation_frameworks"

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String(40), unique=True, nullable=False)  # e.g. SA-ETEC-2026, EG-NAQAAE-PREU
    country_code = Column(String(8), nullable=False, index=True)  # SA or EG
    country_name = Column(String(80), nullable=False)
    authority_name = Column(String(200), nullable=False)
    title = Column(String(250), nullable=False)
    version = Column(String(100), nullable=False)
    source_document = Column(String(250), nullable=False)
    is_official_loaded = Column(Boolean, default=False, nullable=False)
    notes = Column(Text, default="")
    created_at = Column(DateTime(timezone=True), default=utcnow)

    domains = relationship("Domain", back_populates="framework", cascade="all, delete-orphan")
    performance_levels = relationship("PerformanceLevel", back_populates="framework", cascade="all, delete-orphan")


class PerformanceLevel(Base):
    """مستويات الأداء الرسمية المعتمدة داخل الإطار."""
    __tablename__ = "performance_levels"

    id = Column(Integer, primary_key=True, index=True)
    framework_id = Column(Integer, ForeignKey("accreditation_frameworks.id", ondelete="CASCADE"), nullable=False)
    name = Column(String(80), nullable=False)
    min_percent = Column(Float, nullable=False)
    max_percent = Column(Float, nullable=False)
    description = Column(Text, nullable=False)
    color_hex = Column(String(20), default="#0F2A4A")
    source_page = Column(Integer, nullable=True)

    framework = relationship("AccreditationFramework", back_populates="performance_levels")


class SubscriptionPlan(Base):
    """باقات الاشتراك التجاري للمنصة."""
    __tablename__ = "subscription_plans"

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String(40), unique=True, nullable=False)
    name = Column(String(120), nullable=False)
    tier_type = Column(String(40), nullable=False)  # individual, institution, multi_institution
    monthly_price_sar = Column(Float, nullable=False)
    annual_price_sar = Column(Float, nullable=False)
    max_users = Column(Integer, nullable=False)
    max_storage_mb = Column(Integer, nullable=False)
    max_institutions = Column(Integer, default=1, nullable=False)
    trial_days = Column(Integer, default=14, nullable=False)
    features_json = Column(Text, default="[]")
    is_active = Column(Boolean, default=True, nullable=False)


class Institution(Base):
    """المؤسسات التعليمية المسجلة في المنصة."""
    __tablename__ = "institutions"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(200), nullable=False)
    code = Column(String(50), unique=True, nullable=False)
    country_code = Column(String(8), nullable=False, index=True)  # SA or EG
    framework_id = Column(Integer, ForeignKey("accreditation_frameworks.id"), nullable=False)
    institution_type = Column(String(80), nullable=False)  # حكومية / أهلية / عالمية / أزهرية / رياض أطفال
    stage = Column(String(80), nullable=False)  # ابتدائي / متوسط / ثانوي / متعدد المراحل / رياض أطفال
    education_admin = Column(String(150), default="")
    city = Column(String(100), default="")
    students_count = Column(Integer, default=0)
    teachers_count = Column(Integer, default=0)
    classrooms_count = Column(Integer, default=0)
    labs_count = Column(Integer, default=0)
    is_demo = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)

    framework = relationship("AccreditationFramework")
    subscription = relationship("InstitutionSubscription", back_populates="institution", uselist=False, cascade="all, delete-orphan")
    workflow_state = relationship("InstitutionWorkflowState", back_populates="institution", uselist=False, cascade="all, delete-orphan")


class InstitutionWorkflowState(Base):
    """حالة تطبيق مراحل التقويم الذاتي الثلاث وإعدادات حاسبة العينات الرسمية (ص 9-17)."""
    __tablename__ = "institution_workflow_states"

    id = Column(Integer, primary_key=True, index=True)
    institution_id = Column(Integer, ForeignKey("institutions.id", ondelete="CASCADE"), unique=True, nullable=False)
    independence_status = Column(String(30), default="independent", nullable=False)  # independent, shared_base, annex_1, annex_2
    families_count = Column(Integer, default=280, nullable=False)
    stages_checklist_json = Column(Text, default="{}")
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    institution = relationship("Institution", back_populates="workflow_state")


class InstitutionSubscription(Base):
    """اشتراك كل مؤسسة وحدود الاستخدام الفعلية."""
    __tablename__ = "institution_subscriptions"

    id = Column(Integer, primary_key=True, index=True)
    institution_id = Column(Integer, ForeignKey("institutions.id", ondelete="CASCADE"), unique=True, nullable=False)
    plan_id = Column(Integer, ForeignKey("subscription_plans.id"), nullable=False)
    billing_cycle = Column(String(20), default="trial", nullable=False)  # trial, monthly, annual
    status = Column(String(30), default="trialing", nullable=False)  # trialing, active, suspended, expired
    started_at = Column(DateTime(timezone=True), default=utcnow)
    expires_at = Column(DateTime(timezone=True), nullable=True)
    payment_gateway_status = Column(String(80), default="غير مفعّلة (بانتظار إعداد مزود الدفع)")

    institution = relationship("Institution", back_populates="subscription")
    plan = relationship("SubscriptionPlan")


class User(Base):
    """مستخدمو المنصة وفق 9 مستويات صلاحيات."""
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(80), unique=True, nullable=False, index=True)
    full_name = Column(String(150), nullable=False)
    email = Column(String(150), nullable=False)
    password_hash = Column(String(256), nullable=False)
    role = Column(String(40), nullable=False, index=True)
    institution_id = Column(Integer, ForeignKey("institutions.id"), nullable=True)
    assigned_domain_id = Column(Integer, ForeignKey("domains.id"), nullable=True)
    is_active = Column(Boolean, default=True, nullable=False)
    is_demo = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)


class Domain(Base):
    """المجال الرئيسي داخل إطار الاعتماد."""
    __tablename__ = "domains"

    id = Column(Integer, primary_key=True, index=True)
    framework_id = Column(Integer, ForeignKey("accreditation_frameworks.id", ondelete="CASCADE"), nullable=False)
    code = Column(String(30), nullable=False)
    name = Column(String(200), nullable=False)
    description = Column(Text, default="")
    sort_order = Column(Integer, default=1)
    source_document = Column(String(250), nullable=False)
    source_version = Column(String(100), nullable=False)
    source_page = Column(Integer, nullable=True)

    framework = relationship("AccreditationFramework", back_populates="domains")
    standards = relationship("Standard", back_populates="domain", cascade="all, delete-orphan")


class Standard(Base):
    """المعيار داخل المجال."""
    __tablename__ = "standards"

    id = Column(Integer, primary_key=True, index=True)
    domain_id = Column(Integer, ForeignKey("domains.id", ondelete="CASCADE"), nullable=False)
    code = Column(String(30), nullable=False)
    name = Column(String(250), nullable=False)
    description = Column(Text, default="")
    sort_order = Column(Integer, default=1)
    source_document = Column(String(250), nullable=False)
    source_version = Column(String(100), nullable=False)
    source_page = Column(Integer, nullable=True)

    domain = relationship("Domain", back_populates="standards")
    indicators = relationship("Indicator", back_populates="standard", cascade="all, delete-orphan")


class Indicator(Base):
    """المؤشر التفصيلي داخل المعيار مع الممارسات وأدوات القياس والمصدر الرسمي."""
    __tablename__ = "indicators"

    id = Column(Integer, primary_key=True, index=True)
    standard_id = Column(Integer, ForeignKey("standards.id", ondelete="CASCADE"), nullable=False)
    code = Column(String(30), nullable=False, index=True)
    text = Column(Text, nullable=False)
    practices = Column(Text, default="")
    verification_requirements = Column(Text, default="")
    suggested_evidence = Column(Text, default="")
    measurement_tools = Column(Text, default="")
    applies_to_school_types = Column(String(120), default="الكل")  # الكل أو الأهلية والعالمية فقط
    official_weight = Column(Float, nullable=True)  # يترك فارغاً إذا لم ينص الدليل الرسمي على وزن
    source_document = Column(String(250), nullable=False)
    source_version = Column(String(100), nullable=False)
    source_page = Column(Integer, nullable=True)

    standard = relationship("Standard", back_populates="indicators")


class SelfEvaluation(Base):
    """تقييم المؤشر في دورة التقويم الذاتي."""
    __tablename__ = "self_evaluations"

    id = Column(Integer, primary_key=True, index=True)
    institution_id = Column(Integer, ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True)
    indicator_id = Column(Integer, ForeignKey("indicators.id", ondelete="CASCADE"), nullable=False, index=True)
    cycle_name = Column(String(80), default="الدورة الحالية 1447هـ / 2026م", nullable=False)
    achievement_score = Column(Float, default=0.0, nullable=False)  # 0 - 100
    achievement_status = Column(String(40), default="غير مقيم")  # متحقق كلياً / جزئياً / غير متحقق / لا ينطبق
    available_evidence = Column(Text, default="")
    missing_evidence = Column(Text, default="")
    strengths = Column(Text, default="")
    weaknesses = Column(Text, default="")
    challenges = Column(Text, default="")
    improvement_suggestions = Column(Text, default="")
    responsible_person = Column(String(150), default="")
    evaluation_date = Column(String(30), default="")
    updated_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    is_demo = Column(Boolean, default=False, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Evidence(Base):
    """مكتبة الشواهد والأدلة المرتبطة بالمؤشرات."""
    __tablename__ = "evidences"

    id = Column(Integer, primary_key=True, index=True)
    institution_id = Column(Integer, ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True)
    domain_id = Column(Integer, ForeignKey("domains.id"), nullable=True)
    standard_id = Column(Integer, ForeignKey("standards.id"), nullable=True)
    indicator_id = Column(Integer, ForeignKey("indicators.id"), nullable=True)
    title = Column(String(250), nullable=False)
    category = Column(String(100), nullable=False)  # محاضر / خطط / نتائج / استبيانات / متابعة / إنجاز معلمين / صور
    suggested_category = Column(String(100), default="")
    file_name = Column(String(255), nullable=False)
    stored_path = Column(String(500), nullable=False)
    mime_type = Column(String(120), default="application/octet-stream")
    file_size_bytes = Column(Integer, default=0)
    sha256_hash = Column(String(64), nullable=False, index=True)
    extracted_text = Column(Text, default="")
    access_level = Column(String(40), default="internal")  # public_team, internal, confidential
    expires_at = Column(String(30), nullable=True)
    status = Column(String(40), default="مقبول مبدئياً")  # مقبول مبدئياً / معتمد / يحتاج استكمال
    uploaded_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    is_demo = Column(Boolean, default=False, nullable=False)
    uploaded_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    revisions = relationship("EvidenceRevision", back_populates="evidence", cascade="all, delete-orphan")


class EvidenceRevision(Base):
    """سجل التعديلات على الشواهد."""
    __tablename__ = "evidence_revisions"

    id = Column(Integer, primary_key=True, index=True)
    evidence_id = Column(Integer, ForeignKey("evidences.id", ondelete="CASCADE"), nullable=False)
    action = Column(String(60), nullable=False)
    notes = Column(Text, default="")
    actor_name = Column(String(150), nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)

    evidence = relationship("Evidence", back_populates="revisions")


class ImprovementPlan(Base):
    """خطة التحسين المستمر وفق دورة PDCA."""
    __tablename__ = "improvement_plans"

    id = Column(Integer, primary_key=True, index=True)
    institution_id = Column(Integer, ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True)
    indicator_id = Column(Integer, ForeignKey("indicators.id"), nullable=True)
    title = Column(String(250), nullable=False)
    problem_statement = Column(Text, nullable=False)
    root_cause_analysis = Column(Text, default="")
    priority = Column(String(30), default="عالية")  # حرجة / عالية / متوسطة / منخفضة
    smart_goal = Column(Text, default="")
    pdca_stage = Column(String(20), default="Plan")  # Plan, Do, Check, Act
    executive_actions = Column(Text, default="")
    responsible_person = Column(String(150), default="")
    resources_needed = Column(Text, default="")
    start_date = Column(String(30), default="")
    due_date = Column(String(30), default="")
    success_kpi = Column(Text, default="")
    execution_progress = Column(Integer, default=0)  # 0-100
    impact_measurement = Column(Text, default="")
    sustainability_check = Column(Text, default="")
    status = Column(String(40), default="قيد التنفيذ")  # مخططة / قيد التنفيذ / مكتملة / متأخرة
    is_demo = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)


class LearningOutcomeRecord(Base):
    """تحليل نواتج التعلم ونتائج الفصول والفترات (مع حماية خصوصية الطلاب)."""
    __tablename__ = "learning_outcome_records"

    id = Column(Integer, primary_key=True, index=True)
    institution_id = Column(Integer, ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True)
    subject_name = Column(String(120), nullable=False)
    grade_level = Column(String(80), nullable=False)
    classroom_name = Column(String(60), nullable=False)
    term_name = Column(String(80), nullable=False)
    exam_type = Column(String(80), default="اختبار فتري")  # نافس / قدرات / تحصيلي / فتري / نهائي
    total_students = Column(Integer, default=0)
    average_score = Column(Float, default=0.0)
    pass_rate = Column(Float, default=0.0)
    struggling_students_count = Column(Integer, default=0)
    excellent_students_count = Column(Integer, default=0)
    strengths = Column(Text, default="")
    weaknesses = Column(Text, default="")
    remedial_or_enrichment_plan = Column(Text, default="")
    improvement_follow_up = Column(Text, default="")
    is_demo = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)


class CurriculumMap(Base):
    """خرائط المنهج وربط الأهداف بنواتج التعلم وأدوات التقويم."""
    __tablename__ = "curriculum_maps"

    id = Column(Integer, primary_key=True, index=True)
    institution_id = Column(Integer, ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True)
    subject_name = Column(String(120), nullable=False)
    grade_level = Column(String(80), nullable=False)
    unit_title = Column(String(200), nullable=False)
    learning_objectives = Column(Text, nullable=False)
    target_outcomes = Column(Text, nullable=False)
    teaching_strategies = Column(Text, default="")
    assessment_tools = Column(Text, nullable=False)
    linked_indicator_code = Column(String(30), default="")
    is_demo = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)


class TeacherPerformance(Base):
    """متابعة الأداء المهني والتعليمي للمعلمين والزيارات الصفية."""
    __tablename__ = "teacher_performances"

    id = Column(Integer, primary_key=True, index=True)
    institution_id = Column(Integer, ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True)
    teacher_name = Column(String(150), nullable=False)
    specialty = Column(String(100), nullable=False)
    professional_license_status = Column(String(80), default="سارية")
    visit_purpose = Column(String(120), default="ملاحظة صفية لأغراض التقويم الذاتي (غير مرتبطة بالأداء الوظيفي)")
    visit_date = Column(String(30), default="")
    observer_name = Column(String(150), default="")
    lesson_planning_score = Column(Float, default=0.0)
    lesson_execution_score = Column(Float, default=0.0)
    teaching_strategies_score = Column(Float, default=0.0)
    classroom_management_score = Column(Float, default=0.0)
    assessment_score = Column(Float, default=0.0)
    differentiation_score = Column(Float, default=0.0)
    student_outcomes_impact_score = Column(Float, default=0.0)
    professional_dev_hours = Column(Integer, default=0)
    feedback_notes = Column(Text, default="")
    pd_plan = Column(Text, default="")
    is_demo = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)


class AuditSession(Base):
    """جلسات المراجعة الداخلية والخارجية."""
    __tablename__ = "audit_sessions"

    id = Column(Integer, primary_key=True, index=True)
    institution_id = Column(Integer, ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True)
    audit_type = Column(String(40), nullable=False)  # internal or external_simulation
    title = Column(String(220), nullable=False)
    lead_auditor = Column(String(150), nullable=False)
    audit_date = Column(String(30), nullable=False)
    status = Column(String(40), default="جارية")  # مخططة / جارية / مكتملة
    overall_summary = Column(Text, default="")
    is_demo = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)

    items = relationship("AuditChecklistItem", back_populates="session", cascade="all, delete-orphan")


class AuditChecklistItem(Base):
    """بنود قائمة التحقق لكل مؤشر أثناء المراجعة."""
    __tablename__ = "audit_checklists"

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(Integer, ForeignKey("audit_sessions.id", ondelete="CASCADE"), nullable=False)
    indicator_id = Column(Integer, ForeignKey("indicators.id"), nullable=False)
    checklist_passed = Column(Boolean, default=False)
    evidence_sufficiency = Column(String(40), default="غير كافية")  # كافية / جزئية / غير كافية
    auditor_notes = Column(Text, default="")
    strengths_found = Column(Text, default="")
    improvement_opportunities = Column(Text, default="")
    corrective_action = Column(Text, default="")
    corrective_status = Column(String(40), default="مفتوح")  # مفتوح / قيد المعالجة / مغلق

    session = relationship("AuditSession", back_populates="items")
    indicator = relationship("Indicator")


class AIConsultation(Base):
    """سجل استشارات خبير الجودة الذكي القابلة للمراجعة والاعتماد البشري."""
    __tablename__ = "ai_consultations"

    id = Column(Integer, primary_key=True, index=True)
    institution_id = Column(Integer, ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    task_type = Column(String(60), nullable=False)
    prompt_text = Column(Text, nullable=False)
    official_citations_json = Column(Text, default="[]")
    advisory_response = Column(Text, nullable=False)
    human_review_status = Column(String(40), default="بانتظار المراجعة البشرية")  # بانتظار المراجعة / معتمد بشرياً / مرفوض
    reviewed_by_name = Column(String(150), default="")
    created_at = Column(DateTime(timezone=True), default=utcnow)


class Notification(Base):
    """التنبيهات والإشعارات التلقائية."""
    __tablename__ = "notifications"

    id = Column(Integer, primary_key=True, index=True)
    institution_id = Column(Integer, ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True)
    severity = Column(String(20), default="info")  # info, warning, danger, success
    title = Column(String(200), nullable=False)
    message = Column(Text, nullable=False)
    is_read = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)


class ActivityLog(Base):
    """سجل النشاطات والأمان غير القابل للتعديل."""
    __tablename__ = "activity_logs"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    username = Column(String(80), default="system")
    user_role = Column(String(40), default="system")
    institution_id = Column(Integer, nullable=True)
    action = Column(String(80), nullable=False)
    entity_type = Column(String(60), nullable=False)
    entity_id = Column(String(60), default="")
    details = Column(Text, default="")
    created_at = Column(DateTime(timezone=True), default=utcnow)
