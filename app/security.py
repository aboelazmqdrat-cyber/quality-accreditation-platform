"""نظام التوثيق والتشفير والصلاحيات (9 مستويات) وعزل المؤسسات."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Iterable, Optional

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.config import SECRET_KEY, TOKEN_TTL_SECONDS
from app.database import get_db
from app.models import ActivityLog, User

# الأدوار التسعة المعتمدة في المتطلبات
ROLE_SUPER_ADMIN = "super_admin"                 # 1. مدير النظام
ROLE_INSTITUTION_DIRECTOR = "institution_director"  # 2. مدير المؤسسة
ROLE_QUALITY_COORDINATOR = "quality_coordinator"    # 3. منسق الجودة
ROLE_DOMAIN_LEAD = "domain_lead"                 # 4. مسؤول المجال أو المعيار
ROLE_TEACHER = "teacher"                         # 5. المعلم
ROLE_QUALITY_TEAM = "quality_team"               # 6. عضو فريق الجودة
ROLE_INTERNAL_AUDITOR = "internal_auditor"       # 7. المراجع الداخلي
ROLE_EXTERNAL_AUDITOR = "external_auditor"       # 8. المراجع الخارجي
ROLE_VIEWER = "viewer"                           # 9. المستخدم المشاهد

ROLE_LABELS_AR = {
    ROLE_SUPER_ADMIN: "مدير النظام (Super Admin)",
    ROLE_INSTITUTION_DIRECTOR: "مدير المؤسسة",
    ROLE_QUALITY_COORDINATOR: "منسق الجودة",
    ROLE_DOMAIN_LEAD: "مسؤول المجال / المعيار",
    ROLE_TEACHER: "المعلم",
    ROLE_QUALITY_TEAM: "عضو فريق الجودة",
    ROLE_INTERNAL_AUDITOR: "المراجع الداخلي",
    ROLE_EXTERNAL_AUDITOR: "المراجع الخارجي",
    ROLE_VIEWER: "المستخدم المشاهد",
}

# مصفوفة الصلاحيات التفصيلية لكل دور
ROLE_PERMISSIONS: dict[str, set[str]] = {
    ROLE_SUPER_ADMIN: {
        "manage_platform", "manage_institutions", "manage_users", "manage_subscriptions",
        "import_frameworks", "view_standards", "edit_evaluations", "upload_evidence",
        "delete_evidence", "manage_improvements", "manage_learning", "manage_teachers",
        "conduct_internal_audit", "conduct_external_audit", "export_reports",
        "use_ai_expert", "approve_ai", "view_audit_logs", "manage_backups",
    },
    ROLE_INSTITUTION_DIRECTOR: {
        "view_standards", "edit_evaluations", "upload_evidence", "delete_evidence",
        "manage_improvements", "manage_learning", "manage_teachers",
        "conduct_internal_audit", "export_reports", "use_ai_expert", "approve_ai",
        "manage_institution_users", "view_audit_logs", "view_subscriptions",
    },
    ROLE_QUALITY_COORDINATOR: {
        "view_standards", "edit_evaluations", "upload_evidence", "delete_evidence",
        "manage_improvements", "manage_learning", "manage_teachers",
        "conduct_internal_audit", "export_reports", "use_ai_expert", "approve_ai",
        "import_frameworks", "view_audit_logs",
    },
    ROLE_DOMAIN_LEAD: {
        "view_standards", "edit_evaluations", "upload_evidence",
        "manage_improvements", "export_reports", "use_ai_expert",
    },
    ROLE_TEACHER: {
        "view_standards", "upload_evidence", "manage_learning", "view_own_teacher_eval",
        "use_ai_expert",
    },
    ROLE_QUALITY_TEAM: {
        "view_standards", "edit_evaluations", "upload_evidence",
        "manage_improvements", "export_reports", "use_ai_expert",
    },
    ROLE_INTERNAL_AUDITOR: {
        "view_standards", "conduct_internal_audit", "export_reports", "use_ai_expert",
    },
    ROLE_EXTERNAL_AUDITOR: {
        "view_standards", "conduct_external_audit", "export_reports",
    },
    ROLE_VIEWER: {
        "view_standards", "export_reports",
    },
}


def hash_password(password: str) -> str:
    """تجزئة كلمة المرور باستخدام PBKDF2-HMAC-SHA256 مع ملح عشوائي."""
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 150_000)
    return f"pbkdf2_sha256${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """التحقق الآمن من كلمة المرور بمقارنة ثابتة الزمن."""
    try:
        algo, salt, digest_hex = stored_hash.split("$", 2)
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 150_000)
        return hmac.compare_digest(dk.hex(), digest_hex)
    except Exception:
        return False


def create_access_token(user: User) -> str:
    """إصدار رمز وصول موقّع بـ HMAC-SHA256."""
    payload = {
        "uid": user.id,
        "role": user.role,
        "inst": user.institution_id,
        "exp": int(time.time()) + TOKEN_TTL_SECONDS,
    }
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    sig = hmac.new(SECRET_KEY.encode("utf-8"), b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def decode_access_token(token: str) -> dict:
    """فك وتحقق من صلاحية التوقيع والانتهاء."""
    try:
        b64, sig = token.split(".", 1)
        expected_sig = hmac.new(SECRET_KEY.encode("utf-8"), b64.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected_sig):
            raise ValueError("Invalid token signature")
        padded = b64 + "=" * (-len(b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            raise ValueError("Token expired")
        return payload
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="جلسة الدخول غير صالحة أو منتهية، يرجى إعادة تسجيل الدخول.",
        ) from exc


def get_current_user(request: Request, db: Session = Depends(get_db)) -> User:
    """استخراج المستخدم الحالي من الترويسة أو الكوكي أو معامل التنزيل."""
    token = None
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header[7:].strip()
    elif "access_token" in request.cookies:
        token = request.cookies.get("access_token")
    elif "token" in request.query_params:
        token = request.query_params.get("token")

    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="مطلوب تسجيل الدخول للوصول إلى هذا المورد.",
        )
    payload = decode_access_token(token)
    user = db.query(User).filter(User.id == payload["uid"], User.is_active == True).first()  # noqa: E712
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="المستخدم غير موجود أو معطل.")
    return user


def has_permission(user: User, permission: str) -> bool:
    return permission in ROLE_PERMISSIONS.get(user.role, set())


def require_permissions(*permissions: str):
    """حارس صلاحيات يطبق على مسارات API."""
    def dependency(user: User = Depends(get_current_user)) -> User:
        user_perms = ROLE_PERMISSIONS.get(user.role, set())
        if not any(p in user_perms for p in permissions):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"ليس لديك صلاحية تنفيذ هذا الإجراء بدورك الحالي ({ROLE_LABELS_AR.get(user.role, user.role)}).",
            )
        return user
    return dependency


def resolve_institution_scope(user: User, requested_institution_id: Optional[int]) -> Optional[int]:
    """ضمان عزل بيانات المؤسسات: غير مدير النظام يرى مؤسسته فقط."""
    if user.role == ROLE_SUPER_ADMIN:
        return requested_institution_id
    if user.institution_id is None:
        raise HTTPException(status_code=403, detail="لا توجد مؤسسة مرتبطة بحسابك.")
    if requested_institution_id is not None and requested_institution_id != user.institution_id:
        raise HTTPException(status_code=403, detail="غير مصرح بالوصول إلى بيانات مؤسسة أخرى.")
    return user.institution_id


def log_activity(
    db: Session,
    user: Optional[User],
    action: str,
    entity_type: str,
    entity_id: object = "",
    details: str = "",
    institution_id: Optional[int] = None,
) -> None:
    """توثيق النشاط في سجل التدقيق الأمني."""
    entry = ActivityLog(
        user_id=user.id if user else None,
        username=user.username if user else "system",
        user_role=user.role if user else "system",
        institution_id=institution_id if institution_id is not None else (user.institution_id if user else None),
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id),
        details=details,
    )
    db.add(entry)
    db.commit()
