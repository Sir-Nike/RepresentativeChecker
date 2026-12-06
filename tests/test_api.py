"""End-to-end API tests covering auth, RBAC, rep claims, proof upload, and manager approval."""

from __future__ import annotations

from fastapi.testclient import TestClient

from rep_checker.app import create_app


def _login(client: TestClient, username: str, password: str) -> dict[str, str]:
    res = client.post("/api/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200
    token = res.json()["token"]
    return {"Authorization": f"Bearer {token}"}


def test_full_manager_and_rep_verification_workflow(tmp_path):
    app = create_app(db_path=tmp_path / "api_test.db", upload_dir=tmp_path / "uploads")
    client = TestClient(app)

    assert client.get("/api/health").json() == {"status": "ok"}
    assert client.get("/").status_code == 200
    assert client.get("/api/locations").status_code == 401

    # Sign in as default manager
    mgr_headers = _login(client, "admin", "admin123")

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
            "username": "wilson",
            "password": "secret",
        },
        headers=mgr_headers,
    ).json()
    assert rep["username"] == "wilson"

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
    rep_headers = _login(client, "wilson", "secret")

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
    login_res = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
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
        json={"name": "Rep1", "location_id": loc["id"], "username": "rep1", "password": "pw123"},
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
    rep_headers = _login(client, "rep1", "pw123")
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
        res = client.post("/api/auth/login", json={"username": "rep1", "password": "wrong"})
        assert res.status_code == 401
    blocked = client.post("/api/auth/login", json={"username": "rep1", "password": "wrong"})
    assert blocked.status_code == 429
