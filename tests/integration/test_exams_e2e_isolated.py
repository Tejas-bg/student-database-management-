"""Examination and Results verification against a disposable MySQL database.

This module creates a uniquely named database, applies the additive migrations,
seeds a minimal university and exercises the real transactional write flows. It
NEVER connects to the configured university database: every connection is
overridden with the isolated database name, which is dropped in teardown.

Tests are intentionally ordered: the grading scale is configured once and then
reused by the marks, publication and route tests. Run explicitly with::

    python -m pytest -q tests/integration/test_exams_e2e_isolated.py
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
from app.realtime.scopes import role_room, student_room  # noqa: E402
from app.services import exam_service as service  # noqa: E402
from scripts.apply_migrations import apply_migrations, strip_comments  # noqa: E402

DB_PREFIX = "gmu_exam_e2e_"

CANONICAL_BANDS = (
    {
        "min_percentage": Decimal("0"),
        "max_percentage": Decimal("40"),
        "grade_label": "F",
        "grade_point": Decimal("0"),
        "is_pass": False,
        "sort_order": 0,
    },
    {
        "min_percentage": Decimal("40.01"),
        "max_percentage": Decimal("100"),
        "grade_label": "A",
        "grade_point": Decimal("8"),
        "is_pass": True,
        "sort_order": 1,
    },
)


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
    password_hash = generate_password_hash("IsolatedExamsE2E#2026")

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

    admin_user_id = user("admin", "EXAM-E2E-ADMIN", "exam-e2e-admin@example.edu")
    faculty_user_id = user("faculty", "EXAM-E2E-FAC", "exam-e2e-fac@example.edu")
    student_user_id = user("student", "EXAM-E2E-STU", "exam-e2e-stu@example.edu")
    student2_user_id = user("student", "EXAM-E2E-STU2", "exam-e2e-stu2@example.edu")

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
        """INSERT INTO subjects
               (course_id, department_id, semester_number, subject_code,
                subject_name, subject_type, credits, status)
           VALUES (%s, %s, 1, 'CS102', 'Networks', 'theory', 4, 'active')""",
        (course_id, department_id),
    )
    other_subject_id = cursor.lastrowid

    cursor.execute(
        """INSERT INTO faculty
               (user_id, department_id, employee_id, first_name, last_name,
                designation, status)
           VALUES (%s, %s, 'EXAM-E2E-FAC', 'Existing', 'Faculty',
                   'Assistant Professor', 'active')""",
        (faculty_user_id, department_id),
    )
    faculty_id = cursor.lastrowid
    cursor.execute(
        """INSERT INTO students
               (user_id, department_id, course_id, usn, first_name, last_name,
                admission_year, current_semester, status)
           VALUES (%s, %s, %s, 'EXAM-E2E-STU', 'Section', 'One', 2026, 1, 'active')""",
        (student_user_id, department_id, course_id),
    )
    student_id = cursor.lastrowid
    cursor.execute(
        """INSERT INTO students
               (user_id, department_id, course_id, usn, first_name, last_name,
                admission_year, current_semester, status)
           VALUES (%s, %s, %s, 'EXAM-E2E-STU2', 'Section', 'Two', 2026, 1, 'active')""",
        (student2_user_id, department_id, course_id),
    )
    student2_id = cursor.lastrowid

    # The faculty member is assigned only to section A of CS101.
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
    enrolment_id = cursor.lastrowid
    # Section B enrolment is deliberately outside the faculty member's scope.
    cursor.execute(
        """INSERT INTO student_enrolments
               (student_id, subject_id, semester_id, section, enrolment_date, status)
           VALUES (%s, %s, %s, 'B', '2026-06-01', 'enrolled')""",
        (student2_id, subject_id, semester_id),
    )
    out_of_scope_enrolment_id = cursor.lastrowid

    cursor.execute(
        """INSERT INTO semester_exams
               (subject_id, semester_id, exam_name, exam_date, max_marks, passing_marks)
           VALUES (%s, %s, 'Mid Semester', '2026-09-01', 100, 40)""",
        (subject_id, semester_id),
    )
    exam_id = cursor.lastrowid
    # A second exam for an unassigned subject, used for scoping checks.
    cursor.execute(
        """INSERT INTO semester_exams
               (subject_id, semester_id, exam_name, exam_date, max_marks, passing_marks)
           VALUES (%s, %s, 'Mid Semester', '2026-09-01', 100, 40)""",
        (other_subject_id, semester_id),
    )
    other_exam_id = cursor.lastrowid

    return {
        "admin_user_id": admin_user_id,
        "faculty_user_id": faculty_user_id,
        "student_user_id": student_user_id,
        "student2_user_id": student2_user_id,
        "faculty_id": faculty_id,
        "student_id": student_id,
        "student2_id": student2_id,
        "department_id": department_id,
        "course_id": course_id,
        "semester_id": semester_id,
        "subject_id": subject_id,
        "other_subject_id": other_subject_id,
        "exam_id": exam_id,
        "other_exam_id": other_exam_id,
        "enrolment_id": enrolment_id,
        "out_of_scope_enrolment_id": out_of_scope_enrolment_id,
    }


@pytest.fixture(scope="module")
def exams_env(request):
    db_name = DB_PREFIX + uuid.uuid4().hex[:12]
    assert re.fullmatch(r"gmu_exam_e2e_[0-9a-f]{12}", db_name), "unsafe test database name"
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
            "SECRET_KEY": "isolated-exams-e2e-only",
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


def _admin_user(seed: dict) -> dict:
    return {
        "user_id": seed["admin_user_id"],
        "role": "admin",
        "student_id": None,
        "faculty_id": None,
    }


def _faculty_user(seed: dict) -> dict:
    return {
        "user_id": seed["faculty_user_id"],
        "role": "faculty",
        "student_id": None,
        "faculty_id": seed["faculty_id"],
    }


def _student_user(seed: dict) -> dict:
    return {
        "user_id": seed["student_user_id"],
        "role": "student",
        "student_id": seed["student_id"],
        "faculty_id": None,
    }


def _ensure_scale(env) -> None:
    """Configure the canonical scale only when it is not already valid."""
    with env["app"].app_context():
        config = service.grading_config()
        if config["valid"]:
            return
        if env["scalar"]("SELECT COUNT(*) FROM grade_bands") == 0:
            for band in CANONICAL_BANDS:
                service.add_grade_band("admin", band)
        config = service.grading_config()
        assert config["valid"], config["reason"]


def _event_types_since(env, before: int) -> list[str]:
    return [
        row["event_type"]
        for row in env["rows"](
            "SELECT event_type FROM event_outbox ORDER BY event_id"
        )[before:]
    ]


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_no_seeded_grading_and_computation_blocked(exams_env):
    """No grading rule is invented; publishing is blocked until Admin configures."""
    assert exams_env["scalar"]("SELECT COUNT(*) FROM grade_bands") == 0
    assert exams_env["scalar"]("SELECT COUNT(*) FROM exam_publications") == 0

    with exams_env["app"].app_context():
        config = service.grading_config()
        assert config["configured"] is False
        assert config["valid"] is False
        assert config["bands"] == []

        before_events = exams_env["scalar"]("SELECT COUNT(*) FROM event_outbox")
        before_audits = exams_env["scalar"]("SELECT COUNT(*) FROM audit_log")
        with pytest.raises(ValueError, match="grading|complete|scale|0-100|administrator"):
            service.publish_exam("admin", _admin_user(exams_env["seed"]), exams_env["seed"]["exam_id"])

    assert exams_env["scalar"](
        "SELECT COUNT(*) FROM exam_publications WHERE exam_id = %s",
        (exams_env["seed"]["exam_id"],),
    ) == 0
    assert _event_types_since(exams_env, before_events) == []
    assert (
        exams_env["scalar"]("SELECT COUNT(*) FROM audit_log")
        == before_audits
    )


def test_admin_configures_complete_scale_with_scoped_events(exams_env):
    """Admin-defined bands form a complete scale; events are admin-only/sanitized."""
    before_events = exams_env["scalar"]("SELECT COUNT(*) FROM event_outbox")
    before_audits = exams_env["scalar"]("SELECT COUNT(*) FROM audit_log")

    with exams_env["app"].app_context():
        for band in CANONICAL_BANDS:
            service.add_grade_band("admin", band)
        config = service.grading_config()
        assert config["configured"] is True
        assert config["valid"] is True
        assert len(config["bands"]) == 2

        computed = service.compute_grade(config["bands"], Decimal("80"), Decimal("100"))
        assert computed[0] == "A"
        assert computed[2] == "pass"

    events = exams_env["rows"](
        "SELECT event_type, room, audience_scope, status, payload FROM event_outbox "
        "ORDER BY event_id"
    )[before_events:]
    assert [event["event_type"] for event in events] == [
        "grading.configured",
        "grading.configured",
    ]
    assert all(event["room"] == role_room("admin") for event in events)
    assert all(event["audience_scope"] == "role" for event in events)
    assert all(event["status"] == "published" for event in events)
    serialized = str([event["payload"] for event in events]).lower()
    for secret in ("grade_point", "grade_label", "min_percentage", "max_percentage"):
        assert secret not in serialized

    audits = exams_env["rows"]("SELECT action FROM audit_log ORDER BY audit_id")[before_audits:]
    assert [row["action"] for row in audits] == [
        "grading.band_created",
        "grading.band_created",
    ]


def test_incomplete_scale_is_detected_and_restored(exams_env):
    """A gap or overlap invalidates the scale; removing it restores computation."""
    with exams_env["app"].app_context():
        extra = dict(CANONICAL_BANDS[1])
        extra["grade_label"] = "B"
        extra["min_percentage"] = Decimal("50")
        extra["max_percentage"] = Decimal("60")
        band_id = service.add_grade_band("admin", extra)["band_id"]
        config = service.grading_config()
        assert config["valid"] is False

        service.delete_grade_band("admin", band_id)
        config = service.grading_config()
        assert config["valid"] is True


def test_faculty_scoped_entry_grades_and_sanitized_events(exams_env):
    """Faculty may enter marks only for assigned sections; events are sanitized."""
    seed = exams_env["seed"]
    before_events = exams_env["scalar"]("SELECT COUNT(*) FROM event_outbox")
    before_audits = exams_env["scalar"]("SELECT COUNT(*) FROM audit_log")

    with exams_env["app"].app_context():
        user = _faculty_user(seed)
        exams = service.faculty_exams(user, {})
        exam_ids = [row["exam_id"] for row in exams]
        assert seed["exam_id"] in exam_ids
        assert seed["other_exam_id"] not in exam_ids

        detail = service.exam_detail(user, seed["exam_id"])
        assert detail["sections"] == ["A"]
        roster = service.exam_roster(user, seed["exam_id"])
        assert len(roster["students"]) == 1
        assert "usn" not in roster["students"][0]

        result = service.save_marks(
            user,
            seed["exam_id"],
            {
                "semester_marks": [
                    {"enrolment_id": seed["enrolment_id"], "marks_obtained": "80"}
                ]
            },
        )
        assert result["semester_marks_saved"] == 1

        # Unassigned exam and unassigned faculty are both denied.
        with pytest.raises(PermissionError):
            service.exam_detail(user, seed["other_exam_id"])
        with pytest.raises(PermissionError):
            service.exam_roster(
                {"user_id": 999999, "role": "faculty", "faculty_id": 999999},
                seed["exam_id"],
            )

    mark = exams_env["rows"](
        "SELECT marks_obtained, grade, result_status FROM semester_marks "
        "WHERE exam_id = %s AND enrolment_id = %s",
        (seed["exam_id"], seed["enrolment_id"]),
    )[0]
    assert float(mark["marks_obtained"]) == 80.0
    assert mark["grade"] == "A"
    assert mark["result_status"] == "pass"

    events = exams_env["rows"](
        "SELECT event_type, room, audience_scope, status, payload FROM event_outbox "
        "ORDER BY event_id"
    )[before_events:]
    assert [event["event_type"] for event in events] == ["exam.marks_entered"]
    assert all(event["room"] == role_room("admin") for event in events)
    assert all(event["status"] == "published" for event in events)
    serialized = str(events[0]["payload"]).lower()
    for secret in ("mark", "grade", "usn", "first_name", "last_name", "student_id"):
        assert secret not in serialized

    audits = exams_env["rows"]("SELECT action FROM audit_log ORDER BY audit_id")[before_audits:]
    assert [row["action"] for row in audits] == ["exam.marks_entered"]


def test_publish_gate_student_results_and_unpublish(exams_env):
    """Students see results only after Admin publishes; unpublish hides again."""
    seed = exams_env["seed"]
    with exams_env["app"].app_context():
        assert service.student_results(_student_user(seed))["count"] == 0

        before_events = exams_env["scalar"]("SELECT COUNT(*) FROM event_outbox")
        published = service.publish_exam("admin", _admin_user(seed), seed["exam_id"])
        assert published["graded"] == 1

        published_events = exams_env["rows"](
            "SELECT event_type, room, audience_scope, status, payload FROM event_outbox "
            "ORDER BY event_id"
        )[before_events:]
        rooms = {event["room"] for event in published_events}
        assert role_room("admin") in rooms
        assert student_room(seed["student_id"]) in rooms
        assert all(event["event_type"] == "exam.published" for event in published_events)
        assert all(event["status"] == "published" for event in published_events)
        serialized = str([event["payload"] for event in published_events]).lower()
        for secret in ("mark", "grade", "fee", "usn", "first_name"):
            assert secret not in serialized

        assert exams_env["scalar"](
            "SELECT is_published FROM exam_publications WHERE exam_id = %s",
            (seed["exam_id"],),
        ) == 1

        student_view = service.student_results(_student_user(seed))
        assert student_view["count"] == 1
        result = student_view["results"][0]
        assert result["exam_id"] == seed["exam_id"]
        assert result["grade"] == "A"
        assert result["marks_obtained"] == 80.0

        other_view = service.student_results(
            {
                "user_id": seed["student2_user_id"],
                "role": "student",
                "student_id": seed["student2_id"],
            }
        )
        assert other_view["count"] == 0

        before_unpublish = exams_env["scalar"]("SELECT COUNT(*) FROM event_outbox")
        service.unpublish_exam("admin", _admin_user(seed), seed["exam_id"])
        unpublished_events = exams_env["rows"](
            "SELECT event_type, room FROM event_outbox ORDER BY event_id"
        )[before_unpublish:]
        assert all(event["event_type"] == "exam.unpublished" for event in unpublished_events)
        assert student_room(seed["student_id"]) in {event["room"] for event in unpublished_events}

        assert service.student_results(_student_user(seed))["count"] == 0
        assert exams_env["scalar"](
            "SELECT is_published FROM exam_publications WHERE exam_id = %s",
            (seed["exam_id"],),
        ) == 0


def test_invalid_writes_roll_back_without_events(exams_env):
    """Invalid references, scope violations and duplicates leave no trace."""
    seed = exams_env["seed"]
    before_exams = exams_env["scalar"]("SELECT COUNT(*) FROM semester_exams")
    before_bands = exams_env["scalar"]("SELECT COUNT(*) FROM grade_bands")
    before_marks = exams_env["scalar"]("SELECT COUNT(*) FROM semester_marks")
    before_events = exams_env["scalar"]("SELECT COUNT(*) FROM event_outbox")

    with exams_env["app"].app_context():
        bad_exam = {
            "subject_id": 999999,
            "semester_id": seed["semester_id"],
            "exam_name": "Invalid Exam",
            "exam_date": None,
            "max_marks": Decimal("100"),
            "passing_marks": Decimal("40"),
        }
        with pytest.raises(ValueError, match="subject|semester|belong"):
            service.create_exam("admin", bad_exam)

        duplicate_band = dict(CANONICAL_BANDS[0])
        with pytest.raises(ValueError, match="already exists"):
            service.add_grade_band("admin", duplicate_band)

        with pytest.raises(PermissionError, match="scope|assigned"):
            service.save_marks(
                _faculty_user(seed),
                seed["exam_id"],
                {
                    "semester_marks": [
                        {
                            "enrolment_id": seed["out_of_scope_enrolment_id"],
                            "marks_obtained": "50",
                        }
                    ]
                },
            )

        with pytest.raises(ValueError, match="maximum"):
            service.save_marks(
                _faculty_user(seed),
                seed["exam_id"],
                {
                    "semester_marks": [
                        {"enrolment_id": seed["enrolment_id"], "marks_obtained": "150"}
                    ]
                },
            )

        with pytest.raises(ValueError, match="highest|maximum"):
            service.update_exam(
                "admin",
                seed["exam_id"],
                {
                    "exam_name": "Mid Semester",
                    "exam_date": "2026-09-01",
                    "max_marks": Decimal("50"),
                    "passing_marks": Decimal("40"),
                },
            )

    assert exams_env["scalar"]("SELECT COUNT(*) FROM semester_exams") == before_exams
    assert exams_env["scalar"]("SELECT COUNT(*) FROM grade_bands") == before_bands
    assert exams_env["scalar"]("SELECT COUNT(*) FROM semester_marks") == before_marks
    assert exams_env["scalar"]("SELECT COUNT(*) FROM event_outbox") == before_events


def test_routes_enforce_auth_role_and_csrf(exams_env):
    """Every page and API endpoint re-checks authentication, role and CSRF."""
    seed = exams_env["seed"]
    client = exams_env["app"].test_client()

    assert client.get("/exams/list/").status_code == 302
    assert client.get("/api/exams/list").status_code == 401

    csrf = "exams-route-e2e-token"

    def login(role: str) -> None:
        with client.session_transaction() as sess:
            sess["user_id"] = seed["admin_user_id"]
            sess["role"] = role
            sess["role_name"] = role.capitalize()
            sess["display_name"] = "E2E User"
            sess["login_identifier"] = "EXAM-E2E-SESSION"
            sess["faculty_id"] = seed["faculty_id"] if role == "faculty" else None
            sess["student_id"] = seed["student_id"] if role == "student" else None
            sess["_csrf_token"] = csrf

    login("student")
    assert client.get("/exams/list/").status_code == 403
    assert client.get("/exams/grading/").status_code == 403
    assert client.get("/api/exams/list").status_code == 403
    assert client.get("/api/exams/grading").status_code == 403
    assert client.get("/exams/results/").status_code == 200
    student_api = client.get("/api/exams/student/results")
    assert student_api.status_code == 200
    assert student_api.get_json()["count"] == 0

    login("faculty")
    assert client.get("/exams/list/").status_code == 200
    assert client.get("/exams/grading/").status_code == 403
    assert client.get("/api/exams/grading").status_code == 403
    assert (
        client.post(
            "/api/exams/create",
            json={"exam_name": "x"},
            headers={"X-CSRF-Token": csrf},
        ).status_code
        == 403
    )
    assert client.get("/exams/results/").status_code == 403

    login("admin")
    assert client.get("/exams/grading/").status_code == 200
    assert client.get("/exams/list/").status_code == 200
    assert client.get(f"/exams/{seed['exam_id']}/").status_code == 200

    before = exams_env["scalar"]("SELECT COUNT(*) FROM semester_exams")
    # No CSRF token is rejected by the global guard before the route runs.
    assert client.post(
        "/api/exams/create",
        json={
            "subject_id": seed["subject_id"],
            "semester_id": seed["semester_id"],
            "exam_name": "No Token Exam",
            "max_marks": "100",
            "passing_marks": "40",
        },
    ).status_code == 400
    assert exams_env["scalar"]("SELECT COUNT(*) FROM semester_exams") == before

    # A token plus invalid data produces a validation error, not a write.
    assert client.post(
        "/api/exams/create",
        json={
            "subject_id": seed["subject_id"],
            "semester_id": seed["semester_id"],
            "exam_name": "Bad; Name",
            "max_marks": "100",
            "passing_marks": "40",
        },
        headers={"X-CSRF-Token": csrf},
    ).status_code == 400
    assert exams_env["scalar"]("SELECT COUNT(*) FROM semester_exams") == before

    created = client.post(
        "/api/exams/create",
        json={
            "subject_id": seed["subject_id"],
            "semester_id": seed["semester_id"],
            "exam_name": "Route Created Exam",
            "max_marks": "100",
            "passing_marks": "40",
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert created.status_code == 201
    assert exams_env["scalar"]("SELECT COUNT(*) FROM semester_exams") == before + 1
