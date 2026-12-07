"""Pydantic schemas for FastAPI request and response payloads."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=254)
    password: str = Field(..., min_length=1, max_length=128)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=128)
    new_password: str = Field(..., min_length=4, max_length=128)


class AdminResetPasswordRequest(BaseModel):
    new_password: str = Field(..., min_length=4, max_length=128)


class UserOut(BaseModel):
    id: int
    email: str
    role: Literal["admin", "manager", "rep"]
    rep_id: int | None = None
    rep_name: str | None = None


class UserCreate(BaseModel):
    email: str = Field(..., min_length=3, max_length=254)
    password: str = Field(..., min_length=4, max_length=128)
    role: Literal["admin", "manager", "rep"]
    rep_id: int | None = None


class LoginResponse(BaseModel):
    token: str
    user: UserOut


class LocationCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    latitude: float | None = Field(default=None, ge=-90.0, le=90.0)
    longitude: float | None = Field(default=None, ge=-180.0, le=180.0)
    radius_km: float = Field(default=25.0, gt=0.0, le=500.0)


class LocationOut(BaseModel):
    id: int
    code: str
    name: str
    latitude: float | None = None
    longitude: float | None = None
    radius_km: float = 25.0


class MedicineCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)


class MedicineOut(BaseModel):
    id: int
    code: str
    name: str


class DoctorCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    location_id: int
    latitude: float | None = Field(default=None, ge=-90.0, le=90.0)
    longitude: float | None = Field(default=None, ge=-180.0, le=180.0)


class DoctorOut(BaseModel):
    id: int
    code: str
    name: str
    location_id: int
    location_name: str
    latitude: float | None = None
    longitude: float | None = None


class RepresentativeCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    location_id: int
    email: str | None = Field(default=None, max_length=254)
    password: str | None = Field(default=None, max_length=128)


class RepresentativeOut(BaseModel):
    id: int
    code: str
    name: str
    location_id: int
    location_name: str
    email: str | None = None


class DeliveryCreate(BaseModel):
    rep_id: int
    doctor_id: int
    medicine_id: int
    sample_count: int = Field(..., ge=0, le=1_000_000)
    date: date


class BatchMedicineItem(BaseModel):
    medicine_id: int
    sample_count: int = Field(..., ge=0, le=1_000_000)


class RequirementBatchCreate(BaseModel):
    rep_id: int
    doctor_id: int
    date: date
    items: list[BatchMedicineItem] = Field(..., min_length=1, max_length=50)


class TransactionBatchCreate(BaseModel):
    rep_id: int
    doctor_id: int
    date: date
    items: list[BatchMedicineItem] = Field(..., min_length=1, max_length=50)


class DeliveryOut(BaseModel):
    id: int
    code: str
    rep_id: int
    rep_name: str
    doctor_id: int
    doctor_name: str
    medicine_id: int
    medicine_name: str
    sample_count: int
    location_id: int
    location_name: str
    date: str


class RepRequirementOut(DeliveryOut):
    claim_status: Literal["unclaimed", "pending", "approved", "rejected"]
    latest_claim_id: int | None = None
    latest_review_notes: str = ""


class ClaimOut(BaseModel):
    id: int
    code: str
    requirement_id: int
    requirement_code: str
    rep_id: int
    rep_name: str
    doctor_id: int
    doctor_name: str
    medicine_id: int
    medicine_name: str
    location_name: str
    required_sample_count: int
    required_date: str
    sample_count: int
    delivery_date: str
    notes: str
    proof_original_name: str
    proof_content_type: str
    proof_url: str
    latitude: float | None = None
    longitude: float | None = None
    location_accuracy_m: float | None = None
    distance_km: float | None = None
    location_verified: bool | None = None
    location_status: Literal["verified", "out_of_range", "unverified"] = "unverified"
    status: Literal["pending", "approved", "rejected"]
    review_notes: str
    reviewed_by_email: str | None = None
    reviewed_at: str | None = None
    transaction_id: int | None = None
    transaction_code: str | None = None
    created_at: str


class ClaimReviewRequest(BaseModel):
    decision: Literal["approved", "rejected"]
    review_notes: str = Field(default="", max_length=500)


class BugReportOut(BaseModel):
    id: int
    code: str
    user_id: int | None = None
    reporter_email: str
    reporter_role: str
    device_info: str
    surface: Literal["app", "website"]
    description: str
    attachment_original_name: str | None = None
    attachment_content_type: str | None = None
    attachment_url: str | None = None
    status: Literal["open", "in_progress", "resolved"]
    created_at: str


class BugReportStatusUpdate(BaseModel):
    status: Literal["open", "in_progress", "resolved"]
