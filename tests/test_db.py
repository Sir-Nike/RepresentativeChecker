"""Tests for SQLite repository and domain validation."""

from __future__ import annotations

import pytest

from rep_checker.db import ConflictError, Database, NotFoundError, ValidationError


def test_crud_and_codes(tmp_path):
    db = Database(tmp_path / "test.db")

    loc = db.create_location("Downtown")
    assert loc["code"] == "LOC0001"
    assert loc["name"] == "Downtown"

    med = db.create_medicine("Amoxicillin")
    assert med["code"] == "MED0001"

    doc = db.create_doctor("Smith", loc["id"])
    assert doc["code"] == "DOC0001"
    assert doc["location_name"] == "Downtown"

    rep = db.create_representative("Alice", loc["id"])
    assert rep["code"] == "REP0001"

    req = db.create_requirement(rep["id"], doc["id"], med["id"], 10, "2026-05-01")
    assert req["code"] == "REQ0001"
    assert req["date"] == "2026-05-01"

    tra = db.create_transaction(rep["id"], doc["id"], med["id"], 10, "2026-05-01")
    assert tra["code"] == "TRA0001"

    # Foreign key restriction prevents deleting referenced location
    with pytest.raises(ConflictError):
        db.delete_location(loc["id"])

    db.delete_transaction(tra["id"])
    db.delete_requirement(req["id"])
    db.delete_doctor(doc["id"])
    db.delete_representative(rep["id"])
    db.delete_medicine(med["id"])
    db.delete_location(loc["id"])

    assert db.list_locations() == []


def test_validation_errors(tmp_path):
    db = Database(tmp_path / "test.db")

    with pytest.raises(ValidationError):
        db.create_location("   ")

    loc1 = db.create_location("North")
    loc2 = db.create_location("South")
    med = db.create_medicine("Ibuprofen")
    doc = db.create_doctor("Patel", loc1["id"])
    rep = db.create_representative("Bob", loc2["id"])

    with pytest.raises(ValidationError, match="same location"):
        db.create_transaction(rep["id"], doc["id"], med["id"], 5, "2026-05-01")

    rep_same = db.create_representative("Carol", loc1["id"])
    with pytest.raises(ValidationError, match="negative"):
        db.create_requirement(rep_same["id"], doc["id"], med["id"], -1, "2026-05-01")

    with pytest.raises(NotFoundError):
        db.delete_location(9999)
