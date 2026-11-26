"""Focused regression tests for the two browser-reported workflow bugs.

Bug 1: the Student feedback page failed because a stale server without the
       feedback API blueprint answered /api/feedback/* with 404. The app must
       expose those routes, use a canonical /workspace/ URL and surface genuine
       API failures as errors rather than as an empty/successful state.
Bug 2: attendance registers excluded real enrolments whose status had moved to
       "completed", hiding students who own saved attendance records.

Database-backed tests reuse the disposable schemas from the existing isolated
E2E modules; no test connects to the configured university database.
"""

from __future__ import annotations

import sys
from pathlib import Path

import mysql.connector

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config import Config  # noqa: E402
from app.services import attendance_service as attendance  # noqa: E402
from app.services import feedback_service as feedback  # noqa: E402
from tests.integration.test_attendance_e2e_isolated import (  # noqa: E402
    isolated as attendance_db,
    _faculty_user,
)
from tests.integration.test_feedback_e2e_isolated import (  # noqa: E402
    isolated as feedback_db,
    _login,
    _make_cycle,
    _student,
)

STATIC_JS = PROJECT_ROOT / "frontend" / "static" / "js"
TEMPLATES = PROJECT_ROOT / "frontend" / "templates"


def _connect(db_name: str):
    return mysql.connector.connect(
        host=Config.DB_HOST,
        port=Config.DB_PORT,
        user=Config.DB_USER,
        password=Config.DB_PASSWORD,
        database=db_name,
        charset="utf8mb4",
        autocommit=False,
    )


def _set_enrolment_status(db_name: str, student_id: int, status: str) -> None:
    connection = _connect(db_name)
    cursor = connection.cursor()
    try:
        cursor.execute(
            "UPDATE student_enrolments SET status = %s WHERE student_id = %s",
            (status, student_id),
        )
        connection.commit()
    finally:
        cursor.close()
        connection.close()


# ---------------------------------------------------------------------------
# Bug 1 — routes and client-side failure handling
# ---------------------------------------------------------------------------

def test_workspace_is_canonical_and_legacy_prototype_still_works(client):
    with client.session_transaction() as session:
        session["user_id"] = 1
        session["role"] = "student"
        session["role_name"] = "Student"
        session["display_name"] = "Test"
        session["login_identifier"] = "TEST"
        session["student_id"] = 1

    home = client.get("/workspace/")
    assert home.status_code == 302
    assert home.headers["Location"].endswith("/workspace/dashboard/student/index.html")

    page = client.get("/workspace/dashboard/student/feedback.html")
    assert page.status_code == 200
    assert b"static/js/feedback.js" in page.data

    # Existing bookmarks must keep working.
    assert client.get("/prototype/dashboard/student/feedback.html").status_code == 200

    dashboard = client.get("/dashboard")
    assert dashboard.status_code == 200
    assert b"/workspace/dashboard/student/index.html" in dashboard.data
    assert b"/prototype/dashboard/student/index.html" not in dashboard.data


def test_workspace_role_guard_is_not_weakened(client):
    with client.session_transaction() as session:
        session["user_id"] = 1
        session["role"] = "student"
        session["_csrf_token"] = "token"
    assert client.get("/workspace/dashboard/admin/index.html").status_code == 403
    with client.session_transaction() as session:
        session.clear()
    assert client.get("/workspace/dashboard/student/feedback.html").status_code == 302


def test_feedback_script_never_renders_failure_as_empty_or_success():
    script = (STATIC_JS / "feedback.js").read_text(encoding="utf-8")
    assert "apiMessage" in script
    assert "status === 404" in script
    assert "restart the application" in script
    assert "Array.isArray(payload.forms)" in script
    assert "showError(" in script
    # The old catch-all message must no longer be the only failure output.
    assert 'Your feedback forms could not be loaded.</p>"' not in script
    assert "No feedback forms are open for your current enrolments." in script
    # Aggregate views must remain privacy-safe.
    assert "student_id" not in script


def test_feedback_api_is_registered_and_role_scoped(feedback_db):
    seed = feedback_db["seed"]
    client = feedback_db["app"].test_client()
    assert client.get("/api/feedback/student/forms").status_code == 401

    _login(client, "student", seed["student_user_1"], seed["student_id_1"])
    response = client.get("/api/feedback/student/forms")
    assert response.status_code == 200
    assert response.json == {"forms": []}  # true empty state, not an error

    assert client.get("/api/feedback/admin/cycles").status_code == 403


def test_completed_enrolment_can_answer_a_published_cycle(feedback_db):
    seed = feedback_db["seed"]
    cycle_id = _make_cycle(feedback_db, title="Finished semester feedback")
    student_id = seed["student_id_1"]
    _set_enrolment_status(feedback_db["db_name"], student_id, "completed")
    try:
        with feedback_db["app"].app_context():
            forms = feedback.student_forms(_student(seed, 1))
        assert [int(form["cycle_id"]) for form in forms] == [int(cycle_id)]
        assert int(forms[0]["targets"][0]["subject_id"]) == seed["subject_1"]
    finally:
        _set_enrolment_status(feedback_db["db_name"], student_id, "enrolled")


# ---------------------------------------------------------------------------
# Bug 2 — real enrolments in attendance registers
# ---------------------------------------------------------------------------

def test_completed_enrolments_remain_in_roster_with_their_records(attendance_db):
    seed = attendance_db["seed"]
    app = attendance_db["app"]
    faculty = _faculty_user(seed)

    with app.app_context():
        created = attendance.create_session(
            faculty,
            {
                "subject_id": seed["subject_id"],
                "semester_id": seed["semester_id"],
                "section": "A",
                "session_date": "2026-11-18",
                "start_time": "09:00",
                "session_type": "lecture",
            },
        )
        attendance.submit_bulk(
            faculty,
            {
                "session_id": created["session_id"],
                "records": [
                    {"enrolment_id": seed["enrolment_1"], "status": "present"},
                    {"enrolment_id": seed["enrolment_2"], "status": "absent"},
                ],
            },
        )

    # Simulate the live database: these enrolments now read "completed" but
    # their historical attendance records and sessions are still valid.
    _set_enrolment_status(attendance_db["db_name"], seed["student_id_1"], "completed")
    _set_enrolment_status(attendance_db["db_name"], seed["student_id_2"], "completed")
    try:
        with app.app_context():
            roster = attendance.roster(
                faculty,
                {
                    "subject_id": seed["subject_id"],
                    "semester_id": seed["semester_id"],
                    "section": "A",
                },
            )
            with_session = attendance.roster(
                faculty, {"session_id": created["session_id"]}
            )
            student_view_1 = attendance.student_view(
                {"role": "student", "student_id": seed["student_id_1"]}
            )
            student_view_2 = attendance.student_view(
                {"role": "student", "student_id": seed["student_id_2"]}
            )

        assert {row["student_id"] for row in roster["students"]} == {
            seed["student_id_1"], seed["student_id_2"]
        }
        assert all(
            row["enrolment_status"] == "completed" for row in roster["students"]
        )
        # Exactly one row per enrolment when no session is selected.
        assert len(roster["students"]) == 2
        assert all(row["status"] is None for row in roster["students"])
        marks = {row["enrolment_id"]: row["status"] for row in with_session["students"]}
        assert marks == {
            seed["enrolment_1"]: "present",
            seed["enrolment_2"]: "absent",
        }
        assert attendance_db["scalar"]("SELECT COUNT(*) FROM attendance_records") == 2
        assert student_view_1["history"][0]["status"] == "present"
        assert student_view_2["history"][0]["status"] == "absent"
    finally:
        _set_enrolment_status(attendance_db["db_name"], seed["student_id_1"], "enrolled")
        _set_enrolment_status(attendance_db["db_name"], seed["student_id_2"], "enrolled")


def test_roster_rejects_unassigned_faculty_and_unmatched_filters(attendance_db):
    seed = attendance_db["seed"]
    app = attendance_db["app"]
    unassigned = {"user_id": 999, "role": "faculty", "faculty_id": 98765, "student_id": None}
    filters = {
        "subject_id": seed["subject_id"],
        "semester_id": seed["semester_id"],
        "section": "A",
    }
    with app.app_context():
        for bad_filters in (
            filters,
            dict(filters, subject_id=seed["subject_id"] + 100),
            dict(filters, semester_id=seed["semester_id"] + 100),
            dict(filters, section="B"),
        ):
            try:
                attendance.roster(unassigned, bad_filters)
            except PermissionError:
                continue
            raise AssertionError(f"unassigned faculty was allowed for {bad_filters}")

    client = app.test_client()
    _login(client, "faculty", seed["faculty_user_id"], faculty_id=98765)
    assert client.get("/api/attendance/faculty/roster?" + "&".join(
        f"{key}={value}" for key, value in filters.items()
    )).status_code == 403


def test_admin_enrolment_inspection_is_read_only_and_admin_only(attendance_db):
    seed = attendance_db["seed"]
    app = attendance_db["app"]
    before = attendance_db["scalar"]("SELECT COUNT(*) FROM student_enrolments")

    with app.app_context():
        rows = attendance.admin_enrolments(
            {"role": "admin", "user_id": seed["admin_user_id"]},
            {
                "subject_id": seed["subject_id"],
                "semester_id": seed["semester_id"],
                "section": "A",
            },
        )
        try:
            attendance.admin_enrolments(
                {"role": "faculty", "user_id": seed["faculty_user_id"]}, {}
            )
        except PermissionError:
            pass
        else:
            raise AssertionError("faculty must not inspect admin enrolment records")

    assert {row["student_id"] for row in rows["enrolments"]} == {
        seed["student_id_1"], seed["student_id_2"]
    }
    assert all("status" in row and "subject_code" in row for row in rows["enrolments"])
    assert set(rows["eligible_statuses"]) == {"enrolled", "completed"}
    assert attendance_db["scalar"]("SELECT COUNT(*) FROM student_enrolments") == before

    client = app.test_client()
    _login(client, "faculty", seed["faculty_user_id"], faculty_id=seed["faculty_id"])
    assert client.get("/api/attendance/admin/enrolments").status_code == 403


def test_subject_without_enrolments_returns_empty_roster(attendance_db):
    seed = attendance_db["seed"]
    connection = _connect(attendance_db["db_name"])
    cursor = connection.cursor()
    try:
        cursor.execute(
            """INSERT INTO subjects
                   (course_id, department_id, semester_number, subject_code, subject_name, credits)
               VALUES ((SELECT course_id FROM courses LIMIT 1),
                       (SELECT department_id FROM departments LIMIT 1),
                       1, 'CS999', 'No enrolments yet', 4)"""
        )
        subject_id = int(cursor.lastrowid)
        cursor.execute(
            """INSERT INTO faculty_subject_assignments
                   (faculty_id, subject_id, semester_id, section, assigned_on)
               VALUES (%s, %s, %s, 'A', '2026-06-01')""",
            (seed["faculty_id"], subject_id, seed["semester_id"]),
        )
        connection.commit()
    finally:
        cursor.close()
        connection.close()

    with attendance_db["app"].app_context():
        roster = attendance.roster(
            _faculty_user(seed),
            {
                "subject_id": subject_id,
                "semester_id": seed["semester_id"],
                "section": "A",
            },
        )
    assert roster["students"] == []  # never invent or auto-register students
