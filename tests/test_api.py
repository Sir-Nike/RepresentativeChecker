"""End-to-end API tests covering auth, RBAC, rep claims, proof upload, and manager approval."""

from __future__ import annotations

from fastapi.testclient import TestClient

from rep_checker.app import create_app


def _login(client: TestClient, email: str, password: str) -> dict[str, str]:
    res = client.post("/api/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200
    token = res.json()["token"]
    return {"Authorization": f"Bearer {token}"}


def test_full_manager_and_rep_verification_workflow(tmp_path):
    app = create_app(db_path=tmp_path / "api_test.db", upload_dir=tmp_path / "uploads")
    client = TestClient(app)

    assert client.get("/api/health").json() == {"status": "ok"}
    assert client.get("/").status_code == 200
    assert client.get("/api/locations").status_code == 401

    # Sign in as default admin
    mgr_headers = _login(client, "shreenikethchess@gmail.com", "Hello123!")

    loc = client.post("/api/locations", json={"name": "Central"}, headers=mgr_headers).json()
    med = client.post("/api/medicines", json={"name": "Aspirin"}, headers=mgr_headers).json()
    doc = client.post(
        "/api/doctors",
        json={"name": "House", "location_id": loc["id"]},
        headers=mgr_headers,
    ).json()
    rep = client.post(
        "/api/representatives",
        json={
            "name": "Wilson",
            "location_id": loc["id"],
            "email": "wilson@example.com",
            "password": "secret",
        },
        headers=mgr_headers,
    ).json()
    assert rep["email"] == "wilson@example.com"

    # Manager assigns a requirement
    req_res = client.post(
        "/api/requirements",
        json={
            "rep_id": rep["id"],
            "doctor_id": doc["id"],
            "medicine_id": med["id"],
            "sample_count": 12,
            "date": "2026-06-10",
        },
        headers=mgr_headers,
    )
    assert req_res.status_code == 201
    req = req_res.json()

    # Before delivery: 0% compliance, 1 missing
    report_before = client.get(f"/api/reports/{rep['id']}", headers=mgr_headers).json()
    assert report_before["summary"]["compliance_rate"] == 0.0
    assert report_before["summary"]["missing"] == 1

    # Sign in as Representative
    rep_headers = _login(client, "wilson@example.com", "secret")

    # RBAC: rep cannot access manager-only routes
    assert client.get("/api/locations", headers=rep_headers).status_code == 403
    assert client.get("/api/claims", headers=rep_headers).status_code == 403

    # Rep sees assigned requirement as unclaimed
    rep_reqs = client.get("/api/rep/requirements", headers=rep_headers).json()
    assert len(rep_reqs) == 1
    assert rep_reqs[0]["claim_status"] == "unclaimed"

    # Rep submits invalid file type -> 400
    bad_claim = client.post(
        "/api/rep/claims",
        data={
            "requirement_id": str(req["id"]),
            "sample_count": "12",
            "delivery_date": "2026-06-10",
            "notes": "Signed receipt attached",
        },
        files={"proof": ("note.txt", b"hello", "text/plain")},
        headers=rep_headers,
    )
    assert bad_claim.status_code == 400

    # Rep submits valid PNG proof
    claim_res = client.post(
        "/api/rep/claims",
        data={
            "requirement_id": str(req["id"]),
            "sample_count": "12",
            "delivery_date": "2026-06-10",
            "notes": "Blurry photo first try",
        },
        files={"proof": ("receipt.png", b"\x89PNG\r\n\x1a\nfake", "image/png")},
        headers=rep_headers,
    )
    assert claim_res.status_code == 201
    claim1 = claim_res.json()
    assert claim1["status"] == "pending"

    # Duplicate pending claim is rejected with 409
    dup_claim = client.post(
        "/api/rep/claims",
        data={
            "requirement_id": str(req["id"]),
            "sample_count": "12",
            "delivery_date": "2026-06-10",
        },
        files={"proof": ("receipt2.png", b"\x89PNG\r\n\x1a\nfake", "image/png")},
        headers=rep_headers,
    )
    assert dup_claim.status_code == 409

    # Manager can download proof and reject the first claim
    proof_res = client.get(claim1["proof_url"], headers=mgr_headers)
    assert proof_res.status_code == 200
    assert proof_res.content == b"\x89PNG\r\n\x1a\nfake"

    reject_res = client.post(
        f"/api/claims/{claim1['id']}/review",
        json={"decision": "rejected", "review_notes": "Receipt unreadable, please retake"},
        headers=mgr_headers,
    )
    assert reject_res.status_code == 200
    assert reject_res.json()["status"] == "rejected"
    assert reject_res.json()["transaction_id"] is None

    # Rep can resubmit after rejection
    claim2_res = client.post(
        "/api/rep/claims",
        data={
            "requirement_id": str(req["id"]),
            "sample_count": "12",
            "delivery_date": "2026-06-10",
            "notes": "Clear photo attached",
        },
        files={"proof": ("clear_receipt.jpg", b"\xff\xd8\xff\xe0fakejpg", "image/jpeg")},
        headers=rep_headers,
    )
    assert claim2_res.status_code == 201
    claim2 = claim2_res.json()

    # Manager approves -> automatically creates verified Transaction
    approve_res = client.post(
        f"/api/claims/{claim2['id']}/review",
        json={"decision": "approved", "review_notes": "Verified"},
        headers=mgr_headers,
    )
    assert approve_res.status_code == 200
    approved = approve_res.json()
    assert approved["status"] == "approved"
    assert approved["transaction_id"] is not None

    # Compliance report (visible to both rep and manager) is now 100%
    rep_report = client.get(f"/api/reports/{rep['id']}", headers=rep_headers).json()
    assert rep_report["summary"]["compliance_rate"] == 100.0
    assert rep_report["summary"]["fulfilled"] == 1

    # Duplicate location returns 409
    dup = client.post("/api/locations", json={"name": "Central"}, headers=mgr_headers)
    assert dup.status_code == 409


def test_security_hardening(tmp_path):
    app = create_app(db_path=tmp_path / "sec_test.db", upload_dir=tmp_path / "uploads")
    client = TestClient(app)

    # Security headers are present on responses
    home = client.get("/")
    assert home.headers["x-content-type-options"] == "nosniff"
    assert home.headers["x-frame-options"] == "DENY"
    assert "content-security-policy" in home.headers

    # Session tokens are stored hashed (SHA3-256), never in plaintext
    login_res = client.post(
        "/api/auth/login", json={"email": "shreenikethchess@gmail.com", "password": "Hello123!"}
    )
    raw_token = login_res.json()["token"]
    with app.state.db.connect() as con:
        stored_tokens = [r["token"] for r in con.execute("SELECT token FROM sessions").fetchall()]
    assert raw_token not in stored_tokens
    assert len(stored_tokens) == 1
    assert len(stored_tokens[0]) == 64  # SHA3-256 hex digest

    # Spoofed MIME type (claims image/png, sends plain text) is rejected by magic-byte check
    mgr_headers = {"Authorization": f"Bearer {raw_token}"}
    loc = client.post("/api/locations", json={"name": "Zone"}, headers=mgr_headers).json()
    med = client.post("/api/medicines", json={"name": "MedX"}, headers=mgr_headers).json()
    doc = client.post(
        "/api/doctors", json={"name": "Who", "location_id": loc["id"]}, headers=mgr_headers
    ).json()
    rep = client.post(
        "/api/representatives",
        json={
            "name": "Rep1",
            "location_id": loc["id"],
            "email": "rep1@example.com",
            "password": "pw123",
        },
        headers=mgr_headers,
    ).json()
    req = client.post(
        "/api/requirements",
        json={
            "rep_id": rep["id"],
            "doctor_id": doc["id"],
            "medicine_id": med["id"],
            "sample_count": 3,
            "date": "2026-07-01",
        },
        headers=mgr_headers,
    ).json()
    rep_headers = _login(client, "rep1@example.com", "pw123")
    spoofed = client.post(
        "/api/rep/claims",
        data={
            "requirement_id": str(req["id"]),
            "sample_count": "3",
            "delivery_date": "2026-07-01",
        },
        files={"proof": ("fake.png", b"not actually a png", "image/png")},
        headers=rep_headers,
    )
    assert spoofed.status_code == 400

    # Login rate limiter triggers 429 after 10 failed attempts
    for _ in range(10):
        res = client.post(
            "/api/auth/login", json={"email": "rep1@example.com", "password": "wrong"}
        )
        assert res.status_code == 401
    blocked = client.post(
        "/api/auth/login", json={"email": "rep1@example.com", "password": "wrong"}
    )
    assert blocked.status_code == 429


def test_device_geolocation_verification(tmp_path):
    app = create_app(db_path=tmp_path / "geo_test.db", upload_dir=tmp_path / "uploads")
    client = TestClient(app)

    home = client.get("/")
    assert "geolocation=(self)" in home.headers["permissions-policy"]

    mgr_headers = _login(client, "shreenikethchess@gmail.com", "Hello123!")

    # City location with center coordinates (Bengaluru)
    loc = client.post(
        "/api/locations",
        json={"name": "Bengaluru", "latitude": 12.9716, "longitude": 77.5946, "radius_km": 20.0},
        headers=mgr_headers,
    ).json()
    assert loc["latitude"] == 12.9716
    assert loc["radius_km"] == 20.0

    med = client.post("/api/medicines", json={"name": "Paracetamol"}, headers=mgr_headers).json()

    # Doctor with exact clinic coordinates, and a second doctor without clinic coordinates
    doc_clinic = client.post(
        "/api/doctors",
        json={
            "name": "Mehta",
            "location_id": loc["id"],
            "latitude": 12.9750,
            "longitude": 77.6000,
        },
        headers=mgr_headers,
    ).json()
    doc_city_only = client.post(
        "/api/doctors",
        json={"name": "Rao", "location_id": loc["id"]},
        headers=mgr_headers,
    ).json()

    rep = client.post(
        "/api/representatives",
        json={
            "name": "Kiran",
            "location_id": loc["id"],
            "email": "kiran@example.com",
            "password": "pw123",
        },
        headers=mgr_headers,
    ).json()

    req_onsite = client.post(
        "/api/requirements",
        json={
            "rep_id": rep["id"],
            "doctor_id": doc_clinic["id"],
            "medicine_id": med["id"],
            "sample_count": 5,
            "date": "2026-12-06",
        },
        headers=mgr_headers,
    ).json()
    req_far = client.post(
        "/api/requirements",
        json={
            "rep_id": rep["id"],
            "doctor_id": doc_clinic["id"],
            "medicine_id": med["id"],
            "sample_count": 5,
            "date": "2026-12-07",
        },
        headers=mgr_headers,
    ).json()
    req_city = client.post(
        "/api/requirements",
        json={
            "rep_id": rep["id"],
            "doctor_id": doc_city_only["id"],
            "medicine_id": med["id"],
            "sample_count": 5,
            "date": "2026-12-08",
        },
        headers=mgr_headers,
    ).json()

    rep_headers = _login(client, "kiran@example.com", "pw123")
    png_bytes = b"\x89PNG\r\n\x1a\nfake"

    # 1. On-site GPS near Dr. Mehta's clinic (~0.15 km away) -> verified
    c_onsite = client.post(
        "/api/rep/claims",
        data={
            "requirement_id": str(req_onsite["id"]),
            "sample_count": "5",
            "delivery_date": "2026-12-06",
            "latitude": "12.9760",
            "longitude": "77.6010",
            "location_accuracy_m": "18.5",
        },
        files={"proof": ("onsite.png", png_bytes, "image/png")},
        headers=rep_headers,
    )
    assert c_onsite.status_code == 201
    body_on = c_onsite.json()
    assert body_on["location_verified"] is True
    assert body_on["location_status"] == "verified"
    assert body_on["distance_km"] < 1.0

    # 2. Out-of-range GPS (Mumbai coordinates while clinic is in Bengaluru) -> out_of_range
    c_far = client.post(
        "/api/rep/claims",
        data={
            "requirement_id": str(req_far["id"]),
            "sample_count": "5",
            "delivery_date": "2026-12-07",
            "latitude": "19.0760",
            "longitude": "72.8777",
            "location_accuracy_m": "25.0",
        },
        files={"proof": ("far.png", png_bytes, "image/png")},
        headers=rep_headers,
    )
    assert c_far.status_code == 201
    body_far = c_far.json()
    assert body_far["location_verified"] is False
    assert body_far["location_status"] == "out_of_range"
    assert body_far["distance_km"] > 800.0

    # 3. Fallback to city territory radius when doctor has no clinic coords (~5 km away < 20 km)
    c_city = client.post(
        "/api/rep/claims",
        data={
            "requirement_id": str(req_city["id"]),
            "sample_count": "5",
            "delivery_date": "2026-12-08",
            "latitude": "13.0100",
            "longitude": "77.6100",
        },
        files={"proof": ("city.png", png_bytes, "image/png")},
        headers=rep_headers,
    )
    assert c_city.status_code == 201
    assert c_city.json()["location_verified"] is True
    assert c_city.json()["location_status"] == "verified"

    # 4. Partial coordinates (only latitude) -> 400 validation error
    req_bad = client.post(
        "/api/requirements",
        json={
            "rep_id": rep["id"],
            "doctor_id": doc_clinic["id"],
            "medicine_id": med["id"],
            "sample_count": 2,
            "date": "2026-12-09",
        },
        headers=mgr_headers,
    ).json()
    bad_geo = client.post(
        "/api/rep/claims",
        data={
            "requirement_id": str(req_bad["id"]),
            "sample_count": "2",
            "delivery_date": "2026-12-09",
            "latitude": "12.97",
        },
        files={"proof": ("bad.png", png_bytes, "image/png")},
        headers=rep_headers,
    )
    assert bad_geo.status_code == 400

    # 5. Spoofed huge accuracy cannot bypass geofencing
    spoof_acc = client.post(
        "/api/rep/claims",
        data={
            "requirement_id": str(req_bad["id"]),
            "sample_count": "2",
            "delivery_date": "2026-12-09",
            "latitude": "19.0760",
            "longitude": "72.8777",
            "location_accuracy_m": "20000000",
        },
        files={"proof": ("spoof.png", png_bytes, "image/png")},
        headers=rep_headers,
    )
    assert spoof_acc.status_code == 201
    assert spoof_acc.json()["location_verified"] is False
    assert spoof_acc.json()["location_status"] == "out_of_range"

    # 6. Deleting requirement removes orphaned proof files from disk
    upload_dir = tmp_path / "uploads"
    before_files = len(list(upload_dir.iterdir()))
    del_res = client.delete(f"/api/requirements/{req_bad['id']}", headers=mgr_headers)
    assert del_res.status_code == 204
    assert len(list(upload_dir.iterdir())) == before_files - 1

    # 7. Bulk /api/reports works cleanly
    all_reports = client.get("/api/reports", headers=mgr_headers)
    assert all_reports.status_code == 200
    assert len(all_reports.json()) == 1


def test_pwa_manifest_and_service_worker(tmp_path):
    app = create_app(db_path=tmp_path / "pwa_test.db", upload_dir=tmp_path / "uploads")
    client = TestClient(app)

    manifest = client.get("/manifest.webmanifest")
    assert manifest.status_code == 200
    data = manifest.json()
    assert data["display"] == "standalone"
    assert data["display_override"] == ["standalone"]
    assert data["prefer_related_applications"] is False
    assert data["launch_handler"] == {"client_mode": "focus-existing"}
    assert all(icon["purpose"] in ("any", "maskable") for icon in data["icons"])
    assert any(icon["purpose"] == "maskable" for icon in data["icons"])
    assert {s["form_factor"] for s in data["screenshots"]} == {"wide", "narrow"}

    sw = client.get("/sw.js")
    assert sw.status_code == 200
    assert "Service-Worker-Allowed" in sw.headers

    for asset in (
        "/static/icon.svg",
        "/static/icon-192.png",
        "/static/icon-512.png",
        "/static/icon-maskable-192.png",
        "/static/icon-maskable-512.png",
        "/static/screenshot-desktop.png",
        "/static/screenshot-mobile.png",
    ):
        assert client.get(asset).status_code == 200


def test_admin_manager_rbac_conflicts_and_multi_medicine(tmp_path):
    app = create_app(db_path=tmp_path / "rbac_test.db", upload_dir=tmp_path / "uploads")
    client = TestClient(app)

    # Default admin account has role='admin'
    admin_login = client.post(
        "/api/auth/login", json={"email": "shreenikethchess@gmail.com", "password": "Hello123!"}
    )
    assert admin_login.status_code == 200
    assert admin_login.json()["user"]["role"] == "admin"
    admin_hdr = {"Authorization": f"Bearer {admin_login.json()['token']}"}

    # Admin sets up directory and two managers
    loc = client.post("/api/locations", json={"name": "Pune"}, headers=admin_hdr).json()
    med1 = client.post("/api/medicines", json={"name": "Amoxicillin"}, headers=admin_hdr).json()
    med2 = client.post("/api/medicines", json={"name": "Atorvastatin"}, headers=admin_hdr).json()
    med3 = client.post("/api/medicines", json={"name": "Metformin"}, headers=admin_hdr).json()
    doc = client.post(
        "/api/doctors",
        json={"name": "Desai", "location_id": loc["id"]},
        headers=admin_hdr,
    ).json()
    rep = client.post(
        "/api/representatives",
        json={
            "name": "Rohan",
            "location_id": loc["id"],
            "email": "rohan@example.com",
            "password": "pw123",
        },
        headers=admin_hdr,
    ).json()

    m1_res = client.post(
        "/api/users",
        json={"email": "manager1@example.com", "password": "pw123", "role": "manager"},
        headers=admin_hdr,
    )
    assert m1_res.status_code == 201
    m2_res = client.post(
        "/api/users",
        json={"email": "manager2@example.com", "password": "pw123", "role": "manager"},
        headers=admin_hdr,
    )
    assert m2_res.status_code == 201

    mgr1_hdr = _login(client, "manager1@example.com", "pw123")
    mgr2_hdr = _login(client, "manager2@example.com", "pw123")
    rep_hdr = _login(client, "rohan@example.com", "pw123")

    # Manager CANNOT add or delete doctors, locations, medicines, representatives, or users
    assert client.post("/api/locations", json={"name": "Goa"}, headers=mgr1_hdr).status_code == 403
    assert client.delete(f"/api/locations/{loc['id']}", headers=mgr1_hdr).status_code == 403
    assert (
        client.post("/api/medicines", json={"name": "Aspirin"}, headers=mgr1_hdr).status_code == 403
    )
    assert client.delete(f"/api/medicines/{med1['id']}", headers=mgr1_hdr).status_code == 403
    assert (
        client.post(
            "/api/doctors",
            json={"name": "NewDoc", "location_id": loc["id"]},
            headers=mgr1_hdr,
        ).status_code
        == 403
    )
    assert client.delete(f"/api/doctors/{doc['id']}", headers=mgr1_hdr).status_code == 403
    assert (
        client.post(
            "/api/representatives",
            json={"name": "NewRep", "location_id": loc["id"]},
            headers=mgr1_hdr,
        ).status_code
        == 403
    )
    assert client.delete(f"/api/representatives/{rep['id']}", headers=mgr1_hdr).status_code == 403
    assert client.get("/api/users", headers=mgr1_hdr).status_code == 403
    assert client.get("/docs", headers=mgr1_hdr).status_code == 403
    assert client.get("/openapi.json", headers=mgr1_hdr).status_code == 403
    assert client.get("/docs", headers=rep_hdr).status_code == 403
    assert client.get("/openapi.json", headers=rep_hdr).status_code == 403
    assert client.get("/docs", headers=admin_hdr).status_code == 200
    assert client.get("/openapi.json", headers=admin_hdr).status_code == 200
    assert (
        client.post(
            "/api/users",
            json={"email": "x@example.com", "password": "pw123", "role": "manager"},
            headers=mgr1_hdr,
        ).status_code
        == 403
    )
    assert client.delete(f"/api/users/{m2_res.json()['id']}", headers=mgr1_hdr).status_code == 403

    # Manager CAN read directory for dropdowns
    assert client.get("/api/locations", headers=mgr1_hdr).status_code == 200
    assert client.get("/api/doctors", headers=mgr1_hdr).status_code == 200
    assert client.get("/api/representatives", headers=mgr1_hdr).status_code == 200

    # Manager 1 assigns MULTIPLE medicines to the same rep & doctor on the same date
    batch_res = client.post(
        "/api/requirements/batch",
        json={
            "rep_id": rep["id"],
            "doctor_id": doc["id"],
            "date": "2026-12-10",
            "items": [
                {"medicine_id": med1["id"], "sample_count": 10},
                {"medicine_id": med2["id"], "sample_count": 5},
            ],
        },
        headers=mgr1_hdr,
    )
    assert batch_res.status_code == 201
    created = batch_res.json()
    assert len(created) == 2

    # Manager 2 CAN add a non-conflicting medicine to the same rep & doctor on the same date
    ok_res = client.post(
        "/api/requirements",
        json={
            "rep_id": rep["id"],
            "doctor_id": doc["id"],
            "medicine_id": med3["id"],
            "sample_count": 8,
            "date": "2026-12-10",
        },
        headers=mgr2_hdr,
    )
    assert ok_res.status_code == 201

    # Manager 2 CANNOT add a conflicting requirement -> 409 with clear warning mentioning rep & manager1
    conflict_res = client.post(
        "/api/requirements",
        json={
            "rep_id": rep["id"],
            "doctor_id": doc["id"],
            "medicine_id": med1["id"],
            "sample_count": 12,
            "date": "2026-12-10",
        },
        headers=mgr2_hdr,
    )
    assert conflict_res.status_code == 409
    detail = conflict_res.json()["detail"]
    assert "already been given this requirement" in detail
    assert "Rohan" in detail
    assert "manager1@example.com" in detail

    # Atomic batch rollback: if one medicine conflicts, none of the batch is inserted
    med4 = client.post("/api/medicines", json={"name": "Ibuprofen"}, headers=admin_hdr).json()
    before_count = len(client.get("/api/requirements", headers=mgr2_hdr).json())
    bad_batch = client.post(
        "/api/requirements/batch",
        json={
            "rep_id": rep["id"],
            "doctor_id": doc["id"],
            "date": "2026-12-10",
            "items": [
                {"medicine_id": med4["id"], "sample_count": 4},
                {"medicine_id": med1["id"], "sample_count": 4},
            ],
        },
        headers=mgr2_hdr,
    )
    assert bad_batch.status_code == 409
    assert len(client.get("/api/requirements", headers=mgr2_hdr).json()) == before_count

    # Manager 2 CAN inspect rep's submitted claim & approve it
    claim_res = client.post(
        "/api/rep/claims",
        data={
            "requirement_id": str(created[0]["id"]),
            "sample_count": "10",
            "delivery_date": "2026-12-10",
        },
        files={"proof": ("proof.png", b"\x89PNG\r\n\x1a\nfake", "image/png")},
        headers=rep_hdr,
    )
    assert claim_res.status_code == 201
    approve_res = client.post(
        f"/api/claims/{claim_res.json()['id']}/review",
        json={"decision": "approved", "review_notes": "Checked by manager2"},
        headers=mgr2_hdr,
    )
    assert approve_res.status_code == 200
    assert approve_res.json()["status"] == "approved"


def test_bug_report_submission_and_admin_inbox(tmp_path):
    app = create_app(db_path=tmp_path / "bug_test.db", upload_dir=tmp_path / "uploads")
    client = TestClient(app)
    admin_hdr = _login(client, "shreenikethchess@gmail.com", "Hello123!")

    loc = client.post("/api/locations", json={"name": "Kochi"}, headers=admin_hdr).json()
    client.post(
        "/api/representatives",
        json={
            "name": "Maya",
            "location_id": loc["id"],
            "email": "maya@example.com",
            "password": "pw123",
        },
        headers=admin_hdr,
    )
    client.post(
        "/api/users",
        json={"email": "mgr_bug@example.com", "password": "pw123", "role": "manager"},
        headers=admin_hdr,
    )
    rep_hdr = _login(client, "maya@example.com", "pw123")
    mgr_hdr = _login(client, "mgr_bug@example.com", "pw123")

    # Rep submits bug report from installed app with valid MP4 header
    fake_mp4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00"
    r_bug = client.post(
        "/api/bug-reports",
        data={
            "device_info": "Android Chrome (390x844)",
            "surface": "app",
            "description": "GPS capture button stayed on Acquiring GPS indoors.",
        },
        files={"attachment": ("screen.mp4", fake_mp4, "video/mp4")},
        headers=rep_hdr,
    )
    assert r_bug.status_code == 201, r_bug.text
    bug1 = r_bug.json()
    assert bug1["code"] == "BUG0001"
    assert bug1["surface"] == "app"
    assert bug1["attachment_url"] == f"/api/bug-reports/{bug1['id']}/attachment"

    # Spoofed video file is rejected with 400
    bad_bug = client.post(
        "/api/bug-reports",
        data={
            "device_info": "Desktop Chrome",
            "surface": "website",
            "description": "Testing spoofed upload",
        },
        files={"attachment": ("fake.mp4", b"not a real mp4 file", "video/mp4")},
        headers=mgr_hdr,
    )
    assert bad_bug.status_code == 400

    # Rep & manager cannot view the admin bug inbox
    assert client.get("/api/bug-reports", headers=rep_hdr).status_code == 403
    assert client.get("/api/bug-reports", headers=mgr_hdr).status_code == 403

    # Admin sees bug report, downloads sandboxed attachment, and resolves it
    bugs = client.get("/api/bug-reports?status=open", headers=admin_hdr).json()
    assert len(bugs) == 1
    att = client.get(bug1["attachment_url"], headers=admin_hdr)
    assert att.status_code == 200
    assert att.content == fake_mp4
    assert att.headers["content-security-policy"] == "sandbox"

    upd = client.patch(
        f"/api/bug-reports/{bug1['id']}",
        json={"status": "resolved"},
        headers=admin_hdr,
    )
    assert upd.status_code == 200
    assert upd.json()["status"] == "resolved"


def test_multi_medicine_visit_claims_and_batch_transactions(tmp_path):
    import json

    app = create_app(db_path=tmp_path / "visit_test.db", upload_dir=tmp_path / "uploads")
    client = TestClient(app)
    admin_hdr = _login(client, "shreenikethchess@gmail.com", "Hello123!")

    loc = client.post(
        "/api/locations",
        json={"name": "Jaipur", "latitude": 26.9124, "longitude": 75.7873, "radius_km": 20.0},
        headers=admin_hdr,
    ).json()
    med1 = client.post("/api/medicines", json={"name": "MedA"}, headers=admin_hdr).json()
    med2 = client.post("/api/medicines", json={"name": "MedB"}, headers=admin_hdr).json()
    doc1 = client.post(
        "/api/doctors",
        json={
            "name": "DocOne",
            "location_id": loc["id"],
            "latitude": 26.9130,
            "longitude": 75.7880,
        },
        headers=admin_hdr,
    ).json()
    doc2 = client.post(
        "/api/doctors",
        json={"name": "DocTwo", "location_id": loc["id"]},
        headers=admin_hdr,
    ).json()
    rep = client.post(
        "/api/representatives",
        json={
            "name": "Tara",
            "location_id": loc["id"],
            "email": "tara@example.com",
            "password": "pw123",
        },
        headers=admin_hdr,
    ).json()
    rep_hdr = _login(client, "tara@example.com", "pw123")

    # 1. Manager records multi-medicine manual delivery via /api/transactions/batch
    tra_batch = client.post(
        "/api/transactions/batch",
        json={
            "rep_id": rep["id"],
            "doctor_id": doc1["id"],
            "date": "2026-12-01",
            "items": [
                {"medicine_id": med1["id"], "sample_count": 6},
                {"medicine_id": med2["id"], "sample_count": 4},
            ],
        },
        headers=admin_hdr,
    )
    assert tra_batch.status_code == 201
    assert len(tra_batch.json()) == 2

    # Duplicate medicine in batch transaction fails with 400
    dup_tra = client.post(
        "/api/transactions/batch",
        json={
            "rep_id": rep["id"],
            "doctor_id": doc1["id"],
            "date": "2026-12-02",
            "items": [
                {"medicine_id": med1["id"], "sample_count": 5},
                {"medicine_id": med1["id"], "sample_count": 3},
            ],
        },
        headers=admin_hdr,
    )
    assert dup_tra.status_code == 400

    # 2. Assign 2 medicines for DocOne and 1 medicine for DocTwo
    reqs_doc1 = client.post(
        "/api/requirements/batch",
        json={
            "rep_id": rep["id"],
            "doctor_id": doc1["id"],
            "date": "2026-12-10",
            "items": [
                {"medicine_id": med1["id"], "sample_count": 10},
                {"medicine_id": med2["id"], "sample_count": 8},
            ],
        },
        headers=admin_hdr,
    ).json()
    req_doc2 = client.post(
        "/api/requirements",
        json={
            "rep_id": rep["id"],
            "doctor_id": doc2["id"],
            "medicine_id": med1["id"],
            "sample_count": 5,
            "date": "2026-12-10",
        },
        headers=admin_hdr,
    ).json()

    png_bytes = b"\x89PNG\r\n\x1a\nfakevisit"
    upload_dir = tmp_path / "uploads"

    # Mixing two different doctors in one visit claim fails with 400 and leaves no orphan file
    mixed = client.post(
        "/api/rep/claims/batch",
        data={
            "items_json": json.dumps(
                [
                    {"requirement_id": reqs_doc1[0]["id"], "sample_count": 10},
                    {"requirement_id": req_doc2["id"], "sample_count": 5},
                ]
            ),
            "delivery_date": "2026-12-10",
        },
        files={"proof": ("mixed.png", png_bytes, "image/png")},
        headers=rep_hdr,
    )
    assert mixed.status_code == 400
    assert list(upload_dir.iterdir()) == []

    # 3. Rep submits 1 proof photo + 1 GPS capture for BOTH medicines of DocOne's visit
    visit_claim = client.post(
        "/api/rep/claims/batch",
        data={
            "items_json": json.dumps(
                [
                    {"requirement_id": reqs_doc1[0]["id"], "sample_count": 10},
                    {"requirement_id": reqs_doc1[1]["id"], "sample_count": 8},
                ]
            ),
            "delivery_date": "2026-12-10",
            "notes": "Delivered both medicines during single clinic visit",
            "latitude": "26.9132",
            "longitude": "75.7881",
            "location_accuracy_m": "15.0",
        },
        files={"proof": ("visit_receipt.png", png_bytes, "image/png")},
        headers=rep_hdr,
    )
    assert visit_claim.status_code == 201, visit_claim.text
    claims = visit_claim.json()
    assert len(claims) == 2
    assert all(c["location_verified"] is True for c in claims)
    assert len(list(upload_dir.iterdir())) == 1

    # 4. Shared proof safety: deleting 1 requirement keeps proof alive for the 2nd claim;
    #    deleting the 2nd requirement removes the proof file from disk
    assert (
        client.delete(f"/api/requirements/{reqs_doc1[0]['id']}", headers=admin_hdr).status_code
        == 204
    )
    assert len(list(upload_dir.iterdir())) == 1
    assert client.get(claims[1]["proof_url"], headers=admin_hdr).status_code == 200

    assert (
        client.delete(f"/api/requirements/{reqs_doc1[1]['id']}", headers=admin_hdr).status_code
        == 204
    )
    assert list(upload_dir.iterdir()) == []


def test_health_and_offline_warning_assets(tmp_path):
    app = create_app(db_path=tmp_path / "offline_warn.db", upload_dir=tmp_path / "uploads")
    client = TestClient(app)

    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}

    index_resp = client.get("/")
    assert index_resp.status_code == 200
    assert 'id="connection-banner"' in index_resp.text
    assert 'id="connection-retry-btn"' in index_resp.text
    assert 'id="password-modal"' in index_resp.text
    assert 'id="reset-password-modal"' in index_resp.text
    assert 'id="install-modal"' in index_resp.text
    assert 'id="login-install-btn"' in index_resp.text
    assert 'id="export-report-csv-btn"' in index_resp.text
    assert 'id="open-password-modal-btn"' in index_resp.text
    assert 'src="/static/offline_queue.js"' in index_resp.text
    assert 'role="alert"' in index_resp.text

    oq_resp = client.get("/static/offline_queue.js")
    assert oq_resp.status_code == 200
    assert "compressImageIfNeeded" in oq_resp.text
    assert "enqueueClaim" in oq_resp.text

    js_resp = client.get("/static/app.js")
    assert js_resp.status_code == 200
    assert "checkServerHealth" in js_resp.text
    assert "setConnectionStatus" in js_resp.text
    assert "is-server-down" in js_resp.text
    assert "is-offline" in js_resp.text

    css_resp = client.get("/static/styles.css")
    assert css_resp.status_code == 200
    assert ".connection-banner.is-offline" in css_resp.text
    assert ".connection-banner.is-server-down" in css_resp.text

    sw_resp = client.get("/sw.js")
    assert sw_resp.status_code == 200
    assert "repchecker-shell-v9" in sw_resp.text
    assert "/static/offline_queue.js" in sw_resp.text
    assert 'url.pathname.startsWith("/api/")' in sw_resp.text


def test_db_backed_upload_storage_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setenv("UPLOAD_STORAGE", "db")
    upload_dir = tmp_path / "unused_local_uploads"
    app = create_app(db_path=tmp_path / "db_uploads.db", upload_dir=upload_dir)
    client = TestClient(app)

    admin_hdr = _login(client, "shreenikethchess@gmail.com", "Hello123!")
    loc = client.post("/api/locations", json={"name": "Surat"}, headers=admin_hdr).json()
    doc = client.post(
        "/api/doctors", json={"name": "Patel", "location_id": loc["id"]}, headers=admin_hdr
    ).json()
    med = client.post("/api/medicines", json={"name": "Zincovit"}, headers=admin_hdr).json()
    rep = client.post(
        "/api/representatives",
        json={
            "name": "Neha",
            "location_id": loc["id"],
            "email": "neha@example.com",
            "password": "pw123",
        },
        headers=admin_hdr,
    ).json()
    req = client.post(
        "/api/requirements",
        json={
            "rep_id": rep["id"],
            "doctor_id": doc["id"],
            "medicine_id": med["id"],
            "sample_count": 4,
            "date": "2026-12-11",
        },
        headers=admin_hdr,
    ).json()

    rep_hdr = _login(client, "neha@example.com", "pw123")
    png_bytes = b"\x89PNG\r\n\x1a\ndb-persisted-proof"
    claim_res = client.post(
        "/api/rep/claims",
        data={"requirement_id": str(req["id"]), "sample_count": "4", "delivery_date": "2026-12-11"},
        files={"proof": ("receipt.png", png_bytes, "image/png")},
        headers=rep_hdr,
    )
    assert claim_res.status_code == 201, claim_res.text
    claim = claim_res.json()

    # Must not be written to local disk when UPLOAD_STORAGE=db
    assert list(upload_dir.iterdir()) == []

    proof_res = client.get(claim["proof_url"], headers=admin_hdr)
    assert proof_res.status_code == 200
    assert proof_res.content == png_bytes
    assert proof_res.headers["content-security-policy"] == "sandbox"

    # Deleting requirement cleans up the DB-stored upload
    stored_row = app.state.db.get_claim(claim["id"])
    assert app.state.db.get_uploaded_file(stored_row["proof_filename"]) is not None
    assert client.delete(f"/api/requirements/{req['id']}", headers=admin_hdr).status_code == 204
    assert app.state.db.get_uploaded_file(stored_row["proof_filename"]) is None

    # Bug report attachments also persist in DB
    bug_bytes = b"\x89PNG\r\n\x1a\ndb-bug-screenshot"
    bug_res = client.post(
        "/api/bug-reports",
        data={
            "surface": "website",
            "device_info": "Linux Chrome",
            "description": "DB attachment persistence check",
        },
        files={"attachment": ("bug.png", bug_bytes, "image/png")},
        headers=rep_hdr,
    )
    assert bug_res.status_code == 201, bug_res.text
    bug = bug_res.json()
    assert list(upload_dir.iterdir()) == []

    att_res = client.get(bug["attachment_url"], headers=admin_hdr)
    assert att_res.status_code == 200
    assert att_res.content == bug_bytes
    assert att_res.headers["content-security-policy"] == "sandbox"


def test_change_password_all_three_roles_and_email_validation(tmp_path):
    app = create_app(db_path=tmp_path / "pw_test.db", upload_dir=tmp_path / "uploads")
    client = TestClient(app)

    # Admin signs in with updated default password Hello123!
    admin_hdr = _login(client, "shreenikethchess@gmail.com", "Hello123!")

    # Invalid email format is rejected with 400
    bad_user = client.post(
        "/api/users",
        json={"email": "not-an-email", "password": "pw123", "role": "manager"},
        headers=admin_hdr,
    )
    assert bad_user.status_code == 400

    # Create a manager and a representative with email logins
    loc = client.post("/api/locations", json={"name": "Indore"}, headers=admin_hdr).json()
    client.post(
        "/api/users",
        json={"email": "mgr@example.com", "password": "mgr-old-pw", "role": "manager"},
        headers=admin_hdr,
    )
    client.post(
        "/api/representatives",
        json={
            "name": "Dev",
            "location_id": loc["id"],
            "email": "dev@example.com",
            "password": "rep-old-pw",
        },
        headers=admin_hdr,
    )

    # All three roles can change their password; other sessions are revoked while active stays valid
    for email, old_pw, new_pw in [
        ("shreenikethchess@gmail.com", "Hello123!", "AdminUpdated!9"),
        ("mgr@example.com", "mgr-old-pw", "MgrUpdated!9"),
        ("dev@example.com", "rep-old-pw", "RepUpdated!9"),
    ]:
        active_hdr = _login(client, email, old_pw)
        stale_hdr = _login(client, email, old_pw)

        wrong = client.post(
            "/api/auth/change-password",
            json={"current_password": "wrong-password", "new_password": new_pw},
            headers=active_hdr,
        )
        assert wrong.status_code == 401

        ok = client.post(
            "/api/auth/change-password",
            json={"current_password": old_pw, "new_password": new_pw},
            headers=active_hdr,
        )
        assert ok.status_code == 204

        # Current session stays valid; other sessions are revoked; old password rejected
        assert client.get("/api/auth/me", headers=active_hdr).status_code == 200
        assert client.get("/api/auth/me", headers=stale_hdr).status_code == 401
        assert (
            client.post("/api/auth/login", json={"email": email, "password": old_pw}).status_code
            == 401
        )
        relogin_hdr = _login(client, email, new_pw)
        assert client.get("/api/auth/me", headers=relogin_hdr).json()["email"] == email

    # Rate limit triggers 429 after 10 wrong current_password attempts on change-password
    rep_hdr = _login(client, "dev@example.com", "RepUpdated!9")
    for _ in range(10):
        bad_pw = client.post(
            "/api/auth/change-password",
            json={"current_password": "wrong", "new_password": "Another!9"},
            headers=rep_hdr,
        )
        assert bad_pw.status_code == 401
    blocked_pw = client.post(
        "/api/auth/change-password",
        json={"current_password": "wrong", "new_password": "Another!9"},
        headers=rep_hdr,
    )
    assert blocked_pw.status_code == 429


def test_admin_reset_password_and_report_date_filter_csv(tmp_path):
    app = create_app(db_path=tmp_path / "reset_csv.db", upload_dir=tmp_path / "uploads")
    client = TestClient(app)

    admin_hdr = _login(client, "shreenikethchess@gmail.com", "Hello123!")
    loc = client.post("/api/locations", json={"name": "Nagpur"}, headers=admin_hdr).json()
    doc = client.post(
        "/api/doctors", json={"name": "=CMD|FormulaDoc", "location_id": loc["id"]}, headers=admin_hdr
    ).json()
    med = client.post("/api/medicines", json={"name": " =PlusMed"}, headers=admin_hdr).json()
    rep = client.post(
        "/api/representatives",
        json={
            "name": "Asha",
            "location_id": loc["id"],
            "email": "asha@example.com",
            "password": "old-rep-password",
        },
        headers=admin_hdr,
    ).json()
    mgr = client.post(
        "/api/users",
        json={"email": "mgr_reset@example.com", "password": "old-mgr-password", "role": "manager"},
        headers=admin_hdr,
    ).json()

    rep_old_hdr = _login(client, "asha@example.com", "old-rep-password")
    users = client.get("/api/users", headers=admin_hdr).json()
    rep_user = next(u for u in users if u["email"] == "asha@example.com")

    # Non-admin cannot reset passwords
    assert (
        client.post(
            f"/api/users/{rep_user['id']}/reset-password",
            json={"new_password": "hacked123"},
            headers=_login(client, "mgr_reset@example.com", "old-mgr-password"),
        ).status_code
        == 403
    )

    # Admin resets rep password -> old session & old password stop working; new password succeeds
    reset_res = client.post(
        f"/api/users/{rep_user['id']}/reset-password",
        json={"new_password": "TempReset!2026"},
        headers=admin_hdr,
    )
    assert reset_res.status_code == 204
    assert client.get("/api/auth/me", headers=rep_old_hdr).status_code == 401
    assert (
        client.post(
            "/api/auth/login", json={"email": "asha@example.com", "password": "old-rep-password"}
        ).status_code
        == 401
    )
    assert _login(client, "asha@example.com", "TempReset!2026")
    assert mgr["role"] == "manager"

    # Requirements & transactions across two different dates
    client.post(
        "/api/requirements",
        json={
            "rep_id": rep["id"],
            "doctor_id": doc["id"],
            "medicine_id": med["id"],
            "sample_count": 5,
            "date": "2026-12-01",
        },
        headers=admin_hdr,
    )
    client.post(
        "/api/requirements",
        json={
            "rep_id": rep["id"],
            "doctor_id": doc["id"],
            "medicine_id": med["id"],
            "sample_count": 7,
            "date": "2026-12-15",
        },
        headers=admin_hdr,
    )
    client.post(
        "/api/transactions",
        json={
            "rep_id": rep["id"],
            "doctor_id": doc["id"],
            "medicine_id": med["id"],
            "sample_count": 5,
            "date": "2026-12-01",
        },
        headers=admin_hdr,
    )

    # Filtered report for Dec 1-5 shows only the fulfilled Dec 1 visit (100% compliance)
    dec1_report = client.get(
        f"/api/reports/{rep['id']}?date_from=2026-12-01&date_to=2026-12-05", headers=admin_hdr
    ).json()
    assert dec1_report["summary"]["total_requirements"] == 1
    assert dec1_report["summary"]["fulfilled"] == 1
    assert dec1_report["summary"]["compliance_rate"] == 100.0

    # Filtered CSV export includes fulfilled row and neutralizes leading '=' / whitespace+formula chars
    csv_res = client.get(
        f"/api/reports/{rep['id']}/export.csv?date_from=2026-12-01&date_to=2026-12-05",
        headers=admin_hdr,
    )
    assert csv_res.status_code == 200
    assert csv_res.headers["content-type"].startswith("text/csv")
    assert "'=CMD|FormulaDoc" in csv_res.text
    assert "'=PlusMed" in csv_res.text or "' =PlusMed" in csv_res.text
    assert "Fulfilled" in csv_res.text
    assert "2026-12-15" not in csv_res.text


def test_app_restart_does_not_reset_admin_password(tmp_path, monkeypatch):
    """Recreating create_app after a password change keeps the user's chosen password."""
    db_path = tmp_path / "restart_pw.db"
    upload_dir = tmp_path / "uploads"
    monkeypatch.setenv("ADMIN_EMAIL", "shreenikethchess@gmail.com")
    monkeypatch.setenv("ADMIN_PASSWORD", "Hello123!")

    app1 = create_app(db_path=db_path, upload_dir=upload_dir)
    client1 = TestClient(app1)
    hdr1 = _login(client1, "shreenikethchess@gmail.com", "Hello123!")
    chg = client1.post(
        "/api/auth/change-password",
        json={"current_password": "Hello123!", "new_password": "MyKeptPassword!99"},
        headers=hdr1,
    )
    assert chg.status_code == 204
    app1.state.db.close()

    # Simulate fresh process boot / push with default ADMIN_PASSWORD still set in env
    app2 = create_app(db_path=db_path, upload_dir=upload_dir)
    client2 = TestClient(app2)
    ok_res = client2.post(
        "/api/auth/login",
        json={"email": "shreenikethchess@gmail.com", "password": "MyKeptPassword!99"},
    )
    assert ok_res.status_code == 200

    old_res = client2.post(
        "/api/auth/login",
        json={"email": "shreenikethchess@gmail.com", "password": "Hello123!"},
    )
    assert old_res.status_code == 401
    app2.state.db.close()
