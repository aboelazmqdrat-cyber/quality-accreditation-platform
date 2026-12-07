"""نقطة الدخول الرئيسية لتطبيق FastAPI – منصة جودة واعتماد."""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.config import FRONTEND_DIR
from app.database import Base, SessionLocal, engine
from app.models import AccreditationFramework, ActivityLog, Institution, InstitutionWorkflowState, Notification, User
from app.routers import ai_reports_admin, auth_users, core_ops, quality_modules
from app.seed_official import seed_initial_data


@asynccontextmanager
async def lifespan(_app: FastAPI):
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_initial_data(db)
        # تنظيف أي بيانات تجريبية غير مطلوبة لدولة أخرى وضمان تركيز المنصة على المملكة العربية السعودية
        eg_demo_user = db.query(User).filter(User.username == "eg_coordinator", User.is_demo == True).first()  # noqa: E712
        if eg_demo_user:
            db.query(ActivityLog).filter(ActivityLog.user_id == eg_demo_user.id).update({"user_id": None})
            db.delete(eg_demo_user)
            db.flush()
        eg_demo_inst = db.query(Institution).filter(Institution.code == "DEMO-EG-01", Institution.is_demo == True).first()  # noqa: E712
        if eg_demo_inst:
            db.query(Notification).filter(Notification.institution_id == eg_demo_inst.id).delete()
            db.delete(eg_demo_inst)
            db.flush()
        eg_fw = db.query(AccreditationFramework).filter(AccreditationFramework.code == "EG-NAQAAE-PREU").first()
        if eg_fw and not eg_fw.is_official_loaded:
            db.delete(eg_fw)
            db.flush()
        for inst in db.query(Institution).all():
            if not inst.workflow_state:
                db.add(InstitutionWorkflowState(institution_id=inst.id))
        db.commit()
    finally:
        db.close()
    yield


app = FastAPI(
    title="منصة جودة واعتماد – Quality & Accreditation Platform",
    description="نظام متكامل لإدارة الجودة والاعتماد التعليمي والتقويم الذاتي (SA ETEC & EG NAQAAE مفصولان تماماً).",
    version="1.0.0",
    lifespan=lifespan,
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response


@app.exception_handler(Exception)
async def global_exception_handler(_request: Request, exc: Exception):
    return JSONResponse(
        status_code=500,
        content={"detail": "حدث خطأ داخلي غير متوقع، يرجى المحاولة لاحقاً أو مراجعة سجل النشاطات."},
    )


app.include_router(auth_users.router)
app.include_router(core_ops.router)
app.include_router(quality_modules.router)
app.include_router(ai_reports_admin.router)


@app.get("/api/health")
def health():
    return {"status": "ok", "platform": "منصة جودة واعتماد"}


FRONTEND_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


@app.get("/")
def serve_index():
    return FileResponse(str(FRONTEND_DIR / "index.html"))
