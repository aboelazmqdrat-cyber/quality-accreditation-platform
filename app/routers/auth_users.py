"""مسارات المصادقة والمستخدمين والصلاحيات (9 مستويات)."""
from __future__ import annotations

from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Institution, InstitutionSubscription, User
from app.security import (
    ROLE_LABELS_AR,
    ROLE_PERMISSIONS,
    ROLE_SUPER_ADMIN,
    create_access_token,
    get_current_user,
    hash_password,
    log_activity,
    require_permissions,
    verify_password,
)

router = APIRouter(prefix="/api", tags=["Auth & Users"])


class LoginRequest(BaseModel):
    username: str
    password: str


class UserCreateRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=60)
    full_name: str = Field(..., min_length=2, max_length=150)
    email: str = Field(..., min_length=4, max_length=150)
    password: str = Field(..., min_length=6, max_length=100)
    role: str
    institution_id: Optional[int] = None
    assigned_domain_id: Optional[int] = None


class UserUpdateRequest(BaseModel):
    full_name: Optional[str] = None
    email: Optional[str] = None
    role: Optional[str] = None
    institution_id: Optional[int] = None
    assigned_domain_id: Optional[int] = None
    is_active: Optional[bool] = None


def _serialize_user(u: User) -> dict:
    return {
        "id": u.id,
        "username": u.username,
        "full_name": u.full_name,
        "email": u.email,
        "role": u.role,
        "role_label": ROLE_LABELS_AR.get(u.role, u.role),
        "permissions": sorted(ROLE_PERMISSIONS.get(u.role, set())),
        "institution_id": u.institution_id,
        "assigned_domain_id": u.assigned_domain_id,
        "is_active": u.is_active,
        "is_demo": u.is_demo,
    }


@router.get("/auth/demo-accounts")
def list_demo_accounts(db: Session = Depends(get_db)):
    """عرض الحسابات التجريبية التسعة لاختبار الصلاحيات (موسومة بأنها تجريبية)."""
    users = db.query(User).filter(User.is_demo == True, User.is_active == True).order_by(User.id).all()  # noqa: E712
    return {
        "is_demo": True,
        "default_demo_password_hint": "Quality@2026",
        "accounts": [
            {
                "username": u.username,
                "full_name": u.full_name,
                "role": u.role,
                "role_label": ROLE_LABELS_AR.get(u.role, u.role),
                "institution_id": u.institution_id,
            }
            for u in users
        ],
    }


@router.post("/auth/login")
def login(payload: LoginRequest, response: Response, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.username == payload.username.strip()).first()
    if not user or not user.is_active or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="اسم المستخدم أو كلمة المرور غير صحيحة.",
        )
    token = create_access_token(user)
    response.set_cookie("access_token", token, httponly=True, samesite="lax")
    log_activity(db, user, "تسجيل دخول", "User", user.id, f"دخول المستخدم {user.username}")
    return {"access_token": token, "token_type": "bearer", "user": _serialize_user(user)}


@router.post("/auth/logout")
def logout(response: Response):
    response.delete_cookie("access_token")
    return {"ok": True}


@router.get("/auth/me")
def me(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    inst = db.query(Institution).filter(Institution.id == user.institution_id).first() if user.institution_id else None
    return {
        "user": _serialize_user(user),
        "institution": {
            "id": inst.id,
            "name": inst.name,
            "country_code": inst.country_code,
            "framework_id": inst.framework_id,
            "institution_type": inst.institution_type,
            "is_demo": inst.is_demo,
        } if inst else None,
        "roles_catalog": [{"code": k, "label": v} for k, v in ROLE_LABELS_AR.items()],
    }


@router.get("/users")
def list_users(
    institution_id: Optional[int] = None,
    user: User = Depends(require_permissions("manage_users", "manage_institution_users", "manage_platform")),
    db: Session = Depends(get_db),
):
    q = db.query(User)
    if user.role != ROLE_SUPER_ADMIN:
        q = q.filter(User.institution_id == user.institution_id)
    elif institution_id is not None:
        q = q.filter(User.institution_id == institution_id)
    return {"items": [_serialize_user(u) for u in q.order_by(User.id).all()]}


@router.post("/users", status_code=201)
def create_user(
    payload: UserCreateRequest,
    user: User = Depends(require_permissions("manage_users", "manage_institution_users")),
    db: Session = Depends(get_db),
):
    if payload.role not in ROLE_LABELS_AR:
        raise HTTPException(status_code=400, detail="الدور الوظيفي المحدد غير صالح.")
    if user.role != ROLE_SUPER_ADMIN:
        if payload.role == ROLE_SUPER_ADMIN:
            raise HTTPException(status_code=403, detail="لا يمكن إنشاء حساب مدير نظام إلا بواسطة مدير النظام.")
        target_inst_id = user.institution_id
    else:
        target_inst_id = payload.institution_id

    if target_inst_id is not None:
        sub = db.query(InstitutionSubscription).filter(InstitutionSubscription.institution_id == target_inst_id).first()
        if sub and sub.plan:
            current_count = db.query(User).filter(User.institution_id == target_inst_id, User.is_active == True).count()  # noqa: E712
            if current_count >= sub.plan.max_users:
                raise HTTPException(status_code=400, detail=f"تم بلوغ الحد الأقصى للمستخدمين في الباقة ({sub.plan.max_users}).")

    if db.query(User).filter(User.username == payload.username.strip()).first():
        raise HTTPException(status_code=409, detail="اسم المستخدم مستخدم بالفعل.")

    new_user = User(
        username=payload.username.strip(),
        full_name=payload.full_name.strip(),
        email=payload.email.strip(),
        password_hash=hash_password(payload.password),
        role=payload.role,
        institution_id=target_inst_id,
        assigned_domain_id=payload.assigned_domain_id,
        is_active=True,
        is_demo=False,
    )
    db.add(new_user)
    db.commit()
    db.refresh(new_user)
    log_activity(db, user, "إنشاء مستخدم", "User", new_user.id, f"تم إنشاء {new_user.username} بدور {new_user.role}", target_inst_id)
    return {"item": _serialize_user(new_user)}


@router.put("/users/{user_id}")
def update_user(
    user_id: int,
    payload: UserUpdateRequest,
    user: User = Depends(require_permissions("manage_users", "manage_institution_users")),
    db: Session = Depends(get_db),
):
    target = db.query(User).filter(User.id == user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="المستخدم غير موجود.")
    if user.role != ROLE_SUPER_ADMIN and target.institution_id != user.institution_id:
        raise HTTPException(status_code=403, detail="غير مصرح بتعديل مستخدم مؤسسة أخرى.")
    if payload.role is not None:
        if payload.role not in ROLE_LABELS_AR:
            raise HTTPException(status_code=400, detail="دور غير صالح.")
        if user.role != ROLE_SUPER_ADMIN and payload.role == ROLE_SUPER_ADMIN:
            raise HTTPException(status_code=403, detail="تصعيد صلاحيات غير مسموح.")
        target.role = payload.role
    if payload.full_name is not None:
        target.full_name = payload.full_name.strip()
    if payload.email is not None:
        target.email = payload.email.strip()
    if payload.is_active is not None:
        target.is_active = payload.is_active
    if payload.assigned_domain_id is not None:
        target.assigned_domain_id = payload.assigned_domain_id
    if user.role == ROLE_SUPER_ADMIN and payload.institution_id is not None:
        target.institution_id = payload.institution_id
    db.commit()
    db.refresh(target)
    log_activity(db, user, "تعديل مستخدم", "User", target.id, f"تحديث بيانات {target.username}", target.institution_id)
    return {"item": _serialize_user(target)}
