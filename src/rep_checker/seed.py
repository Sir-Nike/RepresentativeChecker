"""Seed RepresentativeChecker (PostgreSQL or SQLite) with realistic demo data."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from pathlib import Path

from rep_checker.config import Settings
from rep_checker.db import ConflictError, Database

SAMPLE_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00"
    b"\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
)
SAMPLE_JPG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
SAMPLE_PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


def _write_proof(upload_dir: Path, ext: str, content: bytes, prefix: str = "seed") -> str:
    fname = f"{prefix}_{uuid.uuid4().hex}{ext}"
    (upload_dir / fname).write_bytes(content)
    return fname


def seed_demo_data() -> None:
    settings = Settings.from_env()
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    db = Database(
        settings.database_url,
        pool_min=settings.db_pool_min,
        pool_max=settings.db_pool_max,
    )
    try:
        db.ensure_default_admin(settings.admin_email, settings.admin_password)

        if db.list_locations():
            print("Database already contains data; skipping seed to avoid duplicates.")
            return

        # 1. Managers
        mgr1 = db.create_user("manager1@repchecker.local", "manager123", "manager")
        mgr2 = db.create_user("manager2@repchecker.local", "manager123", "manager")

        # 2. Cities (Locations with real WGS-84 coordinates & geofence radii)
        city_specs = [
            ("Mumbai", 19.0760, 72.8777, 25.0),
            ("Bengaluru", 12.9716, 77.5946, 25.0),
            ("Delhi", 28.6139, 77.2090, 30.0),
            ("Chennai", 13.0827, 80.2707, 25.0),
            ("Hyderabad", 17.3850, 78.4867, 25.0),
            ("Pune", 18.5204, 73.8567, 20.0),
        ]
        locs = {
            name: db.create_location(name, latitude=lat, longitude=lon, radius_km=rad)
            for name, lat, lon, rad in city_specs
        }

        # 3. Medicines
        med_names = [
            "Amoxicillin 500mg",
            "Atorvastatin 20mg",
            "Metformin 850mg",
            "Omeprazole 20mg",
            "Azithromycin 250mg",
            "Amlodipine 5mg",
            "Paracetamol 650mg",
            "Montelukast 10mg",
        ]
        meds = {name: db.create_medicine(name) for name in med_names}

        # 4. Doctors (2 per city with realistic clinic GPS offsets)
        doc_specs = [
            ("Sarah Sharma", "Mumbai", 19.0765, 72.8782),
            ("Vikram Desai", "Mumbai", 19.0820, 72.8850),
            ("Priya Nair", "Bengaluru", 12.9740, 77.5980),
            ("Karthik Rao", "Bengaluru", 12.9680, 77.5910),
            ("Ananya Verma", "Delhi", 28.6180, 77.2120),
            ("Rohan Malhotra", "Delhi", 28.6100, 77.2050),
            ("Meera Iyer", "Chennai", 13.0850, 80.2730),
            ("Arjun Reddy", "Hyderabad", 17.3880, 78.4890),
            ("Sneha Kulkarni", "Pune", 18.5220, 73.8590),
        ]
        docs = {
            name: db.create_doctor(name, locs[city]["id"], latitude=lat, longitude=lon)
            for name, city, lat, lon in doc_specs
        }

        # 5. Representatives (1 per city, each with login credentials)
        rep_specs = [
            ("Alice Rivera", "Mumbai", "alice@repchecker.local", "alice123"),
            ("Bob Patel", "Bengaluru", "bob@repchecker.local", "bob123"),
            ("Clara Sen", "Delhi", "clara@repchecker.local", "clara123"),
            ("Deepak Menon", "Chennai", "deepak@repchecker.local", "deepak123"),
            ("Eshan Gupta", "Hyderabad", "eshan@repchecker.local", "eshan123"),
            ("Farah Joshi", "Pune", "farah@repchecker.local", "farah123"),
        ]
        reps = {
            email.split("@", 1)[0]: db.create_representative(
                name, locs[city]["id"], email=email, password=pw
            )
            for name, city, email, pw in rep_specs
        }

        today = date.today()
        d0 = today.isoformat()
        d1 = (today - timedelta(days=1)).isoformat()
        d2 = (today - timedelta(days=2)).isoformat()
        d3 = (today + timedelta(days=2)).isoformat()

        # 6. Multi-medicine visits & single requirements assigned by manager1 & manager2
        alice_batch = db.create_requirements_batch(
            rep_id=reps["alice"]["id"],
            doctor_id=docs["Sarah Sharma"]["id"],
            required_date=d2,
            items=[
                (meds["Amoxicillin 500mg"]["id"], 20),
                (meds["Atorvastatin 20mg"]["id"], 15),
            ],
            created_by=mgr1["id"],
        )
        alice_req_unclaimed = db.create_requirement(
            reps["alice"]["id"],
            docs["Vikram Desai"]["id"],
            meds["Metformin 850mg"]["id"],
            10,
            d3,
            created_by=mgr2["id"],
        )

        bob_batch = db.create_requirements_batch(
            rep_id=reps["bob"]["id"],
            doctor_id=docs["Priya Nair"]["id"],
            required_date=d1,
            items=[
                (meds["Omeprazole 20mg"]["id"], 25),
                (meds["Amlodipine 5mg"]["id"], 12),
            ],
            created_by=mgr1["id"],
        )
        bob_req_pending = db.create_requirement(
            reps["bob"]["id"],
            docs["Karthik Rao"]["id"],
            meds["Paracetamol 650mg"]["id"],
            30,
            d0,
            created_by=mgr2["id"],
        )

        clara_req_far = db.create_requirement(
            reps["clara"]["id"],
            docs["Ananya Verma"]["id"],
            meds["Azithromycin 250mg"]["id"],
            15,
            d1,
            created_by=mgr1["id"],
        )
        clara_req_missing = db.create_requirement(
            reps["clara"]["id"],
            docs["Rohan Malhotra"]["id"],
            meds["Montelukast 10mg"]["id"],
            10,
            d0,
            created_by=mgr2["id"],
        )

        deepak_req = db.create_requirement(
            reps["deepak"]["id"],
            docs["Meera Iyer"]["id"],
            meds["Amoxicillin 500mg"]["id"],
            18,
            d1,
            created_by=mgr1["id"],
        )
        eshan_req = db.create_requirement(
            reps["eshan"]["id"],
            docs["Arjun Reddy"]["id"],
            meds["Metformin 850mg"]["id"],
            20,
            d0,
            created_by=mgr2["id"],
        )
        db.create_requirement(
            reps["farah"]["id"],
            docs["Sneha Kulkarni"]["id"],
            meds["Atorvastatin 20mg"]["id"],
            10,
            d3,
            created_by=mgr1["id"],
        )

        # 7. Claims (GPS-verified approved, date-mismatch approved, out-of-range pending, rejected)
        # Alice: 1st medicine exact + GPS verified -> approved
        c1 = db.create_claim(
            requirement_id=alice_batch[0]["id"],
            rep_id=reps["alice"]["id"],
            sample_count=20,
            delivery_date=d2,
            notes="Signed clinic receipt from Dr. Sharma's front desk",
            proof_filename=_write_proof(settings.upload_dir, ".png", SAMPLE_PNG),
            proof_original_name="sharma_amox_receipt.png",
            proof_content_type="image/png",
            latitude=19.0767,
            longitude=72.8784,
            location_accuracy_m=14.0,
        )
        db.review_claim(c1["id"], "approved", mgr1["id"], "On-site GPS and receipt verified.")

        # Alice: 2nd medicine delivered 1 day late + GPS verified -> approved (shows date mismatch)
        c2 = db.create_claim(
            requirement_id=alice_batch[1]["id"],
            rep_id=reps["alice"]["id"],
            sample_count=15,
            delivery_date=d1,
            notes="Clinic was closed earlier; delivered next morning",
            proof_filename=_write_proof(settings.upload_dir, ".pdf", SAMPLE_PDF),
            proof_original_name="sharma_atorv_receipt.pdf",
            proof_content_type="application/pdf",
            latitude=19.0764,
            longitude=72.8781,
            location_accuracy_m=18.5,
        )
        db.review_claim(c2["id"], "approved", mgr1["id"], "Approved with 1-day delay.")

        # Bob: 1st medicine exact + GPS verified -> approved
        c3 = db.create_claim(
            requirement_id=bob_batch[0]["id"],
            rep_id=reps["bob"]["id"],
            sample_count=25,
            delivery_date=d1,
            notes="Handed to Dr. Nair",
            proof_filename=_write_proof(settings.upload_dir, ".jpg", SAMPLE_JPG),
            proof_original_name="nair_omep.jpg",
            proof_content_type="image/jpeg",
            latitude=12.9742,
            longitude=77.5981,
            location_accuracy_m=12.0,
        )
        db.review_claim(c3["id"], "approved", mgr2["id"], "Verified.")

        # Bob: 2nd medicine rejected (blurry photo) -> awaiting resubmission
        c4 = db.create_claim(
            requirement_id=bob_batch[1]["id"],
            rep_id=reps["bob"]["id"],
            sample_count=12,
            delivery_date=d1,
            notes="Quick photo at reception",
            proof_filename=_write_proof(settings.upload_dir, ".jpg", SAMPLE_JPG),
            proof_original_name="blurry_receipt.jpg",
            proof_content_type="image/jpeg",
            latitude=12.9739,
            longitude=77.5979,
            location_accuracy_m=20.0,
        )
        db.review_claim(
            c4["id"], "rejected", mgr1["id"], "Receipt stamp unreadable; please retake."
        )

        # Bob: 3rd requirement pending review with on-site GPS
        db.create_claim(
            requirement_id=bob_req_pending["id"],
            rep_id=reps["bob"]["id"],
            sample_count=30,
            delivery_date=d0,
            notes="Signed by clinic nurse",
            proof_filename=_write_proof(settings.upload_dir, ".png", SAMPLE_PNG),
            proof_original_name="rao_paracetamol.png",
            proof_content_type="image/png",
            latitude=12.9682,
            longitude=77.5912,
            location_accuracy_m=10.5,
        )

        # Clara: pending review with OUT-OF-RANGE GPS (submitted from Mumbai instead of Delhi!)
        db.create_claim(
            requirement_id=clara_req_far["id"],
            rep_id=reps["clara"]["id"],
            sample_count=15,
            delivery_date=d1,
            notes="Uploaded later from hotel",
            proof_filename=_write_proof(settings.upload_dir, ".png", SAMPLE_PNG),
            proof_original_name="verma_azithro.png",
            proof_content_type="image/png",
            latitude=19.0760,
            longitude=72.8777,
            location_accuracy_m=22.0,
        )

        # Deepak: partial quantity (14 instead of 18) -> approved (shows partial mismatch)
        c7 = db.create_claim(
            requirement_id=deepak_req["id"],
            rep_id=reps["deepak"]["id"],
            sample_count=14,
            delivery_date=d1,
            notes="Only 14 packs available in car stock",
            proof_filename=_write_proof(settings.upload_dir, ".pdf", SAMPLE_PDF),
            proof_original_name="iyer_amox.pdf",
            proof_content_type="application/pdf",
            latitude=13.0852,
            longitude=80.2731,
            location_accuracy_m=15.0,
        )
        db.review_claim(c7["id"], "approved", mgr1["id"], "Partial delivery logged.")

        # Eshan: pending review with NO GPS attached
        db.create_claim(
            requirement_id=eshan_req["id"],
            rep_id=reps["eshan"]["id"],
            sample_count=20,
            delivery_date=d0,
            notes="Basement clinic had no GPS signal",
            proof_filename=_write_proof(settings.upload_dir, ".jpg", SAMPLE_JPG),
            proof_original_name="reddy_metformin.jpg",
            proof_content_type="image/jpeg",
        )

        # 8. Sample Bug Reports for the Admin Inbox
        db.create_bug_report(
            user_id=None,
            reporter_email="alice@repchecker.local",
            reporter_role="rep",
            device_info="Android Chrome (390x844)",
            surface="app",
            description="Inside basement clinics, Capture GPS takes ~10 seconds before timing out. Would be helpful to show a retry hint.",
            attachment_filename=_write_proof(settings.upload_dir, ".png", SAMPLE_PNG, prefix="bug"),
            attachment_original_name="gps_timeout_screenshot.png",
            attachment_content_type="image/png",
        )
        db.create_bug_report(
            user_id=mgr1["id"],
            reporter_email="manager1@repchecker.local",
            reporter_role="manager",
            device_info="Linux Chrome (1440x900)",
            surface="website",
            description="When filtering Verification Queue by Out of Range, it would be nice to also filter by city name.",
        )

        # Keep unused references clear
        _ = (alice_req_unclaimed, clara_req_missing, mgr2)

        print("Demo database seeded successfully!")
        print("Accounts:")
        print(f"  Admin:    {settings.admin_email} / {settings.admin_password}")
        print(
            "  Managers: manager1@repchecker.local / manager123, manager2@repchecker.local / manager123"
        )
        print(
            "  Reps:     alice@repchecker.local / alice123, bob@repchecker.local / bob123, "
            "clara@repchecker.local / clara123, deepak@repchecker.local / deepak123, "
            "eshan@repchecker.local / eshan123, farah@repchecker.local / farah123"
        )
    except ConflictError as exc:
        print(f"Seed skipped due to existing data: {exc}")
    finally:
        db.close()


if __name__ == "__main__":
    seed_demo_data()
