"""Data access for student feedback and course/faculty relationships."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any, Mapping

from mysql.connector.cursor import MySQLCursor

from app.realtime.events import utc_naive_string

FEEDBACK_CATEGORY_COURSE = "course"


def _json_value(value: Any) -> Any:
    if isinstance(value, timedelta):
        seconds = int(value.total_seconds())
        return f"{seconds // 3600:02d}:{(seconds % 3600) // 60:02d}:{seconds % 60:02d}"
    if isinstance(value, (date, datetime, time)):
        return value.isoformat(sep=" ") if isinstance(value, datetime) else value.isoformat()
    return value


def clean_row(row: Mapping[str, Any] | None) -> dict[str, Any] | None:
    return None if row is None else {key: _json_value(value) for key, value in row.items()}


def clean_rows(rows: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [clean_row(row) for row in rows]


def list_student_courses(cursor: MySQLCursor, student_id: int, semester_id: int | None = None) -> list[dict]:
    """Return subjects the student is enrolled in, joined with assigned faculty."""
    sql = """
        SELECT
            e.enrolment_id,
            e.student_id,
            e.subject_id,
            e.semester_id,
            e.section,
            e.status,
            s.usn,
            s.first_name,
            s.last_name,
            s.email,
            s.current_semester,
            sub.course_id,
            sub.subject_code,
            sub.subject_name,
            sub.semester_number,
            sub.subject_type,
            sub.credits,
            sub.status AS subject_status,
            c.course_code,
            c.course_name,
            f.faculty_id,
            f.employee_id,
            f.designation,
            f.first_name AS faculty_first_name,
            f.last_name AS faculty_last_name
        FROM student_enrolments AS e
        JOIN students AS s ON s.student_id = e.student_id
        JOIN subjects AS sub ON sub.subject_id = e.subject_id
        JOIN courses AS c ON c.course_id = sub.course_id
        LEFT JOIN faculty_subject_assignments AS fa
               ON fa.subject_id = e.subject_id
              AND fa.semester_id = e.semester_id
              AND fa.is_active = 1
        LEFT JOIN faculty AS f ON f.faculty_id = fa.faculty_id AND f.status = 'active'
        WHERE e.student_id = %s AND e.status = 'enrolled'
    """
    params: list = [student_id]
    if semester_id is not None:
        sql += " AND e.semester_id = %s"
        params.append(semester_id)
    sql += " ORDER BY e.semester_id, sub.course_code, sub.subject_code"
    cursor.execute(sql, tuple(params))
    return [dict(row) for row in cursor.fetchall()]


def list_faculty_for_subject(cursor: MySQLCursor, subject_id: int, semester_id: int) -> list[dict]:
    """Return active faculty assignments for a subject in a semester."""
    cursor.execute(
        """
        SELECT fa.assignment_id, fa.faculty_id, f.employee_id, f.designation,
               f.first_name, f.last_name, f.status AS faculty_status,
               fa.section, fa.is_active, fa.assigned_on
        FROM faculty_subject_assignments AS fa
        JOIN faculty AS f ON f.faculty_id = fa.faculty_id
        WHERE fa.subject_id = %s
          AND fa.semester_id = %s
          AND fa.is_active = 1
        ORDER BY fa.faculty_id
        """,
        (subject_id, semester_id),
    )
    return [dict(row) for row in cursor.fetchall()]


def get_enrolment(cursor: MySQLCursor, student_id: int, subject_id: int) -> dict | None:
    """Return the student's active enrolment for a subject, if any."""
    cursor.execute(
        """
        SELECT enrolment_id, student_id, subject_id, semester_id, section, status
        FROM student_enrolments
        WHERE student_id = %s AND subject_id = %s AND status = 'enrolled'
        ORDER BY enrolment_id DESC
        LIMIT 1
        """,
        (student_id, subject_id),
    )
    row = cursor.fetchone()
    return dict(row) if row else None


def find_feedback(cursor: MySQLCursor, student_id: int, subject_id: int, semester_id: int) -> dict | None:
    """Return an existing course-feedback row for the student/subject/semester."""
    cursor.execute(
        """
        SELECT feedback_id, student_id, subject_id, faculty_id, semester_id, category,
               rating, comments, is_anonymous, status
        FROM feedback
        WHERE student_id = %s AND subject_id = %s AND semester_id = %s
          AND category = %s
        ORDER BY feedback_id DESC
        LIMIT 1
        """,
        (student_id, subject_id, semester_id, FEEDBACK_CATEGORY_COURSE),
    )
    row = cursor.fetchone()
    return dict(row) if row else None


def insert_feedback(
    cursor: MySQLCursor,
    *,
    student_id: int,
    subject_id: int,
    faculty_id: int,
    semester_id: int,
    rating: int,
    comments: str,
    is_anonymous: bool,
) -> int:
    """Insert a course feedback submission."""
    cursor.execute(
        """
        INSERT INTO feedback
            (student_id, subject_id, faculty_id, semester_id, category, rating,
             comments, is_anonymous, status, submitted_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'submitted', NOW())
        """,
        (
            student_id,
            subject_id,
            faculty_id,
            semester_id,
            FEEDBACK_CATEGORY_COURSE,
            rating,
            comments,
            int(bool(is_anonymous)),
        ),
    )
    return int(cursor.lastrowid)


# ---------------------------------------------------------------------------
# Feedback cycles (Phase 10)
# ---------------------------------------------------------------------------

def create_cycle(cursor: MySQLCursor, *, data: Mapping[str, Any]) -> int:
    cursor.execute(
        """
        INSERT INTO feedback_cycles
            (title, description, semester_id, academic_period, opens_at, closes_at,
             anonymity_mode, comments_visible_to_faculty, status,
             created_by_user_id, created_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'draft', %s, %s)
        """,
        (
            data["title"],
            data.get("description") or None,
            data["semester_id"],
            data.get("academic_period") or None,
            data["opens_at"],
            data["closes_at"],
            data["anonymity_mode"],
            int(bool(data.get("comments_visible_to_faculty"))),
            data["created_by_user_id"],
            utc_naive_string(),
        ),
    )
    return int(cursor.lastrowid)


def add_cycle_target(
    cursor: MySQLCursor, *, cycle_id: int, subject_id: int,
    faculty_id: int | None, section: str | None
) -> int:
    cursor.execute(
        """
        INSERT INTO feedback_cycle_targets
            (cycle_id, subject_id, faculty_id, section, created_at)
        VALUES (%s, %s, %s, %s, %s)
        """,
        (cycle_id, subject_id, faculty_id, section or None, utc_naive_string()),
    )
    return int(cursor.lastrowid)


def add_cycle_question(
    cursor: MySQLCursor, *, cycle_id: int, question_text: str,
    sort_order: int, is_required: bool
) -> int:
    cursor.execute(
        """
        INSERT INTO feedback_cycle_questions
            (cycle_id, question_text, sort_order, is_required, created_at)
        VALUES (%s, %s, %s, %s, %s)
        """,
        (cycle_id, question_text[:300], sort_order, int(bool(is_required)), utc_naive_string()),
    )
    return int(cursor.lastrowid)


def get_cycle(cursor: MySQLCursor, *, cycle_id: int) -> dict[str, Any] | None:
    cursor.execute(
        """
        SELECT c.*, s.semester_number, s.term_label, ay.year_label
        FROM feedback_cycles c
        JOIN semesters s ON s.semester_id = c.semester_id
        JOIN academic_years ay ON ay.academic_year_id = s.academic_year_id
        WHERE c.cycle_id = %s LIMIT 1
        """,
        (cycle_id,),
    )
    return clean_row(cursor.fetchone())


def list_cycles(cursor: MySQLCursor) -> list[dict[str, Any]]:
    cursor.execute(
        """
        SELECT c.cycle_id, c.title, c.description, c.semester_id, c.academic_period,
               c.opens_at, c.closes_at, c.anonymity_mode,
               c.comments_visible_to_faculty, c.status, c.published_at, c.closed_at,
               s.semester_number, s.term_label, ay.year_label,
               (SELECT COUNT(*) FROM feedback_cycle_questions q
                 WHERE q.cycle_id = c.cycle_id) AS question_count,
               (SELECT COUNT(*) FROM feedback_cycle_targets t
                 WHERE t.cycle_id = c.cycle_id) AS target_count,
               (SELECT COUNT(*) FROM feedback f
                 WHERE f.cycle_id = c.cycle_id AND f.status = 'submitted') AS response_count
        FROM feedback_cycles c
        JOIN semesters s ON s.semester_id = c.semester_id
        JOIN academic_years ay ON ay.academic_year_id = s.academic_year_id
        ORDER BY c.closes_at DESC, c.cycle_id DESC
        LIMIT 200
        """
    )
    return clean_rows(cursor.fetchall() or [])


def cycle_questions(cursor: MySQLCursor, *, cycle_id: int) -> list[dict[str, Any]]:
    cursor.execute(
        """
        SELECT question_id, question_text, sort_order, is_required
        FROM feedback_cycle_questions
        WHERE cycle_id = %s ORDER BY sort_order, question_id
        """,
        (cycle_id,),
    )
    return clean_rows(cursor.fetchall() or [])


def cycle_targets(cursor: MySQLCursor, *, cycle_id: int) -> list[dict[str, Any]]:
    cursor.execute(
        """
        SELECT t.target_id, t.subject_id, t.faculty_id, t.section,
               sub.subject_code, sub.subject_name,
               f.first_name AS faculty_first, f.last_name AS faculty_last
        FROM feedback_cycle_targets t
        JOIN subjects sub ON sub.subject_id = t.subject_id
        LEFT JOIN faculty f ON f.faculty_id = t.faculty_id
        WHERE t.cycle_id = %s
        ORDER BY sub.subject_code, t.section, f.first_name
        """,
        (cycle_id,),
    )
    return clean_rows(cursor.fetchall() or [])


def set_cycle_status(
    cursor: MySQLCursor, *, cycle_id: int, status: str, user_id: int
) -> None:
    column = {"published": "published_by_user_id", "closed": "closed_by_user_id"}.get(status)
    column_ts = {"published": "published_at", "closed": "closed_at"}.get(status)
    if column and column_ts:
        cursor.execute(
            f"""
            UPDATE feedback_cycles
            SET status = %s, {column} = %s, {column_ts} = %s
            WHERE cycle_id = %s
            """,
            (status, user_id, utc_naive_string(), cycle_id),
        )
    else:
        cursor.execute(
            "UPDATE feedback_cycles SET status = %s WHERE cycle_id = %s",
            (status, cycle_id),
        )


def eligible_targets(
    cursor: MySQLCursor, *, student_id: int, cycle_id: int
) -> list[dict[str, Any]]:
    """Return only targets matching the student's real enrolment and assignment."""
    cursor.execute(
        """
        SELECT t.target_id, t.subject_id, t.faculty_id, t.section,
               sub.subject_code, sub.subject_name,
               e.semester_id, e.enrolment_id,
               f.first_name AS faculty_first, f.last_name AS faculty_last,
               (SELECT 1 FROM feedback fb
                 WHERE fb.cycle_id = c.cycle_id
                   AND fb.student_id = e.student_id
                   AND fb.subject_id = t.subject_id
                   AND fb.semester_id = e.semester_id
                   AND COALESCE(fb.faculty_id, 0) = COALESCE(t.faculty_id, 0)
                 LIMIT 1) AS already_submitted
        FROM feedback_cycles c
        JOIN feedback_cycle_targets t ON t.cycle_id = c.cycle_id
        JOIN subjects sub ON sub.subject_id = t.subject_id
        JOIN student_enrolments e
               ON e.student_id = %s
              AND e.subject_id = t.subject_id
              AND e.semester_id = c.semester_id
              -- A completed enrolment is still a real enrolment; a published
              -- cycle for a finished semester must remain answerable.
              AND e.status IN ('enrolled', 'completed')
              AND (t.section IS NULL OR t.section = '' OR t.section = e.section)
        LEFT JOIN faculty f ON f.faculty_id = t.faculty_id
        LEFT JOIN faculty_subject_assignments fa
               ON fa.subject_id = t.subject_id
              AND fa.semester_id = e.semester_id
              AND fa.faculty_id = t.faculty_id
              AND fa.is_active = 1
        WHERE c.cycle_id = %s
          AND c.status = 'published'
          AND c.opens_at <= NOW() AND c.closes_at >= NOW()
          AND (t.faculty_id IS NULL OR fa.assignment_id IS NOT NULL)
        ORDER BY sub.subject_code, t.section, f.first_name
        """,
        (student_id, cycle_id),
    )
    return clean_rows(cursor.fetchall() or [])


def find_submission(
    cursor: MySQLCursor, *, student_id: int, cycle_id: int,
    subject_id: int, semester_id: int, faculty_id: int | None
) -> dict[str, Any] | None:
    cursor.execute(
        """
        SELECT feedback_id FROM feedback
        WHERE cycle_id = %s AND student_id = %s AND subject_id = %s
          AND semester_id = %s AND COALESCE(faculty_id, 0) = COALESCE(%s, 0)
          AND category = %s
        LIMIT 1
        """,
        (cycle_id, student_id, subject_id, semester_id, faculty_id, FEEDBACK_CATEGORY_COURSE),
    )
    return clean_row(cursor.fetchone())


def insert_submission(cursor: MySQLCursor, *, data: Mapping[str, Any]) -> int:
    cursor.execute(
        """
        INSERT INTO feedback
            (cycle_id, student_id, subject_id, faculty_id, semester_id, category,
             rating, comments, is_anonymous, status, submitted_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'submitted', %s)
        """,
        (
            data["cycle_id"], data["student_id"], data["subject_id"],
            data.get("faculty_id"), data["semester_id"], FEEDBACK_CATEGORY_COURSE,
            data["rating"], data.get("comments") or None,
            int(bool(data["is_anonymous"])), utc_naive_string(),
        ),
    )
    return int(cursor.lastrowid)


def insert_response(
    cursor: MySQLCursor, *, feedback_id: int, question_id: int, rating: int
) -> None:
    cursor.execute(
        """
        INSERT INTO feedback_responses (feedback_id, question_id, rating, created_at)
        VALUES (%s, %s, %s, %s)
        """,
        (feedback_id, question_id, rating, utc_naive_string()),
    )


def submission_questions(cursor: MySQLCursor, *, cycle_id: int) -> set[int]:
    cursor.execute(
        "SELECT question_id FROM feedback_cycle_questions WHERE cycle_id = %s",
        (cycle_id,),
    )
    return {int(row["question_id"]) for row in (cursor.fetchall() or [])}


def response_rows(
    cursor: MySQLCursor, *, faculty_id: int | None = None, cycle_id: int | None = None
) -> list[dict[str, Any]]:
    """Return privacy-safe response rows for aggregation.

    Student identifiers are deliberately not selected. Faculty callers are
    additionally filtered to subjects assigned to that faculty member.
    """
    params: list[Any] = []
    where = ["fb.status = 'submitted'", "fb.cycle_id IS NOT NULL"]
    joins = ""
    if faculty_id is not None:
        joins += """
        JOIN faculty_subject_assignments fa
               ON fa.subject_id = fb.subject_id
              AND fa.semester_id = fb.semester_id
              AND fa.faculty_id = %s
              AND fa.is_active = 1
        """
        params.append(faculty_id)
    if cycle_id is not None:
        where.append("fb.cycle_id = %s")
        params.append(cycle_id)
    cursor.execute(
        f"""
        SELECT fb.feedback_id, fb.cycle_id, c.title AS cycle_title,
               c.anonymity_mode, c.comments_visible_to_faculty,
               fb.subject_id, sub.subject_code, sub.subject_name,
               fb.faculty_id, fb.comments, fb.submitted_at,
               q.question_id, q.question_text, r.rating
        FROM feedback fb
        JOIN feedback_cycles c ON c.cycle_id = fb.cycle_id
        JOIN subjects sub ON sub.subject_id = fb.subject_id
        JOIN feedback_responses r ON r.feedback_id = fb.feedback_id
        JOIN feedback_cycle_questions q
               ON q.question_id = r.question_id AND q.cycle_id = fb.cycle_id
        {joins}
        WHERE {' AND '.join(where)}
        ORDER BY fb.cycle_id, fb.subject_id, q.sort_order
        LIMIT 5000
        """,
        tuple(params),
    )
    return clean_rows(cursor.fetchall() or [])


def target_subject_matches_semester(
    cursor: MySQLCursor, *, semester_id: int, subject_id: int
) -> bool:
    """True when a target subject actually belongs to the cycle's semester.

    ``student_enrolments`` joins targets on both semester and subject, so a
    subject from a different course or semester can never produce a form. The
    Admin UI must not be allowed to save such a combination.
    """
    cursor.execute(
        """
        SELECT 1
        FROM subjects sub
        JOIN semesters sem ON sem.semester_id = %s
        WHERE sub.subject_id = %s
          AND sub.course_id = sem.course_id
          AND sub.semester_number = sem.semester_number
        LIMIT 1
        """,
        (semester_id, subject_id),
    )
    return cursor.fetchone() is not None


def cycle_is_open(cursor: MySQLCursor, *, cycle_id: int) -> bool:
    """Use the database clock, the same clock that drives form visibility."""
    cursor.execute(
        """
        SELECT 1 FROM feedback_cycles
        WHERE cycle_id = %s AND status = 'published'
          AND opens_at <= NOW() AND closes_at >= NOW()
        LIMIT 1
        """,
        (cycle_id,),
    )
    return cursor.fetchone() is not None
