"""Read queries for the Attendance module. All user input is parameterized."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any, Mapping

from app.realtime.events import utc_naive_string

VALID_STATUSES = ("present", "absent", "late", "excused")

# An enrolment can legitimately move from "enrolled" to "completed" while its
# attendance sessions and records remain valid historical data. Filtering a
# register by "enrolled" alone hides those real students (and their saved
# marks) from their own faculty. "dropped" and "failed" are never eligible.
ELIGIBLE_ENROLMENT_STATUSES = ("enrolled", "completed")


def _json_value(value: Any) -> Any:
    if isinstance(value, timedelta):
        seconds = int(value.total_seconds())
        return f"{seconds // 3600:02d}:{(seconds % 3600) // 60:02d}:{seconds % 60:02d}"
    if isinstance(value, (date, datetime, time)):
        return value.isoformat()
    return value


def clean_row(row: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Convert MySQL temporal objects into JSON-safe strings."""
    if row is None:
        return None
    return {key: _json_value(value) for key, value in row.items()}


def clean_rows(rows: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [clean_row(row) for row in rows]


def faculty_options(cursor, *, faculty_id: int) -> dict[str, list[dict[str, Any]]]:
    """Return options derived only from this faculty member's active assignments."""
    cursor.execute(
        """
        SELECT a.assignment_id, a.faculty_id, a.subject_id, a.semester_id, a.section,
               sub.subject_code, sub.subject_name,
               sem.semester_number, sem.term_label,
               ay.academic_year_id, ay.year_label
        FROM faculty_subject_assignments a
        JOIN subjects sub ON sub.subject_id = a.subject_id
        JOIN semesters sem ON sem.semester_id = a.semester_id
        JOIN academic_years ay ON ay.academic_year_id = sem.academic_year_id
        WHERE a.is_active = 1 AND a.faculty_id = %s
        ORDER BY ay.year_label, sem.semester_number, sub.subject_code, a.section
        """,
        (faculty_id,),
    )
    rows = cursor.fetchall() or []
    years, semesters, subjects, sections = [], [], [], []
    seen_years: set[int] = set()
    seen_semesters: set[int] = set()
    seen_subjects: set[int] = set()
    seen_sections: set[tuple[int, int, str]] = set()
    for row in rows:
        if row["academic_year_id"] not in seen_years:
            seen_years.add(row["academic_year_id"])
            years.append(
                {"academic_year_id": row["academic_year_id"], "year_label": row["year_label"]}
            )
        if row["semester_id"] not in seen_semesters:
            seen_semesters.add(row["semester_id"])
            semesters.append(
                {
                    "semester_id": row["semester_id"],
                    "semester_number": row["semester_number"],
                    "term_label": row["term_label"],
                    "academic_year_id": row["academic_year_id"],
                    "year_label": row["year_label"],
                }
            )
        if row["subject_id"] not in seen_subjects:
            seen_subjects.add(row["subject_id"])
            subjects.append(
                {
                    "subject_id": row["subject_id"],
                    "subject_code": row["subject_code"],
                    "subject_name": row["subject_name"],
                }
            )
        key = (row["subject_id"], row["semester_id"], row["section"])
        if key not in seen_sections:
            seen_sections.add(key)
            sections.append(
                {
                    "subject_id": row["subject_id"],
                    "semester_id": row["semester_id"],
                    "section": row["section"],
                }
            )
    return {
        "academic_years": years,
        "semesters": semesters,
        "subjects": subjects,
        "sections": sections,
        "assignments": clean_rows(rows),
    }


def semester_window(cursor, *, semester_id: int) -> dict[str, Any] | None:
    cursor.execute(
        """
        SELECT semester_id, start_date, end_date, status
        FROM semesters WHERE semester_id = %s LIMIT 1
        """,
        (semester_id,),
    )
    return clean_row(cursor.fetchone())


def find_assignment(
    cursor, *, faculty_id: int, subject_id: int, semester_id: int, section: str
) -> dict[str, Any] | None:
    cursor.execute(
        """
        SELECT a.assignment_id, a.faculty_id, a.subject_id, a.semester_id, a.section,
               sub.subject_code, sub.subject_name,
               sem.semester_number, sem.term_label,
               ay.year_label
        FROM faculty_subject_assignments a
        JOIN subjects sub ON sub.subject_id = a.subject_id
        JOIN semesters sem ON sem.semester_id = a.semester_id
        JOIN academic_years ay ON ay.academic_year_id = sem.academic_year_id
        WHERE a.faculty_id = %s AND a.subject_id = %s
          AND a.semester_id = %s AND a.section = %s AND a.is_active = 1
        LIMIT 1
        """,
        (faculty_id, subject_id, semester_id, section),
    )
    return clean_row(cursor.fetchone())


def find_session(cursor, *, session_id: int, faculty_id: int) -> dict[str, Any] | None:
    cursor.execute(
        """
        SELECT ses.session_id, ses.assignment_id, ses.session_date, ses.start_time,
               ses.end_time, ses.topic, ses.session_type, ses.status,
               ses.created_by_user_id, ses.submitted_by_user_id, ses.submitted_at,
               a.faculty_id, a.subject_id, a.semester_id, a.section,
               sub.subject_code, sub.subject_name
        FROM attendance_sessions ses
        JOIN faculty_subject_assignments a ON a.assignment_id = ses.assignment_id
        JOIN subjects sub ON sub.subject_id = a.subject_id
        WHERE ses.session_id = %s AND a.faculty_id = %s
        LIMIT 1
        """,
        (session_id, faculty_id),
    )
    return clean_row(cursor.fetchone())


def find_session_admin(cursor, *, session_id: int) -> dict[str, Any] | None:
    cursor.execute(
        """
        SELECT ses.session_id, ses.assignment_id, ses.session_date, ses.start_time,
               ses.end_time, ses.topic, ses.session_type, ses.status,
               ses.submitted_by_user_id, ses.submitted_at,
               a.faculty_id, a.subject_id, a.semester_id, a.section
        FROM attendance_sessions ses
        JOIN faculty_subject_assignments a ON a.assignment_id = ses.assignment_id
        WHERE ses.session_id = %s
        LIMIT 1
        """,
        (session_id,),
    )
    return clean_row(cursor.fetchone())


def roster(
    cursor, *, assignment: Mapping[str, Any], session_id: int | None
) -> list[dict[str, Any]]:
    cursor.execute(
        """
        SELECT e.enrolment_id, e.student_id, e.status AS enrolment_status,
               st.first_name, st.last_name, st.usn,
               ar.attendance_id, ar.status, ar.remarks
        FROM student_enrolments e
        JOIN students st ON st.student_id = e.student_id
        -- Only join marks when a session is selected. Joining every historical
        -- record duplicated students in the class-level roster and displayed
        -- an arbitrary old status; there must be exactly one row per enrolment.
        LEFT JOIN attendance_records ar
               ON %s IS NOT NULL
              AND ar.enrolment_id = e.enrolment_id
              AND ar.session_id = %s
        WHERE e.subject_id = %s AND e.semester_id = %s
          AND e.section = %s
          AND e.status IN ('enrolled', 'completed')
        ORDER BY st.usn, e.enrolment_id
        """,
        (
            session_id,
            session_id,
            assignment["subject_id"],
            assignment["semester_id"],
            assignment["section"],
        ),
    )
    return clean_rows(cursor.fetchall() or [])


def allowed_enrolments(cursor, *, assignment: Mapping[str, Any]) -> dict[int, int]:
    cursor.execute(
        """
        SELECT enrolment_id, student_id
        FROM student_enrolments
        WHERE subject_id = %s AND semester_id = %s AND section = %s
          AND status IN ('enrolled', 'completed')
        """,
        (assignment["subject_id"], assignment["semester_id"], assignment["section"]),
    )
    return {int(row["enrolment_id"]): int(row["student_id"]) for row in (cursor.fetchall() or [])}


def sessions(
    cursor,
    *,
    assignment: Mapping[str, Any] | None = None,
    filters: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    params: list[Any] = []
    where = ["1 = 1"]
    if assignment:
        where.append("ses.assignment_id = %s")
        params.append(assignment["assignment_id"])
    filters = filters or {}
    for field, column in (
        ("semester_id", "a.semester_id"),
        ("subject_id", "a.subject_id"),
        ("faculty_id", "a.faculty_id"),
        ("department_id", "sub.department_id"),
    ):
        if filters.get(field):
            where.append(f"{column} = %s")
            params.append(filters[field])
    if filters.get("section"):
        where.append("a.section = %s")
        params.append(filters["section"])
    if filters.get("session_id"):
        where.append("ses.session_id = %s")
        params.append(filters["session_id"])
    if filters.get("status"):
        where.append("ses.status = %s")
        params.append(filters["status"])
    if filters.get("date_from"):
        where.append("ses.session_date >= %s")
        params.append(filters["date_from"])
    if filters.get("date_to"):
        where.append("ses.session_date <= %s")
        params.append(filters["date_to"])

    cursor.execute(
        f"""
        SELECT ses.session_id, ses.session_date, ses.start_time, ses.end_time,
               ses.topic, ses.session_type, ses.status, ses.submitted_at,
               a.assignment_id, a.faculty_id, a.subject_id, a.semester_id, a.section,
               sub.subject_code, sub.subject_name,
               f.first_name AS faculty_first, f.last_name AS faculty_last,
               d.department_name,
               COUNT(ar.attendance_id) AS total_marked,
               SUM(CASE WHEN ar.status = 'present' THEN 1 ELSE 0 END) AS present_count,
               SUM(CASE WHEN ar.status = 'absent' THEN 1 ELSE 0 END) AS absent_count,
               SUM(CASE WHEN ar.status = 'late' THEN 1 ELSE 0 END) AS late_count,
               SUM(CASE WHEN ar.status = 'excused' THEN 1 ELSE 0 END) AS excused_count
        FROM attendance_sessions ses
        JOIN faculty_subject_assignments a ON a.assignment_id = ses.assignment_id
        JOIN subjects sub ON sub.subject_id = a.subject_id
        JOIN faculty f ON f.faculty_id = a.faculty_id
        JOIN departments d ON d.department_id = sub.department_id
        LEFT JOIN attendance_records ar ON ar.session_id = ses.session_id
        WHERE {' AND '.join(where)}
        GROUP BY ses.session_id
        ORDER BY ses.session_date DESC, ses.start_time DESC
        LIMIT 200
        """,
        tuple(params),
    )
    return clean_rows(cursor.fetchall() or [])


def finalize_session(cursor, *, session_id: int, user_id: int) -> None:
    cursor.execute(
        """
        UPDATE attendance_sessions
        SET status = 'finalized', submitted_by_user_id = %s, submitted_at = %s
        WHERE session_id = %s AND status = 'draft'
        """,
        (user_id, utc_naive_string(), session_id),
    )


def record_counts(cursor, *, session_id: int) -> dict[str, Any]:
    cursor.execute(
        """
        SELECT COUNT(*) AS total_marked,
               SUM(CASE WHEN status = 'present' THEN 1 ELSE 0 END) AS present_count,
               SUM(CASE WHEN status = 'absent' THEN 1 ELSE 0 END) AS absent_count,
               SUM(CASE WHEN status = 'late' THEN 1 ELSE 0 END) AS late_count,
               SUM(CASE WHEN status = 'excused' THEN 1 ELSE 0 END) AS excused_count
        FROM attendance_records WHERE session_id = %s
        """,
        (session_id,),
    )
    return clean_row(cursor.fetchone()) or {}


def student_records(cursor, *, student_id: int) -> list[dict[str, Any]]:
    cursor.execute(
        """
        SELECT ar.attendance_id, ar.status, ar.remarks, ar.marked_at,
               ses.session_id, ses.session_date, ses.start_time,
               ses.status AS session_status,
               sub.subject_id, sub.subject_code, sub.subject_name,
               sem.semester_number
        FROM attendance_records ar
        JOIN student_enrolments e ON e.enrolment_id = ar.enrolment_id
        JOIN attendance_sessions ses ON ses.session_id = ar.session_id
        JOIN faculty_subject_assignments a ON a.assignment_id = ses.assignment_id
        JOIN subjects sub ON sub.subject_id = a.subject_id
        JOIN semesters sem ON sem.semester_id = a.semester_id
        WHERE e.student_id = %s
        ORDER BY ses.session_date DESC, ses.start_time DESC
        LIMIT 1000
        """,
        (student_id,),
    )
    return clean_rows(cursor.fetchall() or [])


def student_sessions(cursor, *, student_id: int) -> list[dict[str, Any]]:
    """Return conducted sessions per enrolled subject for a student.

    A conducted session is an attendance session created for the student's
    active enrolment (subject, semester and section). Missing attendance records
    are reported as ``unmarked`` and are never converted into absences here.
    """
    cursor.execute(
        """
        SELECT sub.subject_id, sub.subject_code, sub.subject_name,
               sem.semester_id, sem.semester_number,
               COUNT(DISTINCT ses.session_id) AS total_conducted
        FROM student_enrolments e
        JOIN subjects sub ON sub.subject_id = e.subject_id
        JOIN semesters sem ON sem.semester_id = e.semester_id
        JOIN faculty_subject_assignments a
               ON a.subject_id = e.subject_id
              AND a.semester_id = e.semester_id
              AND a.section = e.section
              AND a.is_active = 1
        JOIN attendance_sessions ses ON ses.assignment_id = a.assignment_id
        WHERE e.student_id = %s AND e.status IN ('enrolled', 'completed')
        GROUP BY sub.subject_id, sub.subject_code, sub.subject_name,
                 sem.semester_id, sem.semester_number
        ORDER BY sem.semester_number, sub.subject_code
        """,
        (student_id,),
    )
    return clean_rows(cursor.fetchall() or [])


def get_policy(cursor) -> dict[str, Any] | None:
    cursor.execute(
        """
        SELECT policy_key, minimum_percentage, count_late_as_present,
               count_excused_as_present, notes, updated_by_user_id, updated_at
        FROM attendance_policies
        WHERE policy_key = 'default'
        LIMIT 1
        """
    )
    return clean_row(cursor.fetchone())


def set_policy(cursor, *, data: Mapping[str, Any], user_id: int) -> None:
    cursor.execute(
        """
        INSERT INTO attendance_policies
            (policy_key, minimum_percentage, count_late_as_present,
             count_excused_as_present, notes, updated_by_user_id, updated_at)
        VALUES ('default', %s, %s, %s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE
            minimum_percentage = VALUES(minimum_percentage),
            count_late_as_present = VALUES(count_late_as_present),
            count_excused_as_present = VALUES(count_excused_as_present),
            notes = VALUES(notes),
            updated_by_user_id = VALUES(updated_by_user_id),
            updated_at = VALUES(updated_at)
        """,
        (
            data["minimum_percentage"],
            int(bool(data.get("count_late_as_present"))),
            int(bool(data.get("count_excused_as_present"))),
            (data.get("notes") or "")[:255] or None,
            user_id,
            utc_naive_string(),
        ),
    )


def shortage_rows(cursor) -> list[dict[str, Any]]:
    cursor.execute(
        """
        SELECT e.student_id, st.first_name, st.last_name, st.usn,
               s.subject_id, s.subject_code, s.subject_name,
               COUNT(DISTINCT ses.session_id) AS total,
               SUM(CASE WHEN ar.status = 'present' THEN 1 ELSE 0 END) AS present_count,
               SUM(CASE WHEN ar.status = 'absent' THEN 1 ELSE 0 END) AS absent_count,
               SUM(CASE WHEN ar.status = 'late' THEN 1 ELSE 0 END) AS late_count,
               SUM(CASE WHEN ar.status = 'excused' THEN 1 ELSE 0 END) AS excused_count
        FROM student_enrolments e
        JOIN students st ON st.student_id = e.student_id
        JOIN subjects s ON s.subject_id = e.subject_id
        JOIN faculty_subject_assignments a
               ON a.subject_id = e.subject_id
              AND a.semester_id = e.semester_id
              AND a.section = e.section
              AND a.is_active = 1
        JOIN attendance_sessions ses ON ses.assignment_id = a.assignment_id
        LEFT JOIN attendance_records ar
               ON ar.session_id = ses.session_id AND ar.enrolment_id = e.enrolment_id
        WHERE e.status IN ('enrolled', 'completed')
        GROUP BY e.student_id, s.subject_id
        HAVING total > 0
        ORDER BY st.usn, s.subject_code
        LIMIT 1000
        """
    )
    return clean_rows(cursor.fetchall() or [])


def admin_enrolments(cursor, *, filters: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    """Return real enrolment records for Admin inspection (read-only).

    This exists so an administrator can confirm exactly which student,
    subject, section, semester and assignment relationships are present
    instead of guessing why a register is empty. It never creates records.
    """
    filters = filters or {}
    params: list[Any] = []
    where = ["1 = 1"]
    for field, column in (
        ("department_id", "st.department_id"),
        ("semester_id", "e.semester_id"),
        ("subject_id", "e.subject_id"),
        ("student_id", "e.student_id"),
        ("faculty_id", "a.faculty_id"),
    ):
        if filters.get(field):
            where.append(f"{column} = %s")
            params.append(filters[field])
    if filters.get("section"):
        where.append("e.section = %s")
        params.append(filters["section"])
    if filters.get("status"):
        where.append("e.status = %s")
        params.append(filters["status"])

    cursor.execute(
        f"""
        SELECT e.enrolment_id, e.student_id, st.usn, st.first_name, st.last_name,
               e.subject_id, sub.subject_code, sub.subject_name,
               e.semester_id, sem.semester_number, sem.term_label,
               e.section, e.enrolment_date, e.status,
               a.faculty_id, f.first_name AS faculty_first, f.last_name AS faculty_last,
               (SELECT COUNT(*) FROM attendance_records ar
                 WHERE ar.enrolment_id = e.enrolment_id) AS attendance_records
        FROM student_enrolments e
        JOIN students st ON st.student_id = e.student_id
        JOIN subjects sub ON sub.subject_id = e.subject_id
        JOIN semesters sem ON sem.semester_id = e.semester_id
        LEFT JOIN faculty_subject_assignments a
               ON a.subject_id = e.subject_id
              AND a.semester_id = e.semester_id
              AND a.section = e.section
              AND a.is_active = 1
        LEFT JOIN faculty f ON f.faculty_id = a.faculty_id
        WHERE {' AND '.join(where)}
        ORDER BY sem.semester_number, sub.subject_code, e.section, st.usn
        LIMIT 1000
        """,
        tuple(params),
    )
    return clean_rows(cursor.fetchall() or [])


def corrections(cursor, *, filters: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    filters = filters or {}
    params: list[Any] = []
    where = ["1 = 1"]
    if filters.get("date_from"):
        where.append("c.corrected_at >= %s")
        params.append(filters["date_from"])
    if filters.get("date_to"):
        where.append("c.corrected_at <= %s")
        params.append(filters["date_to"])
    if filters.get("subject_id"):
        where.append("a.subject_id = %s")
        params.append(filters["subject_id"])
    if filters.get("semester_id"):
        where.append("a.semester_id = %s")
        params.append(filters["semester_id"])
    if filters.get("faculty_id"):
        where.append("a.faculty_id = %s")
        params.append(filters["faculty_id"])
    if filters.get("section"):
        where.append("a.section = %s")
        params.append(filters["section"])
    cursor.execute(
        f"""
        SELECT c.correction_id, c.session_id, c.enrolment_id, c.previous_status,
               c.new_status, c.reason, c.corrected_at,
               st.first_name, st.last_name, st.usn,
               sub.subject_code, sub.subject_name,
               u.login_identifier AS corrected_by_login
        FROM attendance_corrections c
        JOIN attendance_sessions ses ON ses.session_id = c.session_id
        JOIN faculty_subject_assignments a ON a.assignment_id = ses.assignment_id
        JOIN subjects sub ON sub.subject_id = a.subject_id
        JOIN student_enrolments e ON e.enrolment_id = c.enrolment_id
        JOIN students st ON st.student_id = e.student_id
        LEFT JOIN users u ON u.user_id = c.corrected_by_user_id
        WHERE {' AND '.join(where)}
        ORDER BY c.corrected_at DESC
        LIMIT 300
        """,
        tuple(params),
    )
    return clean_rows(cursor.fetchall() or [])


def correction_request(cursor, *, request_id: int) -> dict[str, Any] | None:
    cursor.execute(
        """
        SELECT cr.request_id, cr.attendance_id, cr.session_id, cr.enrolment_id,
               cr.requested_status, cr.reason, cr.status, cr.decision_note,
               cr.created_at, cr.decided_at,
               ar.status AS current_status, ar.remarks AS current_remarks,
               ses.session_date, ses.start_time,
               a.faculty_id, a.subject_id, a.semester_id, a.section,
               sub.subject_code, sub.subject_name,
               st.first_name, st.last_name, st.usn,
               e.student_id
        FROM attendance_correction_requests cr
        JOIN attendance_records ar ON ar.attendance_id = cr.attendance_id
        JOIN attendance_sessions ses ON ses.session_id = cr.session_id
        JOIN faculty_subject_assignments a ON a.assignment_id = ses.assignment_id
        JOIN subjects sub ON sub.subject_id = a.subject_id
        JOIN student_enrolments e ON e.enrolment_id = cr.enrolment_id
        JOIN students st ON st.student_id = e.student_id
        WHERE cr.request_id = %s
        LIMIT 1
        """,
        (request_id,),
    )
    return clean_row(cursor.fetchone())


def attendance_record_details(cursor, *, attendance_id: int) -> dict[str, Any] | None:
    cursor.execute(
        """
        SELECT ar.attendance_id, ar.session_id, ar.enrolment_id, ar.status, ar.remarks,
               ses.status AS session_status,
               a.faculty_id, a.subject_id, a.semester_id, a.section,
               e.student_id
        FROM attendance_records ar
        JOIN attendance_sessions ses ON ses.session_id = ar.session_id
        JOIN faculty_subject_assignments a ON a.assignment_id = ses.assignment_id
        JOIN student_enrolments e ON e.enrolment_id = ar.enrolment_id
        WHERE ar.attendance_id = %s LIMIT 1
        """,
        (attendance_id,),
    )
    return clean_row(cursor.fetchone())


def pending_request_exists(cursor, *, attendance_id: int) -> bool:
    cursor.execute(
        """
        SELECT 1 FROM attendance_correction_requests
        WHERE attendance_id = %s AND status = 'pending' LIMIT 1
        """,
        (attendance_id,),
    )
    return cursor.fetchone() is not None


def correction_requests(
    cursor, *, filters: Mapping[str, Any] | None = None
) -> list[dict[str, Any]]:
    filters = filters or {}
    params: list[Any] = []
    where = ["1 = 1"]
    if filters.get("status"):
        where.append("cr.status = %s")
        params.append(filters["status"])
    if filters.get("subject_id"):
        where.append("a.subject_id = %s")
        params.append(filters["subject_id"])
    if filters.get("semester_id"):
        where.append("a.semester_id = %s")
        params.append(filters["semester_id"])
    if filters.get("faculty_id"):
        where.append("a.faculty_id = %s")
        params.append(filters["faculty_id"])
    if filters.get("section"):
        where.append("a.section = %s")
        params.append(filters["section"])
    if filters.get("date_from"):
        where.append("cr.created_at >= %s")
        params.append(filters["date_from"])
    if filters.get("date_to"):
        where.append("cr.created_at <= %s")
        params.append(filters["date_to"])
    if filters.get("student_id"):
        where.append("e.student_id = %s")
        params.append(filters["student_id"])
    cursor.execute(
        f"""
        SELECT cr.request_id, cr.attendance_id, cr.session_id, cr.requested_status,
               cr.reason, cr.status, cr.decision_note, cr.created_at, cr.decided_at,
               ar.status AS current_status,
               ses.session_date,
               a.subject_id, a.semester_id, a.section,
               sub.subject_code, sub.subject_name,
               st.first_name, st.last_name, st.usn
        FROM attendance_correction_requests cr
        JOIN attendance_records ar ON ar.attendance_id = cr.attendance_id
        JOIN attendance_sessions ses ON ses.session_id = cr.session_id
        JOIN faculty_subject_assignments a ON a.assignment_id = ses.assignment_id
        JOIN subjects sub ON sub.subject_id = a.subject_id
        JOIN student_enrolments e ON e.enrolment_id = cr.enrolment_id
        JOIN students st ON st.student_id = e.student_id
        WHERE {' AND '.join(where)}
        ORDER BY cr.created_at DESC
        LIMIT 300
        """,
        tuple(params),
    )
    return clean_rows(cursor.fetchall() or [])


def insert_correction_request(
    cursor, *, data: Mapping[str, Any]
) -> int:
    cursor.execute(
        """
        INSERT INTO attendance_correction_requests
            (attendance_id, session_id, enrolment_id, requested_by_user_id,
             requested_status, reason, status, created_at)
        VALUES (%s, %s, %s, %s, %s, %s, 'pending', %s)
        """,
        (
            data["attendance_id"],
            data["session_id"],
            data["enrolment_id"],
            data["requested_by_user_id"],
            data["requested_status"],
            data["reason"][:255],
            utc_naive_string(),
        ),
    )
    return int(cursor.lastrowid)


def decide_correction_request(cursor, *, request_id: int, data: Mapping[str, Any]) -> None:
    cursor.execute(
        """
        UPDATE attendance_correction_requests
        SET status = %s, decided_by_user_id = %s, decision_note = %s, decided_at = %s
        WHERE request_id = %s AND status = 'pending'
        """,
        (
            data["status"],
            data["decided_by_user_id"],
            (data.get("decision_note") or "")[:255] or None,
            utc_naive_string(),
            request_id,
        ),
    )


def admin_filter_options(cursor) -> dict[str, list[dict[str, Any]]]:
    cursor.execute(
        """
        SELECT department_id, department_name, department_code
        FROM departments ORDER BY department_name
        """
    )
    departments = cursor.fetchall() or []
    cursor.execute(
        """
        SELECT s.semester_id, s.course_id, s.semester_number, s.term_label, ay.year_label
        FROM semesters s JOIN academic_years ay ON ay.academic_year_id = s.academic_year_id
        ORDER BY ay.year_label, s.semester_number
        """
    )
    semesters = cursor.fetchall() or []
    cursor.execute(
        """SELECT subject_id, course_id, semester_number, subject_code, subject_name
           FROM subjects ORDER BY subject_code"""
    )
    subjects = cursor.fetchall() or []
    cursor.execute(
        """
        SELECT f.faculty_id, f.first_name, f.last_name, f.employee_id
        FROM faculty f ORDER BY f.first_name, f.last_name
        """
    )
    faculty = cursor.fetchall() or []
    cursor.execute(
        "SELECT DISTINCT section FROM faculty_subject_assignments ORDER BY section"
    )
    sections = cursor.fetchall() or []
    return {
        "departments": clean_rows(departments),
        "semesters": clean_rows(semesters),
        "subjects": clean_rows(subjects),
        "faculty": clean_rows(faculty),
        "sections": clean_rows(sections),
    }
