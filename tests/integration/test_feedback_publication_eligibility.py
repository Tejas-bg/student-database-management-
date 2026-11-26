"""Regression tests for published-cycle visibility and target/semester integrity.

These tests use the disposable feedback schema only. They reproduce the live
failure where an Admin published a cycle whose semester belonged to a different
course than its subject targets, so no real enrolment could ever match.

The eligibility checks themselves are intentionally NOT weakened: a form is
returned only for a published, in-window cycle whose target subject, semester,
section and faculty match a real student enrolment.
"""

from __future__ import annotations

import sys
from pathlib import Path

import mysql.connector
import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.services import feedback_service as service  # noqa: E402
from tests.integration.test_feedback_e2e_isolated import (  # noqa: E402
    CLOSED_FROM,
    CLOSED_TO,
    OPEN_FROM,
    OPEN_TO,
    _login,
    _make_cycle,
    _student,
    isolated,  # noqa: F401 - pytest fixture
)


def _execute(isolated_db, sql: str, args=()) -> None:
    app = isolated_db["app"]
    connection = mysql.connector.connect(
        host=app.config["DB_HOST"], port=app.config["DB_PORT"],
        user=app.config["DB_USER"], password=app.config["DB_PASSWORD"],
        database=isolated_db["db_name"], charset="utf8mb4", autocommit=False,
    )
    cursor = connection.cursor()
    try:
        cursor.execute(sql, args)
        connection.commit()
    finally:
        cursor.close()
        connection.close()


def _cycle_ids(forms) -> set[int]:
    return {int(form["cycle_id"]) for form in forms}


# ---------------------------------------------------------------------------
# Root cause: target subject must belong to the cycle's semester
# ---------------------------------------------------------------------------

def test_create_cycle_rejects_subject_from_another_semester(isolated):
    seed = isolated["seed"]
    course_id = isolated["rows"](
        "SELECT course_id FROM semesters WHERE semester_id = %s",
        (seed["semester_id"],),
    )[0]["course_id"]
    _execute(
        isolated,
        """INSERT INTO subjects
               (course_id, department_id, semester_number, subject_code,
                subject_name, credits, status)
           VALUES (%s, 1, 2, 'CS999', 'Wrong semester subject', 4, 'active')""",
        (course_id,),
    )
    wrong_subject_id = isolated["scalar"](
        "SELECT subject_id FROM subjects WHERE subject_code = 'CS999'"
    )
    cycles_before = isolated["scalar"]("SELECT COUNT(*) FROM feedback_cycles")

    payload = {
        "title": "Mismatched target",
        "semester_id": seed["semester_id"],
        "opens_at": OPEN_FROM,
        "closes_at": OPEN_TO,
        "questions": [{"question_text": "Clear?", "sort_order": 1}],
        "targets": [{"subject_id": wrong_subject_id, "faculty_id": None, "section": "A"}],
    }
    with isolated["app"].app_context():
        with pytest.raises(ValueError, match="does not belong to semester"):
            service.create_cycle(
                {"user_id": seed["admin_user_id"], "role": "admin"}, payload
            )
    assert isolated["scalar"]("SELECT COUNT(*) FROM feedback_cycles") == cycles_before
    assert isolated["scalar"]("SELECT COUNT(*) FROM feedback_cycle_targets") == 0


def test_publish_requires_at_least_one_target_and_question(isolated):
    seed = isolated["seed"]
    cycle_id = _make_cycle(isolated, title="Missing configuration", publish=False)
    _execute(isolated, "DELETE FROM feedback_cycle_targets WHERE cycle_id = %s", (cycle_id,))

    with isolated["app"].app_context():
        with pytest.raises(ValueError, match="at least one target and one question"):
            service.publish_cycle(
                {"user_id": seed["admin_user_id"], "role": "admin"}, cycle_id
            )
        cycles = service.admin_cycles({"user_id": seed["admin_user_id"], "role": "admin"})
    assert next(row for row in cycles if int(row["cycle_id"]) == cycle_id)["status"] == "draft"


# ---------------------------------------------------------------------------
# Required visibility scenarios 1-7
# ---------------------------------------------------------------------------

def test_published_subject_a_form_is_visible_only_to_matching_enrolments(isolated):
    seed = isolated["seed"]
    cycle_id = _make_cycle(isolated, title="Subject A feedback")

    with isolated["app"].app_context():
        enrolled = service.student_forms(_student(seed, 1))
    assert cycle_id in _cycle_ids(enrolled)
    target = next(
        target for target in enrolled[0]["targets"]
        if int(target["subject_id"]) == seed["subject_1"]
    )
    assert int(target["faculty_id"]) == seed["faculty_id_1"]
    assert target["section"] == "A"

    # Scenario 3: same semester, but enrolled only in Subject B.
    _execute(
        isolated,
        "DELETE FROM student_enrolments WHERE student_id = %s",
        (seed["student_id_2"],),
    )
    _execute(
        isolated,
        """INSERT INTO student_enrolments
               (student_id, subject_id, semester_id, section, enrolment_date, status)
           VALUES (%s, %s, %s, 'A', '2026-06-01', 'enrolled')""",
        (seed["student_id_2"], seed["subject_2"], seed["semester_id"]),
    )
    with isolated["app"].app_context():
        other_subject = service.student_forms(_student(seed, 2))
    assert cycle_id not in _cycle_ids(other_subject)

    # Scenario 4: right subject, wrong semester.
    source = isolated["rows"](
        "SELECT course_id, academic_year_id FROM semesters WHERE semester_id = %s",
        (seed["semester_id"],),
    )[0]
    _execute(
        isolated,
        """INSERT INTO semesters
               (course_id, academic_year_id, semester_number, term_label,
                start_date, end_date, status)
           VALUES (%s, %s, 2, 'Even', '2026-06-01', '2026-12-31', 'active')""",
        (source["course_id"], source["academic_year_id"]),
    )
    other_semester = isolated["scalar"](
        "SELECT semester_id FROM semesters WHERE semester_number = 2"
    )
    _execute(isolated, "DELETE FROM student_enrolments WHERE student_id = %s", (seed["student_id_2"],))
    _execute(
        isolated,
        """INSERT INTO student_enrolments
               (student_id, subject_id, semester_id, section, enrolment_date, status)
           VALUES (%s, %s, %s, 'A', '2026-06-01', 'enrolled')""",
        (seed["student_id_2"], seed["subject_1"], other_semester),
    )
    with isolated["app"].app_context():
        other_semester_forms = service.student_forms(_student(seed, 2))
    assert cycle_id not in _cycle_ids(other_semester_forms)


def test_unpublished_future_and_expired_cycles_are_not_visible(isolated):
    seed = isolated["seed"]
    draft_id = _make_cycle(isolated, title="Draft", publish=False)
    future_id = _make_cycle(
        isolated, title="Future", opens="2027-01-01 00:00:00", closes="2027-02-01 00:00:00"
    )
    expired_id = _make_cycle(
        isolated, title="Expired", opens=CLOSED_FROM, closes=CLOSED_TO
    )

    with isolated["app"].app_context():
        visible = _cycle_ids(service.student_forms(_student(seed, 1)))
    assert draft_id not in visible
    assert future_id not in visible
    assert expired_id not in visible

    client = isolated["app"].test_client()
    _login(client, "student", seed["student_user_1"], student_id=seed["student_id_1"])
    response = client.get("/api/feedback/student/forms")
    assert response.status_code == 200
    assert response.json == {"forms": []}


# ---------------------------------------------------------------------------
# Required scenarios 8-10: submission, duplicate, faculty aggregation
# ---------------------------------------------------------------------------

def test_eligible_student_submits_once_and_faculty_sees_only_permitted_results(isolated):
    seed = isolated["seed"]
    cycle_id = _make_cycle(
        isolated, title="Identified feedback", anonymity="identified", comments=True
    )
    with isolated["app"].app_context():
        form = next(
            form for form in service.student_forms(_student(seed, 1))
            if int(form["cycle_id"]) == cycle_id
        )
        target_id = form["targets"][0]["target_id"]
        answers = {
            str(question["question_id"]): 5 for question in form["questions"]
        }
        # Submission must not depend on a second, potentially different clock.
        original_datetime = service.datetime
        service.datetime = object()
        try:
            result = service.submit_cycle_feedback(
                _student(seed, 1), cycle_id, target_id, answers, "Please add more labs"
            )
        finally:
            service.datetime = original_datetime
        with pytest.raises(ValueError, match="already been submitted"):
            service.submit_cycle_feedback(
                _student(seed, 1), cycle_id, target_id, answers, "duplicate"
            )
        assigned = service.faculty_summary(
            {"user_id": seed["faculty_user_1"], "role": "faculty", "faculty_id": seed["faculty_id_1"]},
            cycle_id=cycle_id,
        )
        unassigned = service.faculty_summary(
            {"user_id": seed["faculty_user_2"], "role": "faculty", "faculty_id": seed["faculty_id_2"]},
            cycle_id=cycle_id,
        )
        admin = service.admin_summary(cycle_id=cycle_id)

    assert result["status"] == "submitted"
    assert isolated["scalar"](
        "SELECT is_anonymous FROM feedback WHERE cycle_id = %s", (cycle_id,)
    ) == 0
    assert isolated["scalar"](
        """SELECT COUNT(*) FROM feedback_responses r
           JOIN feedback f ON f.feedback_id = r.feedback_id WHERE f.cycle_id = %s""",
        (cycle_id,),
    ) == len(answers)
    assert assigned["comments"][0]["comments"] == ["Please add more labs"]
    assert assigned["aggregates"]
    assert unassigned["aggregates"] == []
    assert unassigned["comments"] == []
    assert admin["aggregates"]


def test_one_submitted_target_does_not_hide_other_eligible_targets(isolated):
    seed = isolated["seed"]
    cycle_id = _make_cycle(isolated, title="Two targets")
    _execute(
        isolated,
        """INSERT INTO feedback_cycle_targets
               (cycle_id, subject_id, faculty_id, section, created_at)
           VALUES (%s, %s, %s, 'A', NOW())""",
        (cycle_id, seed["subject_2"], seed["faculty_id_1"]),
    )
    _execute(
        isolated,
        """INSERT INTO faculty_subject_assignments
               (faculty_id, subject_id, semester_id, section, assigned_on)
           VALUES (%s, %s, %s, 'A', '2026-06-01')""",
        (seed["faculty_id_1"], seed["subject_2"], seed["semester_id"]),
    )
    with isolated["app"].app_context():
        form = next(
            form for form in service.student_forms(_student(seed, 1))
            if int(form["cycle_id"]) == cycle_id
        )
        assert len(form["targets"]) == 2
        first = form["targets"][0]["target_id"]
        answers = {str(q["question_id"]): 4 for q in form["questions"]}
        service.submit_cycle_feedback(_student(seed, 1), cycle_id, first, answers, "done")
        remaining = service.student_forms(_student(seed, 1))
        remaining_form = next(f for f in remaining if int(f["cycle_id"]) == cycle_id)
    assert len(remaining_form["targets"]) == 2
    assert sum(1 for target in remaining_form["targets"] if target["already_submitted"]) == 1
