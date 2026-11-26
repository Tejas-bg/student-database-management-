"""End-to-end Attendance verification against a disposable MySQL database.

This module creates a uniquely named database, applies the additive migrations,
seeds a minimal university, and exercises real transactional writes. It NEVER
connects to the configured university database: every connection is overridden
with the isolated database name. The database is dropped in teardown.

Run explicitly with::

    python -m pytest -q tests/integration/test_attendance_e2e_isolated.py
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
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config import Config  # noqa: E402
from app import create_app  # noqa: E402
from app.realtime.replay import fetch_events_after  # noqa: E402
from app.realtime.scopes import student_room, subject_room  # noqa: E402
from app.services import attendance_service as service  # noqa: E402
from scripts.apply_migrations import apply_migrations, strip_comments  # noqa: E402

DB_PREFIX = "gmu_att_e2e_"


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


def _statements(sql: str) -> list[str]:
    """Split SQL on semicolons that are outside quoted strings or identifiers.

    The base schema contains a semicolon inside a column COMMENT string, so a
    plain ``str.split(';')`` produces invalid statements.
    """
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


def _execute_script(cursor, path: Path, *, skip: tuple[str, ...] = ()) -> None:
    for statement in _statements(path.read_text(encoding="utf-8")):
        upper = " ".join(statement.upper().split())
        if any(upper.startswith(prefix) for prefix in skip):
            continue
        cursor.execute(statement)


def _seed_minimal_university(cursor) -> dict[str, int]:
    password_hash = generate_password_hash("IsolatedTest#2026")

    cursor.execute("INSERT INTO roles (role_code, role_name) VALUES ('admin','Administrator')")
    admin_role_id = cursor.lastrowid
    cursor.execute("INSERT INTO roles (role_code, role_name) VALUES ('faculty','Faculty')")
    faculty_role_id = cursor.lastrowid
    cursor.execute("INSERT INTO roles (role_code, role_name) VALUES ('student','Student')")
    student_role_id = cursor.lastrowid

    cursor.execute(
        """INSERT INTO users (role_id, login_identifier, email, password_hash)
           VALUES (%s, %s, %s, %s)""",
        (admin_role_id, "E2E-ADMIN", "e2e-admin@example.edu", password_hash),
    )
    admin_user_id = cursor.lastrowid
    cursor.execute(
        """INSERT INTO users (role_id, login_identifier, email, password_hash)
           VALUES (%s, %s, %s, %s)""",
        (faculty_role_id, "E2E-FACULTY", "e2e-faculty@example.edu", password_hash),
    )
    faculty_user_id = cursor.lastrowid
    cursor.execute(
        """INSERT INTO users (role_id, login_identifier, email, password_hash)
           VALUES (%s, %s, %s, %s)""",
        (student_role_id, "E2E-STUDENT-1", "e2e-student1@example.edu", password_hash),
    )
    student_user_1 = cursor.lastrowid
    cursor.execute(
        """INSERT INTO users (role_id, login_identifier, email, password_hash)
           VALUES (%s, %s, %s, %s)""",
        (student_role_id, "E2E-STUDENT-2", "e2e-student2@example.edu", password_hash),
    )
    student_user_2 = cursor.lastrowid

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
        """INSERT INTO academic_years (year_label, start_date, end_date, is_current, status)
           VALUES ('2026-27', '2026-06-01', '2027-05-31', 1, 'active')"""
    )
    academic_year_id = cursor.lastrowid
    cursor.execute(
        """INSERT INTO semesters
               (course_id, academic_year_id, semester_number, term_label, status)
           VALUES (%s, %s, 1, 'Odd', 'active')""",
        (course_id, academic_year_id),
    )
    semester_id = cursor.lastrowid
    cursor.execute(
        """INSERT INTO subjects
               (course_id, department_id, semester_number, subject_code, subject_name, credits)
           VALUES (%s, %s, 1, 'CS101', 'Databases', 4)""",
        (course_id, department_id),
    )
    subject_id = cursor.lastrowid
    cursor.execute(
        """INSERT INTO faculty (user_id, department_id, employee_id, first_name, last_name, designation)
           VALUES (%s, %s, 'E2E-FAC-1', 'Test', 'Faculty', 'Assistant Professor')""",
        (faculty_user_id, department_id),
    )
    faculty_id = cursor.lastrowid
    for index, (user_id, usn, first_name) in enumerate(
        ((student_user_1, "E2EUSN001", "Student",), (student_user_2, "E2EUSN002", "Other",)),
        start=1,
    ):
        cursor.execute(
            """INSERT INTO students
                   (user_id, department_id, course_id, usn, first_name, last_name,
                    admission_year, current_semester, status)
               VALUES (%s, %s, %s, %s, %s, 'Test', 2026, 1, 'active')""",
            (user_id, department_id, course_id, usn, first_name),
        )
        if index == 1:
            student_id_1 = cursor.lastrowid
        else:
            student_id_2 = cursor.lastrowid

    cursor.execute(
        """INSERT INTO faculty_subject_assignments
               (faculty_id, subject_id, semester_id, section, assigned_on)
           VALUES (%s, %s, %s, 'A', '2026-06-01')""",
        (faculty_id, subject_id, semester_id),
    )
    assignment_id = cursor.lastrowid
    enrolments = {}
    for index, student_id in enumerate((student_id_1, student_id_2), start=1):
        cursor.execute(
            """INSERT INTO student_enrolments
                   (student_id, subject_id, semester_id, section, enrolment_date, status)
               VALUES (%s, %s, %s, 'A', '2026-06-01', 'enrolled')""",
            (student_id, subject_id, semester_id),
        )
        enrolments[f"student_{index}"] = cursor.lastrowid

    return {
        "admin_user_id": admin_user_id,
        "faculty_user_id": faculty_user_id,
        "faculty_id": faculty_id,
        "student_user_1": student_user_1,
        "student_user_2": student_user_2,
        "student_id_1": student_id_1,
        "student_id_2": student_id_2,
        "subject_id": subject_id,
        "semester_id": semester_id,
        "assignment_id": assignment_id,
        "enrolment_1": enrolments["student_1"],
        "enrolment_2": enrolments["student_2"],
    }


@pytest.fixture(scope="module")
def isolated(request):
    db_name = DB_PREFIX + uuid.uuid4().hex[:12]
    assert re.fullmatch(r"gmu_att_e2e_[0-9a-f]{12}", db_name), "unsafe test database name"
    # Registered immediately: even a failure during seeding must not leave the
    # disposable database behind. _drop_test_database() is idempotent.
    request.addfinalizer(lambda: _drop_test_database(db_name))

    server = _server_connection()
    cursor = server.cursor()
    try:
        cursor.execute(f"CREATE DATABASE `{db_name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci")
        server.commit()
    finally:
        cursor.close()
        server.close()

    connection = mysql.connector.connect(
        host=Config.DB_HOST,
        port=Config.DB_PORT,
        user=Config.DB_USER,
        password=Config.DB_PASSWORD,
        database=db_name,
        charset="utf8mb4",
        autocommit=False,
    )
    cursor = connection.cursor()
    try:
        _execute_script(
            cursor,
            PROJECT_ROOT / "database" / "schema" / "001_schema.sql",
            skip=("CREATE DATABASE", "USE "),
        )
        connection.commit()
    finally:
        cursor.close()
        connection.close()

    apply_migrations(database=db_name)

    connection = mysql.connector.connect(
        host=Config.DB_HOST,
        port=Config.DB_PORT,
        user=Config.DB_USER,
        password=Config.DB_PASSWORD,
        database=db_name,
        charset="utf8mb4",
        autocommit=False,
    )
    cursor = connection.cursor()
    try:
        seed = _seed_minimal_university(cursor)
        connection.commit()
    finally:
        cursor.close()
        connection.close()

    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "isolated-e2e-only",
            "DB_NAME": db_name,
            "LOGIN_FAILURE_DELAY_SECONDS": 0.0,
        }
    )

    def rows(query, params=None):
        conn = mysql.connector.connect(
            host=app.config["DB_HOST"],
            port=app.config["DB_PORT"],
            user=app.config["DB_USER"],
            password=app.config["DB_PASSWORD"],
            database=db_name,
        )
        try:
            cur = conn.cursor(dictionary=True)
            try:
                cur.execute(query, params or ())
                return cur.fetchall()
            finally:
                cur.close()
        finally:
            conn.close()

    def scalar(query, params=None):
        result = rows(query, params)
        return list(result[0].values())[0] if result else None

    try:
        yield {"app": app, "db_name": db_name, "seed": seed, "rows": rows, "scalar": scalar}
    finally:
        _drop_test_database(db_name)


def _faculty_user(seed):
    return {
        "user_id": seed["faculty_user_id"],
        "role": "faculty",
        "faculty_id": seed["faculty_id"],
        "student_id": None,
    }


def test_e2e_session_creation_bulk_submit_and_postcommit_publication(isolated):
    seed = isolated["seed"]
    app = isolated["app"]
    with app.app_context():
        created = service.create_session(
            _faculty_user(seed),
            {
                "subject_id": seed["subject_id"],
                "semester_id": seed["semester_id"],
                "section": "A",
                "session_date": "2026-11-18",
                "start_time": "09:00",
                "end_time": "10:00",
                "topic": "Isolated transaction test",
                "session_type": "lecture",
            },
        )
        session_id = created["session_id"]
        result = service.submit_bulk(
            _faculty_user(seed),
            {
                "session_id": session_id,
                "records": [
                    {"enrolment_id": seed["enrolment_1"], "status": "present"},
                    {"enrolment_id": seed["enrolment_2"], "status": "absent", "remarks": "Test"},
                ],
            },
        )

    assert result["inserted"] == 2
    assert result["updated"] == 0
    assert isolated["scalar"](
        "SELECT COUNT(*) FROM attendance_records WHERE session_id = %s", (session_id,)
    ) == 2

    # Events were written in the same transaction and published only after commit.
    outbox = isolated["rows"]("SELECT event_type, room, audience_scope, status FROM event_outbox")
    assert len(outbox) == 6
    assert {row["status"] for row in outbox} == {"published"}
    assert {row["event_type"] for row in outbox} == {
        "attendance.session_created",
        "attendance.marked",
        "attendance.submitted",
    }
    personal_rooms = {
        row["room"] for row in outbox if row["audience_scope"] == "student"
    }
    assert personal_rooms == {
        f"student:{seed['student_id_1']}",
        f"student:{seed['student_id_2']}",
    }
    assert not any(row["room"] in ("role:student", "role:faculty") for row in outbox)

    audit_actions = isolated["rows"]("SELECT action FROM audit_log")
    assert {row["action"] for row in audit_actions} == {
        "attendance.session_created",
        "attendance.submitted",
    }


def test_e2e_duplicate_and_unauthorized_enrolments_roll_back(isolated):
    seed = isolated["seed"]
    app = isolated["app"]
    with app.app_context():
        created = service.create_session(
            _faculty_user(seed),
            {
                "subject_id": seed["subject_id"],
                "semester_id": seed["semester_id"],
                "section": "A",
                "session_date": "2026-11-19",
                "start_time": "09:00",
                "session_type": "lecture",
            },
        )
        session_id = created["session_id"]
        before_records = isolated["scalar"]("SELECT COUNT(*) FROM attendance_records")
        before_events = isolated["scalar"]("SELECT COUNT(*) FROM event_outbox")

        with pytest.raises(ValueError, match="Duplicate enrolment"):
            service.submit_bulk(
                _faculty_user(seed),
                {
                    "session_id": session_id,
                    "records": [
                        {"enrolment_id": seed["enrolment_1"], "status": "present"},
                        {"enrolment_id": seed["enrolment_1"], "status": "absent"},
                    ],
                },
            )
        assert isolated["scalar"]("SELECT COUNT(*) FROM attendance_records") == before_records
        assert isolated["scalar"]("SELECT COUNT(*) FROM event_outbox") == before_events

        other_student = {
            "user_id": seed["faculty_user_id"],
            "role": "faculty",
            "faculty_id": seed["faculty_id"],
            "student_id": None,
        }
        with pytest.raises(PermissionError):
            service.submit_bulk(
                other_student,
                {"session_id": 999999, "records": [{"enrolment_id": seed["enrolment_1"], "status": "present"}]},
            )
        assert isolated["scalar"]("SELECT COUNT(*) FROM event_outbox") == before_events


def test_e2e_correction_history_and_reason_enforcement(isolated):
    seed = isolated["seed"]
    app = isolated["app"]
    with app.app_context():
        created = service.create_session(
            _faculty_user(seed),
            {
                "subject_id": seed["subject_id"],
                "semester_id": seed["semester_id"],
                "section": "A",
                "session_date": "2026-11-17",
                "start_time": "09:00",
                "session_type": "lecture",
            },
        )
        session_id = created["session_id"]
        service.submit_bulk(
            _faculty_user(seed),
            {"session_id": session_id, "records": [{"enrolment_id": seed["enrolment_1"], "status": "absent"}]},
        )
        attendance_id = isolated["scalar"](
            "SELECT attendance_id FROM attendance_records WHERE session_id = %s", (session_id,)
        )
        before_events = isolated["scalar"]("SELECT COUNT(*) FROM event_outbox")

        with pytest.raises(ValueError, match="correction reason"):
            service.correct_record(
                _faculty_user(seed), attendance_id, {"status": "present"}
            )
        assert isolated["scalar"](
            "SELECT status FROM attendance_records WHERE attendance_id = %s", (attendance_id,)
        ) == "absent"
        assert isolated["scalar"]("SELECT COUNT(*) FROM event_outbox") == before_events

        corrected = service.correct_record(
            _faculty_user(seed),
            attendance_id,
            {"status": "present", "reason": "Verified by isolated E2E test"},
        )
        assert corrected["status"] == "present"
        assert isolated["scalar"](
            "SELECT COUNT(*) FROM attendance_corrections WHERE attendance_id = %s", (attendance_id,)
        ) == 1
        assert isolated["scalar"](
            "SELECT previous_status FROM attendance_corrections WHERE attendance_id = %s", (attendance_id,)
        ) == "absent"


def test_e2e_scoped_catchup_and_admin_policy_flow(isolated):
    seed = isolated["seed"]
    app = isolated["app"]
    with app.app_context():
        before = isolated["scalar"]("SELECT COUNT(*) FROM event_outbox")
        policy = service.update_policy(
            {"user_id": seed["admin_user_id"], "role": "admin"},
            {
                "minimum_percentage": 75,
                "count_late_as_present": True,
                "count_excused_as_present": False,
                "notes": "Isolated E2E policy",
            },
        )
        assert policy["minimum_percentage"] == 75.0
        assert isolated["scalar"](
            "SELECT minimum_percentage FROM attendance_policies WHERE policy_key = 'default'"
        ) == 75.00

        student_viewer = {
            "user_id": seed["student_user_1"],
            "role": "student",
            "student_id": seed["student_id_1"],
            "faculty_id": None,
        }
        own_events = fetch_events_after(0, user=student_viewer, limit=100)
        assert own_events
        allowed_rooms = {
            student_room(seed["student_id_1"]),
            subject_room(seed["subject_id"], seed["semester_id"], "A"),
        }
        # Personal events arrive on the private room; class-level aggregates
        # arrive on the enrolled subject room. No role-wide broadcast carries
        # confidential data.
        assert all(event["room"] in allowed_rooms for event in own_events)
        assert all(event["room"] != student_room(seed["student_id_2"]) for event in own_events)

        admin_viewer = {
            "user_id": seed["admin_user_id"],
            "role": "admin",
            "student_id": None,
            "faculty_id": None,
        }
        admin_events = fetch_events_after(before, user=admin_viewer, limit=100)
        assert admin_events == []

        overview = service.admin_view({})
        assert overview["policy"]["minimum_percentage"] == 75.0
        assert overview["policy"]["notes"] == "Isolated E2E policy"


def test_e2e_finalize_locks_session_and_requires_complete_register(isolated):
    seed = isolated["seed"]
    app = isolated["app"]
    faculty = _faculty_user(seed)
    with app.app_context():
        created = service.create_session(
            faculty,
            {
                "subject_id": seed["subject_id"], "semester_id": seed["semester_id"],
                "section": "A", "session_date": "2026-11-16", "start_time": "09:00",
                "session_type": "lecture",
            },
        )
        session_id = created["session_id"]
        with pytest.raises(ValueError, match="incomplete"):
            service.finalize_session(faculty, session_id)
        service.submit_bulk(
            faculty,
            {
                "session_id": session_id,
                "records": [
                    {"enrolment_id": seed["enrolment_1"], "status": "present"},
                    {"enrolment_id": seed["enrolment_2"], "status": "absent"},
                ],
            },
        )
        finalized = service.finalize_session(faculty, session_id)
        assert finalized["status"] == "finalized"
        assert isolated["scalar"](
            "SELECT status FROM attendance_sessions WHERE session_id = %s", (session_id,)
        ) == "finalized"
        with pytest.raises(PermissionError, match="Finalized"):
            service.submit_bulk(
                faculty,
                {"session_id": session_id, "records": [{"enrolment_id": seed["enrolment_1"], "status": "absent"}]},
            )


def test_e2e_student_request_and_admin_approved_correction_are_audited(isolated):
    seed = isolated["seed"]
    app = isolated["app"]
    faculty = _faculty_user(seed)
    with app.app_context():
        created = service.create_session(
            faculty,
            {
                "subject_id": seed["subject_id"], "semester_id": seed["semester_id"],
                "section": "A", "session_date": "2026-11-15", "start_time": "09:00",
                "session_type": "lecture",
            },
        )
        session_id = created["session_id"]
        service.submit_bulk(
            faculty,
            {
                "session_id": session_id,
                "records": [
                    {"enrolment_id": seed["enrolment_1"], "status": "absent"},
                    {"enrolment_id": seed["enrolment_2"], "status": "present"},
                ],
            },
        )
        service.finalize_session(faculty, session_id)
        attendance_id = isolated["scalar"](
            """SELECT attendance_id FROM attendance_records
               WHERE session_id = %s AND enrolment_id = %s""",
            (session_id, seed["enrolment_1"]),
        )
        student = {
            "user_id": seed["student_user_1"], "role": "student",
            "student_id": seed["student_id_1"], "faculty_id": None,
        }
        request = service.request_correction(
            student, attendance_id, {"status": "present", "reason": "Medical certificate submitted"}
        )
        request_id = request["request_id"]
        other_student = dict(student, student_id=seed["student_id_2"])
        with pytest.raises(PermissionError):
            service.request_correction(
                other_student, attendance_id, {"status": "present", "reason": "Not my record"}
            )
        with pytest.raises(PermissionError):
            service.review_correction(student, request_id, {"decision": "approve"})
        approved = service.review_correction(
            {"user_id": seed["admin_user_id"], "role": "admin"},
            request_id,
            {"decision": "approve", "decision_note": "Certificate verified"},
        )
        assert approved["decision"] == "approved"
        assert isolated["scalar"](
            "SELECT status FROM attendance_records WHERE attendance_id = %s", (attendance_id,)
        ) == "present"
        assert isolated["scalar"](
            "SELECT COUNT(*) FROM attendance_corrections WHERE attendance_id = %s", (attendance_id,)
        ) == 1
        assert isolated["scalar"](
            """SELECT COUNT(*) FROM audit_log
               WHERE action = 'attendance.correction_reviewed' AND entity_id = %s""",
            (str(request_id),),
        ) == 1


def test_e2e_faculty_options_are_limited_to_assigned_classes(isolated):
    with isolated["app"].app_context():
        options = service.faculty_options(_faculty_user(isolated["seed"]))
    assignment_ids = {row["assignment_id"] for row in options["assignments"]}
    assert assignment_ids == {isolated["seed"]["assignment_id"]}


def test_e2e_student_summary_uses_conducted_sessions(isolated):
    seed = isolated["seed"]
    app = isolated["app"]
    with app.app_context():
        created = service.create_session(
            _faculty_user(seed),
            {
                "subject_id": seed["subject_id"], "semester_id": seed["semester_id"],
                "section": "A", "session_date": "2026-11-14", "start_time": "09:00",
                "session_type": "lecture",
            },
        )
        service.submit_bulk(
            _faculty_user(seed),
            {
                "session_id": created["session_id"],
                "records": [{"enrolment_id": seed["enrolment_1"], "status": "present"}],
            },
        )
        student = {
            "user_id": seed["student_user_1"], "role": "student",
            "student_id": seed["student_id_1"], "faculty_id": None,
        }
        view = service.student_view(student)
    subject = view["subjects"][0]
    assert subject["total"] >= 1
    assert subject["marked"] >= 1
    assert subject["present"] >= 1
    assert subject["unmarked"] == subject["total"] - subject["marked"]
