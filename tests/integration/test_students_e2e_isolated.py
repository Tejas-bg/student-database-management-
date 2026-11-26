"""Student Management verification against a disposable MySQL database.

This module creates a uniquely named database, applies the additive migrations,
seeds a minimal university and exercises the real transactional write flows.
It NEVER connects to the configured university database: every connection is
overridden with the isolated database name, which is dropped in teardown.

Run explicitly with::

    python -m pytest -q tests/integration/test_students_e2e_isolated.py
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
from app.realtime.scopes import role_room, student_room  # noqa: E402
from app.services import student_service as service  # noqa: E402
from scripts.apply_migrations import apply_migrations, strip_comments  # noqa: E402

DB_PREFIX = "gmu_stu_e2e_"


def _server_connection():
    return mysql.connector.connect(
        host=Config.DB_HOST,
        port=Config.DB_PORT,
        user=Config.DB_USER,
        password=Config.DB_PASSWORD,
        charset="utf8mb4",
        autocommit=False,
    )


def _statements(sql: str) -> list[str]:
    """Split on semicolons outside quoted strings (column COMMENTs contain ';')."""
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


def _connect(db_name: str | None):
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
    password_hash = generate_password_hash("IsolatedStudentE2E#2026")

    role_ids = {}
    for code, name in (("student", "Student"), ("faculty", "Faculty"), ("admin", "Administrator")):
        cursor.execute(
            "INSERT INTO roles (role_code, role_name) VALUES (%s, %s)", (code, name)
        )
        role_ids[code] = cursor.lastrowid

    cursor.execute(
        "INSERT INTO users (role_id, login_identifier, email, password_hash, account_status) "
        "VALUES (%s, %s, %s, %s, 'active')",
        (role_ids["admin"], "STU-E2E-ADMIN", "stu-e2e-admin@example.edu", password_hash),
    )
    admin_user_id = cursor.lastrowid

    cursor.execute(
        "INSERT INTO users (role_id, login_identifier, email, password_hash, account_status) "
        "VALUES (%s, %s, %s, %s, 'active')",
        (role_ids["student"], "STU-E2E-EXISTING", "stu-e2e-existing@example.edu", password_hash),
    )
    existing_user_id = cursor.lastrowid

    cursor.execute(
        "INSERT INTO departments (department_code, department_name) VALUES ('CSE','Computer Science')"
    )
    department_id = cursor.lastrowid
    cursor.execute(
        """INSERT INTO courses (department_id, course_code, course_name, level, duration_semesters)
           VALUES (%s, 'CS', 'Computer Science', 'UG', 8)""",
        (department_id,),
    )
    course_id = cursor.lastrowid

    cursor.execute(
        """INSERT INTO students
               (user_id, department_id, course_id, usn, first_name, last_name,
                admission_year, current_semester, status)
           VALUES (%s, %s, %s, %s, 'Existing', 'Student', 2026, 1, 'active')""",
        (existing_user_id, department_id, course_id, "STU-E2E-001"),
    )
    existing_student_id = cursor.lastrowid

    return {
        "admin_user_id": admin_user_id,
        "existing_user_id": existing_user_id,
        "existing_student_id": existing_student_id,
        "student_role_id": role_ids["student"],
        "department_id": department_id,
        "course_id": course_id,
    }


@pytest.fixture(scope="module")
def students_env(request):
    db_name = DB_PREFIX + uuid.uuid4().hex[:12]
    assert re.fullmatch(r"gmu_stu_e2e_[0-9a-f]{12}", db_name), "unsafe test database name"
    # Registered immediately: even a failure during seeding must not leave the
    # disposable database behind. _drop_test_database() is idempotent.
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
            "SECRET_KEY": "isolated-student-e2e-only",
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

    try:
        yield {"app": app, "db_name": db_name, "seed": seed, "rows": rows, "scalar": scalar}
    finally:
        _drop_test_database(db_name)


def _admin(seed):
    return {"user_id": seed["admin_user_id"], "role": "admin", "student_id": None}


def _new_student_payload(usn: str, email: str, seed: dict | None = None) -> dict:
    return {
        "department_id": (seed or {}).get("department_id", 1),
        "course_id": (seed or {}).get("course_id", 1),
        "usn": usn,
        "first_name": "Isolated",
        "last_name": "Created",
        "date_of_birth": "2006-01-15",
        "gender": "other",
        "email": email,
        "phone": "9999999999",
        "address_line1": "1 Test Street",
        "city": "Test City",
        "state": "Test State",
        "pincode": "123456",
        "admission_year": 2026,
        "current_semester": 1,
        "status": "active",
    }


def test_create_writes_audit_and_publishes_admin_event_after_commit(students_env):
    seed = students_env["seed"]
    app = students_env["app"]
    payload = _new_student_payload("STU-E2E-NEW01", "stu-e2e-new01@example.edu", seed)

    with app.app_context():
        student_id = service.create_student("admin", **payload)

    assert student_id
    created_user = students_env["rows"](
        "SELECT role_id, login_identifier, account_status, must_change_password "
        "FROM users WHERE login_identifier = %s",
        (payload["usn"],),
    )
    assert len(created_user) == 1
    assert created_user[0]["role_id"] == seed["student_role_id"]
    assert created_user[0]["account_status"] == "pending_reset"
    assert created_user[0]["must_change_password"] == 1

    events = students_env["rows"](
        "SELECT event_type, room, audience_scope, status, payload FROM event_outbox"
    )
    assert len(events) == 1
    event = events[0]
    assert event["event_type"] == "student.created"
    assert event["room"] == role_room("admin")
    assert event["audience_scope"] == "role"
    assert event["status"] == "published"

    # No personal student data may leave the server in a broadcast payload.
    serialized = str(event["payload"]).lower()
    for secret in ("usn", "email", "phone", "dob", "address", "city", "state", "pincode"):
        assert secret not in serialized

    audits = students_env["rows"]("SELECT action, entity_type, entity_id FROM audit_log")
    assert len(audits) == 1
    assert audits[0]["action"] == "student.created"
    assert audits[0]["entity_id"] == str(student_id)


def test_update_publishes_admin_and_private_student_events(students_env):
    seed = students_env["seed"]
    app = students_env["app"]
    student_id = seed["existing_student_id"]
    before_events = students_env["scalar"]("SELECT COUNT(*) FROM event_outbox")
    before_audits = students_env["scalar"]("SELECT COUNT(*) FROM audit_log")

    payload = _new_student_payload("STU-E2E-001", "stu-e2e-existing@example.edu", seed)
    payload["first_name"] = "Renamed"
    payload["current_semester"] = 3
    with app.app_context():
        assert service.update_student("admin", student_id, **payload) is True

    assert students_env["scalar"](
        "SELECT current_semester FROM students WHERE student_id = %s", (student_id,)
    ) == 3
    assert students_env["scalar"](
        "SELECT login_identifier FROM users WHERE user_id = %s", (seed["existing_user_id"],)
    ) == "STU-E2E-001"

    events = students_env["rows"](
        "SELECT event_type, room, audience_scope, status FROM event_outbox "
        "ORDER BY event_id"
    )
    new_events = events[before_events:]
    assert len(new_events) == 2
    assert {row["room"] for row in new_events} == {
        role_room("admin"),
        student_room(student_id),
    }
    assert {row["event_type"] for row in new_events} == {"student.updated"}
    assert all(row["status"] == "published" for row in new_events)
    assert students_env["scalar"]("SELECT COUNT(*) FROM audit_log") == before_audits + 1


def test_delete_removes_linked_rows_and_notifies_admins_only(students_env):
    app = students_env["app"]
    payload = _new_student_payload("STU-E2E-DEL01", "stu-e2e-del01@example.edu", students_env["seed"])
    before_events = students_env["scalar"]("SELECT COUNT(*) FROM event_outbox")
    with app.app_context():
        student_id = service.create_student("admin", **payload)
        assert service.delete_student("admin", student_id) is True

    assert students_env["scalar"](
        "SELECT COUNT(*) FROM students WHERE student_id = %s", (student_id,)
    ) == 0
    assert students_env["scalar"](
        "SELECT COUNT(*) FROM users WHERE login_identifier = %s", (payload["usn"],)
    ) == 0

    new_events = students_env["rows"](
        "SELECT event_type, room, audience_scope, status FROM event_outbox "
        "ORDER BY event_id LIMIT %s OFFSET %s",
        (10, before_events),
    )
    assert len(new_events) == 2  # create + delete
    delete_event = new_events[-1]
    assert delete_event["event_type"] == "student.deleted"
    assert delete_event["room"] == role_room("admin")
    assert delete_event["status"] == "published"


def test_invalid_reference_and_duplicate_roll_back_without_events(students_env):
    app = students_env["app"]
    before_students = students_env["scalar"]("SELECT COUNT(*) FROM students")
    before_users = students_env["scalar"]("SELECT COUNT(*) FROM users")
    before_events = students_env["scalar"]("SELECT COUNT(*) FROM event_outbox")

    bad_ref = _new_student_payload(
        "STU-E2E-BADREF", "stu-e2e-badref@example.edu", students_env["seed"]
    )
    bad_ref["department_id"] = 999999
    with app.app_context():
        with pytest.raises(ValueError, match="department"):
            service.create_student("admin", **bad_ref)

    duplicate = _new_student_payload(
        "STU-E2E-001", "stu-e2e-duplicate@example.edu", students_env["seed"]
    )
    with app.app_context():
        with pytest.raises(Exception):
            service.create_student("admin", **duplicate)

    assert students_env["scalar"]("SELECT COUNT(*) FROM students") == before_students
    assert students_env["scalar"]("SELECT COUNT(*) FROM users") == before_users
    assert students_env["scalar"]("SELECT COUNT(*) FROM event_outbox") == before_events


def test_non_admin_and_cross_student_access_are_denied(students_env):
    seed = students_env["seed"]
    app = students_env["app"]
    before_events = students_env["scalar"]("SELECT COUNT(*) FROM event_outbox")
    payload = _new_student_payload("STU-E2E-DENIED", "stu-e2e-denied@example.edu", seed)

    with app.app_context():
        assert service.create_student("faculty", **payload) is None
        assert service.update_student("faculty", seed["existing_student_id"], **payload) is False
        assert service.delete_student("faculty", seed["existing_student_id"]) is False
        assert (
            service.get_student(
                "student",
                seed["existing_student_id"] + 1000,
                current_student_id=seed["existing_student_id"],
            )
            is None
        )
        assert (
            service.get_student(
                "student",
                seed["existing_student_id"],
                current_student_id=seed["existing_student_id"],
            )
            is not None
        )
    assert students_env["scalar"]("SELECT COUNT(*) FROM event_outbox") == before_events
