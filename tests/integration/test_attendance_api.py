"""Attendance API authorization and CSRF tests with mocked services."""

from __future__ import annotations

from app.services import attendance_service as service


def _login(client, **extra):
    with client.session_transaction() as session:
        session["user_id"] = extra.pop("user_id", 11)
        session["role"] = extra.pop("role", "student")
        session["student_id"] = extra.pop("student_id", 4)
        session["faculty_id"] = extra.pop("faculty_id", None)
        session.update(extra)


def test_attendance_endpoints_require_login(client):
    assert client.get("/api/attendance/student/summary").status_code == 401
    assert client.get("/api/attendance/faculty/options").status_code == 401
    assert client.get("/api/attendance/admin/overview").status_code == 401


def test_student_cannot_access_faculty_or_admin_endpoints(client):
    _login(client, role="student")
    assert client.get("/api/attendance/faculty/options").status_code == 403
    assert client.get("/api/attendance/admin/overview").status_code == 403


def test_faculty_cannot_access_student_or_admin_endpoints(client):
    _login(client, role="faculty", user_id=12, faculty_id=9, student_id=None)
    assert client.get("/api/attendance/student/summary").status_code == 403
    assert client.get("/api/attendance/admin/overview").status_code == 403


def test_student_summary_uses_server_session_identity(client, monkeypatch):
    seen = []

    def fake_view(user):
        seen.append(user)
        return {"summary": {"total": 1}, "policy_configured": False, "subjects": [], "warnings": [], "history": []}

    monkeypatch.setattr(service, "student_view", fake_view)
    _login(client, role="student", user_id=11, student_id=4)
    response = client.get("/api/attendance/student/summary")
    assert response.status_code == 200
    assert seen[0]["student_id"] == 4
    assert response.get_json()["summary"]["total"] == 1


def test_faculty_save_requires_csrf_token(client, monkeypatch):
    monkeypatch.setattr(service, "submit_bulk", lambda user, body: {"inserted": 1})
    _login(client, role="faculty", user_id=12, faculty_id=9, student_id=None)
    response = client.post(
        "/api/attendance/faculty/save",
        json={"session_id": 5, "records": []},
    )
    assert response.status_code == 400
    assert response.is_json


def test_faculty_save_succeeds_with_valid_csrf(client, monkeypatch):
    monkeypatch.setattr(service, "submit_bulk", lambda user, body: {"inserted": 2, "updated": 0})
    _login(client, role="faculty", user_id=12, faculty_id=9, student_id=None)
    with client.session_transaction() as session:
        session["_csrf_token"] = "test-csrf-token"
    response = client.post(
        "/api/attendance/faculty/save",
        headers={"X-CSRF-Token": "test-csrf-token"},
        json={"session_id": 5, "records": [{"enrolment_id": 10, "status": "present"}]},
    )
    assert response.status_code == 200
    assert response.get_json()["inserted"] == 2


def test_policy_endpoint_is_admin_only(client):
    _login(client, role="student")
    assert client.get("/api/attendance/admin/policy").status_code == 403
    _login(client, role="faculty", user_id=12, faculty_id=9, student_id=None)
    assert client.get("/api/attendance/admin/policy").status_code == 403


def test_policy_update_requires_csrf_and_valid_value(client, monkeypatch):
    updated = []
    monkeypatch.setattr(service, "update_policy", lambda user, body: updated.append(body) or {"ok": True})
    _login(client, role="admin", user_id=13, faculty_id=None, student_id=None)

    denied = client.put("/api/attendance/admin/policy", json={"minimum_percentage": 75})
    assert denied.status_code == 400
    assert updated == []

    with client.session_transaction() as session:
        session["_csrf_token"] = "test-csrf-token"
    ok = client.put(
        "/api/attendance/admin/policy",
        headers={"X-CSRF-Token": "test-csrf-token"},
        json={"minimum_percentage": 75, "count_late_as_present": True},
    )
    assert ok.status_code == 200
    assert updated[0]["minimum_percentage"] == 75


def test_new_attendance_endpoints_enforce_roles(client):
    csrf_headers = {"X-CSRF-Token": "test-csrf-token"}
    _login(client, role="student")
    with client.session_transaction() as session:
        session["_csrf_token"] = "test-csrf-token"
    assert client.post("/api/attendance/faculty/finalize", headers=csrf_headers, json={"session_id": 5}).status_code == 403
    # The read endpoint is role-scoped in the service: students and faculty can
    # see only requests tied to their own identity; only Admin may review.
    assert client.get("/api/attendance/correction-requests").status_code == 200
    assert client.post("/api/attendance/correction-requests/1/review", headers=csrf_headers, json={"decision": "approve"}).status_code == 403

    _login(client, role="faculty", user_id=12, faculty_id=9, student_id=None)
    with client.session_transaction() as session:
        session["_csrf_token"] = "test-csrf-token"
    assert client.get("/api/attendance/correction-requests").status_code == 200
    assert client.post("/api/attendance/correction-requests/1/review", headers=csrf_headers, json={"decision": "approve"}).status_code == 403


def test_finalize_requires_csrf_and_succeeds_with_token(client, monkeypatch):
    seen = []
    monkeypatch.setattr(
        service, "finalize_session", lambda user, session_id: seen.append(session_id) or {"status": "finalized"}
    )
    _login(client, role="faculty", user_id=12, faculty_id=9, student_id=None)
    denied = client.post("/api/attendance/faculty/finalize", json={"session_id": 5})
    assert denied.status_code == 400

    with client.session_transaction() as session:
        session["_csrf_token"] = "test-csrf-token"
    ok = client.post(
        "/api/attendance/faculty/finalize",
        headers={"X-CSRF-Token": "test-csrf-token"},
        json={"session_id": 5},
    )
    assert ok.status_code == 200
    assert seen == [5]


def test_correction_request_review_is_admin_only_and_csrf_protected(client, monkeypatch):
    seen = []
    monkeypatch.setattr(
        service,
        "review_correction",
        lambda user, request_id, body: seen.append((request_id, body)) or {"decision": "approved"},
    )
    _login(client, role="admin", user_id=13, faculty_id=None, student_id=None)
    denied = client.post("/api/attendance/correction-requests/7/review", json={"decision": "approve"})
    assert denied.status_code == 400

    with client.session_transaction() as session:
        session["_csrf_token"] = "test-csrf-token"
    ok = client.post(
        "/api/attendance/correction-requests/7/review",
        headers={"X-CSRF-Token": "test-csrf-token"},
        json={"decision": "approve", "decision_note": "Verified"},
    )
    assert ok.status_code == 200
    assert seen[0][0] == 7
