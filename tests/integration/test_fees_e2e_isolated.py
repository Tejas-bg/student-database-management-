"""Fees and Payments verification against a disposable MySQL database.

This module creates a uniquely named database, applies the additive migrations,
seeds a minimal university and exercises the real transactional write flows. It
NEVER connects to the configured university database: every connection is
overridden with the isolated database name, which is dropped in teardown.

No payment gateway is configured or simulated. Tests verify that payments stay
pending until an administrator explicitly verifies them.

Run explicitly with::

    python -m pytest -q tests/integration/test_fees_e2e_isolated.py
"""

from __future__ import annotations

import re
import sys
import uuid
from decimal import Decimal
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
from app.realtime.events import SENSITIVE_KEY_PARTS  # noqa: E402
from app.realtime.scopes import role_room, student_room  # noqa: E402
from app.services import fee_service as service  # noqa: E402
from scripts.apply_migrations import apply_migrations  # noqa: E402
from tests.integration.test_exams_e2e_isolated import _statements  # noqa: E402

DB_PREFIX = "gmu_fee_e2e_"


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
    password_hash = generate_password_hash("IsolatedFeesE2E#2026")
    role_ids: dict[str, int] = {}
    for code, name in (("admin", "Administrator"), ("faculty", "Faculty"), ("student", "Student")):
        cursor.execute("INSERT INTO roles (role_code, role_name) VALUES (%s, %s)", (code, name))
        role_ids[code] = cursor.lastrowid

    def user(role_code: str, identifier: str) -> int:
        cursor.execute(
            "INSERT INTO users (role_id, login_identifier, email, password_hash, account_status) "
            "VALUES (%s, %s, %s, %s, 'active')",
            (role_ids[role_code], identifier, identifier.lower() + "@example.edu", password_hash),
        )
        return cursor.lastrowid

    admin_user_id = user("admin", "FEE-E2E-ADMIN")
    faculty_user_id = user("faculty", "FEE-E2E-FAC")
    student_user_id = user("student", "FEE-E2E-STU")
    student2_user_id = user("student", "FEE-E2E-STU2")

    cursor.execute(
        "INSERT INTO departments (department_code, department_name) VALUES ('CSE','Computer Science')"
    )
    department_id = cursor.lastrowid
    cursor.execute(
        "INSERT INTO courses (department_id, course_code, course_name, level, duration_semesters) "
        "VALUES (%s, 'CS', 'Computer Science', 'UG', 8)", (department_id,)
    )
    course_id = cursor.lastrowid
    cursor.execute(
        "INSERT INTO courses (department_id, course_code, course_name, level, duration_semesters) "
        "VALUES (%s, 'MG', 'Management', 'PG', 4)", (department_id,)
    )
    other_course_id = cursor.lastrowid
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

    def student(user_id: int, usn: str, course: int) -> int:
        cursor.execute(
            "INSERT INTO students (user_id, department_id, course_id, usn, first_name, "
            "last_name, admission_year, current_semester, status) "
            "VALUES (%s, %s, %s, %s, 'Isolated', 'Student', 2026, 1, 'active')",
            (user_id, department_id, course, usn),
        )
        return cursor.lastrowid

    student_id = student(student_user_id, "FEE-E2E-STU", course_id)
    student2_id = student(student2_user_id, "FEE-E2E-STU2", course_id)

    return {
        "admin_user_id": admin_user_id,
        "faculty_user_id": faculty_user_id,
        "student_user_id": student_user_id,
        "student2_user_id": student2_user_id,
        "student_id": student_id,
        "student2_id": student2_id,
        "department_id": department_id,
        "course_id": course_id,
        "other_course_id": other_course_id,
        "academic_year_id": academic_year_id,
        "semester_id": semester_id,
    }


@pytest.fixture(scope="module")
def fee_env(request):
    db_name = DB_PREFIX + uuid.uuid4().hex[:12]
    assert re.fullmatch(r"gmu_fee_e2e_[0-9a-f]{12}", db_name), "unsafe test database name"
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
        "SECRET_KEY": "isolated-fees-e2e-only",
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
        }
    finally:
        _drop_test_database(db_name)


def _admin() -> dict:
    return {"user_id": 0, "role": "admin", "student_id": None, "faculty_id": None}


def _student(seed: dict) -> dict:
    return {
        "user_id": seed["student_user_id"],
        "role": "student",
        "student_id": seed["student_id"],
        "faculty_id": None,
    }


def _events(env) -> list[dict]:
    return env["rows"](
        "SELECT event_type, room, audience_scope, payload FROM event_outbox ORDER BY event_id"
    )


def _assert_clean_payload(payload) -> None:
    if isinstance(payload, str):
        import json
        payload = json.loads(payload)
    for key in payload or {}:
        assert not any(part in str(key).lower() for part in SENSITIVE_KEY_PARTS), key


def _structure_data(env, head="Tuition", amount="10000.00") -> dict:
    seed = env["seed"]
    return {
        "course_id": seed["course_id"],
        "academic_year_id": seed["academic_year_id"],
        "semester_number": 1,
        "fee_head": head,
        "amount": Decimal(amount),
        "due_date": "2027-01-31",
        "is_mandatory": True,
    }


# ---------------------------------------------------------------------------
# Tests (ordered: module state is shared deliberately)
# ---------------------------------------------------------------------------


def test_phase8_no_seeded_fee_rules_or_payments(fee_env):
    assert fee_env["scalar"]("SELECT COUNT(*) FROM fee_structures") == 0
    assert fee_env["scalar"]("SELECT COUNT(*) FROM fee_payments") == 0
    for table in ("fee_assignments", "fee_payment_fingerprints", "fee_payment_corrections"):
        assert fee_env["scalar"](f"SELECT COUNT(*) FROM {table}") == 0
    assert "004" in [
        row["migration_id"] for row in fee_env["rows"]("SELECT migration_id FROM schema_migrations")
    ]


def test_admin_creates_fee_structure_with_admin_only_event(fee_env):
    before_events = fee_env["scalar"]("SELECT COUNT(*) FROM event_outbox")
    before_audits = fee_env["scalar"]("SELECT COUNT(*) FROM audit_log")
    with fee_env["app"].app_context():
        result = service.create_structure("admin", _structure_data(fee_env))
    structure_id = result["fee_structure_id"]
    assert fee_env["scalar"](
        "SELECT fee_head FROM fee_structures WHERE fee_structure_id = %s", (structure_id,)
    ) == "Tuition"
    assert fee_env["scalar"](
        "SELECT COUNT(*) FROM audit_log WHERE entity_type = 'fee_structure'"
    ) == before_audits + 1
    new_events = _events(fee_env)[before_events:]
    assert [row["event_type"] for row in new_events] == ["fee.structure.created"]
    assert all(row["room"] == role_room("admin") for row in new_events)
    _assert_clean_payload(new_events[0]["payload"])

    # Invalid academic references roll back without a write, event or audit row.
    with fee_env["app"].app_context():
        bad = _structure_data(fee_env, head="Invalid", amount="10.00")
        bad["course_id"] = 999999
        with pytest.raises(ValueError):
            service.create_structure("admin", bad)
    assert fee_env["scalar"]("SELECT COUNT(*) FROM fee_structures") == 1
    assert fee_env["scalar"]("SELECT COUNT(*) FROM event_outbox") == before_events + 1


def test_non_admin_cannot_create_structure(fee_env):
    with fee_env["app"].app_context():
        with pytest.raises(PermissionError):
            service.create_structure("student", _structure_data(fee_env, head="Nope"))
        with pytest.raises(PermissionError):
            service.record_payment(
                "student",
                {
                    "student_id": fee_env["seed"]["student_id"],
                    "fee_structure_id": 1,
                    "amount_paid": Decimal("10.00"),
                    "payment_date": "2026-12-01",
                    "payment_mode": "cash",
                },
            )
    assert fee_env["scalar"]("SELECT COUNT(*) FROM fee_structures") == 1
    assert fee_env["scalar"]("SELECT COUNT(*) FROM fee_payments") == 0


def test_admin_assigns_fees_from_stored_academic_facts(fee_env):
    seed = fee_env["seed"]
    with fee_env["app"].app_context():
        preview = service.assignment_preview("admin", {
            "course_id": seed["course_id"],
            "semester_number": 1,
        })
        assert len(preview["students"]) == 2
        assert len(preview["structures"]) == 1
        result = service.assign_fees("admin", {
            "student_ids": [seed["student_id"], seed["student2_id"]],
            "structure_ids": [1],
        })
    assert result["created"] == 2
    assert fee_env["scalar"]("SELECT COUNT(*) FROM fee_assignments WHERE status = 'active'") == 2
    events = _events(fee_env)
    assignment_events = [row for row in events if row["event_type"] == "fee.assignment.created"]
    # One sanitized notice to the admin room and one private notice per student.
    assert len(assignment_events) == 4
    assert {row["room"] for row in assignment_events} == {
        role_room("admin"),
        student_room(seed["student_id"]),
        student_room(seed["student2_id"]),
    }
    for event in assignment_events:
        _assert_clean_payload(event["payload"])

    # Assignments must belong to the student's stored course.
    with fee_env["app"].app_context():
        wrong = service.create_structure("admin", {
            **_structure_data(fee_env, head="Other Course", amount="500.00"),
            "course_id": seed["other_course_id"],
        })
        with pytest.raises(ValueError, match="course"):
            service.assign_fees("admin", {
                "student_ids": [seed["student_id"]],
                "structure_ids": [wrong["fee_structure_id"]],
            })
    assert fee_env["scalar"]("SELECT COUNT(*) FROM fee_assignments") == 2


def test_manual_payment_is_pending_until_admin_verifies(fee_env):
    seed = fee_env["seed"]
    data = {
        "student_id": seed["student_id"],
        "fee_structure_id": 1,
        "amount_paid": Decimal("6000.00"),
        "payment_date": "2026-12-01",
        "payment_mode": "cash",
        "transaction_ref": None,
        "remarks": "Cash received at counters",
    }
    with fee_env["app"].app_context():
        recorded = service.record_payment("admin", data)
    payment_id = recorded["payment_id"]
    assert recorded["status"] == "pending"
    row = fee_env["rows"]("SELECT * FROM fee_payments WHERE payment_id = %s", (payment_id,))[0]
    assert row["payment_status"] == "pending"
    assert row["receipt_no"] is None
    assert fee_env["scalar"](
        "SELECT COUNT(*) FROM fee_payment_fingerprints WHERE payment_id = %s", (payment_id,)
    ) == 1

    with fee_env["app"].app_context():
        overview = service.overview({"student_id": seed["student_id"]})
    student_row = overview["rows"][0]
    assert student_row["total_paid"] == 0.0
    assert student_row["outstanding"] == 10000.0
    assert student_row["status"] == "pending"

    with fee_env["app"].app_context():
        with pytest.raises(LookupError, match="receipt"):
            service.receipt_data(payment_id)

    before_events = fee_env["scalar"]("SELECT COUNT(*) FROM event_outbox")
    with fee_env["app"].app_context():
        verified = service.verify_payment("admin", payment_id, "Cash counted and bank statement matched")
    assert verified["status"] == "success"
    assert verified["receipt_no"].startswith("RCPT-")
    receipt = fee_env["rows"]("SELECT payment_status, receipt_no FROM fee_payments WHERE payment_id = %s", (payment_id,))[0]
    assert receipt["payment_status"] == "success"
    assert receipt["receipt_no"] == verified["receipt_no"]
    assert fee_env["scalar"](
        "SELECT COUNT(*) FROM fee_payment_corrections WHERE payment_id = %s", (payment_id,)
    ) == 1
    verify_events = _events(fee_env)[before_events:]
    assert [row["event_type"] for row in verify_events] == ["fee.payment.verified"] * 2
    assert role_room("admin") in [row["room"] for row in verify_events]
    assert student_room(seed["student_id"]) in [row["room"] for row in verify_events]
    for event in verify_events:
        _assert_clean_payload(event["payload"])

    with fee_env["app"].app_context():
        receipt_data = service.receipt_data(payment_id)
    assert receipt_data["payment"]["receipt_no"] == verified["receipt_no"]
    assert receipt_data["payment"]["amount_paid"] == 6000.0


def test_duplicate_payment_records_are_rejected(fee_env):
    seed = fee_env["seed"]
    data = {
        "student_id": seed["student2_id"],
        "fee_structure_id": 1,
        "amount_paid": Decimal("5000.00"),
        "payment_date": "2026-12-02",
        "payment_mode": "upi",
        "transaction_ref": "DUP-REF-001",
        "remarks": None,
    }
    with fee_env["app"].app_context():
        first = service.record_payment("admin", data)
        # Same reference is caught by the unique constraint and pre-check.
        with pytest.raises(ValueError):
            service.record_payment("admin", data)
        # Same natural key with no reference is caught by the fingerprint.
        duplicate = dict(data)
        duplicate["transaction_ref"] = None
        with pytest.raises(ValueError, match="already exists"):
            service.record_payment("admin", duplicate)
    count = fee_env["scalar"](
        "SELECT COUNT(*) FROM fee_payments WHERE student_id = %s AND fee_structure_id = 1",
        (seed["student2_id"],),
    )
    assert count == 1
    assert fee_env["scalar"]("SELECT COUNT(*) FROM fee_payment_fingerprints") == 2


def test_invalid_payment_rolls_back_without_events_or_audit(fee_env):
    seed = fee_env["seed"]
    before_payments = fee_env["scalar"]("SELECT COUNT(*) FROM fee_payments")
    before_events = fee_env["scalar"]("SELECT COUNT(*) FROM event_outbox")
    before_audits = fee_env["scalar"]("SELECT COUNT(*) FROM audit_log")
    with fee_env["app"].app_context():
        with pytest.raises(ValueError, match="outstanding"):
            service.record_payment("admin", {
                "student_id": seed["student_id"],
                "fee_structure_id": 1,
                "amount_paid": Decimal("999999.00"),
                "payment_date": "2026-12-03",
                "payment_mode": "cash",
            })
        with pytest.raises(LookupError):
            service.record_payment("admin", {
                "student_id": 999999,
                "fee_structure_id": 1,
                "amount_paid": Decimal("100.00"),
                "payment_date": "2026-12-03",
                "payment_mode": "cash",
            })
    assert fee_env["scalar"]("SELECT COUNT(*) FROM fee_payments") == before_payments
    assert fee_env["scalar"]("SELECT COUNT(*) FROM event_outbox") == before_events
    assert fee_env["scalar"]("SELECT COUNT(*) FROM audit_log") == before_audits


def test_correction_keeps_audit_history(fee_env):
    payment_id = fee_env["scalar"](
        "SELECT payment_id FROM fee_payments WHERE transaction_ref = 'DUP-REF-001'"
    )
    corrected = {
        "amount_paid": Decimal("4500.00"),
        "payment_date": "2026-12-04",
        "payment_mode": "cash",
        "transaction_ref": "DUP-REF-001",
        "payment_status": "pending",
        "remarks": "Corrected after counter reconciliation",
        "reason": "Original amount keyed incorrectly at the counter",
    }
    with fee_env["app"].app_context():
        result = service.correct_payment("admin", payment_id, corrected)
        detail = service.payment_detail(payment_id)
    assert result["correction_type"] == "amount_change"
    assert fee_env["scalar"](
        "SELECT amount_paid FROM fee_payments WHERE payment_id = %s", (payment_id,)
    ) == 4500.0
    corrections = detail["corrections"]
    assert len(corrections) == 1
    assert "5000.00" in corrections[0]["previous_values"]
    assert "4500.00" in corrections[0]["new_values"]
    assert any(row["action"] == "fee.payment_corrected" for row in detail["audit"])

    # The correction audit table is append-only in the application: there is no
    # route or service function that edits or deletes a correction row.
    assert not any(
        name in dir(service)
        for name in ("delete_correction", "update_correction", "erase_correction")
    )


def test_student_privacy_and_no_self_payment(fee_env):
    seed = fee_env["seed"]
    client = fee_env["app"].test_client()
    csrf = "fees-student-csrf"

    def login(student_id: int, user_id: int) -> None:
        with client.session_transaction() as sess:
            sess["user_id"] = user_id
            sess["role"] = "student"
            sess["role_name"] = "Student"
            sess["display_name"] = "Isolated Student"
            sess["login_identifier"] = "FEE-E2E-STU"
            sess["student_id"] = student_id
            sess["_csrf_token"] = csrf

    login(seed["student_id"], seed["student_user_id"])
    summary = client.get("/api/fees/student/summary")
    assert summary.status_code == 200
    own = summary.get_json()
    assert own["student_id"] == seed["student_id"]
    assert {row["fee_structure_id"] for row in own["components"]} == {1}
    assert client.get("/api/fees/student/history").status_code == 200

    other_payment = fee_env["scalar"](
        "SELECT payment_id FROM fee_payments WHERE student_id = %s", (seed["student2_id"],)
    )
    # 404 (not 403) is intentional: a receipt outside the student's own scope
    # is not revealed to exist at all.
    assert client.get(f"/api/fees/student/receipt/{other_payment}").status_code == 404
    assert client.get(f"/fees/receipt/{other_payment}/").status_code == 404
    assert client.get("/api/fees/overview").status_code == 403
    assert client.get("/api/fees/payments").status_code == 403
    assert client.get("/fees/admin/").status_code == 403
    blocked = client.post(
        "/api/fees/payments",
        json={
            "student_id": seed["student_id"], "fee_structure_id": 1,
            "amount_paid": "1.00", "payment_date": "2026-12-05", "payment_mode": "cash",
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert blocked.status_code == 403

    # A student may only read their own receipt.
    own_payment = fee_env["scalar"](
        "SELECT payment_id FROM fee_payments WHERE student_id = %s AND payment_status = 'success'",
        (seed["student_id"],),
    )
    assert client.get(f"/fees/receipt/{own_payment}/").status_code == 200


def test_routes_enforce_auth_role_and_csrf(fee_env):
    seed = fee_env["seed"]
    client = fee_env["app"].test_client()
    assert client.get("/fees/admin/").status_code == 302
    assert client.get("/api/fees/overview").status_code == 401

    csrf = "fees-route-csrf"

    def login(role: str, student_id=None) -> None:
        with client.session_transaction() as sess:
            sess["user_id"] = seed["admin_user_id"]
            sess["role"] = role
            sess["role_name"] = role.capitalize()
            sess["display_name"] = "E2E User"
            sess["login_identifier"] = "FEE-E2E-SESSION"
            sess["student_id"] = student_id
            sess["_csrf_token"] = csrf

    login("faculty")
    assert client.get("/fees/admin/").status_code == 403
    assert client.get("/api/fees/structures").status_code == 403
    assert client.get("/api/fees/student/summary").status_code == 403
    assert client.get("/fees/student/").status_code == 403

    login("admin")
    assert client.get("/fees/admin/").status_code == 200
    assert client.get("/fees/").status_code == 302
    assert client.get("/api/fees/options").status_code == 200
    assert client.get("/api/fees/overview").status_code == 200

    before = fee_env["scalar"]("SELECT COUNT(*) FROM fee_structures")
    assert client.post(
        "/api/fees/structures",
        json={**{k: str(v) for k, v in _structure_data(fee_env, head="NoToken").items()}},
    ).status_code == 400
    assert fee_env["scalar"]("SELECT COUNT(*) FROM fee_structures") == before

    created = client.post(
        "/api/fees/structures",
        json={**{k: str(v) for k, v in _structure_data(fee_env, head="Route Created", amount="750.00").items()}},
        headers={"X-CSRF-Token": csrf},
    )
    assert created.status_code == 201
    assert fee_env["scalar"]("SELECT COUNT(*) FROM fee_structures") == before + 1


def test_overview_filters_and_payload_sanitization(fee_env):
    seed = fee_env["seed"]
    with fee_env["app"].app_context():
        all_rows = service.overview()
        filtered = service.overview({
            "department_id": seed["department_id"],
            "semester_number": 1,
            "student_id": seed["student_id"],
        })
        by_status = service.overview({"status": "partial"})
    assert len(all_rows["rows"]) == 2
    assert len(filtered["rows"]) == 1
    assert filtered["rows"][0]["student_id"] == seed["student_id"]
    assert all(row["status"] == "partial" for row in by_status["rows"])

    events = _events(fee_env)
    allowed_rooms = {role_room("admin")} | {
        student_room(seed["student_id"]), student_room(seed["student2_id"])
    }
    for event in events:
        assert event["room"] in allowed_rooms
        assert event["event_type"].startswith("fee.")
        _assert_clean_payload(event["payload"])
