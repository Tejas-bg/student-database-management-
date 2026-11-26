"""Course/Subject Management verification against a disposable MySQL database.

This module creates a uniquely named database, applies the additive migrations,
seeds a minimal university and exercises the real transactional write flows. It
NEVER connects to the configured university database: every connection is
overridden with the isolated database name, which is dropped in teardown.

Run explicitly with::

    python -m pytest -q tests/integration/test_academics_e2e_isolated.py
"""

from __future__ import annotations

import re
import sys
import uuid
from pathlib import Path

import mysql.connector
import pytest
from werkzeug.security import generate_password_hash

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = PROJECT_ROOT / "backend"
for candidate in (str(BACKEND_DIR), str(PROJECT_ROOT)):
    if candidate not in sys.path:
        sys.path.insert(0, candidate)

from config import Config  # noqa: E402
from app import create_app  # noqa: E402
from app.realtime.scopes import role_room  # noqa: E402
from app.services import academic_service as service  # noqa: E402
from scripts.apply_migrations import apply_migrations, strip_comments  # noqa: E402

DB_PREFIX = "gmu_acad_e2e_"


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
    """Drop only a generated test database, if it still exists."""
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


def _statements(sql: str) -> list[str]:
    """Split on semicolons outside quoted strings (COMMENTs may contain ';')."""
    text = strip_comments(sql)
    statements: list[str] = []
    current: list[str] = []
    quote: str | None = None
    escaped = False
    index = 0
    while index < len(text):
        char = text[index]
        if quote:
            current.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                if index + 1 < len(text) and text[index + 1] == quote:
                    current.append(text[index + 1])
                    index += 2
                    continue
                quote = None
        elif char in ("'", '"', "`"):
            quote = char
            current.append(char)
        elif char == ";":
            statement = "".join(current).strip()
            if statement:
                statements.append(statement)
            current = []
        else:
            current.append(char)
        index += 1
    tail = "".join(current).strip()
    if tail:
        statements.append(tail)
    return statements


def _seed(cursor) -> dict[str, int]:
    password_hash = generate_password_hash("IsolatedAcademicsE2E#2026")

    role_ids: dict[str, int] = {}
    for code, name in (("admin", "Administrator"), ("faculty", "Faculty"), ("student", "Student")):
        cursor.execute(
            "INSERT INTO roles (role_code, role_name) VALUES (%s, %s)", (code, name)
        )
        role_ids[code] = cursor.lastrowid

    def user(role_code: str, identifier: str, email: str) -> int:
        cursor.execute(
            "INSERT INTO users (role_id, login_identifier, email, password_hash, account_status) "
            "VALUES (%s, %s, %s, %s, 'active')",
            (role_ids[role_code], identifier, email, password_hash),
        )
        return cursor.lastrowid

    admin_user_id = user("admin", "ACAD-E2E-ADMIN", "acad-e2e-admin@example.edu")
    faculty_user_id = user("faculty", "ACAD-E2E-FAC", "acad-e2e-fac@example.edu")
    student_user_id = user("student", "ACAD-E2E-STU", "acad-e2e-stu@example.edu")

    cursor.execute(
        "INSERT INTO departments (department_code, department_name) "
        "VALUES ('CSE','Computer Science')"
    )
    department_id = cursor.lastrowid
    cursor.execute(
        "INSERT INTO courses (department_id, course_code, course_name, level, duration_semesters) "
        "VALUES (%s, 'CS', 'Computer Science', 'UG', 8)",
        (department_id,),
    )
    course_id = cursor.lastrowid
    cursor.execute(
        "INSERT INTO academic_years (year_label, start_date, end_date, is_current, status) "
        "VALUES ('2026-27', '2026-06-01', '2027-05-31', 1, 'active')"
    )
    academic_year_id = cursor.lastrowid
    cursor.execute(
        "INSERT INTO semesters (course_id, academic_year_id, semester_number, term_label, status) "
        "VALUES (%s, %s, 1, 'Odd', 'active')",
        (course_id, academic_year_id),
    )
    semester_id = cursor.lastrowid
    cursor.execute(
        """INSERT INTO subjects
               (course_id, department_id, semester_number, subject_code,
                subject_name, subject_type, credits, status)
           VALUES (%s, %s, 1, 'CS101', 'Databases', 'theory', 4, 'active')""",
        (course_id, department_id),
    )
    subject_id = cursor.lastrowid

    cursor.execute(
        """INSERT INTO faculty
               (user_id, department_id, employee_id, first_name, last_name,
                designation, status)
           VALUES (%s, %s, 'ACAD-E2E-FAC', 'Existing', 'Faculty',
                   'Assistant Professor', 'active')""",
        (faculty_user_id, department_id),
    )
    faculty_id = cursor.lastrowid
    cursor.execute(
        """INSERT INTO students
               (user_id, department_id, course_id, usn, first_name, last_name,
                admission_year, current_semester, status)
           VALUES (%s, %s, %s, 'ACAD-E2E-STU', 'Existing', 'Student', 2026, 1, 'active')""",
        (student_user_id, department_id, course_id),
    )
    student_id = cursor.lastrowid

    cursor.execute(
        """INSERT INTO faculty_subject_assignments
               (faculty_id, subject_id, semester_id, section, assigned_on, is_active)
           VALUES (%s, %s, %s, 'A', '2026-06-01', 1)""",
        (faculty_id, subject_id, semester_id),
    )
    cursor.execute(
        """INSERT INTO student_enrolments
               (student_id, subject_id, semester_id, section, enrolment_date, status)
           VALUES (%s, %s, %s, 'A', '2026-06-01', 'enrolled')""",
        (student_id, subject_id, semester_id),
    )

    return {
        "admin_user_id": admin_user_id,
        "faculty_user_id": faculty_user_id,
        "student_user_id": student_user_id,
        "faculty_id": faculty_id,
        "student_id": student_id,
        "department_id": department_id,
        "course_id": course_id,
        "semester_id": semester_id,
        "subject_id": subject_id,
    }


@pytest.fixture(scope="module")
def academics_env(request):
    db_name = DB_PREFIX + uuid.uuid4().hex[:12]
    assert re.fullmatch(r"gmu_acad_e2e_[0-9a-f]{12}", db_name), "unsafe test database name"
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

    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "isolated-academics-e2e-only",
            "DB_NAME": db_name,
            "LOGIN_FAILURE_DELAY_SECONDS": 0.0,
        }
    )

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
        }
    finally:
        _drop_test_database(db_name)


def _course_payload(code: str, seed: dict) -> dict:
    return {
        "department_id": seed["department_id"],
        "course_code": code,
        "course_name": "Isolated Test Course",
        "level": "UG",
        "duration_semesters": 6,
        "total_credits": 120,
        "status": "active",
    }


def _subject_payload(code: str, seed: dict) -> dict:
    return {
        "course_id": seed["course_id"],
        "department_id": seed["department_id"],
        "semester_number": 2,
        "subject_code": code,
        "subject_name": "Isolated Test Subject",
        "subject_type": "theory",
        "credits": 3,
        "status": "active",
    }


def test_create_writes_audit_and_publishes_admin_event_after_commit(academics_env):
    seed = academics_env["seed"]
    before_events = academics_env["scalar"]("SELECT COUNT(*) FROM event_outbox")
    before_audits = academics_env["scalar"]("SELECT COUNT(*) FROM audit_log")

    with academics_env["app"].app_context():
        course_id = service.create_course("admin", **_course_payload("ACAD-E2E-NEW", seed))
        subject_id = service.create_subject("admin", **_subject_payload("ACAD-E2E-NEW", seed))

    assert course_id and subject_id
    events = academics_env["rows"](
        "SELECT event_type, room, audience_scope, status, payload FROM event_outbox "
        "ORDER BY event_id"
    )[before_events:]
    assert [event["event_type"] for event in events] == ["course.created", "subject.created"]
    assert all(event["room"] == role_room("admin") for event in events)
    assert all(event["audience_scope"] == "role" for event in events)
    assert all(event["status"] == "published" for event in events)

    serialized = str([event["payload"] for event in events]).lower()
    for secret in ("course_name", "subject_name", "course_code", "subject_code"):
        assert secret not in serialized

    audits = academics_env["rows"]("SELECT action FROM audit_log ORDER BY audit_id")
    assert [row["action"] for row in audits][before_audits:] == [
        "course.created",
        "subject.created",
    ]


def test_update_publishes_admin_events_and_persists_changes(academics_env):
    seed = academics_env["seed"]
    course_id = seed["course_id"]
    subject_id = seed["subject_id"]
    before_events = academics_env["scalar"]("SELECT COUNT(*) FROM event_outbox")

    course_data = _course_payload("CS", seed)
    course_data["course_name"] = "Updated Computer Science"
    course_data["duration_semesters"] = 8
    subject_data = _subject_payload("CS101", seed)
    # The seeded subject has an enrolment and an assignment, so its course and
    # semester must stay unchanged; only descriptive fields may be updated.
    subject_data["semester_number"] = 1
    subject_data["subject_name"] = "Updated Databases"
    subject_data["credits"] = 5

    with academics_env["app"].app_context():
        assert service.update_course("admin", course_id, **course_data) is True
        assert service.update_subject("admin", subject_id, **subject_data) is True

    assert academics_env["scalar"](
        "SELECT course_name FROM courses WHERE course_id = %s", (course_id,)
    ) == "Updated Computer Science"
    assert academics_env["scalar"](
        "SELECT credits FROM subjects WHERE subject_id = %s", (subject_id,)
    ) == 5

    events = academics_env["rows"](
        "SELECT event_type, room, status FROM event_outbox ORDER BY event_id"
    )[before_events:]
    assert [event["event_type"] for event in events] == ["course.updated", "subject.updated"]
    assert all(event["room"] == role_room("admin") for event in events)
    assert all(event["status"] == "published" for event in events)


def test_delete_removes_rows_and_notifies_admins_only(academics_env):
    seed = academics_env["seed"]
    before_events = academics_env["scalar"]("SELECT COUNT(*) FROM event_outbox")

    with academics_env["app"].app_context():
        course_id = service.create_course("admin", **_course_payload("ACAD-E2E-DEL", seed))
        subject_payload = _subject_payload("ACAD-E2E-DEL", seed)
        subject_payload["course_id"] = course_id
        subject_payload["semester_number"] = 3
        subject_id = service.create_subject("admin", **subject_payload)
        assert service.delete_subject("admin", subject_id) is True
        assert service.delete_course("admin", course_id) is True

    assert academics_env["scalar"](
        "SELECT COUNT(*) FROM subjects WHERE subject_id = %s", (subject_id,)
    ) == 0
    assert academics_env["scalar"](
        "SELECT COUNT(*) FROM courses WHERE course_id = %s", (course_id,)
    ) == 0
    events = academics_env["rows"](
        "SELECT event_type, room, status FROM event_outbox ORDER BY event_id"
    )[before_events:]
    assert [event["event_type"] for event in events] == [
        "course.created",
        "subject.created",
        "subject.deleted",
        "course.deleted",
    ]
    assert all(event["room"] == role_room("admin") for event in events)
    assert all(event["status"] == "published" for event in events)


def test_invalid_references_duplicates_and_semester_roll_back(academics_env):
    seed = academics_env["seed"]
    before_courses = academics_env["scalar"]("SELECT COUNT(*) FROM courses")
    before_subjects = academics_env["scalar"]("SELECT COUNT(*) FROM subjects")
    before_events = academics_env["scalar"]("SELECT COUNT(*) FROM event_outbox")

    bad_course = _course_payload("ACAD-E2E-BAD", seed)
    bad_course["department_id"] = 999999
    with academics_env["app"].app_context():
        with pytest.raises(ValueError, match="department"):
            service.create_course("admin", **bad_course)

    duplicate_course = _course_payload("CS", seed)
    with academics_env["app"].app_context():
        with pytest.raises(Exception):
            service.create_course("admin", **duplicate_course)

    long_semester = _subject_payload("ACAD-E2E-LONG", seed)
    long_semester["semester_number"] = 9
    with academics_env["app"].app_context():
        with pytest.raises(ValueError, match="duration"):
            service.create_subject("admin", **long_semester)

    assert academics_env["scalar"]("SELECT COUNT(*) FROM courses") == before_courses
    assert academics_env["scalar"]("SELECT COUNT(*) FROM subjects") == before_subjects
    assert academics_env["scalar"]("SELECT COUNT(*) FROM event_outbox") == before_events


def test_role_scoped_reads_and_write_denials(academics_env):
    seed = academics_env["seed"]
    with academics_env["app"].app_context():
        assert service.get_course("student", 999999, current_student_id=seed["student_id"]) is None
        assert service.get_subject("student", 999999, current_student_id=seed["student_id"]) is None
        assert (
            service.get_subject(
                "student", seed["subject_id"], current_student_id=seed["student_id"]
            )
            is not None
        )
        assert (
            service.get_subject(
                "faculty", seed["subject_id"], current_faculty_id=seed["faculty_id"]
            )
            is not None
        )
        assert service.get_subject("faculty", seed["subject_id"], current_faculty_id=999999) is None
        assert service.get_course("admin", seed["course_id"]) is not None

        payload_course = _course_payload("ACAD-E2E-DENIED", seed)
        payload_subject = _subject_payload("ACAD-E2E-DENIED", seed)
        for role in ("faculty", "student"):
            assert service.create_course(role, **payload_course) is None
            assert service.create_subject(role, **payload_subject) is None
            assert service.update_course(role, seed["course_id"], **payload_course) is False
            assert service.update_subject(role, seed["subject_id"], **payload_subject) is False
            assert service.delete_course(role, seed["course_id"]) is False
            assert service.delete_subject(role, seed["subject_id"]) is False


def test_delete_is_blocked_when_dependencies_exist(academics_env):
    seed = academics_env["seed"]
    before_events = academics_env["scalar"]("SELECT COUNT(*) FROM event_outbox")

    with academics_env["app"].app_context():
        with pytest.raises(ValueError, match="enrolments"):
            service.delete_subject("admin", seed["subject_id"])
        with pytest.raises(ValueError, match="semesters"):
            service.delete_course("admin", seed["course_id"])

        subject_data = _subject_payload("CS101", seed)
        subject_data["course_id"] = 999999
        with pytest.raises(ValueError, match="course"):
            service.update_subject("admin", seed["subject_id"], **subject_data)

    assert academics_env["scalar"](
        "SELECT COUNT(*) FROM subjects WHERE subject_id = %s", (seed["subject_id"],)
    ) == 1
    assert academics_env["scalar"](
        "SELECT COUNT(*) FROM courses WHERE course_id = %s", (seed["course_id"],)
    ) == 1
    assert academics_env["scalar"]("SELECT COUNT(*) FROM event_outbox") == before_events


def test_routes_enforce_auth_role_and_csrf(academics_env):
    seed = academics_env["seed"]
    client = academics_env["app"].test_client()

    assert client.get("/academics/courses/").status_code == 302
    assert client.get("/academics/subjects/").status_code == 302

    def login(role: str) -> None:
        with client.session_transaction() as sess:
            sess["user_id"] = seed["admin_user_id"]
            sess["role"] = role
            sess["role_name"] = role.capitalize()
            sess["display_name"] = "E2E User"
            sess["login_identifier"] = "ACAD-E2E-SESSION"
            sess["faculty_id"] = seed["faculty_id"] if role == "faculty" else None
            sess["student_id"] = seed["student_id"] if role == "student" else None
            sess["_csrf_token"] = "academics-route-e2e-token"

    login("student")
    assert client.get("/academics/courses/add").status_code == 403
    assert client.get("/academics/subjects/add").status_code == 403
    # CSRF is enforced globally before the route runs; with a valid token the
    # role guard must still deny the write.
    assert (
        client.post(
            "/academics/courses/add",
            data=_course_payload("ACAD-E2E-DENIED", seed),
            headers={"X-CSRF-Token": "academics-route-e2e-token"},
        ).status_code
        == 403
    )

    login("faculty")
    assert client.get("/academics/courses/add").status_code == 403
    faculty_subjects = client.get("/academics/subjects/")
    assert faculty_subjects.status_code == 200
    assert b"CS101" in faculty_subjects.data

    login("admin")
    listing = client.get("/academics/courses/")
    assert listing.status_code == 200
    assert b"CS" in listing.data
    assert b"Add course" in listing.data

    before = academics_env["scalar"]("SELECT COUNT(*) FROM courses")
    payload = _course_payload("ACAD-E2E-ROUTE", seed)
    assert client.post("/academics/courses/add", data=payload).status_code == 400
    assert academics_env["scalar"]("SELECT COUNT(*) FROM courses") == before

    created = client.post(
        "/academics/courses/add",
        data=payload,
        headers={"X-CSRF-Token": "academics-route-e2e-token"},
    )
    assert created.status_code == 302
    assert academics_env["scalar"]("SELECT COUNT(*) FROM courses") == before + 1
