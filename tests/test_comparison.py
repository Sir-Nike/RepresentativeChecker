"""Tests for compliance comparison logic."""

from __future__ import annotations

from rep_checker.comparison import build_compliance_report


def _entry(doctor: str, medicine: str, count: int, location: str, entry_date: str) -> dict:
    return {
        "doctor_name": doctor,
        "medicine_name": medicine,
        "sample_count": count,
        "location_name": location,
        "date": entry_date,
    }


def test_unvisited_doctor_is_reported_as_missing():
    rep = {"id": 1, "code": "REP0001", "name": "Alice", "location_name": "North"}
    requirements = [_entry("NeverVisited", "MedA", 5, "North", "2026-05-01")]
    transactions: list[dict] = []

    report = build_compliance_report(rep, requirements, transactions)
    assert report["summary"]["total_requirements"] == 1
    assert report["summary"]["fulfilled"] == 0
    assert report["summary"]["missing"] == 1
    assert report["summary"]["compliance_rate"] == 0.0
    assert len(report["doctors"]) == 1
    assert report["doctors"][0]["doctor"] == "NeverVisited"
    assert len(report["doctors"][0]["missing"]) == 1


def test_exact_date_partial_and_extra_classification():
    rep = {"id": 1, "code": "REP0001", "name": "Alice", "location_name": "North"}
    requirements = [
        _entry("Smith", "MedExact", 10, "North", "2026-05-01"),
        _entry("Smith", "MedDate", 5, "North", "2026-05-02"),
        _entry("Smith", "MedCount", 8, "North", "2026-05-03"),
    ]
    transactions = [
        _entry("Smith", "MedExact", 10, "North", "2026-05-01"),
        _entry("Smith", "MedDate", 5, "North", "2026-05-05"),
        _entry("Smith", "MedCount", 4, "North", "2026-05-03"),
        _entry("Smith", "MedExtra", 2, "North", "2026-05-04"),
    ]

    report = build_compliance_report(rep, requirements, transactions)
    s = report["summary"]
    assert s["total_requirements"] == 3
    assert s["fulfilled"] == 1
    assert s["date_mismatches"] == 1
    assert s["partial_mismatches"] == 1
    assert s["extra"] == 1
    assert s["missing"] == 0
    assert s["compliance_rate"] == 33.3
