"""Focused wiring checks for the live Attendance and Feedback workspaces.

These tests read static assets and exercise role guards only. They do not
create, update or delete university records.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DASHBOARD = ROOT / "frontend" / "dashboard"
STATIC_JS = ROOT / "frontend" / "static" / "js"


def _login(client, role: str) -> None:
    with client.session_transaction() as session:
        session["user_id"] = 1
        session["role"] = role
        session["role_name"] = role.title()
        session["display_name"] = "Test User"
        session["login_identifier"] = "TEST-USER"
        session["_csrf_token"] = "test-token"


def test_live_workspace_scripts_are_loaded_for_every_role():
    for role in ("student", "faculty", "admin"):
        attendance = (DASHBOARD / role / "attendance.html").read_text(encoding="utf-8")
        assert 'static/js/attendance.js' in attendance, (role, "attendance")
        feedback = (DASHBOARD / role / "feedback.html").read_text(encoding="utf-8")
        assert 'static/js/feedback.js' in feedback, (role, "feedback")
        assert f'data-role="{role}"' in feedback
        assert 'data-page="feedback"' in feedback


def test_attendance_script_wires_lifecycle_and_corrections():
    script = (STATIC_JS / "attendance.js").read_text(encoding="utf-8")
    for fragment in (
        "/api/attendance/faculty/finalize",
        "/api/attendance/correction-requests",
        "/api/attendance/correction-requests/\" + id + \"/review",
        "This register is read-only",
        "nx-workflow",
    ):
        assert fragment in script, fragment


def test_feedback_script_uses_live_cycle_apis_and_no_student_identifiers():
    script = (STATIC_JS / "feedback.js").read_text(encoding="utf-8")
    for fragment in (
        "/api/feedback/student/forms",
        "/api/feedback/student/submit",
        "/api/feedback/admin/cycles",
        "/api/feedback/admin/options",
        "/api/feedback/admin/summary",
        "/api/feedback/admin/export.csv",
        "/api/feedback/faculty/summary",
        "anonymity_mode",
    ):
        assert fragment in script, fragment
    # Aggregate views must never render or submit a student identifier.
    assert "student_id" not in script
    assert re.search(r"\b(usn|roll_number|register_number)\b", script) is None


def test_legacy_feedback_form_wiring_is_disabled_on_live_pages():
    script = (STATIC_JS / "dashboard.js").read_text(encoding="utf-8")
    assert script.count('data-page") === "feedback"') == 2
    assert 'fetch("/feedback"' in script  # legacy route remains for other callers


def test_feedback_admin_options_endpoint_is_admin_only(client):
    assert client.get("/api/feedback/admin/options").status_code == 401
    _login(client, "student")
    assert client.get("/api/feedback/admin/options").status_code == 403
    _login(client, "faculty")
    assert client.get("/api/feedback/admin/options").status_code == 403
