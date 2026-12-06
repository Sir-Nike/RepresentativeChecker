"""Comparison logic between required deliveries and actual transactions."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class DeliveryItem:
    medicine: str
    sample_count: int
    location: str
    date: str


def _to_item(record: dict[str, Any]) -> DeliveryItem:
    return DeliveryItem(
        medicine=str(record["medicine_name"]),
        sample_count=int(record["sample_count"]),
        location=str(record["location_name"]),
        date=str(record["date"]),
    )


def build_compliance_report(
    representative: dict[str, Any],
    requirements: list[dict[str, Any]],
    transactions: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compare a representative's requirements against actual transactions.

    Includes the union of doctors across both requirements and transactions so
    that unvisited doctors with pending requirements are always reported.
    """
    req_by_doctor: dict[str, list[DeliveryItem]] = defaultdict(list)
    tra_by_doctor: dict[str, list[DeliveryItem]] = defaultdict(list)

    for row in requirements:
        req_by_doctor[row["doctor_name"]].append(_to_item(row))
    for row in transactions:
        tra_by_doctor[row["doctor_name"]].append(_to_item(row))

    all_doctors = sorted(set(req_by_doctor.keys()) | set(tra_by_doctor.keys()))

    doctor_reports: list[dict[str, Any]] = []
    total_requirements = 0
    total_fulfilled = 0
    total_missing = 0
    total_date_mismatches = 0
    total_partial_mismatches = 0
    total_extra = 0

    for doctor in all_doctors:
        req_counter = Counter(req_by_doctor.get(doctor, []))
        tra_counter = Counter(tra_by_doctor.get(doctor, []))

        # 1. Exact matches (multiset intersection)
        exact_matches = req_counter & tra_counter
        remaining_reqs = list((req_counter - exact_matches).elements())
        remaining_tras = list((tra_counter - exact_matches).elements())

        fulfilled_list = [asdict(item) for item in exact_matches.elements()]

        # 2. Date mismatches: same medicine, sample_count, location; different date
        date_mismatches: list[dict[str, Any]] = []
        unmatched_reqs: list[DeliveryItem] = []
        used_tra_indices: set[int] = set()

        for req in remaining_reqs:
            matched_idx = None
            for idx, tra in enumerate(remaining_tras):
                if idx in used_tra_indices:
                    continue
                if (
                    tra.medicine == req.medicine
                    and tra.sample_count == req.sample_count
                    and tra.location == req.location
                ):
                    matched_idx = idx
                    break
            if matched_idx is not None:
                used_tra_indices.add(matched_idx)
                tra = remaining_tras[matched_idx]
                date_mismatches.append(
                    {
                        "medicine": req.medicine,
                        "sample_count": req.sample_count,
                        "location": req.location,
                        "required_date": req.date,
                        "given_date": tra.date,
                    }
                )
            else:
                unmatched_reqs.append(req)

        leftover_tras = [
            tra for idx, tra in enumerate(remaining_tras) if idx not in used_tra_indices
        ]

        # 3. Partial mismatches: same medicine, different count/location/date
        partial_mismatches: list[dict[str, Any]] = []
        missing_reqs: list[DeliveryItem] = []
        used_leftover_indices: set[int] = set()

        for req in unmatched_reqs:
            matched_idx = None
            for idx, tra in enumerate(leftover_tras):
                if idx in used_leftover_indices:
                    continue
                if tra.medicine == req.medicine:
                    matched_idx = idx
                    break
            if matched_idx is not None:
                used_leftover_indices.add(matched_idx)
                partial_mismatches.append(
                    {
                        "required": asdict(req),
                        "given": asdict(leftover_tras[matched_idx]),
                    }
                )
            else:
                missing_reqs.append(req)

        extra_tras = [
            tra for idx, tra in enumerate(leftover_tras) if idx not in used_leftover_indices
        ]

        doc_req_count = len(req_by_doctor.get(doctor, []))
        doc_fulfilled_count = len(fulfilled_list)
        total_requirements += doc_req_count
        total_fulfilled += doc_fulfilled_count
        total_missing += len(missing_reqs)
        total_date_mismatches += len(date_mismatches)
        total_partial_mismatches += len(partial_mismatches)
        total_extra += len(extra_tras)

        doctor_reports.append(
            {
                "doctor": doctor,
                "fulfilled": fulfilled_list,
                "missing": [asdict(item) for item in missing_reqs],
                "date_mismatches": date_mismatches,
                "partial_mismatches": partial_mismatches,
                "extra": [asdict(item) for item in extra_tras],
            }
        )

    compliance_rate = (
        round((total_fulfilled / total_requirements) * 100, 1) if total_requirements > 0 else 100.0
    )

    return {
        "representative": representative,
        "summary": {
            "total_requirements": total_requirements,
            "fulfilled": total_fulfilled,
            "missing": total_missing,
            "date_mismatches": total_date_mismatches,
            "partial_mismatches": total_partial_mismatches,
            "extra": total_extra,
            "compliance_rate": compliance_rate,
        },
        "doctors": doctor_reports,
    }
