"""Notifications and announcements verification on a disposable MySQL database.

This module creates a uniquely named ``gmu_notif_e2e_<uuid>`` database, applies
the base schema plus all additive migrations, seeds a minimal university and
exercises the real MySQL-backed notification flows through authenticated Flask
routes, the service layer and scoped Socket.IO delivery. It NEVER connects to
the configured university database. The generated database is dropped by an
immediately registered finalizer.

Run explicitly with::

    python -m pytest -q tests/integration/test_notifications_e2e_isolated.py
"""

from __future__ import annotations

import json
import re
import sys
import uuid
from pathlib import Path

import mysql.connector
import pytest
from flask import session as flask_session
from werkzeug.security import generate_password_hash

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = PROJECT_ROOT / "backend"
for candidate in (str(BACKEND_DIR), str(PROJECT_ROOT)):
    if candidate not in sys.path:
        sys.path.insert(0, candidate)

from config import Config  # noqa: E402
from app import create_app  # noqa: E402
from app.realtime import socketio  # noqa: E402
from app.realtime.events import (  # noqa: E402
    NAMESPACE,
    SENSITIVE_KEY_PARTS,
    dedupe_events,
)
from app.realtime.scopes import role_room, user_room  # noqa: E402
from app.repositories import notification_repository as repo  # noqa: E402
from app.services import notification_service as service  # noqa: E402
from scripts.apply_migrations import apply_migrations  # noqa: E402
from tests.integration.test_exams_e2e_isolated import _statements  # noqa: E402

DB_PREFIX = "gmu_notif_e2e_"
CSRF_TOKEN = "phase9-isolated-csrf"


def _server_connection():
    return mysql.connector.connect(
        host=Config.DB_HOST,
        port=Config.DB_PORT,
        user=Config.DB_USER,
        password=Config.DB_PASSWORD,
        charset="utf8mb4",
        autocommit=False,
    )


def _drop_test_database(db_name: str) -> None:
    server = _server_connection()
    cursor = server.cursor()
    try:
        cursor.execute(
            "SELECT SCHEMA_NAME FROM information_schema.SCHEMATA WHERE SCHEMA_NAME = %s",
            (db_name,),
        )
        if cursor.fetchone():
            cursor.execute(f"DROP DATABASE `{db_name}`")
            server.commit()
    finally:
        cursor.close()
        server.close()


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


def _seed(cursor) -> dict[str, int]:
    password_hash = generate_password_hash("IsolatedNotificationsE2E#2026")
    role_ids: dict[str, int] = {}
    for code, name in (("admin", "Administrator"), ("faculty", "Faculty"), ("student", "Student")):
        cursor.execute("INSERT INTO roles (role_code, role_name) VALUES (%s, %s)", (code, name))
        role_ids[code] = cursor.lastrowid

    def user(role_code: str, identifier: str) -> int:
        cursor.execute(
            "INSERT INTO users (role_id, login_identifier, email, password_hash, account_status) "
            "VALUES (%s, %s, %s, %s, 'active')",
            (
                role_ids[role_code],
                identifier,
                identifier.lower().replace("-", ".") + "@example.edu",
                password_hash,
            ),
        )
        return cursor.lastrowid

    admin_user_id = user("admin", "NOTIF-E2E-ADMIN")
    faculty_user_id = user("faculty", "NOTIF-E2E-FAC")
    student_user_id = user("student", "NOTIF-E2E-STU1")
    student2_user_id = user("student", "NOTIF-E2E-STU2")
    student3_user_id = user("student", "NOTIF-E2E-STU3")

    cursor.execute(
        "INSERT INTO departments (department_code, department_name) VALUES ('CSE','Computer Science')"
    )
    department_id = cursor.lastrowid
    cursor.execute(
        "INSERT INTO departments (department_code, department_name) VALUES ('ECE','Electronics')"
    )
    department2_id = cursor.lastrowid

    cursor.execute(
        "INSERT INTO courses (department_id, course_code, course_name, level, duration_semesters) "
        "VALUES (%s, 'CS', 'Computer Science', 'UG', 8)", (department_id,)
    )
    course_id = cursor.lastrowid
    cursor.execute(
        "INSERT INTO courses (department_id, course_code, course_name, level, duration_semesters) "
        "VALUES (%s, 'EC', 'Electronics', 'UG', 8)", (department2_id,)
    )
    course2_id = cursor.lastrowid

    cursor.execute(
        "INSERT INTO academic_years (year_label, start_date, end_date, is_current, status) "
        "VALUES ('2026-27', '2026-06-01', '2027-05-31', 1, 'active')"
    )
    academic_year_id = cursor.lastrowid
    cursor.execute(
        "INSERT INTO semesters (course_id, academic_year_id, semester_number, term_label, status) "
        "VALUES (%s, %s, 1, 'Odd', 'active')", (course_id, academic_year_id)
    )
    semester_id = cursor.lastrowid
    cursor.execute(
        "INSERT INTO semesters (course_id, academic_year_id, semester_number, term_label, status) "
        "VALUES (%s, %s, 1, 'Odd', 'active')", (course2_id, academic_year_id)
    )
    semester2_id = cursor.lastrowid

    def subject(course: int, department: int, code: str, number: int) -> int:
        cursor.execute(
            """INSERT INTO subjects
                   (course_id, department_id, semester_number, subject_code,
                    subject_name, subject_type, credits, status)
               VALUES (%s, %s, %s, %s, %s, 'theory', 4, 'active')""",
            (course, department, number, code, code + " topic"),
        )
        return cursor.lastrowid

    subject_id = subject(course_id, department_id, "CS101", 1)
    other_subject_id = subject(course_id, department_id, "CS102", 1)
    subject2_id = subject(course2_id, department2_id, "EC101", 1)

    cursor.execute(
        """INSERT INTO faculty
               (user_id, department_id, employee_id, first_name, last_name,
                designation, status)
           VALUES (%s, %s, 'NOTIF-E2E-FAC', 'Isolated', 'Faculty',
                   'Assistant Professor', 'active')""",
        (faculty_user_id, department_id),
    )
    faculty_id = cursor.lastrowid

    def student(user_id: int, usn: str, department: int, course: int) -> int:
        cursor.execute(
            """INSERT INTO students
                   (user_id, department_id, course_id, usn, first_name, last_name,
                    admission_year, current_semester, status)
               VALUES (%s, %s, %s, %s, 'Isolated', 'Student', 2026, 1, 'active')""",
            (user_id, department, course, usn),
        )
        return cursor.lastrowid

    student_id = student(student_user_id, "NOTIF-E2E-STU1", department_id, course_id)
    student2_id = student(student2_user_id, "NOTIF-E2E-STU2", department_id, course_id)
    student3_id = student(student3_user_id, "NOTIF-E2E-STU3", department2_id, course2_id)

    # Only section A of CS101 is assigned to this faculty member.
    cursor.execute(
        """INSERT INTO faculty_subject_assignments
               (faculty_id, subject_id, semester_id, section, assigned_on, is_active)
           VALUES (%s, %s, %s, 'A', '2026-06-01', 1)""",
        (faculty_id, subject_id, semester_id),
    )
    assignment_id = cursor.lastrowid

    def enrol(student: int, subject: int, semester: int, section: str) -> int:
        cursor.execute(
            """INSERT INTO student_enrolments
                   (student_id, subject_id, semester_id, section, enrolment_date, status)
               VALUES (%s, %s, %s, %s, '2026-06-01', 'enrolled')""",
            (student, subject, semester, section),
        )
        return cursor.lastrowid

    enrolment_id = enrol(student_id, subject_id, semester_id, "A")
    enrol(student2_id, subject_id, semester_id, "B")
    enrol(student3_id, subject2_id, semester2_id, "A")

    cursor.execute(
        """INSERT INTO fee_structures
               (course_id, academic_year_id, semester_number, fee_head, amount,
                due_date, is_mandatory)
           VALUES (%s, %s, 1, 'Tuition', 10000.00, '2026-12-31', 1)""",
        (course_id, academic_year_id),
    )
    fee_structure_id = cursor.lastrowid
    cursor.execute(
        """INSERT INTO fee_payments
               (student_id, fee_structure_id, amount_paid, payment_date, payment_mode,
                transaction_ref, receipt_no, payment_status)
           VALUES (%s, %s, 10000.00, '2026-11-01', 'upi',
                   'NOTIF-E2E-TXN-1', 'NOTIF-E2E-RCPT-1', 'success')""",
        (student_id, fee_structure_id),
    )
    payment_id = cursor.lastrowid

    cursor.execute(
        """INSERT INTO semester_exams
               (subject_id, semester_id, exam_name, exam_date, max_marks, passing_marks)
           VALUES (%s, %s, 'End Semester', '2026-10-01', 100, 40)""",
        (subject_id, semester_id),
    )
    exam_id = cursor.lastrowid
    cursor.execute(
        """INSERT INTO exam_publications
               (exam_id, semester_id, subject_id, is_published, published_at,
                published_by_user_id)
           VALUES (%s, %s, %s, 1, '2026-11-01 10:00:00', %s)""",
        (exam_id, semester_id, subject_id, admin_user_id),
    )
    cursor.execute(
        """INSERT INTO semester_marks
               (exam_id, enrolment_id, marks_obtained, grade, grade_point,
                result_status, published_at)
           VALUES (%s, %s, 82.00, 'A', 8.2, 'pass', '2026-11-01 10:00:00')""",
        (exam_id, enrolment_id),
    )
    cursor.execute(
        """INSERT INTO attendance_sessions
               (assignment_id, session_date, start_time, topic, session_type,
                created_by_user_id)
           VALUES (%s, '2026-11-02', '10:00:00', 'Phase 9 class', 'lecture', %s)""",
        (assignment_id, faculty_user_id),
    )
    session_id = cursor.lastrowid

    return {
        "admin_user_id": admin_user_id,
        "faculty_user_id": faculty_user_id,
        "student_user_id": student_user_id,
        "student2_user_id": student2_user_id,
        "student3_user_id": student3_user_id,
        "faculty_id": faculty_id,
        "student_id": student_id,
        "student2_id": student2_id,
        "student3_id": student3_id,
        "department_id": department_id,
        "department2_id": department2_id,
        "course_id": course_id,
        "semester_id": semester_id,
        "semester2_id": semester2_id,
        "subject_id": subject_id,
        "other_subject_id": other_subject_id,
        "assignment_id": assignment_id,
        "payment_id": payment_id,
        "exam_id": exam_id,
        "attendance_session_id": session_id,
    }


@pytest.fixture(scope="module")
def notif_env(request):
    db_name = DB_PREFIX + uuid.uuid4().hex[:12]
    assert re.fullmatch(r"gmu_notif_e2e_[0-9a-f]{12}", db_name), "unsafe test database name"
    request.addfinalizer(lambda: _drop_test_database(db_name))

    server = _server_connection()
    cursor = server.cursor()
    try:
        cursor.execute(
            f"CREATE DATABASE `{db_name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci"
        )
        server.commit()
    finally:
        cursor.close()
        server.close()

    connection = _connect(db_name)
    cursor = connection.cursor()
    try:
        for statement in _statements(
            (PROJECT_ROOT / "database" / "schema" / "001_schema.sql").read_text(encoding="utf-8")
        ):
            upper = " ".join(statement.upper().split())
            if upper.startswith("CREATE DATABASE") or upper.startswith("USE "):
                continue
            cursor.execute(statement)
        connection.commit()
    finally:
        cursor.close()
        connection.close()

    apply_migrations(database=db_name)

    connection = _connect(db_name)
    cursor = connection.cursor()
    try:
        seed = _seed(cursor)
        connection.commit()
    finally:
        cursor.close()
        connection.close()

    app = create_app({
        "TESTING": True,
        "SECRET_KEY": "isolated-notifications-e2e-only",
        "DB_NAME": db_name,
        "LOGIN_FAILURE_DELAY_SECONDS": 0.0,
    })

    def rows(query, params=None):
        connection = _connect(db_name)
        try:
            cursor = connection.cursor(dictionary=True)
            try:
                cursor.execute(query, params or ())
                return cursor.fetchall()
            finally:
                cursor.close()
        finally:
            connection.close()

    def scalar(query, params=None):
        result = rows(query, params)
        return list(result[0].values())[0] if result else None

    def execute(query, params=None):
        connection = _connect(db_name)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(query, params or ())
                connection.commit()
                return cursor.lastrowid
            finally:
                cursor.close()
        finally:
            connection.close()

    try:
        yield {
            "app": app,
            "db_name": db_name,
            "seed": seed,
            "rows": rows,
            "scalar": scalar,
            "execute": execute,
            "ids": {},
        }
    finally:
        _drop_test_database(db_name)


def _login(env, actor: str):
    """Return a test client with a server-side session for the chosen actor."""
    seed = env["seed"]
    identities = {
        "admin": ("admin", seed["admin_user_id"], None, None),
        "faculty": ("faculty", seed["faculty_user_id"], seed["faculty_id"], None),
        "student": ("student", seed["student_user_id"], None, seed["student_id"]),
        "student2": ("student", seed["student2_user_id"], None, seed["student2_id"]),
        "student3": ("student", seed["student3_user_id"], None, seed["student3_id"]),
    }
    role, user_id, faculty_id, student_id = identities[actor]
    client = env["app"].test_client()
    with client.session_transaction() as session:
        session["user_id"] = user_id
        session["role"] = role
        session["role_name"] = role.title()
        session["display_name"] = actor.title()
        session["login_identifier"] = actor.upper()
        session["faculty_id"] = faculty_id
        session["student_id"] = student_id
        session["_csrf_token"] = CSRF_TOKEN
    return client


def _post(client, path: str, payload: dict | None = None):
    return client.post(path, json=payload or {}, headers={"X-CSRF-Token": CSRF_TOKEN})


def _put(client, path: str, payload: dict | None = None):
    return client.put(path, json=payload or {}, headers={"X-CSRF-Token": CSRF_TOKEN})


def _announcement(title: str, target: dict, *, category: str = "academic") -> dict:
    return {
        "title": title,
        "message": "A stored notice for the selected audience.",
        "category": category,
        "priority": "normal",
        "targets": [target],
    }


def _all_students() -> dict:
    return {"target_type": "all_students"}


def _assert_clean_payload(payload) -> None:
    if isinstance(payload, str):
        payload = json.loads(payload)
    for key in payload or {}:
        assert not any(part in str(key).lower() for part in SENSITIVE_KEY_PARTS), key
    serialized = json.dumps(payload, default=str)
    assert "NOTIF-E2E" not in serialized
    assert "A stored notice" not in serialized


def _events_since(env, event_id: int) -> list[dict]:
    return env["rows"](
        "SELECT event_id, event_type, room, audience_scope, payload, status "
        "FROM event_outbox WHERE event_id > %s ORDER BY event_id",
        (event_id,),
    )


# ---------------------------------------------------------------------------
# Tests (ordered; the module fixture is shared deliberately)
# ---------------------------------------------------------------------------


def test_phase9_schema_is_additive_and_starts_empty(notif_env):
    ledger = [row["migration_id"] for row in notif_env["rows"](
        "SELECT migration_id FROM schema_migrations ORDER BY migration_id"
    )]
    # 001-005 are the preserved Phase 1-9 migrations; 006 is the additive
    # attendance/feedback workflow migration applied in the current phase.
    assert ledger == ["001", "002", "003", "004", "005", "006"]
    for table in ("notifications", "notification_reads"):
        assert notif_env["scalar"](
            "SELECT COUNT(*) FROM information_schema.TABLES "
            "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s",
            (notif_env["db_name"], table),
        ) == 1
    for table in ("notification_targets", "notification_deliveries", "announcement_archives"):
        assert notif_env["scalar"](f"SELECT COUNT(*) FROM {table}") == 0
    assert notif_env["scalar"]("SELECT COUNT(*) FROM notifications") == 0
    assert notif_env["scalar"]("SELECT COUNT(*) FROM notification_reads") == 0


def test_admin_creates_announcement_with_scoped_post_commit_events(notif_env):
    seed = notif_env["seed"]
    before_events = notif_env["scalar"]("SELECT COALESCE(MAX(event_id), 0) FROM event_outbox")
    before_audits = notif_env["scalar"]("SELECT COUNT(*) FROM audit_log")
    client = _login(notif_env, "admin")

    response = _post(client, "/api/notifications/announcements",
                     _announcement("Admin all-students notice", _all_students()))
    assert response.status_code == 201
    body = response.get_json()
    notification_id = body["notification_id"]
    notif_env["ids"]["admin_all"] = notification_id
    assert body["recipient_count"] == 3

    assert notif_env["scalar"](
        "SELECT target_role FROM notifications WHERE notification_id = %s", (notification_id,)
    ) == "student"
    assert notif_env["scalar"](
        "SELECT is_published FROM notifications WHERE notification_id = %s", (notification_id,)
    ) == 1
    assert notif_env["scalar"](
        "SELECT COUNT(*) FROM notification_targets WHERE notification_id = %s", (notification_id,)
    ) == 1
    delivered_users = [row["user_id"] for row in notif_env["rows"](
        "SELECT user_id FROM notification_deliveries WHERE notification_id = %s ORDER BY user_id",
        (notification_id,),
    )]
    assert delivered_users == sorted([
        seed["student_user_id"], seed["student2_user_id"], seed["student3_user_id"]
    ])

    events = _events_since(notif_env, before_events)
    expected_rooms = [role_room("admin")] + [
        user_room(user_id) for user_id in delivered_users
    ]
    assert [event["room"] for event in events] == expected_rooms
    assert {event["event_type"] for event in events} == {"notification.created"}
    assert all(event["status"] == "published" for event in events)
    for event in events:
        _assert_clean_payload(event["payload"])
    assert notif_env["scalar"](
        "SELECT COUNT(*) FROM audit_log WHERE entity_type = 'announcement' "
        "AND action = 'notification.announcement_created'"
    ) == before_audits + 1


def test_admin_target_types_resolve_only_stored_university_facts(notif_env):
    seed = notif_env["seed"]
    client = _login(notif_env, "admin")
    cases = [
        ("department", {"target_type": "department", "department_id": seed["department_id"]}, 2),
        ("semester", {"target_type": "semester", "semester_id": seed["semester_id"]}, 2),
        ("section", {
            "target_type": "section",
            "semester_id": seed["semester_id"],
            "section": "A",
        }, 1),
    ]
    for name, target, expected_count in cases:
        response = _post(client, "/api/notifications/announcements",
                         _announcement("Admin " + name + " notice", target))
        assert response.status_code == 201, response.get_data(as_text=True)
        assert response.get_json()["recipient_count"] == expected_count
        notification_id = response.get_json()["notification_id"]
        actual = notif_env["scalar"](
            "SELECT COUNT(*) FROM notification_deliveries WHERE notification_id = %s",
            (notification_id,),
        )
        assert actual == expected_count

    options = client.get("/api/notifications/options")
    assert options.status_code == 200
    assert any(
        int(row["semester_id"]) == seed["semester_id"] and row["section"] == "A"
        for row in options.get_json()["sections"]
    )


def test_faculty_scope_is_enforced_for_announcements(notif_env):
    seed = notif_env["seed"]
    client = _login(notif_env, "faculty")
    assigned = {
        "target_type": "subject",
        "subject_id": seed["subject_id"],
        "semester_id": seed["semester_id"],
        "section": "A",
    }
    response = _post(client, "/api/notifications/announcements",
                     _announcement("Faculty section notice", assigned))
    assert response.status_code == 201, response.get_data(as_text=True)
    faculty_notification_id = response.get_json()["notification_id"]
    notif_env["ids"]["faculty_section"] = faculty_notification_id
    assert response.get_json()["recipient_count"] == 1

    recipients = [row["user_id"] for row in notif_env["rows"](
        "SELECT user_id FROM notification_deliveries WHERE notification_id = %s",
        (faculty_notification_id,),
    )]
    assert recipients == [seed["student_user_id"]]

    before = notif_env["scalar"]("SELECT COUNT(*) FROM notifications")
    out_of_scope = dict(assigned, section="B")
    denied = _post(client, "/api/notifications/announcements",
                   _announcement("Faculty out-of-scope notice", out_of_scope))
    assert denied.status_code == 403
    wrong_type = _post(client, "/api/notifications/announcements",
                       _announcement("Faculty invalid target", _all_students()))
    assert wrong_type.status_code == 400
    assert notif_env["scalar"]("SELECT COUNT(*) FROM notifications") == before

    options = client.get("/api/notifications/options")
    assert options.status_code == 200
    assert [row["section"] for row in options.get_json()["assignments"]] == ["A"]


def test_student_inbox_is_private_and_read_state_is_durable(notif_env):
    seed = notif_env["seed"]
    faculty_notification_id = notif_env["ids"]["faculty_section"]
    student = _login(notif_env, "student")

    inbox = student.get("/api/notifications/inbox")
    assert inbox.status_code == 200
    own_titles = {row["title"] for row in inbox.get_json()["notifications"]}
    assert "Faculty section notice" in own_titles
    assert "Admin department notice" in own_titles
    assert len(own_titles) >= 2
    before_unread = student.get("/api/notifications/unread-count").get_json()["unread"]
    assert before_unread >= 2

    first = _post(student, f"/api/notifications/{faculty_notification_id}/read")
    assert first.status_code == 200
    assert first.get_json()["changed"] is True
    second = _post(student, f"/api/notifications/{faculty_notification_id}/read")
    assert second.status_code == 200
    assert second.get_json()["changed"] is False
    assert student.get("/api/notifications/unread-count").get_json()["unread"] == before_unread - 1

    read_titles = {row["title"] for row in student.get(
        "/api/notifications/inbox?status=read"
    ).get_json()["notifications"]}
    assert "Faculty section notice" in read_titles
    assert notif_env["scalar"](
        "SELECT COUNT(*) FROM notification_reads WHERE notification_id = %s AND user_id = %s",
        (faculty_notification_id, seed["student_user_id"]),
    ) == 1

    other = _login(notif_env, "student2")
    other_titles = {row["title"] for row in other.get("/api/notifications/inbox").get_json()["notifications"]}
    assert "Faculty section notice" not in other_titles
    assert other.get("/api/notifications/unread-count").get_json()["unread"] >= 1
    assert _post(other, f"/api/notifications/{faculty_notification_id}/read").status_code == 404
    assert student.get("/api/notifications/announcements").status_code == 403


def test_admin_edit_archive_and_delivery_stats(notif_env):
    seed = notif_env["seed"]
    admin = _login(notif_env, "admin")
    create = _post(admin, "/api/notifications/announcements", _announcement(
        "Lifecycle notice",
        {"target_type": "department", "department_id": seed["department_id"]},
    ))
    assert create.status_code == 201
    notification_id = create.get_json()["notification_id"]

    stats = admin.get(f"/api/notifications/stats/{notification_id}").get_json()
    assert stats["targeted"] == 2
    assert stats["delivered"] == 2
    assert stats["unread"] == 2
    assert stats["read"] == 0
    assert stats["archived"] is False

    student = _login(notif_env, "student")
    assert _post(student, f"/api/notifications/{notification_id}/read").status_code == 200
    stats = admin.get(f"/api/notifications/stats/{notification_id}").get_json()
    assert stats["unread"] == 1
    assert stats["read"] == 1
    assert stats["read_percent"] == 50.0

    faculty = _login(notif_env, "faculty")
    assert _put(faculty, f"/api/notifications/announcements/{notification_id}",
                _announcement("Unauthorized edit", _all_students())).status_code == 403

    edit = _put(admin, f"/api/notifications/announcements/{notification_id}",
                _announcement("Lifecycle notice updated", _all_students()))
    assert edit.status_code == 200
    assert edit.get_json()["recipient_count"] == 3
    assert notif_env["scalar"](
        "SELECT title FROM notifications WHERE notification_id = %s", (notification_id,)
    ) == "Lifecycle notice updated"
    assert notif_env["scalar"](
        "SELECT COUNT(*) FROM notification_deliveries WHERE notification_id = %s", (notification_id,)
    ) == 3
    assert admin.get(f"/api/notifications/stats/{notification_id}").get_json()["targeted"] == 3

    archive = _post(admin, f"/api/notifications/announcements/{notification_id}/archive",
                    {"reason": "Superseded"})
    assert archive.status_code == 200
    assert archive.get_json()["archived"] is True
    assert notif_env["scalar"](
        "SELECT is_published FROM notifications WHERE notification_id = %s", (notification_id,)
    ) == 0
    assert notif_env["scalar"](
        "SELECT COUNT(*) FROM announcement_archives WHERE notification_id = %s", (notification_id,)
    ) == 1
    assert admin.get(f"/api/notifications/stats/{notification_id}").get_json()["archived"] is True
    assert _put(admin, f"/api/notifications/announcements/{notification_id}",
                _announcement("Cannot edit archived", _all_students())).status_code == 403

    # Archived notices remain readable by recipients with their archived reason.
    archived_titles = {row["title"] for row in student.get(
        "/api/notifications/inbox?archived=1"
    ).get_json()["notifications"]}
    assert "Lifecycle notice updated" in archived_titles


def test_unauthorized_access_and_csrf_are_enforced(notif_env):
    notification_id = notif_env["ids"]["admin_all"]
    anonymous = notif_env["app"].test_client()
    # Supply a valid CSRF token so the API authorization layer, not the
    # global CSRF guard, is what rejects the unauthenticated request.
    with anonymous.session_transaction() as session:
        session["_csrf_token"] = CSRF_TOKEN
    assert _post(anonymous, "/api/notifications/announcements",
                 _announcement("Anonymous", _all_students())).status_code == 401
    assert anonymous.get("/api/notifications/inbox").status_code == 302

    student = _login(notif_env, "student")
    assert student.get("/api/notifications/options").status_code == 403
    assert student.get("/api/notifications/announcements").status_code == 403
    assert student.get(f"/api/notifications/stats/{notification_id}").status_code == 403
    assert _post(student, "/api/notifications/announcements",
                 _announcement("Student forbidden", _all_students())).status_code == 403
    assert student.get("/notifications/admin/").status_code == 403
    assert student.get("/notifications/student/").status_code == 200

    admin = _login(notif_env, "admin")
    assert admin.get("/notifications/admin/").status_code == 200
    missing_token = admin.post(
        "/api/notifications/announcements",
        json=_announcement("Missing token", _all_students()),
    )
    assert missing_token.status_code == 400
    assert notif_env["scalar"](
        "SELECT COUNT(*) FROM notifications WHERE title = 'Missing token'"
    ) == 0


def test_scoped_socket_delivery_reconnect_catchup_and_deduplication(notif_env, monkeypatch):
    seed = notif_env["seed"]
    before_events = int(notif_env["scalar"](
        "SELECT COALESCE(MAX(event_id), 0) FROM event_outbox"
    ) or 0)
    identity = {
        "user_id": seed["student_user_id"],
        "role": "student",
        "student_id": seed["student_id"],
        "faculty_id": None,
        "display_name": "Isolated Student",
    }
    monkeypatch.setattr("app.realtime.socketio_handlers.session_user", lambda: identity)
    monkeypatch.setattr("app.realtime.socketio_handlers.latest_event_id", lambda: before_events)

    socket_client = socketio.test_client(notif_env["app"], namespace=NAMESPACE)
    socket_client.get_received(NAMESPACE)
    assert socket_client.is_connected(NAMESPACE)

    socket_client.emit("subscribe", {"rooms": [
        user_room(seed["student_user_id"]),
        user_room(seed["student2_user_id"]),
        role_room("admin"),
    ]}, namespace=NAMESPACE)
    subscribed = next(
        packet for packet in socket_client.get_received(NAMESPACE)
        if packet["name"] == "realtime:subscribed"
    )
    assert set(subscribed["args"][0]["rooms"]) == {user_room(seed["student_user_id"])}
    assert set(subscribed["args"][0]["denied"]) == {
        user_room(seed["student2_user_id"]), role_room("admin")
    }

    admin = _login(notif_env, "admin")
    create = _post(admin, "/api/notifications/announcements", _announcement(
        "Realtime section notice",
        {"target_type": "section", "semester_id": seed["semester_id"], "section": "A"},
    ))
    assert create.status_code == 201
    notification_id = create.get_json()["notification_id"]

    received = socket_client.get_received(NAMESPACE)
    event_packets = [packet for packet in received if packet["name"] == "realtime:event"]
    assert event_packets, received
    payload = event_packets[-1]["args"][0]
    assert payload["notification_id"] == notification_id
    assert payload["action"] == "created"
    assert payload["recipient_count"] == 1
    _assert_clean_payload(payload)
    socket_client.disconnect(namespace=NAMESPACE)

    student = _login(notif_env, "student")
    first_catchup = student.get(
        f"/api/realtime/events?after={before_events}&limit=50"
    ).get_json()
    second_catchup = student.get(
        f"/api/realtime/events?after={before_events}&limit=50"
    ).get_json()
    assert first_catchup["events"] == second_catchup["events"]
    assert any(event["payload"].get("notification_id") == notification_id
               for event in first_catchup["events"])
    assert all(event["room"] in {
        user_room(seed["student_user_id"]), role_room("student")
    } for event in first_catchup["events"])
    for event in first_catchup["events"]:
        _assert_clean_payload(event["payload"])
    unique = dedupe_events(first_catchup["events"] + second_catchup["events"])
    assert len(unique) == len(first_catchup["events"])
    assert notif_env["scalar"](
        "SELECT COUNT(*) FROM event_outbox_reads WHERE user_id = %s",
        (seed["student_user_id"],),
    ) >= 1


def test_rollback_removes_notification_target_event_and_audit(notif_env, monkeypatch):
    seed = notif_env["seed"]
    counters = {
        "notifications": notif_env["scalar"]("SELECT COUNT(*) FROM notifications"),
        "targets": notif_env["scalar"]("SELECT COUNT(*) FROM notification_targets"),
        "deliveries": notif_env["scalar"]("SELECT COUNT(*) FROM notification_deliveries"),
        "events": notif_env["scalar"]("SELECT COUNT(*) FROM event_outbox"),
        "audits": notif_env["scalar"]("SELECT COUNT(*) FROM audit_log"),
    }

    def boom(*args, **kwargs):
        raise RuntimeError("simulated delivery failure")

    monkeypatch.setattr(repo, "insert_deliveries", boom)
    with notif_env["app"].test_request_context("/api/notifications/announcements"):
        flask_session.update({
            "user_id": seed["admin_user_id"],
            "role": "admin",
            "faculty_id": None,
            "student_id": None,
            "_csrf_token": CSRF_TOKEN,
        })
        with pytest.raises(RuntimeError):
            service.create_announcement("admin", _announcement(
                "Rollback notice", _all_students()
            ))

    assert notif_env["scalar"]("SELECT COUNT(*) FROM notifications") == counters["notifications"]
    assert notif_env["scalar"]("SELECT COUNT(*) FROM notification_targets") == counters["targets"]
    assert notif_env["scalar"]("SELECT COUNT(*) FROM notification_deliveries") == counters["deliveries"]
    assert notif_env["scalar"]("SELECT COUNT(*) FROM event_outbox") == counters["events"]
    assert notif_env["scalar"]("SELECT COUNT(*) FROM audit_log") == counters["audits"]
    assert notif_env["scalar"](
        "SELECT COUNT(*) FROM notifications WHERE title = 'Rollback notice'"
    ) == 0

    admin = _login(notif_env, "admin")
    invalid = _post(admin, "/api/notifications/announcements", _announcement(
        "Invalid target notice", {"target_type": "department", "department_id": 999999}
    ))
    assert invalid.status_code == 404
    assert notif_env["scalar"]("SELECT COUNT(*) FROM notifications") == counters["notifications"]


def test_explicit_operational_triggers_use_stored_facts_only(notif_env):
    seed = notif_env["seed"]
    admin = _login(notif_env, "admin")
    faculty = _login(notif_env, "faculty")

    assert _post(faculty, "/api/notifications/triggers/exam-results",
                 {"exam_id": seed["exam_id"]}).status_code == 403
    assert _post(admin, "/api/notifications/triggers/attendance",
                 {"session_id": seed["attendance_session_id"]}).status_code == 403

    triggers = [
        ("exam-results", {"exam_id": seed["exam_id"]}, "exam", 1, seed["student_user_id"]),
        ("fee-verification", {"payment_id": seed["payment_id"]}, "fees", 1, seed["student_user_id"]),
    ]
    for kind, body, category, expected_count, expected_user in triggers:
        before = notif_env["scalar"]("SELECT COUNT(*) FROM notifications")
        response = _post(admin, f"/api/notifications/triggers/{kind}", body)
        assert response.status_code == 201, response.get_data(as_text=True)
        assert response.get_json()["recipient_count"] == expected_count
        notification_id = response.get_json()["notification_id"]
        assert notif_env["scalar"](
            "SELECT category FROM notifications WHERE notification_id = %s", (notification_id,)
        ) == category
        recipients = [row["user_id"] for row in notif_env["rows"](
            "SELECT user_id FROM notification_deliveries WHERE notification_id = %s",
            (notification_id,),
        )]
        assert recipients == [expected_user]
        assert notif_env["scalar"]("SELECT COUNT(*) FROM notifications") == before + 1

    attendance = _post(faculty, "/api/notifications/triggers/attendance",
                       {"session_id": seed["attendance_session_id"]})
    assert attendance.status_code == 201, attendance.get_data(as_text=True)
    assert attendance.get_json()["recipient_count"] == 1
    assert notif_env["scalar"](
        "SELECT category FROM notifications WHERE notification_id = %s",
        (attendance.get_json()["notification_id"],),
    ) == "attendance"

    before = notif_env["scalar"]("SELECT COUNT(*) FROM notifications")
    assert _post(admin, "/api/notifications/triggers/exam-results",
                 {"exam_id": 999999}).status_code == 404
    assert _post(admin, "/api/notifications/triggers/fee-verification",
                 {"payment_id": 999999}).status_code == 404
    assert notif_env["scalar"]("SELECT COUNT(*) FROM notifications") == before


def test_notification_assets_and_indicator_are_wired_without_browser_use():
    dashboard_dir = PROJECT_ROOT / "frontend" / "dashboard"
    pages = sorted(dashboard_dir.glob("*/*.html"))
    # 35 original role pages plus the new faculty feedback page.
    assert len(pages) == 36
    for path in pages:
        text = path.read_text(encoding="utf-8")
        assert "css/notifications.css" in text, path
        assert "js/notifications.js" in text, path
        assert "css/realtime.css" in text, path
        assert "js/realtime.js" in text, path

    for role in ("admin", "faculty", "student"):
        text = (dashboard_dir / role / "notifications.html").read_text(encoding="utf-8")
        assert f'data-notification-role="{role}"' in text
        assert "data-notification-list" in text
        assert "data-unread-count" in text

    shell = (PROJECT_ROOT / "frontend" / "templates" / "dashboard.html").read_text(encoding="utf-8")
    assert "data-notification-role" in shell
    assert "data-unread-count" in shell
    assert "js/notifications.js" in shell
    assert "css/notifications.css" in shell

    app_shell = (PROJECT_ROOT / "frontend" / "static" / "js" / "app-shell.js").read_text(encoding="utf-8")
    assert "data-notification-dropdown" in app_shell
    assert 'page: "notifications", href: "notifications.html"' in app_shell

    client_js = (PROJECT_ROOT / "frontend" / "static" / "js" / "notifications.js").read_text(encoding="utf-8")
    assert 'target_type: "section", semester_id: row.semester_id, section: section' in client_js
