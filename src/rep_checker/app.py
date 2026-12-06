"""FastAPI web application for RepresentativeChecker."""

from __future__ import annotations

import time
import uuid
from collections import defaultdict, deque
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
from fastapi.responses import FileResponse, JSONResponse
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
    resolved_db_path = Path(db_path) if db_path is not None else settings.database_path
    resolved_upload_dir = Path(upload_dir) if upload_dir is not None else settings.upload_dir
    resolved_upload_dir.mkdir(parents=True, exist_ok=True)

    db = Database(resolved_db_path)
    db.ensure_default_manager(settings.admin_username, settings.admin_password)

    app = FastAPI(
        title="RepresentativeChecker",
        description="Track, verify, and audit medical representative sample deliveries.",
        version="1.1.0",
    )
    app.state.db = db
    app.state.upload_dir = resolved_upload_dir

    # Sliding-window rate limiter for failed logins (10 attempts per 5 minutes per IP+user)
    login_failures: dict[str, deque[float]] = defaultdict(deque)
    rate_limit_window = 300.0
    rate_limit_max = 10

    @app.middleware("http")
    async def add_security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if not request.url.path.startswith(("/docs", "/redoc", "/openapi.json")):
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; "
                "img-src 'self' blob: data:; "
                "style-src 'self' 'unsafe-inline'; "
                "script-src 'self'; "
                "frame-ancestors 'none'; "
                "base-uri 'self'"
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

    def require_manager(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        if user["role"] != "manager":
            raise HTTPException(status_code=403, detail="Manager privileges required.")
        return user

    def require_rep(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        if user["role"] != "rep" or user["rep_id"] is None:
            raise HTTPException(status_code=403, detail="Representative account required.")
        return user

    # --- Health ---

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    # --- Authentication ---

    @app.post("/api/auth/login", response_model=LoginResponse)
    def login(
        payload: LoginRequest,
        request: Request,
        response: Response,
    ) -> dict[str, Any]:
        client_ip = request.client.host if request.client else "unknown"
        bucket_key = f"{client_ip}:{payload.username.strip().lower()}"
        now = time.monotonic()
        attempts = login_failures[bucket_key]
        while attempts and now - attempts[0] > rate_limit_window:
            attempts.popleft()
        if len(attempts) >= rate_limit_max:
            raise HTTPException(
                status_code=429,
                detail="Too many failed login attempts. Please try again later.",
            )

        try:
            user = db.authenticate_user(payload.username, payload.password)
        except AuthError:
            attempts.append(now)
            raise

        attempts.clear()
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
        response.delete_cookie(SESSION_COOKIE)

    @app.get("/api/auth/me", response_model=UserOut)
    def me(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        return user

    # --- User Management (Manager) ---

    @app.get("/api/users", response_model=list[UserOut])
    def list_users(_manager: dict[str, Any] = Depends(require_manager)) -> list[dict[str, Any]]:
        return db.list_users()

    @app.post("/api/users", response_model=UserOut, status_code=201)
    def create_user(
        payload: UserCreate,
        _manager: dict[str, Any] = Depends(require_manager),
    ) -> dict[str, Any]:
        return db.create_user(
            username=payload.username,
            password=payload.password,
            role=payload.role,
            rep_id=payload.rep_id,
        )

    @app.delete("/api/users/{user_id}", status_code=204)
    def delete_user(
        user_id: int,
        manager: dict[str, Any] = Depends(require_manager),
    ) -> None:
        db.delete_user(user_id, acting_user_id=manager["id"])

    # --- Locations (Manager) ---

    @app.get("/api/locations", response_model=list[LocationOut])
    def list_locations(_manager: dict[str, Any] = Depends(require_manager)) -> list[dict[str, Any]]:
        return db.list_locations()

    @app.post("/api/locations", response_model=LocationOut, status_code=201)
    def create_location(
        payload: LocationCreate,
        _manager: dict[str, Any] = Depends(require_manager),
    ) -> dict[str, Any]:
        return db.create_location(payload.name)

    @app.delete("/api/locations/{location_id}", status_code=204)
    def delete_location(
        location_id: int,
        _manager: dict[str, Any] = Depends(require_manager),
    ) -> None:
        db.delete_location(location_id)

    # --- Medicines (Manager) ---

    @app.get("/api/medicines", response_model=list[MedicineOut])
    def list_medicines(_manager: dict[str, Any] = Depends(require_manager)) -> list[dict[str, Any]]:
        return db.list_medicines()

    @app.post("/api/medicines", response_model=MedicineOut, status_code=201)
    def create_medicine(
        payload: MedicineCreate,
        _manager: dict[str, Any] = Depends(require_manager),
    ) -> dict[str, Any]:
        return db.create_medicine(payload.name)

    @app.delete("/api/medicines/{medicine_id}", status_code=204)
    def delete_medicine(
        medicine_id: int,
        _manager: dict[str, Any] = Depends(require_manager),
    ) -> None:
        db.delete_medicine(medicine_id)

    # --- Doctors (Manager) ---

    @app.get("/api/doctors", response_model=list[DoctorOut])
    def list_doctors(_manager: dict[str, Any] = Depends(require_manager)) -> list[dict[str, Any]]:
        return db.list_doctors()

    @app.post("/api/doctors", response_model=DoctorOut, status_code=201)
    def create_doctor(
        payload: DoctorCreate,
        _manager: dict[str, Any] = Depends(require_manager),
    ) -> dict[str, Any]:
        return db.create_doctor(payload.name, payload.location_id)

    @app.delete("/api/doctors/{doctor_id}", status_code=204)
    def delete_doctor(
        doctor_id: int,
        _manager: dict[str, Any] = Depends(require_manager),
    ) -> None:
        db.delete_doctor(doctor_id)

    # --- Representatives (Manager) ---

    @app.get("/api/representatives", response_model=list[RepresentativeOut])
    def list_representatives(
        _manager: dict[str, Any] = Depends(require_manager),
    ) -> list[dict[str, Any]]:
        return db.list_representatives()

    @app.post("/api/representatives", response_model=RepresentativeOut, status_code=201)
    def create_representative(
        payload: RepresentativeCreate,
        _manager: dict[str, Any] = Depends(require_manager),
    ) -> dict[str, Any]:
        return db.create_representative(
            name=payload.name,
            location_id=payload.location_id,
            username=payload.username,
            password=payload.password,
        )

    @app.delete("/api/representatives/{rep_id}", status_code=204)
    def delete_representative(
        rep_id: int,
        _manager: dict[str, Any] = Depends(require_manager),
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
        _manager: dict[str, Any] = Depends(require_manager),
    ) -> dict[str, Any]:
        return db.create_requirement(
            rep_id=payload.rep_id,
            doctor_id=payload.doctor_id,
            medicine_id=payload.medicine_id,
            sample_count=payload.sample_count,
            required_date=payload.date,
        )

    @app.delete("/api/requirements/{requirement_id}", status_code=204)
    def delete_requirement(
        requirement_id: int,
        _manager: dict[str, Any] = Depends(require_manager),
    ) -> None:
        db.delete_requirement(requirement_id)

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
        proof: UploadFile = File(...),
        rep_user: dict[str, Any] = Depends(require_rep),
    ) -> dict[str, Any]:
        content_type = (proof.content_type or "").lower()
        if content_type not in ALLOWED_PROOF_TYPES:
            raise ValidationError("Proof file must be a JPG, PNG, WEBP image, or PDF document.")

        data = await proof.read()
        if not data:
            raise ValidationError("Uploaded proof file is empty.")
        if len(data) > settings.max_upload_bytes:
            raise ValidationError("Proof file exceeds the 5 MB size limit.")
        if not verify_file_signature(data, content_type):
            raise ValidationError(
                "Uploaded file contents do not match its declared image/PDF format."
            )

        ext = ALLOWED_PROOF_TYPES[content_type]
        stored_name = f"{uuid.uuid4().hex}{ext}"
        dest = resolved_upload_dir / stored_name
        dest.write_bytes(data)

        try:
            return db.create_claim(
                requirement_id=requirement_id,
                rep_id=rep_user["rep_id"],
                sample_count=sample_count,
                delivery_date=delivery_date,
                notes=notes,
                proof_filename=stored_name,
                proof_original_name=proof.filename or f"proof{ext}",
                proof_content_type=content_type,
            )
        except Exception:
            dest.unlink(missing_ok=True)
            raise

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
    ) -> FileResponse:
        claim = db.get_claim(claim_id)
        if user["role"] == "rep" and claim["rep_id"] != user["rep_id"]:
            raise HTTPException(status_code=403, detail="Access denied.")
        file_path = resolved_upload_dir / claim["proof_filename"]
        if not file_path.exists():
            raise HTTPException(status_code=404, detail="Proof file not found.")
        return FileResponse(
            file_path,
            media_type=claim["proof_content_type"],
            content_disposition_type="inline",
            filename=claim["proof_original_name"],
        )

    # --- Compliance Reports ---

    @app.get("/api/reports")
    def list_all_reports(
        _manager: dict[str, Any] = Depends(require_manager),
    ) -> list[dict[str, Any]]:
        reports = []
        for rep in db.list_representatives():
            reqs = db.list_requirements(rep_id=rep["id"])
            tras = db.list_transactions(rep_id=rep["id"])
            reports.append(build_compliance_report(rep, reqs, tras))
        return reports

    @app.get("/api/reports/{rep_id}")
    def get_rep_report(
        rep_id: int,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        if user["role"] == "rep" and user["rep_id"] != rep_id:
            raise HTTPException(status_code=403, detail="Access denied.")
        rep = db.get_representative(rep_id)
        reqs = db.list_requirements(rep_id=rep_id)
        tras = db.list_transactions(rep_id=rep_id)
        return build_compliance_report(rep, reqs, tras)

    # --- Static Frontend ---

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

        @app.get("/", include_in_schema=False)
        def serve_index() -> FileResponse:
            index_file = STATIC_DIR / "index.html"
            if not index_file.exists():
                raise HTTPException(status_code=404, detail="UI not found")
            return FileResponse(index_file)

    return app


app = create_app()


def run() -> None:
    """Console entry point to start the web server."""
    settings = Settings.from_env()
    uvicorn.run(
        "rep_checker.app:app",
        host=settings.host,
        port=settings.port,
        reload=False,
    )
