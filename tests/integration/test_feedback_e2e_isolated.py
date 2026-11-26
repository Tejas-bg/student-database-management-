"""End-to-end Feedback verification against a disposable MySQL database.

Creates a uniquely named schema, applies all additive migrations, seeds only a
minimal fictional university, and exercises the real transactional workflow.
It never connects to the configured university database.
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
from app.services import feedback_service as service  # noqa: E402
from scripts.apply_migrations import apply_migrations, strip_comments  # noqa: E402

DB_PREFIX = "gmu_fb_e2e_"
OPEN_FROM = "2026-11-01 00:00:00"
OPEN_TO = "2026-12-31 23:59:59"
CLOSED_FROM = "2026-01-01 00:00:00"
CLOSED_TO = "2026-01-31 23:59:59"


def _server_connection():
    return mysql.connector.connect(
        host=Config.DB_HOST, port=Config.DB_PORT, user=Config.DB_USER,
        password=Config.DB_PASSWORD, charset="utf8mb4", autocommit=False,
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


def _statements(sql: str) -> list[str]:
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
    password_hash = generate_password_hash("IsolatedFeedback#2026")
    role_ids = {}
    for code, name in (("admin", "Administrator"), ("faculty", "Faculty"), ("student", "Student")):
        cursor.execute("INSERT INTO roles (role_code, role_name) VALUES (%s, %s)", (code, name))
        role_ids[code] = cursor.lastrowid

    def user(role: str, identifier: str) -> int:
        cursor.execute(
            "INSERT INTO users (role_id, login_identifier, email, password_hash) VALUES (%s, %s, %s, %s)",
            (role_ids[role], identifier, f"{identifier.lower()}@example.edu", password_hash),
        )
        return int(cursor.lastrowid)

    admin_user = user("admin", "FB-ADMIN")
    faculty_user_1 = user("faculty", "FB-FAC-1")
    faculty_user_2 = user("faculty", "FB-FAC-2")
    student_user_1 = user("student", "FB-STU-1")
    student_user_2 = user("student", "FB-STU-2")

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
    year_id = cursor.lastrowid
    cursor.execute(
        """INSERT INTO semesters
               (course_id, academic_year_id, semester_number, term_label, start_date, end_date, status)
           VALUES (%s, %s, 1, 'Odd', '2026-06-01', '2026-12-31', 'active')""",
        (course_id, year_id),
    )
    semester_id = cursor.lastrowid

    subject_ids = {}
    for code, name in (("CS101", "Databases"), ("CS102", "Networks")):
        cursor.execute(
            """INSERT INTO subjects
                   (course_id, department_id, semester_number, subject_code, subject_name, credits)
               VALUES (%s, %s, 1, %s, %s, 4)""",
            (course_id, department_id, code, name),
        )
        subject_ids[code] = int(cursor.lastrowid)

    cursor.execute(
        """INSERT INTO faculty (user_id, department_id, employee_id, first_name, last_name, designation)
           VALUES (%s, %s, 'FB-FAC-1', 'Assigned', 'Faculty', 'Professor')""",
        (faculty_user_1, department_id),
    )
    faculty_id_1 = cursor.lastrowid
    cursor.execute(
        """INSERT INTO faculty (user_id, department_id, employee_id, first_name, last_name, designation)
           VALUES (%s, %s, 'FB-FAC-2', 'Unassigned', 'Faculty', 'Professor')""",
        (faculty_user_2, department_id),
    )
    faculty_id_2 = cursor.lastrowid
    cursor.execute(
        """INSERT INTO faculty_subject_assignments
               (faculty_id, subject_id, semester_id, section, assigned_on)
           VALUES (%s, %s, %s, 'A', '2026-06-01')""",
        (faculty_id_1, subject_ids["CS101"], semester_id),
    )
    assignment_id = cursor.lastrowid

    student_ids = {}
    for index, user_id in enumerate((student_user_1, student_user_2), start=1):
        cursor.execute(
            """INSERT INTO students
                   (user_id, department_id, course_id, usn, first_name, last_name,
                    admission_year, current_semester, status)
               VALUES (%s, %s, %s, %s, %s, 'Test', 2026, 1, 'active')""",
            (user_id, department_id, course_id, f"FBUSN00{index}", f"Student{index}"),
        )
        student_ids[index] = int(cursor.lastrowid)

    for student_id in student_ids.values():
        cursor.execute(
            """INSERT INTO student_enrolments
                   (student_id, subject_id, semester_id, section, enrolment_date, status)
               VALUES (%s, %s, %s, 'A', '2026-06-01', 'enrolled')""",
            (student_id, subject_ids["CS101"], semester_id),
        )
    # Student 1 is also enrolled in a subject with no faculty assignment.
    cursor.execute(
        """INSERT INTO student_enrolments
               (student_id, subject_id, semester_id, section, enrolment_date, status)
           VALUES (%s, %s, %s, 'A', '2026-06-01', 'enrolled')""",
        (student_ids[1], subject_ids["CS102"], semester_id),
    )

    return {
        "admin_user_id": admin_user,
        "faculty_user_1": faculty_user_1,
        "faculty_user_2": faculty_user_2,
        "faculty_id_1": faculty_id_1,
        "faculty_id_2": faculty_id_2,
        "student_user_1": student_user_1,
        "student_user_2": student_user_2,
        "student_id_1": student_ids[1],
        "student_id_2": student_ids[2],
        "subject_1": subject_ids["CS101"],
        "subject_2": subject_ids["CS102"],
        "semester_id": semester_id,
        "assignment_id": assignment_id,
    }


@pytest.fixture(scope="function")
def isolated(request):
    db_name = DB_PREFIX + uuid.uuid4().hex[:12]
    assert re.fullmatch(r"gmu_fb_e2e_[0-9a-f]{12}", db_name)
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
        host=Config.DB_HOST, port=Config.DB_PORT, user=Config.DB_USER,
        password=Config.DB_PASSWORD, database=db_name, charset="utf8mb4", autocommit=False,
    )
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

    connection = mysql.connector.connect(
        host=Config.DB_HOST, port=Config.DB_PORT, user=Config.DB_USER,
        password=Config.DB_PASSWORD, database=db_name, charset="utf8mb4", autocommit=False,
    )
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
            "SECRET_KEY": "isolated-feedback-e2e",
            "DB_NAME": db_name,
            "LOGIN_FAILURE_DELAY_SECONDS": 0.0,
        }
    )

    def rows(query, params=None):
        conn = mysql.connector.connect(
            host=app.config["DB_HOST"], port=app.config["DB_PORT"],
            user=app.config["DB_USER"], password=app.config["DB_PASSWORD"], database=db_name,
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


def _make_cycle(isolated, *, title, anonymity="anonymous", comments=False,
                opens=OPEN_FROM, closes=OPEN_TO, publish=True):
    seed = isolated["seed"]
    with isolated["app"].app_context():
        created = service.create_cycle(
            {"user_id": seed["admin_user_id"], "role": "admin"},
            {
                "title": title,
                "description": "Isolated workflow verification",
                "semester_id": seed["semester_id"],
                "academic_period": "Odd 2026",
                "opens_at": opens,
                "closes_at": closes,
                "anonymity_mode": anonymity,
                "comments_visible_to_faculty": comments,
                "questions": [
                    {"question_text": "How clear were the explanations?", "sort_order": 1},
                    {"question_text": "How useful were the examples?", "sort_order": 2},
                ],
                "targets": [
                    {
                        "subject_id": seed["subject_1"],
                        "faculty_id": seed["faculty_id_1"],
                        "section": "A",
                    }
                ],
            },
        )
        if publish:
            service.publish_cycle(
                {"user_id": seed["admin_user_id"], "role": "admin"}, created["cycle_id"]
            )
    return int(created["cycle_id"])


def _student(seed, index=1):
    return {
        "user_id": seed[f"student_user_{index}"],
        "role": "student",
        "student_id": seed[f"student_id_{index}"],
        "faculty_id": None,
    }


def _login(client, role, user_id, student_id=None, faculty_id=None):
    with client.session_transaction() as session:
        session["user_id"] = user_id
        session["role"] = role
        session["student_id"] = student_id
        session["faculty_id"] = faculty_id
        session["_csrf_token"] = "test-csrf-token"


def _form_for_cycle(forms, cycle_id):
    return next(form for form in forms if int(form["cycle_id"]) == int(cycle_id))


def test_e2e_eligibility_uses_real_enrolments_and_rejects_other_subjects(isolated):
    seed = isolated["seed"]
    cycle_id = _make_cycle(isolated, title="Open course feedback")
    with isolated["app"].app_context():
        forms = service.student_forms(_student(seed, 1))
        other_forms = service.student_forms(_student(seed, 2))
    assert [form["cycle_id"] for form in forms] == [cycle_id]
    assert [form["cycle_id"] for form in other_forms] == [cycle_id]
    target = forms[0]["targets"][0]
    assert int(target["subject_id"]) == seed["subject_1"]
    with pytest.raises(PermissionError):
        with isolated["app"].app_context():
            service.submit_cycle_feedback(
                _student(seed, 1), cycle_id, 999999, {"1": 5}, "invalid target"
            )


def test_e2e_closed_cycle_rejects_submission(isolated):
    seed = isolated["seed"]
    cycle_id = _make_cycle(
        isolated, title="Closed course feedback", opens=CLOSED_FROM, closes=CLOSED_TO
    )
    with isolated["app"].app_context():
        visible = service.student_forms(_student(seed, 1))
        assert cycle_id not in [form["cycle_id"] for form in visible]
        with pytest.raises(ValueError, match="outside its submission window"):
            service.submit_cycle_feedback(_student(seed, 1), cycle_id, 1, {"1": 5}, "late")


def test_e2e_duplicate_invalid_rating_and_anonymous_privacy(isolated):
    seed = isolated["seed"]
    cycle_id = _make_cycle(isolated, title="Anonymous feedback")
    with isolated["app"].app_context():
        form = _form_for_cycle(service.student_forms(_student(seed, 1)), cycle_id)
        target_id = form["targets"][0]["target_id"]
        question_ids = [question["question_id"] for question in form["questions"]]
        with pytest.raises(ValueError, match="1 to 5"):
            service.submit_cycle_feedback(
                _student(seed, 1), cycle_id, target_id,
                {str(question_ids[0]): 6, str(question_ids[1]): 4}, "bad rating",
            )
        result = service.submit_cycle_feedback(
            _student(seed, 1), cycle_id, target_id,
            {str(question_ids[0]): 5, str(question_ids[1]): 4}, "Helpful examples",
        )
        assert result["status"] == "submitted"
        with pytest.raises(ValueError, match="already been submitted"):
            service.submit_cycle_feedback(
                _student(seed, 1), cycle_id, target_id,
                {str(question_ids[0]): 5, str(question_ids[1]): 4}, "duplicate",
            )
        faculty_summary = service.faculty_summary(
            {"user_id": seed["faculty_user_1"], "role": "faculty", "faculty_id": seed["faculty_id_1"]},
            cycle_id=cycle_id,
        )
    assert faculty_summary["aggregates"]
    assert faculty_summary["comments"] == []
    assert all("comments" not in row or not row["comments"] for row in faculty_summary["aggregates"])
    assert isolated["scalar"](
        "SELECT is_anonymous FROM feedback WHERE cycle_id = %s", (cycle_id,)
    ) == 1
    assert isolated["scalar"](
        "SELECT COUNT(*) FROM feedback_responses r JOIN feedback f ON f.feedback_id = r.feedback_id WHERE f.cycle_id = %s",
        (cycle_id,),
    ) == 2


def test_e2e_faculty_summary_is_scoped_and_identified_comments_are_controlled(isolated):
    seed = isolated["seed"]
    cycle_id = _make_cycle(
        isolated, title="Identified feedback", anonymity="identified", comments=True
    )
    with isolated["app"].app_context():
        form = _form_for_cycle(service.student_forms(_student(seed, 1)), cycle_id)
        target_id = form["targets"][0]["target_id"]
        answers = {str(question["question_id"]): 4 for question in form["questions"]}
        service.submit_cycle_feedback(_student(seed, 1), cycle_id, target_id, answers, "Please add more labs")
        assigned = service.faculty_summary(
            {"user_id": seed["faculty_user_1"], "role": "faculty", "faculty_id": seed["faculty_id_1"]},
            cycle_id=cycle_id,
        )
        unassigned = service.faculty_summary(
            {"user_id": seed["faculty_user_2"], "role": "faculty", "faculty_id": seed["faculty_id_2"]},
            cycle_id=cycle_id,
        )
        admin = service.admin_summary(cycle_id=cycle_id)
    assert assigned["comments"]
    assert assigned["comments"][0]["comments"] == ["Please add more labs"]
    assert unassigned["aggregates"] == []
    assert unassigned["comments"] == []
    assert admin["aggregates"]
    response_text = isolated["rows"](
        "SELECT comments FROM feedback WHERE cycle_id = %s", (cycle_id,)
    )
    assert response_text[0]["comments"] == "Please add more labs"


def test_e2e_admin_permissions_and_csrf_are_enforced(isolated):
    seed = isolated["seed"]
    client = isolated["app"].test_client()
    cycle_id = _make_cycle(isolated, title="Permission feedback", publish=False)

    _login(client, "student", seed["student_user_1"], student_id=seed["student_id_1"])
    assert client.get("/api/feedback/admin/cycles").status_code == 403
    assert client.get("/api/feedback/faculty/summary").status_code == 403
    assert client.get("/api/feedback/student/forms").status_code == 200

    _login(client, "faculty", seed["faculty_user_1"], faculty_id=seed["faculty_id_1"])
    assert client.get("/api/feedback/admin/cycles").status_code == 403
    assert client.get("/api/feedback/faculty/summary").status_code == 200

    _login(client, "admin", seed["admin_user_id"])
    denied = client.post(f"/api/feedback/admin/cycles/{cycle_id}/publish", json={})
    assert denied.status_code == 400
    with client.session_transaction() as session:
        session["_csrf_token"] = "other-token"
    allowed = client.post(
        f"/api/feedback/admin/cycles/{cycle_id}/publish",
        headers={"X-CSRF-Token": "other-token"},
        json={},
    )
    assert allowed.status_code == 200
    assert allowed.get_json()["status"] == "published"
