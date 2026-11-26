"""Data access for Examination and Results. Every statement is parameterized.

The four examination tables, enrolments and assignments are pre-existing. This
module only adds the new `grade_bands` and `exam_publications` tables from
migration 003; it never alters the original schema.
"""

from __future__ import annotations

from mysql.connector.cursor import MySQLCursor

_EXAM_SQL = """
SELECT DISTINCT
    x.exam_id,
    x.subject_id,
    x.semester_id,
    x.exam_name,
    x.exam_date,
    x.max_marks,
    x.passing_marks,
    s.subject_code,
    s.subject_name,
    m.semester_number,
    m.term_label,
    c.course_id,
    c.course_code,
    c.course_name,
    pub.publication_id,
    COALESCE(pub.is_published, 0) AS is_published,
    pub.published_at,
    pub.unpublished_at
FROM semester_exams AS x
JOIN subjects AS s ON s.subject_id = x.subject_id
JOIN semesters AS m ON m.semester_id = x.semester_id
JOIN courses AS c ON c.course_id = m.course_id
LEFT JOIN exam_publications AS pub ON pub.exam_id = x.exam_id
"""

_STUDENT_RESULT_SQL = """
SELECT DISTINCT
    x.exam_id,
    x.exam_name,
    x.exam_date,
    x.max_marks,
    x.passing_marks,
    s.subject_id,
    s.subject_code,
    s.subject_name,
    m.semester_id,
    m.semester_number,
    sm.marks_obtained,
    sm.grade,
    sm.grade_point,
    sm.result_status,
    sm.published_at
FROM semester_marks AS sm
JOIN semester_exams AS x ON x.exam_id = sm.exam_id
JOIN exam_publications AS pub
    ON pub.exam_id = x.exam_id AND pub.is_published = 1
JOIN subjects AS s ON s.subject_id = x.subject_id
JOIN semesters AS m ON m.semester_id = x.semester_id
JOIN student_enrolments AS e ON e.enrolment_id = sm.enrolment_id
WHERE e.student_id = %s
"""


# ---------------------------------------------------------------------------
# Grading configuration
# ---------------------------------------------------------------------------


def list_grade_bands(cursor: MySQLCursor) -> list[dict]:
    """Return all grade bands ordered by percentage range."""
    cursor.execute(
        """SELECT band_id, min_percentage, max_percentage, grade_label,
                  grade_point, is_pass, sort_order, created_at, updated_at
           FROM grade_bands
           ORDER BY min_percentage, max_percentage, grade_label"""
    )
    return [dict(row) for row in cursor.fetchall()]


def get_grade_band(cursor: MySQLCursor, band_id: int) -> dict | None:
    """Return one grade band by id, or ``None``."""
    cursor.execute(
        """SELECT band_id, min_percentage, max_percentage, grade_label,
                  grade_point, is_pass, sort_order
           FROM grade_bands WHERE band_id = %s LIMIT 1""",
        (band_id,),
    )
    row = cursor.fetchone()
    return dict(row) if row else None


def get_grade_band_by_label(cursor: MySQLCursor, label: str) -> dict | None:
    """Return a grade band by its unique label, or ``None``."""
    cursor.execute(
        """SELECT band_id, min_percentage, max_percentage, grade_label,
                  grade_point, is_pass, sort_order
           FROM grade_bands WHERE grade_label = %s LIMIT 1""",
        (label,),
    )
    row = cursor.fetchone()
    return dict(row) if row else None


def insert_grade_band(
    cursor: MySQLCursor,
    *,
    min_percentage,
    max_percentage,
    grade_label,
    grade_point,
    is_pass,
    sort_order,
) -> int:
    """Insert a grade band and return its id."""
    cursor.execute(
        """INSERT INTO grade_bands
               (min_percentage, max_percentage, grade_label,
                grade_point, is_pass, sort_order)
           VALUES (%s, %s, %s, %s, %s, %s)""",
        (min_percentage, max_percentage, grade_label, grade_point, is_pass, sort_order),
    )
    return int(cursor.lastrowid)


def update_grade_band(
    cursor: MySQLCursor,
    band_id: int,
    *,
    min_percentage,
    max_percentage,
    grade_label,
    grade_point,
    is_pass,
    sort_order,
) -> None:
    """Update every configurable column of a grade band."""
    cursor.execute(
        """UPDATE grade_bands SET
               min_percentage = %s,
               max_percentage = %s,
               grade_label = %s,
               grade_point = %s,
               is_pass = %s,
               sort_order = %s
           WHERE band_id = %s""",
        (
            min_percentage,
            max_percentage,
            grade_label,
            grade_point,
            is_pass,
            sort_order,
            band_id,
        ),
    )


def delete_grade_band(cursor: MySQLCursor, band_id: int) -> None:
    """Delete one admin-managed grade band."""
    cursor.execute("DELETE FROM grade_bands WHERE band_id = %s", (band_id,))


def grade_label_in_use(cursor: MySQLCursor, label: str) -> bool:
    """Return True when a stored result already uses this grade label."""
    cursor.execute(
        "SELECT COUNT(*) AS found FROM semester_marks WHERE grade = %s", (label,)
    )
    row = cursor.fetchone()
    return bool(row and int(row["found"]) > 0)


# ---------------------------------------------------------------------------
# Exams
# ---------------------------------------------------------------------------


def list_exams(cursor: MySQLCursor, filters: dict) -> list[dict]:
    """Return exams, optionally filtered and role-scoped."""
    sql = _EXAM_SQL
    params: list = []
    where: list[str] = []

    role = filters.get("role")
    if role == "faculty":
        sql += (
            " JOIN faculty_subject_assignments AS a"
            " ON a.subject_id = x.subject_id AND a.semester_id = x.semester_id"
            " AND a.faculty_id = %s AND a.is_active = 1"
        )
        params.append(filters["faculty_id"])
    elif role == "student":
        sql += (
            " JOIN student_enrolments AS e"
            " ON e.subject_id = x.subject_id AND e.semester_id = x.semester_id"
            " AND e.student_id = %s AND e.status = 'enrolled'"
        )
        params.append(filters["student_id"])
    elif role != "admin":
        return []

    if filters.get("subject_id"):
        where.append("x.subject_id = %s")
        params.append(filters["subject_id"])
    if filters.get("semester_id"):
        where.append("x.semester_id = %s")
        params.append(filters["semester_id"])
    if filters.get("course_id"):
        where.append("c.course_id = %s")
        params.append(filters["course_id"])
    if filters.get("published") in {"1", 1, "0", 0}:
        where.append("COALESCE(pub.is_published, 0) = %s")
        params.append(1 if str(filters["published"]) == "1" else 0)

    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY m.semester_number, s.subject_code, x.exam_name"
    cursor.execute(sql, tuple(params))
    return [dict(row) for row in cursor.fetchall()]


def get_exam(cursor: MySQLCursor, exam_id: int) -> dict | None:
    """Return one exam with its academic context, or ``None``."""
    cursor.execute(_EXAM_SQL + " WHERE x.exam_id = %s LIMIT 1", (exam_id,))
    row = cursor.fetchone()
    return dict(row) if row else None


def subject_semester_exists(
    cursor: MySQLCursor, subject_id: int, semester_id: int
) -> bool:
    """Return True when the subject belongs to the semester's course."""
    cursor.execute(
        """SELECT COUNT(*) AS found
           FROM subjects AS s
           JOIN semesters AS m ON m.course_id = s.course_id
           WHERE s.subject_id = %s AND m.semester_id = %s
             AND s.semester_number = m.semester_number""",
        (subject_id, semester_id),
    )
    row = cursor.fetchone()
    return bool(row and int(row["found"]) > 0)


def exam_name_exists(
    cursor: MySQLCursor, subject_id: int, semester_id: int, exam_name: str,
    *, exclude_exam_id: int | None = None,
) -> bool:
    """Return True when this subject/semester already has the exam name."""
    sql = (
        "SELECT COUNT(*) AS found FROM semester_exams "
        "WHERE subject_id = %s AND semester_id = %s AND exam_name = %s"
    )
    params: list = [subject_id, semester_id, exam_name]
    if exclude_exam_id:
        sql += " AND exam_id <> %s"
        params.append(exclude_exam_id)
    cursor.execute(sql, tuple(params))
    row = cursor.fetchone()
    return bool(row and int(row["found"]) > 0)


def insert_exam(
    cursor: MySQLCursor,
    *,
    subject_id: int,
    semester_id: int,
    exam_name: str,
    exam_date,
    max_marks,
    passing_marks,
) -> int:
    """Insert a semester exam and return its id."""
    cursor.execute(
        """INSERT INTO semester_exams
               (subject_id, semester_id, exam_name, exam_date, max_marks, passing_marks)
           VALUES (%s, %s, %s, %s, %s, %s)""",
        (subject_id, semester_id, exam_name, exam_date, max_marks, passing_marks),
    )
    return int(cursor.lastrowid)


def update_exam(
    cursor: MySQLCursor,
    exam_id: int,
    *,
    exam_name: str,
    exam_date,
    max_marks,
    passing_marks,
) -> None:
    """Update the editable columns of a semester exam."""
    cursor.execute(
        """UPDATE semester_exams SET
               exam_name = %s, exam_date = %s, max_marks = %s, passing_marks = %s
           WHERE exam_id = %s""",
        (exam_name, exam_date, max_marks, passing_marks, exam_id),
    )


def assigned_faculty_ids(
    cursor: MySQLCursor, subject_id: int, semester_id: int
) -> list[int]:
    """Return faculty ids actively assigned to this subject/semester."""
    cursor.execute(
        """SELECT DISTINCT faculty_id FROM faculty_subject_assignments
           WHERE subject_id = %s AND semester_id = %s AND is_active = 1
           ORDER BY faculty_id""",
        (subject_id, semester_id),
    )
    return [int(row["faculty_id"]) for row in cursor.fetchall()]


def max_recorded_mark(cursor: MySQLCursor, exam_id: int):
    """Return the highest recorded mark for an exam, or ``None``."""
    cursor.execute(
        "SELECT MAX(marks_obtained) AS highest FROM semester_marks WHERE exam_id = %s",
        (exam_id,),
    )
    row = cursor.fetchone()
    return row["highest"] if row and row["highest"] is not None else None


def exam_has_marks(cursor: MySQLCursor, exam_id: int) -> bool:
    """Return True when marks have already been recorded for this exam."""
    cursor.execute(
        "SELECT COUNT(*) AS found FROM semester_marks WHERE exam_id = %s", (exam_id,)
    )
    row = cursor.fetchone()
    return bool(row and int(row["found"]) > 0)


# ---------------------------------------------------------------------------
# Internal assessments
# ---------------------------------------------------------------------------


def list_internal_assessments(
    cursor: MySQLCursor, subject_id: int, semester_id: int
) -> list[dict]:
    """Return internal assessments configured for a subject/semester."""
    cursor.execute(
        """SELECT assessment_id, subject_id, semester_id, assessment_name,
                  max_marks, weightage_percent, assessment_date
           FROM internal_assessments
           WHERE subject_id = %s AND semester_id = %s
           ORDER BY assessment_name""",
        (subject_id, semester_id),
    )
    return [dict(row) for row in cursor.fetchall()]


def get_internal_assessment(cursor: MySQLCursor, assessment_id: int) -> dict | None:
    """Return one internal assessment with its subject/semester context."""
    cursor.execute(
        """SELECT assessment_id, subject_id, semester_id, assessment_name,
                  max_marks, weightage_percent, assessment_date
           FROM internal_assessments WHERE assessment_id = %s LIMIT 1""",
        (assessment_id,),
    )
    row = cursor.fetchone()
    return dict(row) if row else None


def internal_assessment_exists(
    cursor: MySQLCursor, subject_id: int, semester_id: int, name: str
) -> bool:
    """Return True when this assessment name already exists."""
    cursor.execute(
        """SELECT COUNT(*) AS found FROM internal_assessments
           WHERE subject_id = %s AND semester_id = %s AND assessment_name = %s""",
        (subject_id, semester_id, name),
    )
    row = cursor.fetchone()
    return bool(row and int(row["found"]) > 0)


def insert_internal_assessment(
    cursor: MySQLCursor,
    *,
    subject_id: int,
    semester_id: int,
    assessment_name: str,
    max_marks,
    weightage_percent,
    assessment_date,
) -> int:
    """Insert an internal assessment and return its id."""
    cursor.execute(
        """INSERT INTO internal_assessments
               (subject_id, semester_id, assessment_name, max_marks,
                weightage_percent, assessment_date)
           VALUES (%s, %s, %s, %s, %s, %s)""",
        (
            subject_id,
            semester_id,
            assessment_name,
            max_marks,
            weightage_percent,
            assessment_date,
        ),
    )
    return int(cursor.lastrowid)


def remove_internal_assessment(cursor: MySQLCursor, assessment_id: int) -> None:
    """Delete an admin-managed internal assessment."""
    cursor.execute(
        "DELETE FROM internal_assessments WHERE assessment_id = %s", (assessment_id,)
    )


def internal_assessment_has_marks(cursor: MySQLCursor, assessment_id: int) -> bool:
    """Return True when marks exist for this assessment."""
    cursor.execute(
        "SELECT COUNT(*) AS found FROM internal_marks WHERE assessment_id = %s",
        (assessment_id,),
    )
    row = cursor.fetchone()
    return bool(row and int(row["found"]) > 0)


# ---------------------------------------------------------------------------
# Mark entry
# ---------------------------------------------------------------------------


def faculty_sections(
    cursor: MySQLCursor, faculty_id: int, subject_id: int, semester_id: int
) -> list[str]:
    """Return sections this faculty member is actively assigned to."""
    cursor.execute(
        """SELECT section FROM faculty_subject_assignments
           WHERE faculty_id = %s AND subject_id = %s AND semester_id = %s
             AND is_active = 1
           ORDER BY section""",
        (faculty_id, subject_id, semester_id),
    )
    return [str(row["section"]) for row in cursor.fetchall()]


def roster(
    cursor: MySQLCursor,
    *,
    subject_id: int,
    semester_id: int,
    sections: list[str] | None,
) -> list[dict]:
    """Return enrolled students, optionally restricted to faculty sections."""
    sql = """
        SELECT DISTINCT
            e.enrolment_id, e.section, e.status AS enrolment_status,
            st.student_id, st.usn, st.first_name, st.last_name,
            d.department_code
        FROM student_enrolments AS e
        JOIN students AS st ON st.student_id = e.student_id
        JOIN departments AS d ON d.department_id = st.department_id
        WHERE e.subject_id = %s AND e.semester_id = %s AND e.status = 'enrolled'
    """
    params: list = [subject_id, semester_id]
    if sections:
        placeholders = ", ".join(["%s"] * len(sections))
        sql += f" AND e.section IN ({placeholders})"
        params.extend(sections)
    sql += " ORDER BY e.section, st.usn"
    cursor.execute(sql, tuple(params))
    rows: list[dict] = []
    for row in cursor.fetchall():
        item = dict(row)
        item.pop("usn", None)
        rows.append(item)
    return rows


def semester_mark_map(cursor: MySQLCursor, exam_id: int) -> dict[int, dict]:
    """Return existing semester marks keyed by enrolment id."""
    cursor.execute(
        """SELECT semester_mark_id, exam_id, enrolment_id, marks_obtained,
                  grade, grade_point, result_status, published_at
           FROM semester_marks WHERE exam_id = %s""",
        (exam_id,),
    )
    return {int(row["enrolment_id"]): dict(row) for row in cursor.fetchall()}


def internal_mark_map(cursor: MySQLCursor, assessment_id: int) -> dict[int, dict]:
    """Return existing internal marks keyed by enrolment id."""
    cursor.execute(
        """SELECT internal_mark_id, assessment_id, enrolment_id, marks_obtained, remarks
           FROM internal_marks WHERE assessment_id = %s""",
        (assessment_id,),
    )
    return {int(row["enrolment_id"]): dict(row) for row in cursor.fetchall()}


def enrolment_allowed(
    cursor: MySQLCursor,
    enrolment_id: int,
    *,
    subject_id: int,
    semester_id: int,
    sections: list[str] | None,
) -> bool:
    """Return True when an enrolment belongs to the scoped subject/semester."""
    sql = (
        "SELECT COUNT(*) AS found FROM student_enrolments "
        "WHERE enrolment_id = %s AND subject_id = %s AND semester_id = %s "
        "AND status = 'enrolled'"
    )
    params: list = [enrolment_id, subject_id, semester_id]
    if sections:
        placeholders = ", ".join(["%s"] * len(sections))
        sql += f" AND section IN ({placeholders})"
        params.extend(sections)
    cursor.execute(sql, tuple(params))
    row = cursor.fetchone()
    return bool(row and int(row["found"]) > 0)


def save_semester_mark(
    cursor: MySQLCursor,
    *,
    exam_id: int,
    enrolment_id: int,
    marks_obtained,
    grade,
    grade_point,
    result_status: str,
    published_at,
    user_id: int,
) -> int:
    """Insert or update one semester mark with parameterized SQL."""
    cursor.execute(
        """SELECT semester_mark_id FROM semester_marks
           WHERE exam_id = %s AND enrolment_id = %s LIMIT 1""",
        (exam_id, enrolment_id),
    )
    existing = cursor.fetchone()
    if existing:
        mark_id = int(existing["semester_mark_id"])
        cursor.execute(
            """UPDATE semester_marks SET
                   marks_obtained = %s, grade = %s, grade_point = %s,
                   result_status = %s, published_at = %s, entered_by_user_id = %s
               WHERE semester_mark_id = %s""",
            (
                marks_obtained, grade, grade_point, result_status,
                published_at, user_id, mark_id,
            ),
        )
        return mark_id
    cursor.execute(
        """INSERT INTO semester_marks
               (exam_id, enrolment_id, marks_obtained, grade, grade_point,
                result_status, published_at, entered_by_user_id)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
        (
            exam_id, enrolment_id, marks_obtained, grade, grade_point,
            result_status, published_at, user_id,
        ),
    )
    return int(cursor.lastrowid)


def save_internal_mark(
    cursor: MySQLCursor,
    *,
    assessment_id: int,
    enrolment_id: int,
    marks_obtained,
    remarks,
    user_id: int,
) -> int:
    """Insert or update one internal mark with parameterized SQL."""
    cursor.execute(
        """SELECT internal_mark_id FROM internal_marks
           WHERE assessment_id = %s AND enrolment_id = %s LIMIT 1""",
        (assessment_id, enrolment_id),
    )
    existing = cursor.fetchone()
    if existing:
        mark_id = int(existing["internal_mark_id"])
        cursor.execute(
            """UPDATE internal_marks SET
                   marks_obtained = %s, remarks = %s, entered_by_user_id = %s
               WHERE internal_mark_id = %s""",
            (marks_obtained, remarks, user_id, mark_id),
        )
        return mark_id
    cursor.execute(
        """INSERT INTO internal_marks
               (assessment_id, enrolment_id, marks_obtained, remarks, entered_by_user_id)
           VALUES (%s, %s, %s, %s, %s)""",
        (assessment_id, enrolment_id, marks_obtained, remarks, user_id),
    )
    return int(cursor.lastrowid)


def marks_for_exam(cursor: MySQLCursor, exam_id: int) -> list[dict]:
    """Return every semester mark for an exam with its student id."""
    cursor.execute(
        """SELECT sm.semester_mark_id, sm.enrolment_id, sm.marks_obtained,
                  sm.grade, sm.grade_point, sm.result_status, sm.published_at,
                  e.student_id
           FROM semester_marks AS sm
           JOIN student_enrolments AS e ON e.enrolment_id = sm.enrolment_id
           WHERE sm.exam_id = %s
           ORDER BY e.student_id""",
        (exam_id,),
    )
    return [dict(row) for row in cursor.fetchall()]


# ---------------------------------------------------------------------------
# Publication
# ---------------------------------------------------------------------------


def get_publication(cursor: MySQLCursor, exam_id: int) -> dict | None:
    """Return the publication row for an exam, or ``None``."""
    cursor.execute(
        """SELECT publication_id, exam_id, semester_id, subject_id, is_published,
                  published_at, published_by_user_id, unpublished_at
           FROM exam_publications WHERE exam_id = %s LIMIT 1""",
        (exam_id,),
    )
    row = cursor.fetchone()
    return dict(row) if row else None


def ensure_publication(
    cursor: MySQLCursor, *, exam_id: int, semester_id: int, subject_id: int
) -> dict:
    """Create the publication row if absent and return it (idempotent)."""
    existing = get_publication(cursor, exam_id)
    if existing:
        return existing
    cursor.execute(
        """INSERT INTO exam_publications
               (exam_id, semester_id, subject_id, is_published)
           VALUES (%s, %s, %s, 0)""",
        (exam_id, semester_id, subject_id),
    )
    return {
        "publication_id": int(cursor.lastrowid),
        "exam_id": exam_id,
        "semester_id": semester_id,
        "subject_id": subject_id,
        "is_published": 0,
        "published_at": None,
        "published_by_user_id": None,
        "unpublished_at": None,
    }


def set_publication_state(
    cursor: MySQLCursor,
    *,
    exam_id: int,
    is_published: bool,
    published_at,
    user_id: int,
) -> None:
    """Record the admin's publish/unpublish decision."""
    now = published_at if is_published else None
    cursor.execute(
        """UPDATE exam_publications SET
               is_published = %s,
               published_at = %s,
               published_by_user_id = %s,
               unpublished_at = CASE WHEN %s = 0 THEN CURRENT_TIMESTAMP ELSE NULL END
           WHERE exam_id = %s""",
        (1 if is_published else 0, now, user_id, 1 if is_published else 0, exam_id),
    )
    cursor.execute(
        "UPDATE semester_marks SET published_at = %s WHERE exam_id = %s",
        (now, exam_id),
    )


def set_mark_grade(
    cursor: MySQLCursor,
    semester_mark_id: int,
    *,
    grade,
    grade_point,
    result_status: str,
) -> None:
    """Store a recomputed grade for one semester mark."""
    cursor.execute(
        """UPDATE semester_marks SET
               grade = %s, grade_point = %s, result_status = %s
           WHERE semester_mark_id = %s""",
        (grade, grade_point, result_status, semester_mark_id),
    )


def student_results(cursor: MySQLCursor, student_id: int) -> list[dict]:
    """Return only published results belonging to one student."""
    cursor.execute(_STUDENT_RESULT_SQL, (student_id,))
    return [dict(row) for row in cursor.fetchall()]


def published_student_ids(cursor: MySQLCursor, exam_id: int) -> list[int]:
    """Return student ids with a mark in an exam, for private notification."""
    cursor.execute(
        """SELECT DISTINCT e.student_id
           FROM semester_marks AS sm
           JOIN student_enrolments AS e ON e.enrolment_id = sm.enrolment_id
           WHERE sm.exam_id = %s""",
        (exam_id,),
    )
    return [int(row["student_id"]) for row in cursor.fetchall()]
