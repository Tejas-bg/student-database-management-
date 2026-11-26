"""Faculty Management verification against a disposable MySQL database.

This module creates a uniquely named database, applies the additive migrations,
seeds a minimal university and exercises the real transactional write flows. It
NEVER connects to the configured university database: every connection is
overridden with the isolated database name, which is dropped in teardown.

Run explicitly with::

    python -m pytest -q tests/integration/test_faculty_e2e_isolated.py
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
from app.realtime.scopes import faculty_room, role_room  # noqa: E402
from app.services import faculty_service as service  # noqa: E402
from scripts.apply_migrations import apply_migrations, strip_comments  # noqa: E402

DB_PREFIX = "gmu_fac_e2e_"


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
    password_hash = generate_password_hash("IsolatedFacultyE2E#2026")

    role_ids: dict[str, int] = {}
    for code, name in (("admin", "Administrator"), ("faculty", "Faculty"), ("student", "Student")):
        cursor.execute(
            "INSERT INTO roles (role_code, role_name) VALUES (%s, %s)", (code, name)
        )
        role_ids[code] = cursor.lastrowid

    cursor.execute(
        "INSERT INTO users (role_id, login_identifier, email, password_hash, account_status) "
        "VALUES (%s, %s, %s, %s, 'active')",
        (role_ids["admin"], "FAC-E2E-ADMIN", "fac-e2e-admin@example.edu", password_hash),
    )
    admin_user_id = cursor.lastrowid

    cursor.execute(
        "INSERT INTO departments (department_code, department_name) VALUES ('CSE','Computer Science')"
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
        "INSERT INTO subjects (course_id, department_id, semester_number, subject_code, subject_name, credits) "
        "VALUES (%s, %s, 1, 'CS101', 'Databases', 4)",
        (course_id, department_id),
    )
    subject_id = cursor.lastrowid

    cursor.execute(
        "INSERT INTO users (role_id, login_identifier, email, password_hash, account_status) "
        "VALUES (%s, %s, %s, %s, 'active')",
        (role_ids["faculty"], "FAC-E2E-001", "fac-e2e-001@example.edu", password_hash),
    )
    existing_user_id = cursor.lastrowid
    cursor.execute(
        """INSERT INTO faculty
               (user_id, department_id, employee_id, first_name, last_name,
                designation, qualification, email, phone, date_of_joining, status)
           VALUES (%s, %s, %s, 'Existing', 'Faculty', 'Assistant Professor',
                   'M.Tech', 'fac-e2e-001@example.edu', '9999999999', '2024-06-01', 'active')""",
        (existing_user_id, department_id, "FAC-E2E-001"),
    )
    existing_faculty_id = cursor.lastrowid

    return {
        "admin_user_id": admin_user_id,
        "existing_user_id": existing_user_id,
        "existing_faculty_id": existing_faculty_id,
        "admin_role_id": role_ids["admin"],
        "faculty_role_id": role_ids["faculty"],
        "student_role_id": role_ids["student"],
        "department_id": department_id,
        "subject_id": subject_id,
        "semester_id": semester_id,
    }


@pytest.fixture(scope="module")
def faculty_env(request):
    db_name = DB_PREFIX + uuid.uuid4().hex[:12]
    assert re.fullmatch(r"gmu_fac_e2e_[0-9a-f]{12}", db_name), "unsafe test database name"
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
            "SECRET_KEY": "isolated-faculty-e2e-only",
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


def _new_faculty_payload(employee_id: str, email: str, seed: dict) -> dict:
    return {
        "department_id": seed["department_id"],
        "employee_id": employee_id,
        "first_name": "Isolated",
        "last_name": "Created",
        "designation": "Assistant Professor",
        "qualification": "M.Tech",
        "email": email,
        "phone": "9999999999",
        "date_of_joining": "2025-06-01",
        "status": "active",
    }


def test_create_writes_audit_and_publishes_admin_event_after_commit(faculty_env):
    seed = faculty_env["seed"]
    payload = _new_faculty_payload("FAC-E2E-NEW01", "fac-e2e-new01@example.edu", seed)

    with faculty_env["app"].app_context():
        faculty_id = service.create_faculty("admin", **payload)

    assert faculty_id
    user = faculty_env["rows"](
        "SELECT role_id, login_identifier, account_status, must_change_password "
        "FROM users WHERE login_identifier = %s",
        (payload["employee_id"],),
    )
    assert len(user) == 1
    assert user[0]["role_id"] == seed["faculty_role_id"]
    assert user[0]["account_status"] == "pending_reset"
    assert user[0]["must_change_password"] == 1

    events = faculty_env["rows"](
        "SELECT event_type, room, audience_scope, status, payload FROM event_outbox"
    )
    assert len(events) == 1
    event = events[0]
    assert event["event_type"] == "faculty.created"
    assert event["room"] == role_room("admin")
    assert event["audience_scope"] == "role"
    assert event["status"] == "published"

    serialized = str(event["payload"]).lower()
    for secret in ("employee_id", "email", "phone", "qualification", "first_name", "last_name"):
        assert secret not in serialized

    audits = faculty_env["rows"]("SELECT action, entity_type, entity_id FROM audit_log")
    assert len(audits) == 1
    assert audits[0]["action"] == "faculty.created"
    assert audits[0]["entity_id"] == str(faculty_id)


def test_update_publishes_admin_and_private_faculty_events(faculty_env):
    seed = faculty_env["seed"]
    faculty_id = seed["existing_faculty_id"]
    before_events = faculty_env["scalar"]("SELECT COUNT(*) FROM event_outbox")
    before_audits = faculty_env["scalar"]("SELECT COUNT(*) FROM audit_log")

    payload = _new_faculty_payload("FAC-E2E-001", "fac-e2e-001@example.edu", seed)
    payload["designation"] = "Associate Professor"
    payload["status"] = "on_leave"
    with faculty_env["app"].app_context():
        assert service.update_faculty("admin", faculty_id, **payload) is True

    assert faculty_env["scalar"](
        "SELECT designation FROM faculty WHERE faculty_id = %s", (faculty_id,)
    ) == "Associate Professor"
    assert faculty_env["scalar"](
        "SELECT login_identifier FROM users WHERE user_id = %s", (seed["existing_user_id"],)
    ) == "FAC-E2E-001"

    events = faculty_env["rows"](
        "SELECT event_type, room, audience_scope, status FROM event_outbox "
        "ORDER BY event_id"
    )[before_events:]
    assert len(events) == 2
    assert {row["room"] for row in events} == {
        role_room("admin"),
        faculty_room(faculty_id),
    }
    assert {row["event_type"] for row in events} == {"faculty.updated"}
    assert all(row["status"] == "published" for row in events)
    assert faculty_env["scalar"]("SELECT COUNT(*) FROM audit_log") == before_audits + 1


def test_delete_removes_linked_rows_and_notifies_admins_only(faculty_env):
    seed = faculty_env["seed"]
    payload = _new_faculty_payload("FAC-E2E-DEL01", "fac-e2e-del01@example.edu", seed)
    before_events = faculty_env["scalar"]("SELECT COUNT(*) FROM event_outbox")

    with faculty_env["app"].app_context():
        faculty_id = service.create_faculty("admin", **payload)
        assert service.delete_faculty("admin", faculty_id) is True

    assert faculty_env["scalar"](
        "SELECT COUNT(*) FROM faculty WHERE faculty_id = %s", (faculty_id,)
    ) == 0
    assert faculty_env["scalar"](
        "SELECT COUNT(*) FROM users WHERE login_identifier = %s", (payload["employee_id"],)
    ) == 0

    events = faculty_env["rows"](
        "SELECT event_type, room, audience_scope, status FROM event_outbox "
        "ORDER BY event_id LIMIT %s OFFSET %s",
        (10, before_events),
    )
    assert len(events) == 2  # create + delete
    assert events[-1]["event_type"] == "faculty.deleted"
    assert events[-1]["room"] == role_room("admin")
    assert events[-1]["status"] == "published"


def test_invalid_reference_and_duplicate_roll_back_without_events(faculty_env):
    seed = faculty_env["seed"]
    before_faculty = faculty_env["scalar"]("SELECT COUNT(*) FROM faculty")
    before_users = faculty_env["scalar"]("SELECT COUNT(*) FROM users")
    before_events = faculty_env["scalar"]("SELECT COUNT(*) FROM event_outbox")

    bad_ref = _new_faculty_payload("FAC-E2E-BADREF", "fac-e2e-badref@example.edu", seed)
    bad_ref["department_id"] = 999999
    with faculty_env["app"].app_context():
        with pytest.raises(ValueError, match="department"):
            service.create_faculty("admin", **bad_ref)

    duplicate = _new_faculty_payload("FAC-E2E-001", "fac-e2e-duplicate@example.edu", seed)
    with faculty_env["app"].app_context():
        with pytest.raises(Exception):
            service.create_faculty("admin", **duplicate)

    assert faculty_env["scalar"]("SELECT COUNT(*) FROM faculty") == before_faculty
    assert faculty_env["scalar"]("SELECT COUNT(*) FROM users") == before_users
    assert faculty_env["scalar"]("SELECT COUNT(*) FROM event_outbox") == before_events


def test_non_admin_and_cross_faculty_access_are_denied(faculty_env):
    seed = faculty_env["seed"]
    before_events = faculty_env["scalar"]("SELECT COUNT(*) FROM event_outbox")
    payload = _new_faculty_payload("FAC-E2E-DENIED", "fac-e2e-denied@example.edu", seed)

    with faculty_env["app"].app_context():
        assert service.create_faculty("faculty", **payload) is None
        assert service.update_faculty("faculty", seed["existing_faculty_id"], **payload) is False
        assert service.delete_faculty("faculty", seed["existing_faculty_id"]) is False
        assert service.get_faculty("student", seed["existing_faculty_id"]) is None
        assert (
            service.get_faculty(
                "faculty",
                seed["existing_faculty_id"] + 1000,
                current_faculty_id=seed["existing_faculty_id"],
            )
            is None
        )
        assert (
            service.get_faculty(
                "faculty",
                seed["existing_faculty_id"],
                current_faculty_id=seed["existing_faculty_id"],
            )
            is not None
        )
    assert faculty_env["scalar"]("SELECT COUNT(*) FROM event_outbox") == before_events


def _login(client, seed: dict, role: str) -> None:
    with client.session_transaction() as sess:
        sess["user_id"] = seed["admin_user_id"]
        sess["role"] = role
        sess["role_name"] = role.capitalize()
        sess["display_name"] = "E2E User"
        sess["login_identifier"] = "FAC-E2E-SESSION"
        sess["faculty_id"] = seed["existing_faculty_id"] if role == "faculty" else None
        sess["student_id"] = None
        sess["_csrf_token"] = "faculty-route-e2e-token"


def test_routes_enforce_auth_role_and_csrf(faculty_env):
    seed = faculty_env["seed"]
    client = faculty_env["app"].test_client()

    assert client.get("/faculty/").status_code == 302  # login redirect

    _login(client, seed, "student")
    assert client.get("/faculty/").status_code == 403
    assert client.get(f"/faculty/{seed['existing_faculty_id']}").status_code == 403

    _login(client, seed, "faculty")
    own = client.get("/faculty/")
    assert own.status_code == 302
    assert f"/faculty/{seed['existing_faculty_id']}" in own.headers["Location"]
    assert client.get(f"/faculty/{seed['existing_faculty_id']}").status_code == 200

    _login(client, seed, "admin")
    listing = client.get("/faculty/")
    assert listing.status_code == 200
    assert b"FAC-E2E-001" in listing.data
    assert b"Add faculty" in listing.data

    before = faculty_env["scalar"]("SELECT COUNT(*) FROM faculty")
    payload = _new_faculty_payload("FAC-E2E-ROUTE", "fac-e2e-route@example.edu", seed)
    without_csrf = client.post("/faculty/add", data=payload)
    assert without_csrf.status_code == 400
    assert faculty_env["scalar"]("SELECT COUNT(*) FROM faculty") == before

    with_csrf = client.post(
        "/faculty/add",
        data=payload,
        headers={"X-CSRF-Token": "faculty-route-e2e-token"},
    )
    assert with_csrf.status_code == 302
    assert faculty_env["scalar"]("SELECT COUNT(*) FROM faculty") == before + 1


def test_delete_is_blocked_when_academic_assignments_exist(faculty_env):
    seed = faculty_env["seed"]
    faculty_env["execute"](
        """INSERT INTO faculty_subject_assignments
               (faculty_id, subject_id, semester_id, section, assigned_on)
           VALUES (%s, %s, %s, 'A', '2026-06-01')""",
        (seed["existing_faculty_id"], seed["subject_id"], seed["semester_id"]),
    )
    before_events = faculty_env["scalar"]("SELECT COUNT(*) FROM event_outbox")

    with faculty_env["app"].app_context():
        with pytest.raises(ValueError, match="assignments"):
            service.delete_faculty("admin", seed["existing_faculty_id"])

    assert faculty_env["scalar"](
        "SELECT COUNT(*) FROM faculty WHERE faculty_id = %s", (seed["existing_faculty_id"],)
    ) == 1
    assert faculty_env["scalar"]("SELECT COUNT(*) FROM event_outbox") == before_events
