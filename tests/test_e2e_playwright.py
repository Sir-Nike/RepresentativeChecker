"""End-to-end Playwright browser tests for RepresentativeChecker."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from rep_checker.app import create_app

sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright

pytestmark = pytest.mark.e2e


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture()
def live_server_url(tmp_path: Path):
    """Run a real uvicorn server against an isolated SQLite DB over HTTP for local browser tests."""
    port = _free_port()
    db_path = tmp_path / "e2e.db"
    upload_dir = tmp_path / "uploads"

    env = os.environ.copy()
    env.update(
        {
            "DATABASE_URL": str(db_path),
            "UPLOAD_DIR": str(upload_dir),
            "ADMIN_EMAIL": "shreenikethchess@gmail.com",
            "ADMIN_PASSWORD": "Hello123!",
            "SECURE_COOKIES": "false",
        }
    )

    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "rep_checker.app:create_app",
            "--factory",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    base_url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(50):
            try:
                resp = httpx.get(f"{base_url}/api/health", timeout=1.0)
                if resp.status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.15)
        else:
            output = proc.stdout.read() if proc.stdout else ""
            raise RuntimeError(f"E2E server failed to start: {output}")

        yield base_url
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


def _sign_in(page, base_url: str, email: str, password: str) -> None:
    page.goto(base_url, wait_until="networkidle")
    page.fill("#login-email", email)
    page.fill("#login-password", password)
    page.click('#form-login button[type="submit"]')
    page.wait_for_selector("#view-app:not(.hidden)")


def _sign_in_as_admin(page, base_url: str) -> None:
    _sign_in(page, base_url, "shreenikethchess@gmail.com", "Hello123!")


def test_e2e_login_admin_workflow_and_bug_report(live_server_url: str) -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context()
        page = context.new_page()
        try:
            _sign_in_as_admin(page, live_server_url)

            # Open Directory & access tab and create territory, medicine, doctor, representative
            page.click("#nav-directory-btn")
            page.wait_for_selector("#manager-tab-directory.active")

            page.fill('#form-location input[name="name"]', "Jaipur")
            page.click('#form-location button[type="submit"]')
            page.wait_for_selector("#list-locations >> text=Jaipur")

            page.fill('#form-medicine input[name="name"]', "Cefixime 200mg")
            page.click('#form-medicine button[type="submit"]')
            page.wait_for_selector("#list-medicines >> text=Cefixime 200mg")

            page.fill('#form-doctor input[name="name"]', "Meera Joshi")
            page.click('#form-doctor button[type="submit"]')
            page.wait_for_selector("#list-doctors >> text=Meera Joshi")

            page.fill('#form-representative input[name="name"]', "Rohan Singh")
            page.fill('#form-representative input[name="email"]', "rohan@example.com")
            page.fill('#form-representative input[name="password"]', "rohan123")
            page.click('#form-representative button[type="submit"]')
            page.wait_for_selector("#list-representatives >> text=rohan@example.com")

            # Submit a bug report and verify it appears in Admin Bug reports inbox
            page.click("#open-bug-modal-btn")
            page.wait_for_selector("#bug-modal:not(.hidden)")
            page.fill("#bug-description", "E2E automated check: bug inbox verification")
            page.click('#form-bug button[type="submit"]')
            page.locator("#bug-modal").wait_for(state="hidden")

            page.click("#nav-bugs-btn")
            page.wait_for_selector("#manager-tab-bugs.active")
            page.wait_for_selector(
                "#admin-bugs-list >> text=E2E automated check: bug inbox verification"
            )
        finally:
            context.close()
            browser.close()


def test_e2e_offline_mode_and_service_worker_cache(live_server_url: str) -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context()
        page = context.new_page()
        try:
            _sign_in_as_admin(page, live_server_url)

            # Wait for the PWA service worker to install & activate
            sw_active = page.evaluate(
                """async () => {
                    const reg = await navigator.serviceWorker.ready;
                    return Boolean(reg && reg.active);
                }"""
            )
            assert sw_active is True

            # Go offline -> warning banner must appear immediately
            context.set_offline(True)
            banner = page.locator("#connection-banner")
            banner.wait_for(state="visible")
            assert "is-offline" in (banner.get_attribute("class") or "")
            assert "No internet connection" in page.inner_text("#connection-banner-text")

            # Reload while offline -> cached PWA shell loads and still warns user
            page.reload(wait_until="domcontentloaded")
            banner.wait_for(state="visible")
            assert "is-offline" in (banner.get_attribute("class") or "")

            # Reconnect -> banner clears and recovery toast appears
            context.set_offline(False)
            banner.wait_for(state="hidden")
            page.wait_for_selector("#toast-region >> text=Connection restored.")
        finally:
            context.set_offline(False)
            context.close()
            browser.close()


def test_e2e_server_down_banner_and_recovery(live_server_url: str) -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context()
        page = context.new_page()
        try:
            _sign_in_as_admin(page, live_server_url)

            # Simulate server unreachable while network stays online
            page.route("**/api/**", lambda route: route.abort("connectionrefused"))
            page.click("#refresh-claims-btn")

            banner = page.locator("#connection-banner")
            banner.wait_for(state="visible")
            assert "is-server-down" in (banner.get_attribute("class") or "")
            assert "Server unreachable" in page.inner_text("#connection-banner-text")
            # User must stay in the authenticated shell rather than being kicked to login
            assert page.locator("#view-app").is_visible()

            # Restore backend and click Retry -> banner hides and toast confirms recovery
            page.unroute("**/api/**")
            page.click("#connection-retry-btn")
            banner.wait_for(state="hidden")
            page.wait_for_selector("#toast-region >> text=Connection restored.")
            assert page.locator("#view-app").is_visible()
        finally:
            context.close()
            browser.close()


def test_secure_cookies_and_hsts_headers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SECURE_COOKIES", "true")
    monkeypatch.setenv("ADMIN_EMAIL", "shreenikethchess@gmail.com")
    monkeypatch.setenv("ADMIN_PASSWORD", "Hello123!")

    app = create_app(db_path=tmp_path / "https_test.db", upload_dir=tmp_path / "uploads")
    client = TestClient(app, base_url="https://localhost")

    health = client.get("/api/health")
    assert health.status_code == 200
    assert "max-age=63072000" in health.headers["strict-transport-security"]

    login = client.post(
        "/api/auth/login",
        json={"email": "shreenikethchess@gmail.com", "password": "Hello123!"},
    )
    assert login.status_code == 200
    set_cookie = login.headers.get("set-cookie", "")
    assert "rep_session=" in set_cookie
    assert "HttpOnly" in set_cookie
    assert "Secure" in set_cookie


def test_e2e_change_password_modal(live_server_url: str) -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context()
        page = context.new_page()
        try:
            _sign_in_as_admin(page, live_server_url)

            page.click("#open-password-modal-btn")
            page.wait_for_selector("#password-modal:not(.hidden)")
            page.fill("#pw-current", "Hello123!")
            page.fill("#pw-new", "UpdatedPass!2026")
            page.fill("#pw-confirm", "UpdatedPass!2026")
            page.click('#form-change-password button[type="submit"]')
            page.locator("#password-modal").wait_for(state="hidden")
            page.wait_for_selector("#toast-region >> text=Password updated successfully.")

            page.click("#logout-btn")
            page.wait_for_selector("#view-login:not(.hidden)")

            _sign_in(page, live_server_url, "shreenikethchess@gmail.com", "UpdatedPass!2026")
            assert page.locator("#view-app").is_visible()
        finally:
            context.close()
            browser.close()


def test_e2e_admin_reset_password_and_offline_queue(live_server_url: str, tmp_path: Path) -> None:
    proof_file = tmp_path / "offline_receipt.png"
    proof_file.write_bytes(
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00"
        b"\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
    )

    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context()
        page = context.new_page()
        try:
            _sign_in_as_admin(page, live_server_url)

            # Create location, medicine, doctor, rep, and requirement
            page.click("#nav-directory-btn")
            page.wait_for_selector("#manager-tab-directory.active")
            page.fill('#form-location input[name="name"]', "Bhopal")
            page.click('#form-location button[type="submit"]')
            page.wait_for_selector("#list-locations >> text=Bhopal")

            page.fill('#form-medicine input[name="name"]', "Dolo 650")
            page.click('#form-medicine button[type="submit"]')
            page.wait_for_selector("#list-medicines >> text=Dolo 650")

            page.fill('#form-doctor input[name="name"]', "Verma")
            page.click('#form-doctor button[type="submit"]')
            page.wait_for_selector("#list-doctors >> text=Verma")

            page.fill('#form-representative input[name="name"]', "Sita Rao")
            page.fill('#form-representative input[name="email"]', "sita@example.com")
            page.fill('#form-representative input[name="password"]', "initial123")
            page.click('#form-representative button[type="submit"]')
            page.wait_for_selector("#list-users >> text=sita@example.com")

            # Admin resets Sita's password from Directory -> Login Accounts
            page.click('#list-users button[data-action="reset-password"]')
            page.wait_for_selector("#reset-password-modal:not(.hidden)")
            page.fill("#admin-reset-new-pw", "ResetPass!99")
            page.click('#form-admin-reset-password button[type="submit"]')
            page.locator("#reset-password-modal").wait_for(state="hidden")
            page.wait_for_selector("#toast-region >> text=User password reset.")

            # Assign a requirement to Sita
            page.click('.nav-item[data-tab="requirements"]')
            page.wait_for_selector("#manager-tab-requirements.active")
            page.click("#toggle-req-form")
            page.fill("#req-date", "2026-12-12")
            page.click('#form-requirement button[type="submit"]')
            page.wait_for_selector("#table-requirements >> text=Sita Rao")

            # Sign out and sign in as Sita using her reset password
            page.click("#logout-btn")
            page.wait_for_selector("#view-login:not(.hidden)")
            _sign_in(page, live_server_url, "sita@example.com", "ResetPass!99")

            # Go offline -> submit proof -> queued locally in IndexedDB
            context.set_offline(True)
            page.locator("#connection-banner").wait_for(state="visible")
            page.click('#rep-requirements-list button[data-action="open-claim"]')
            page.wait_for_selector("#claim-modal:not(.hidden)")
            page.set_input_files("#claim-proof-file", str(proof_file))
            page.click('#form-claim button[type="submit"]')
            page.locator("#claim-modal").wait_for(state="hidden")
            page.locator("#rep-offline-queue-bar").wait_for(state="visible")
            assert "1 offline delivery proof" in page.inner_text("#rep-offline-queue-text")

            # Reconnect -> auto-sync uploads the queued proof and hides queue bar
            context.set_offline(False)
            page.locator("#rep-offline-queue-bar").wait_for(state="hidden")
            page.wait_for_selector("#rep-requirements-list >> text=Pending Review")
        finally:
            context.set_offline(False)
            context.close()
            browser.close()
