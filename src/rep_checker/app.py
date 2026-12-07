"""FastAPI web application for RepresentativeChecker."""

from __future__ import annotations

import asyncio
import csv
import io
import json
import uuid
from collections import defaultdict
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.concurrency import run_in_threadpool
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from rep_checker.auth import verify_file_signature
from rep_checker.comparison import build_compliance_report
from rep_checker.config import Settings
from rep_checker.db import (
    AuthError,
    ConflictError,
    Database,
    DomainError,
    NotFoundError,
    ValidationError,
)
from rep_checker.schemas import (
    AdminResetPasswordRequest,
    BugReportOut,
    BugReportStatusUpdate,
    ChangePasswordRequest,
    ClaimOut,
    ClaimReviewRequest,
    DeliveryCreate,
    DeliveryOut,
    DoctorCreate,
    DoctorOut,
    LocationCreate,
    LocationOut,
    LoginRequest,
    LoginResponse,
    MedicineCreate,
    MedicineOut,
    RepRequirementOut,
    RepresentativeCreate,
    RepresentativeOut,
    RequirementBatchCreate,
    TransactionBatchCreate,
    UserCreate,
    UserOut,
)

STATIC_DIR = Path(__file__).parent / "static"
SESSION_COOKIE = "rep_session"
ALLOWED_PROOF_TYPES = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "application/pdf": ".pdf",
}
ALLOWED_BUG_ATTACHMENT_TYPES = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "video/mp4": ".mp4",
    "video/webm": ".webm",
    "video/quicktime": ".mov",
}
MAX_BUG_ATTACHMENT_BYTES = 25 * 1024 * 1024


def _extract_token(request: Request) -> str | None:
    auth_header = request.headers.get("Authorization", "")
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip() or None
    return request.cookies.get(SESSION_COOKIE)


def create_app(
    db_path: str | Path | None = None,
    upload_dir: str | Path | None = None,
) -> FastAPI:
    settings = Settings.from_env()
    resolved_db_url: str | Path = db_path if db_path is not None else settings.database_url
    resolved_upload_dir = Path(upload_dir) if upload_dir is not None else settings.upload_dir
    resolved_upload_dir.mkdir(parents=True, exist_ok=True)

    db = Database(
        resolved_db_url,
        pool_min=settings.db_pool_min,
        pool_max=settings.db_pool_max,
    )
    db.ensure_default_admin(settings.admin_email, settings.admin_password)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            db.close()

    app = FastAPI(
        title="RepresentativeChecker",
        description="Track, verify, and audit medical representative sample deliveries.",
        version="1.1.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.db = db
    app.state.upload_dir = resolved_upload_dir

    def _store_upload(filename: str, content_type: str, data: bytes) -> None:
        if settings.upload_storage == "db":
            db.save_uploaded_file(filename, content_type, data)
            return
        (resolved_upload_dir / filename).write_bytes(data)

    def _remove_upload(filename: str) -> None:
        if settings.upload_storage == "db":
            db.delete_uploaded_file(filename)
        base_dir = resolved_upload_dir.resolve()
        candidate = (resolved_upload_dir / filename).resolve()
        if candidate.is_relative_to(base_dir):
            candidate.unlink(missing_ok=True)

    def _serve_upload(
        filename: str,
        original_name: str,
        fallback_content_type: str,
        missing_detail: str,
    ) -> Response:
        safe_name = (
            (Path(original_name).name or filename)
            .replace('"', "")
            .replace("\r", "")
            .replace("\n", "")
        )
        if settings.upload_storage == "db":
            stored = db.get_uploaded_file(filename)
            if stored is not None:
                raw, ct = stored
                return Response(
                    content=raw,
                    media_type=ct or fallback_content_type,
                    headers={
                        "Content-Disposition": f'inline; filename="{safe_name}"',
                        "Content-Security-Policy": "sandbox",
                    },
                )
        base_dir = resolved_upload_dir.resolve()
        file_path = (resolved_upload_dir / filename).resolve()
        if not file_path.is_relative_to(base_dir) or not file_path.exists():
            raise HTTPException(status_code=404, detail=missing_detail)
        return FileResponse(
            file_path,
            media_type=fallback_content_type,
            content_disposition_type="inline",
            filename=safe_name,
            headers={"Content-Security-Policy": "sandbox"},
        )

    rate_limit_window = 300.0
    rate_limit_max = 10

    @app.middleware("http")
    async def add_security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(self)"
        if not request.url.path.startswith(("/docs", "/redoc", "/openapi.json")):
            response.headers.setdefault(
                "Content-Security-Policy",
                "default-src 'self'; "
                "img-src 'self' blob: data:; "
                "style-src 'self' 'unsafe-inline'; "
                "script-src 'self'; "
                "frame-ancestors 'none'; "
                "base-uri 'self'",
            )
        if settings.secure_cookies:
            response.headers["Strict-Transport-Security"] = (
                "max-age=63072000; includeSubDomains; preload"
            )
        return response

    @app.exception_handler(AuthError)
    async def handle_auth(_request: Request, exc: AuthError) -> JSONResponse:
        return JSONResponse(status_code=401, content={"detail": str(exc)})

    @app.exception_handler(NotFoundError)
    async def handle_not_found(_request: Request, exc: NotFoundError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.exception_handler(ConflictError)
    async def handle_conflict(_request: Request, exc: ConflictError) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.exception_handler(ValidationError)
    async def handle_validation(_request: Request, exc: ValidationError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    @app.exception_handler(DomainError)
    async def handle_domain(_request: Request, exc: DomainError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    # --- Auth Dependencies ---

    def get_current_user(request: Request) -> dict[str, Any]:
        token = _extract_token(request)
        if not token:
            raise HTTPException(status_code=401, detail="Authentication required.")
        user = db.get_user_by_session(token)
        if user is None:
            raise HTTPException(status_code=401, detail="Session expired or invalid.")
        return user

    def require_admin(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        if user["role"] != "admin":
            raise HTTPException(status_code=403, detail="Admin privileges required.")
        return user

    def require_manager(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        if user["role"] not in ("admin", "manager"):
            raise HTTPException(status_code=403, detail="Manager or admin privileges required.")
        return user

    def require_rep(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        if user["role"] != "rep" or user["rep_id"] is None:
            raise HTTPException(status_code=403, detail="Representative account required.")
        return user

    # --- Health ---

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    # --- OpenAPI Docs (Admin only) ---

    @app.get("/openapi.json", include_in_schema=False)
    def admin_openapi(_admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
        return app.openapi()

    @app.get("/docs", include_in_schema=False)
    def admin_docs(_admin: dict[str, Any] = Depends(require_admin)) -> HTMLResponse:
        return get_swagger_ui_html(
            openapi_url="/openapi.json", title="RepresentativeChecker — API Docs"
        )

    # --- Authentication ---

    @app.post("/api/auth/login", response_model=LoginResponse)
    def login(
        payload: LoginRequest,
        request: Request,
        response: Response,
    ) -> dict[str, Any]:
        client_ip = request.client.host if request.client else "unknown"
        bucket_key = f"{client_ip}:{payload.email.strip().lower()}"

        if db.check_login_rate_limit(
            bucket_key,
            window_seconds=rate_limit_window,
            max_attempts=rate_limit_max,
        ):
            raise HTTPException(
                status_code=429,
                detail="Too many failed login attempts. Please try again later.",
            )

        try:
            user = db.authenticate_user(payload.email, payload.password)
        except AuthError:
            db.record_login_failure(bucket_key)
            raise

        db.clear_login_failures(bucket_key)
        token = db.create_session(user["id"], ttl_hours=settings.session_ttl_hours)
        response.set_cookie(
            key=SESSION_COOKIE,
            value=token,
            httponly=True,
            secure=settings.secure_cookies,
            samesite="lax",
            max_age=settings.session_ttl_hours * 3600,
        )
        return {"token": token, "user": user}

    @app.post("/api/auth/logout", status_code=204)
    def logout(request: Request, response: Response) -> None:
        token = _extract_token(request)
        if token:
            db.delete_session(token)
        response.delete_cookie(
            key=SESSION_COOKIE,
            httponly=True,
            secure=settings.secure_cookies,
            samesite="lax",
        )

    @app.get("/api/auth/me", response_model=UserOut)
    def me(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        return user

    @app.post("/api/auth/change-password", status_code=204)
    def change_password(
        payload: ChangePasswordRequest,
        request: Request,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> None:
        bucket_key = f"pwchange:{user['id']}"
        if db.check_login_rate_limit(
            bucket_key,
            window_seconds=rate_limit_window,
            max_attempts=rate_limit_max,
        ):
            raise HTTPException(
                status_code=429,
                detail="Too many failed password change attempts. Please try again later.",
            )
        try:
            db.change_password(
                user_id=user["id"],
                current_password=payload.current_password,
                new_password=payload.new_password,
                keep_session_token=_extract_token(request),
            )
        except AuthError:
            db.record_login_failure(bucket_key)
            raise
        db.clear_login_failures(bucket_key)

    # --- User Management (Admin only) ---

    @app.get("/api/users", response_model=list[UserOut])
    def list_users(_admin: dict[str, Any] = Depends(require_admin)) -> list[dict[str, Any]]:
        return db.list_users()

    @app.post("/api/users", response_model=UserOut, status_code=201)
    def create_user(
        payload: UserCreate,
        _admin: dict[str, Any] = Depends(require_admin),
    ) -> dict[str, Any]:
        return db.create_user(
            email=payload.email,
            password=payload.password,
            role=payload.role,
            rep_id=payload.rep_id,
        )

    @app.delete("/api/users/{user_id}", status_code=204)
    def delete_user(
        user_id: int,
        admin: dict[str, Any] = Depends(require_admin),
    ) -> None:
        db.delete_user(user_id, acting_user_id=admin["id"])

    @app.post("/api/users/{user_id}/reset-password", status_code=204)
    def admin_reset_password(
        user_id: int,
        payload: AdminResetPasswordRequest,
        _admin: dict[str, Any] = Depends(require_admin),
    ) -> None:
        db.admin_reset_password(user_id=user_id, new_password=payload.new_password)

    # --- Locations (Read: Manager/Admin, Write: Admin only) ---

    @app.get("/api/locations", response_model=list[LocationOut])
    def list_locations(_manager: dict[str, Any] = Depends(require_manager)) -> list[dict[str, Any]]:
        return db.list_locations()

    @app.post("/api/locations", response_model=LocationOut, status_code=201)
    def create_location(
        payload: LocationCreate,
        _admin: dict[str, Any] = Depends(require_admin),
    ) -> dict[str, Any]:
        return db.create_location(
            payload.name,
            latitude=payload.latitude,
            longitude=payload.longitude,
            radius_km=payload.radius_km,
        )

    @app.delete("/api/locations/{location_id}", status_code=204)
    def delete_location(
        location_id: int,
        _admin: dict[str, Any] = Depends(require_admin),
    ) -> None:
        db.delete_location(location_id)

    # --- Medicines (Read: Manager/Admin, Write: Admin only) ---

    @app.get("/api/medicines", response_model=list[MedicineOut])
    def list_medicines(_manager: dict[str, Any] = Depends(require_manager)) -> list[dict[str, Any]]:
        return db.list_medicines()

    @app.post("/api/medicines", response_model=MedicineOut, status_code=201)
    def create_medicine(
        payload: MedicineCreate,
        _admin: dict[str, Any] = Depends(require_admin),
    ) -> dict[str, Any]:
        return db.create_medicine(payload.name)

    @app.delete("/api/medicines/{medicine_id}", status_code=204)
    def delete_medicine(
        medicine_id: int,
        _admin: dict[str, Any] = Depends(require_admin),
    ) -> None:
        db.delete_medicine(medicine_id)

    # --- Doctors (Read: Manager/Admin, Write: Admin only) ---

    @app.get("/api/doctors", response_model=list[DoctorOut])
    def list_doctors(_manager: dict[str, Any] = Depends(require_manager)) -> list[dict[str, Any]]:
        return db.list_doctors()

    @app.post("/api/doctors", response_model=DoctorOut, status_code=201)
    def create_doctor(
        payload: DoctorCreate,
        _admin: dict[str, Any] = Depends(require_admin),
    ) -> dict[str, Any]:
        return db.create_doctor(
            payload.name,
            payload.location_id,
            latitude=payload.latitude,
            longitude=payload.longitude,
        )

    @app.delete("/api/doctors/{doctor_id}", status_code=204)
    def delete_doctor(
        doctor_id: int,
        _admin: dict[str, Any] = Depends(require_admin),
    ) -> None:
        db.delete_doctor(doctor_id)

    # --- Representatives (Read: Manager/Admin, Write: Admin only) ---

    @app.get("/api/representatives", response_model=list[RepresentativeOut])
    def list_representatives(
        _manager: dict[str, Any] = Depends(require_manager),
    ) -> list[dict[str, Any]]:
        return db.list_representatives()

    @app.post("/api/representatives", response_model=RepresentativeOut, status_code=201)
    def create_representative(
        payload: RepresentativeCreate,
        _admin: dict[str, Any] = Depends(require_admin),
    ) -> dict[str, Any]:
        return db.create_representative(
            name=payload.name,
            location_id=payload.location_id,
            email=payload.email,
            password=payload.password,
        )

    @app.delete("/api/representatives/{rep_id}", status_code=204)
    def delete_representative(
        rep_id: int,
        _admin: dict[str, Any] = Depends(require_admin),
    ) -> None:
        db.delete_representative(rep_id)

    # --- Transactions (Manager) ---

    @app.get("/api/transactions", response_model=list[DeliveryOut])
    def list_transactions(
        rep_id: int | None = Query(default=None),
        _manager: dict[str, Any] = Depends(require_manager),
    ) -> list[dict[str, Any]]:
        return db.list_transactions(rep_id=rep_id)

    @app.post("/api/transactions", response_model=DeliveryOut, status_code=201)
    def create_transaction(
        payload: DeliveryCreate,
        _manager: dict[str, Any] = Depends(require_manager),
    ) -> dict[str, Any]:
        return db.create_transaction(
            rep_id=payload.rep_id,
            doctor_id=payload.doctor_id,
            medicine_id=payload.medicine_id,
            sample_count=payload.sample_count,
            delivery_date=payload.date,
        )

    @app.post("/api/transactions/batch", response_model=list[DeliveryOut], status_code=201)
    def create_transactions_batch(
        payload: TransactionBatchCreate,
        _manager: dict[str, Any] = Depends(require_manager),
    ) -> list[dict[str, Any]]:
        return db.create_transactions_batch(
            rep_id=payload.rep_id,
            doctor_id=payload.doctor_id,
            delivery_date=payload.date,
            items=[(item.medicine_id, item.sample_count) for item in payload.items],
        )

    @app.delete("/api/transactions/{transaction_id}", status_code=204)
    def delete_transaction(
        transaction_id: int,
        _manager: dict[str, Any] = Depends(require_manager),
    ) -> None:
        db.delete_transaction(transaction_id)

    # --- Requirements (Manager) ---

    @app.get("/api/requirements", response_model=list[DeliveryOut])
    def list_requirements(
        rep_id: int | None = Query(default=None),
        _manager: dict[str, Any] = Depends(require_manager),
    ) -> list[dict[str, Any]]:
        return db.list_requirements(rep_id=rep_id)

    @app.post("/api/requirements", response_model=DeliveryOut, status_code=201)
    def create_requirement(
        payload: DeliveryCreate,
        manager: dict[str, Any] = Depends(require_manager),
    ) -> dict[str, Any]:
        return db.create_requirement(
            rep_id=payload.rep_id,
            doctor_id=payload.doctor_id,
            medicine_id=payload.medicine_id,
            sample_count=payload.sample_count,
            required_date=payload.date,
            created_by=manager["id"],
        )

    @app.post("/api/requirements/batch", response_model=list[DeliveryOut], status_code=201)
    def create_requirements_batch(
        payload: RequirementBatchCreate,
        manager: dict[str, Any] = Depends(require_manager),
    ) -> list[dict[str, Any]]:
        return db.create_requirements_batch(
            rep_id=payload.rep_id,
            doctor_id=payload.doctor_id,
            required_date=payload.date,
            items=[(item.medicine_id, item.sample_count) for item in payload.items],
            created_by=manager["id"],
        )

    @app.delete("/api/requirements/{requirement_id}", status_code=204)
    def delete_requirement(
        requirement_id: int,
        _manager: dict[str, Any] = Depends(require_manager),
    ) -> None:
        proof_files = db.delete_requirement(requirement_id)
        for fname in proof_files:
            _remove_upload(fname)

    # --- Representative Portal (Rep) ---

    @app.get("/api/rep/requirements", response_model=list[RepRequirementOut])
    def rep_list_requirements(
        rep_user: dict[str, Any] = Depends(require_rep),
    ) -> list[dict[str, Any]]:
        return db.list_rep_requirements_with_status(rep_id=rep_user["rep_id"])

    @app.get("/api/rep/claims", response_model=list[ClaimOut])
    def rep_list_claims(
        rep_user: dict[str, Any] = Depends(require_rep),
    ) -> list[dict[str, Any]]:
        return db.list_claims(rep_id=rep_user["rep_id"])

    @app.post("/api/rep/claims", response_model=ClaimOut, status_code=201)
    async def rep_submit_claim(
        requirement_id: int = Form(...),
        sample_count: int = Form(...),
        delivery_date: str = Form(...),
        notes: str = Form(default=""),
        latitude: float | None = Form(default=None),
        longitude: float | None = Form(default=None),
        location_accuracy_m: float | None = Form(default=None),
        proof: UploadFile = File(...),
        rep_user: dict[str, Any] = Depends(require_rep),
    ) -> dict[str, Any]:
        content_type = (proof.content_type or "").lower()
        if content_type not in ALLOWED_PROOF_TYPES:
            raise ValidationError("Proof file must be a JPG, PNG, WEBP image, or PDF document.")

        # Stream upload in bounded chunks to prevent unbounded memory buffering
        chunks: list[bytes] = []
        total_bytes = 0
        chunk_size = 64 * 1024
        while True:
            chunk = await proof.read(chunk_size)
            if not chunk:
                break
            total_bytes += len(chunk)
            if total_bytes > settings.max_upload_bytes:
                raise ValidationError("Proof file exceeds the 5 MB size limit.")
            chunks.append(chunk)
        data = b"".join(chunks)

        if not data:
            raise ValidationError("Uploaded proof file is empty.")
        if not verify_file_signature(data, content_type):
            raise ValidationError(
                "Uploaded file contents do not match its declared image/PDF format."
            )

        ext = ALLOWED_PROOF_TYPES[content_type]
        stored_name = f"{uuid.uuid4().hex}{ext}"
        safe_original_name = Path(proof.filename or f"proof{ext}").name[:180] or f"proof{ext}"

        def _persist_claim() -> dict[str, Any]:
            _store_upload(stored_name, content_type, data)
            try:
                return db.create_claim(
                    requirement_id=requirement_id,
                    rep_id=rep_user["rep_id"],
                    sample_count=sample_count,
                    delivery_date=delivery_date,
                    notes=notes,
                    proof_filename=stored_name,
                    proof_original_name=safe_original_name,
                    proof_content_type=content_type,
                    latitude=latitude,
                    longitude=longitude,
                    location_accuracy_m=location_accuracy_m,
                )
            except Exception:
                _remove_upload(stored_name)
                raise

        return await run_in_threadpool(_persist_claim)

    @app.post("/api/rep/claims/batch", response_model=list[ClaimOut], status_code=201)
    async def rep_submit_claims_batch(
        items_json: str = Form(...),
        delivery_date: str = Form(...),
        notes: str = Form(default=""),
        latitude: float | None = Form(default=None),
        longitude: float | None = Form(default=None),
        location_accuracy_m: float | None = Form(default=None),
        proof: UploadFile = File(...),
        rep_user: dict[str, Any] = Depends(require_rep),
    ) -> list[dict[str, Any]]:
        try:
            raw_items = json.loads(items_json)
        except json.JSONDecodeError as exc:
            raise ValidationError("Invalid items_json payload.") from exc
        if not isinstance(raw_items, list) or not raw_items or len(raw_items) > 50:
            raise ValidationError("Visit submission must include between 1 and 50 medicines.")

        parsed_items: list[tuple[int, int]] = []
        for entry in raw_items:
            if not isinstance(entry, dict):
                raise ValidationError("Each visit item must be an object.")
            raw_req = entry.get("requirement_id")
            raw_cnt = entry.get("sample_count")
            if (
                isinstance(raw_req, bool)
                or not isinstance(raw_req, int)
                or isinstance(raw_cnt, bool)
                or not isinstance(raw_cnt, int)
            ):
                raise ValidationError(
                    "Each visit item requires integer requirement_id and sample_count."
                )
            parsed_items.append((raw_req, raw_cnt))

        content_type = (proof.content_type or "").lower()
        if content_type not in ALLOWED_PROOF_TYPES:
            raise ValidationError("Proof file must be a JPG, PNG, WEBP image, or PDF document.")

        chunks: list[bytes] = []
        total_bytes = 0
        while True:
            chunk = await proof.read(64 * 1024)
            if not chunk:
                break
            total_bytes += len(chunk)
            if total_bytes > settings.max_upload_bytes:
                raise ValidationError("Proof file exceeds the 5 MB size limit.")
            chunks.append(chunk)
        data = b"".join(chunks)

        if not data:
            raise ValidationError("Uploaded proof file is empty.")
        if not verify_file_signature(data, content_type):
            raise ValidationError(
                "Uploaded file contents do not match its declared image/PDF format."
            )

        ext = ALLOWED_PROOF_TYPES[content_type]
        stored_name = f"{uuid.uuid4().hex}{ext}"
        safe_original_name = Path(proof.filename or f"proof{ext}").name[:180] or f"proof{ext}"

        def _persist_batch() -> list[dict[str, Any]]:
            _store_upload(stored_name, content_type, data)
            try:
                return db.create_claims_batch(
                    items=parsed_items,
                    rep_id=rep_user["rep_id"],
                    delivery_date=delivery_date,
                    notes=notes,
                    proof_filename=stored_name,
                    proof_original_name=safe_original_name,
                    proof_content_type=content_type,
                    latitude=latitude,
                    longitude=longitude,
                    location_accuracy_m=location_accuracy_m,
                )
            except Exception:
                _remove_upload(stored_name)
                raise

        return await run_in_threadpool(_persist_batch)

    # --- Claims Review (Manager) & Proof Access (Manager or owning Rep) ---

    @app.get("/api/claims", response_model=list[ClaimOut])
    def manager_list_claims(
        status: str | None = Query(default=None),
        _manager: dict[str, Any] = Depends(require_manager),
    ) -> list[dict[str, Any]]:
        return db.list_claims(status=status)

    @app.post("/api/claims/{claim_id}/review", response_model=ClaimOut)
    def manager_review_claim(
        claim_id: int,
        payload: ClaimReviewRequest,
        manager: dict[str, Any] = Depends(require_manager),
    ) -> dict[str, Any]:
        return db.review_claim(
            claim_id=claim_id,
            decision=payload.decision,
            reviewer_user_id=manager["id"],
            review_notes=payload.review_notes,
        )

    @app.get("/api/claims/{claim_id}/proof")
    def get_claim_proof(
        claim_id: int,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> Response:
        claim = db.get_claim(claim_id)
        if user["role"] == "rep" and claim["rep_id"] != user["rep_id"]:
            raise HTTPException(status_code=403, detail="Access denied.")
        return _serve_upload(
            claim["proof_filename"],
            claim["proof_original_name"],
            claim["proof_content_type"],
            "Proof file not found.",
        )

    # --- Compliance Reports (parallelized across DB pool) ---

    def _csv_cell(value: Any) -> str:
        text = str(value if value is not None else "")
        stripped = text.lstrip()
        if (stripped and stripped[0] in ("=", "+", "-", "@")) or text[:1] in ("\t", "\r", "\n"):
            return f"'{text}"
        return text

    def _validate_date_range(date_from: date | None, date_to: date | None) -> None:
        if date_from and date_to and date_from > date_to:
            raise ValidationError("date_from cannot be after date_to.")

    async def _fetch_rep_report(
        rep_id: int, date_from: date | None, date_to: date | None
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        _validate_date_range(date_from, date_to)
        rep, reqs, tras = await asyncio.gather(
            run_in_threadpool(db.get_representative, rep_id),
            run_in_threadpool(db.list_requirements, rep_id, date_from, date_to),
            run_in_threadpool(db.list_transactions, rep_id, date_from, date_to),
        )
        return rep, build_compliance_report(rep, reqs, tras)

    @app.get("/api/reports")
    async def list_all_reports(
        date_from: date | None = Query(default=None),
        date_to: date | None = Query(default=None),
        _manager: dict[str, Any] = Depends(require_manager),
    ) -> list[dict[str, Any]]:
        _validate_date_range(date_from, date_to)
        reps, all_reqs, all_tras = await asyncio.gather(
            run_in_threadpool(db.list_representatives),
            run_in_threadpool(db.list_requirements, None, date_from, date_to),
            run_in_threadpool(db.list_transactions, None, date_from, date_to),
        )
        reqs_by_rep: dict[int, list[dict[str, Any]]] = defaultdict(list)
        for req in all_reqs:
            reqs_by_rep[req["rep_id"]].append(req)
        tras_by_rep: dict[int, list[dict[str, Any]]] = defaultdict(list)
        for tra in all_tras:
            tras_by_rep[tra["rep_id"]].append(tra)
        return [
            build_compliance_report(rep, reqs_by_rep[rep["id"]], tras_by_rep[rep["id"]])
            for rep in reps
        ]

    @app.get("/api/reports/{rep_id}")
    async def get_rep_report(
        rep_id: int,
        date_from: date | None = Query(default=None),
        date_to: date | None = Query(default=None),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        if user["role"] == "rep" and user["rep_id"] != rep_id:
            raise HTTPException(status_code=403, detail="Access denied.")
        _rep, report = await _fetch_rep_report(rep_id, date_from, date_to)
        return report

    @app.get("/api/reports/{rep_id}/export.csv")
    async def export_rep_report_csv(
        rep_id: int,
        date_from: date | None = Query(default=None),
        date_to: date | None = Query(default=None),
        _manager: dict[str, Any] = Depends(require_manager),
    ) -> Response:
        rep, report = await _fetch_rep_report(rep_id, date_from, date_to)
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "Representative",
                "Territory",
                "Doctor",
                "Status",
                "Medicine",
                "Required Samples",
                "Required Date",
                "Delivered Samples",
                "Delivery Date",
            ]
        )
        rep_name = report["representative"]["name"]
        loc_name = report["representative"]["location_name"]

        def _append_row(
            doc_name: str,
            status_label: str,
            medicine: str,
            req_samples: int,
            req_date: str,
            deliv_samples: int,
            deliv_date: str,
        ) -> None:
            writer.writerow(
                [
                    _csv_cell(rep_name),
                    _csv_cell(loc_name),
                    _csv_cell(doc_name),
                    status_label,
                    _csv_cell(medicine),
                    req_samples,
                    _csv_cell(req_date),
                    deliv_samples,
                    _csv_cell(deliv_date),
                ]
            )

        for doc in report["doctors"]:
            doc_name = doc["doctor"]
            for item in doc["fulfilled"]:
                _append_row(
                    doc_name, "Fulfilled", item["medicine"],
                    item["sample_count"], item["date"], item["sample_count"], item["date"],
                )
            for item in doc["missing"]:
                _append_row(
                    doc_name, "Missing", item["medicine"],
                    item["sample_count"], item["date"], 0, "",
                )
            for item in doc["date_mismatches"]:
                _append_row(
                    doc_name, "Date Mismatch", item["medicine"],
                    item["sample_count"], item["required_date"],
                    item["sample_count"], item["given_date"],
                )
            for item in doc["partial_mismatches"]:
                req_item, giv_item = item["required"], item["given"]
                _append_row(
                    doc_name, "Partial Mismatch", req_item["medicine"],
                    req_item["sample_count"], req_item["date"],
                    giv_item["sample_count"], giv_item["date"],
                )
            for item in doc["extra"]:
                _append_row(
                    doc_name, "Extra Delivery", item["medicine"],
                    0, "", item["sample_count"], item["date"],
                )
        filename = f"compliance_report_{rep['code']}.csv"
        return Response(
            content=buf.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    # --- Bug Reports (Submit: any signed-in user; Inbox/Manage: Admin) ---

    @app.post("/api/bug-reports", response_model=BugReportOut, status_code=201)
    async def submit_bug_report(
        device_info: str = Form(...),
        surface: str = Form(...),
        description: str = Form(...),
        attachment: UploadFile | None = File(default=None),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        # Validate text fields before reading up to 25 MB of attachment data
        if surface not in ("app", "website"):
            raise ValidationError("Surface must be 'app' or 'website'.")
        if not device_info.strip():
            raise ValidationError("Device information cannot be empty.")
        cleaned_desc = description.strip()
        if not cleaned_desc:
            raise ValidationError("Issue description cannot be empty.")
        if len(cleaned_desc) > 2000:
            raise ValidationError("Issue description cannot exceed 2000 characters.")

        stored_name: str | None = None
        safe_original_name: str | None = None
        content_type: str | None = None
        data: bytes | None = None

        if attachment is not None and attachment.filename:
            content_type = (attachment.content_type or "").lower()
            if content_type not in ALLOWED_BUG_ATTACHMENT_TYPES:
                raise ValidationError(
                    "Attachment must be a JPG, PNG, WEBP image or MP4, WEBM, MOV video."
                )
            chunks: list[bytes] = []
            total_bytes = 0
            while True:
                chunk = await attachment.read(64 * 1024)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > MAX_BUG_ATTACHMENT_BYTES:
                    raise ValidationError("Attachment exceeds the 25 MB size limit.")
                chunks.append(chunk)
            data = b"".join(chunks)
            if not data:
                raise ValidationError("Uploaded attachment is empty.")
            if not verify_file_signature(data, content_type):
                raise ValidationError(
                    "Uploaded file contents do not match its declared image/video format."
                )
            ext = ALLOWED_BUG_ATTACHMENT_TYPES[content_type]
            stored_name = f"bug_{uuid.uuid4().hex}{ext}"
            safe_original_name = Path(attachment.filename).name[:180] or f"bug{ext}"

        def _persist_bug() -> dict[str, Any]:
            if stored_name is not None and data is not None and content_type is not None:
                _store_upload(stored_name, content_type, data)
            try:
                return db.create_bug_report(
                    user_id=user["id"],
                    reporter_email=user["email"],
                    reporter_role=user["role"],
                    device_info=device_info,
                    surface=surface,
                    description=description,
                    attachment_filename=stored_name,
                    attachment_original_name=safe_original_name,
                    attachment_content_type=content_type,
                )
            except Exception:
                if stored_name is not None:
                    _remove_upload(stored_name)
                raise

        return await run_in_threadpool(_persist_bug)

    @app.get("/api/bug-reports", response_model=list[BugReportOut])
    def list_bug_reports(
        status: str | None = Query(default=None),
        _admin: dict[str, Any] = Depends(require_admin),
    ) -> list[dict[str, Any]]:
        return db.list_bug_reports(status=status)

    @app.patch("/api/bug-reports/{bug_id}", response_model=BugReportOut)
    def update_bug_report_status(
        bug_id: int,
        payload: BugReportStatusUpdate,
        _admin: dict[str, Any] = Depends(require_admin),
    ) -> dict[str, Any]:
        return db.update_bug_report_status(bug_id, payload.status)

    @app.get("/api/bug-reports/{bug_id}/attachment")
    def get_bug_report_attachment(
        bug_id: int,
        _admin: dict[str, Any] = Depends(require_admin),
    ) -> Response:
        report = db.get_bug_report(bug_id)
        if not report["attachment_filename"]:
            raise HTTPException(status_code=404, detail="No attachment for this bug report.")
        return _serve_upload(
            report["attachment_filename"],
            report["attachment_original_name"] or report["attachment_filename"],
            report["attachment_content_type"] or "application/octet-stream",
            "Attachment file not found.",
        )

    # --- Static Frontend ---

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

        @app.get("/", include_in_schema=False)
        def serve_index() -> FileResponse:
            index_file = STATIC_DIR / "index.html"
            if not index_file.exists():
                raise HTTPException(status_code=404, detail="UI not found")
            return FileResponse(index_file)

        @app.get("/manifest.webmanifest", include_in_schema=False)
        def serve_manifest() -> FileResponse:
            manifest_file = STATIC_DIR / "manifest.webmanifest"
            if not manifest_file.exists():
                raise HTTPException(status_code=404, detail="Manifest not found")
            return FileResponse(manifest_file, media_type="application/manifest+json")

        @app.get("/sw.js", include_in_schema=False)
        def serve_service_worker() -> FileResponse:
            sw_file = STATIC_DIR / "sw.js"
            if not sw_file.exists():
                raise HTTPException(status_code=404, detail="Service worker not found")
            return FileResponse(
                sw_file,
                media_type="application/javascript",
                headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"},
            )

    return app


def run() -> None:
    """Console entry point to start the web server."""
    settings = Settings.from_env()
    worker_count = settings.workers if settings.is_postgres else 1
    uvicorn.run(
        "rep_checker.app:create_app",
        factory=True,
        host=settings.host,
        port=settings.port,
        workers=worker_count,
        reload=False,
        proxy_headers=True,
        forwarded_allow_ips="*",
    )
