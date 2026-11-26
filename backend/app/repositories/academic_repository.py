"""Data access for courses and subjects. Every statement is parameterized."""

from __future__ import annotations

from mysql.connector.cursor import MySQLCursor

_COURSE_SQL = """
SELECT DISTINCT
    c.course_id,
    c.department_id,
    c.course_code,
    c.course_name,
    c.level,
    c.duration_semesters,
    c.total_credits,
    c.status,
    c.created_at,
    c.updated_at,
    d.department_code,
    d.department_name
FROM courses AS c
JOIN departments AS d ON d.department_id = c.department_id
"""

_SUBJECT_SQL = """
SELECT DISTINCT
    s.subject_id,
    s.course_id,
    s.department_id,
    s.semester_number,
    s.subject_code,
    s.subject_name,
    s.subject_type,
    s.credits,
    s.status,
    s.created_at,
    s.updated_at,
    c.course_code,
    c.course_name,
    d.department_code,
    d.department_name
FROM subjects AS s
JOIN courses AS c ON c.course_id = s.course_id
JOIN departments AS d ON d.department_id = s.department_id
"""


def list_departments(cursor: MySQLCursor) -> list[dict]:
    """Return active departments for dropdowns."""
    cursor.execute(
        "SELECT department_id, department_code, department_name "
        "FROM departments WHERE status = 'active' ORDER BY department_code"
    )
    return [dict(row) for row in cursor.fetchall()]


def list_active_courses(cursor: MySQLCursor) -> list[dict]:
    """Return active courses for subject dropdowns."""
    cursor.execute(
        "SELECT course_id, course_code, course_name, department_id "
        "FROM courses WHERE status = 'active' ORDER BY course_code"
    )
    return [dict(row) for row in cursor.fetchall()]


def department_exists(cursor: MySQLCursor, department_id: int) -> bool:
    """Return True when the referenced active department exists."""
    cursor.execute(
        "SELECT COUNT(*) AS found FROM departments "
        "WHERE department_id = %s AND status = 'active'",
        (department_id,),
    )
    row = cursor.fetchone()
    return bool(row and int(row["found"]) > 0)


def course_exists(cursor: MySQLCursor, course_id: int) -> bool:
    """Return True when the referenced active course exists."""
    cursor.execute(
        "SELECT COUNT(*) AS found FROM courses "
        "WHERE course_id = %s AND status = 'active'",
        (course_id,),
    )
    row = cursor.fetchone()
    return bool(row and int(row["found"]) > 0)


def course_duration(cursor: MySQLCursor, course_id: int) -> int | None:
    """Return the configured semester duration of a course, or ``None``."""
    cursor.execute(
        "SELECT duration_semesters FROM courses WHERE course_id = %s LIMIT 1",
        (course_id,),
    )
    row = cursor.fetchone()
    return int(row["duration_semesters"]) if row else None


def max_subject_semester(cursor: MySQLCursor, course_id: int) -> int | None:
    """Return the highest configured subject semester for a course."""
    cursor.execute(
        "SELECT MAX(semester_number) AS highest FROM subjects WHERE course_id = %s",
        (course_id,),
    )
    row = cursor.fetchone()
    return int(row["highest"]) if row and row["highest"] is not None else None


def is_course_visible(
    cursor: MySQLCursor,
    course_id: int,
    *,
    role: str,
    current_faculty_id: int | None = None,
    current_student_id: int | None = None,
) -> bool:
    """Return True when the role may read this course."""
    if role == "admin":
        return True
    if role == "faculty" and current_faculty_id:
        cursor.execute(
            """SELECT COUNT(*) AS found
               FROM faculty_subject_assignments AS a
               JOIN subjects AS s ON s.subject_id = a.subject_id
               WHERE a.faculty_id = %s AND a.is_active = 1 AND s.course_id = %s""",
            (current_faculty_id, course_id),
        )
    elif role == "student" and current_student_id:
        cursor.execute(
            """SELECT COUNT(*) AS found
               FROM student_enrolments AS e
               JOIN semesters AS m ON m.semester_id = e.semester_id
               WHERE e.student_id = %s AND e.status = 'enrolled' AND m.course_id = %s""",
            (current_student_id, course_id),
        )
    else:
        return False
    row = cursor.fetchone()
    return bool(row and int(row["found"]) > 0)


def is_subject_visible(
    cursor: MySQLCursor,
    subject_id: int,
    *,
    role: str,
    current_faculty_id: int | None = None,
    current_student_id: int | None = None,
) -> bool:
    """Return True when the role may read this subject."""
    if role == "admin":
        return True
    if role == "faculty" and current_faculty_id:
        cursor.execute(
            """SELECT COUNT(*) AS found
               FROM faculty_subject_assignments
               WHERE faculty_id = %s AND subject_id = %s AND is_active = 1""",
            (current_faculty_id, subject_id),
        )
    elif role == "student" and current_student_id:
        cursor.execute(
            """SELECT COUNT(*) AS found
               FROM student_enrolments
               WHERE student_id = %s AND subject_id = %s AND status = 'enrolled'""",
            (current_student_id, subject_id),
        )
    else:
        return False
    row = cursor.fetchone()
    return bool(row and int(row["found"]) > 0)


def list_courses(
    cursor: MySQLCursor,
    *,
    role: str,
    current_faculty_id: int | None = None,
    current_student_id: int | None = None,
    search: str | None = None,
) -> list[dict]:
    """Return courses visible to the requesting role."""
    sql = _COURSE_SQL
    params: list = []
    where: list[str] = []

    if role == "faculty" and current_faculty_id:
        sql += (
            " JOIN faculty_subject_assignments AS a ON a.subject_id IN "
            "(SELECT subject_id FROM subjects WHERE course_id = c.course_id) "
            "AND a.faculty_id = %s AND a.is_active = 1"
        )
        params.append(current_faculty_id)
    elif role == "student" and current_student_id:
        sql += (
            " JOIN semesters AS m ON m.course_id = c.course_id"
            " JOIN student_enrolments AS e ON e.semester_id = m.semester_id"
            " AND e.student_id = %s AND e.status = 'enrolled'"
        )
        params.append(current_student_id)
    elif role not in {"admin", "faculty", "student"}:
        return []

    if search:
        like = f"%{search}%"
        where.append(
            "(c.course_code LIKE %s OR c.course_name LIKE %s OR d.department_name LIKE %s)"
        )
        params.extend([like, like, like])

    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY c.course_code"

    # DISTINCT keeps role-scoped joins from returning the same record once per
    # assignment or enrolment.
    cursor.execute(sql, tuple(params))
    return [dict(row) for row in cursor.fetchall()]


def get_course(cursor: MySQLCursor, course_id: int) -> dict | None:
    """Return a single course by id, or ``None``."""
    cursor.execute(_COURSE_SQL + " WHERE c.course_id = %s LIMIT 1", (course_id,))
    row = cursor.fetchone()
    return dict(row) if row else None


def get_course_by_code(cursor: MySQLCursor, course_code: str) -> dict | None:
    """Return a course by its unique code, or ``None``."""
    cursor.execute(_COURSE_SQL + " WHERE c.course_code = %s LIMIT 1", (course_code,))
    row = cursor.fetchone()
    return dict(row) if row else None


def create_course(
    cursor: MySQLCursor,
    *,
    department_id: int,
    course_code: str,
    course_name: str,
    level: str,
    duration_semesters: int,
    total_credits: int | None,
    status: str,
) -> int:
    """Insert a course and return its id."""
    cursor.execute(
        """INSERT INTO courses
               (department_id, course_code, course_name, level,
                duration_semesters, total_credits, status)
           VALUES (%s, %s, %s, %s, %s, %s, %s)""",
        (
            department_id,
            course_code,
            course_name,
            level,
            duration_semesters,
            total_credits,
            status,
        ),
    )
    return int(cursor.lastrowid)


def update_course(
    cursor: MySQLCursor,
    course_id: int,
    *,
    department_id: int,
    course_code: str,
    course_name: str,
    level: str,
    duration_semesters: int,
    total_credits: int | None,
    status: str,
) -> None:
    """Update all editable columns of a course."""
    cursor.execute(
        """UPDATE courses SET
               department_id = %s,
               course_code = %s,
               course_name = %s,
               level = %s,
               duration_semesters = %s,
               total_credits = %s,
               status = %s
           WHERE course_id = %s""",
        (
            department_id,
            course_code,
            course_name,
            level,
            duration_semesters,
            total_credits,
            status,
            course_id,
        ),
    )


def delete_course(cursor: MySQLCursor, course_id: int) -> None:
    """Delete a course by id."""
    cursor.execute("DELETE FROM courses WHERE course_id = %s", (course_id,))


def course_has_dependencies(cursor: MySQLCursor, course_id: int) -> bool:
    """Return True when academic records still reference this course."""
    cursor.execute(
        """SELECT
               (SELECT COUNT(*) FROM semesters WHERE course_id = %s)
             + (SELECT COUNT(*) FROM subjects WHERE course_id = %s)
             + (SELECT COUNT(*) FROM students WHERE course_id = %s)
             + (SELECT COUNT(*) FROM fee_structures WHERE course_id = %s) AS total""",
        (course_id, course_id, course_id, course_id),
    )
    row = cursor.fetchone()
    return bool(row and int(row["total"]) > 0)


def list_subjects(
    cursor: MySQLCursor,
    *,
    role: str,
    current_faculty_id: int | None = None,
    current_student_id: int | None = None,
    search: str | None = None,
    course_id: int | None = None,
) -> list[dict]:
    """Return subjects visible to the requesting role."""
    sql = _SUBJECT_SQL
    params: list = []
    where: list[str] = []

    if role == "faculty" and current_faculty_id:
        sql += (
            " JOIN faculty_subject_assignments AS a"
            " ON a.subject_id = s.subject_id AND a.faculty_id = %s AND a.is_active = 1"
        )
        params.append(current_faculty_id)
    elif role == "student" and current_student_id:
        sql += (
            " JOIN student_enrolments AS e ON e.subject_id = s.subject_id"
            " AND e.student_id = %s AND e.status = 'enrolled'"
        )
        params.append(current_student_id)
    elif role not in {"admin", "faculty", "student"}:
        return []

    if course_id:
        where.append("s.course_id = %s")
        params.append(course_id)
    if search:
        like = f"%{search}%"
        where.append(
            "(s.subject_code LIKE %s OR s.subject_name LIKE %s OR c.course_name LIKE %s)"
        )
        params.extend([like, like, like])

    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY c.course_code, s.semester_number, s.subject_code"

    cursor.execute(sql, tuple(params))
    return [dict(row) for row in cursor.fetchall()]


def get_subject(cursor: MySQLCursor, subject_id: int) -> dict | None:
    """Return a single subject by id, or ``None``."""
    cursor.execute(_SUBJECT_SQL + " WHERE s.subject_id = %s LIMIT 1", (subject_id,))
    row = cursor.fetchone()
    return dict(row) if row else None


def get_subject_by_code(cursor: MySQLCursor, subject_code: str) -> dict | None:
    """Return a subject by its unique code, or ``None``."""
    cursor.execute(_SUBJECT_SQL + " WHERE s.subject_code = %s LIMIT 1", (subject_code,))
    row = cursor.fetchone()
    return dict(row) if row else None


def create_subject(
    cursor: MySQLCursor,
    *,
    course_id: int,
    department_id: int,
    semester_number: int,
    subject_code: str,
    subject_name: str,
    subject_type: str,
    credits: int,
    status: str,
) -> int:
    """Insert a subject and return its id."""
    cursor.execute(
        """INSERT INTO subjects
               (course_id, department_id, semester_number, subject_code,
                subject_name, subject_type, credits, status)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
        (
            course_id,
            department_id,
            semester_number,
            subject_code,
            subject_name,
            subject_type,
            credits,
            status,
        ),
    )
    return int(cursor.lastrowid)


def update_subject(
    cursor: MySQLCursor,
    subject_id: int,
    *,
    course_id: int,
    department_id: int,
    semester_number: int,
    subject_code: str,
    subject_name: str,
    subject_type: str,
    credits: int,
    status: str,
) -> None:
    """Update all editable columns of a subject."""
    cursor.execute(
        """UPDATE subjects SET
               course_id = %s,
               department_id = %s,
               semester_number = %s,
               subject_code = %s,
               subject_name = %s,
               subject_type = %s,
               credits = %s,
               status = %s
           WHERE subject_id = %s""",
        (
            course_id,
            department_id,
            semester_number,
            subject_code,
            subject_name,
            subject_type,
            credits,
            status,
            subject_id,
        ),
    )


def delete_subject(cursor: MySQLCursor, subject_id: int) -> None:
    """Delete a subject by id."""
    cursor.execute("DELETE FROM subjects WHERE subject_id = %s", (subject_id,))


def subject_has_dependencies(cursor: MySQLCursor, subject_id: int) -> bool:
    """Return True when academic records still reference this subject."""
    cursor.execute(
        """SELECT
               (SELECT COUNT(*) FROM faculty_subject_assignments WHERE subject_id = %s)
             + (SELECT COUNT(*) FROM student_enrolments WHERE subject_id = %s)
             + (SELECT COUNT(*) FROM timetable_entries WHERE subject_id = %s)
             + (SELECT COUNT(*) FROM internal_assessments WHERE subject_id = %s)
             + (SELECT COUNT(*) FROM semester_exams WHERE subject_id = %s)
             + (SELECT COUNT(*) FROM feedback WHERE subject_id = %s) AS total""",
        (subject_id,) * 6,
    )
    row = cursor.fetchone()
    return bool(row and int(row["total"]) > 0)
