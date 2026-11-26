"""Data access for faculty records. Every statement is parameterized."""

from __future__ import annotations

from mysql.connector.cursor import MySQLCursor

_FACULTY_SQL = """
SELECT
    f.faculty_id,
    f.user_id,
    f.department_id,
    f.employee_id,
    f.first_name,
    f.last_name,
    f.designation,
    f.qualification,
    f.email,
    f.phone,
    f.date_of_joining,
    f.status,
    f.created_at,
    f.updated_at,
    d.department_code,
    d.department_name,
    u.login_identifier,
    u.account_status AS account_status,
    u.is_active AS is_active
FROM faculty AS f
JOIN departments AS d ON d.department_id = f.department_id
LEFT JOIN users AS u ON u.user_id = f.user_id
"""


def list_faculty(
    cursor: MySQLCursor,
    *,
    role: str,
    current_faculty_id: int | None = None,
    search: str | None = None,
) -> list[dict]:
    """Return faculty visible to the requesting role.

    * Admin: all faculty.
    * Faculty: only their own record.
    * Any other role: no records.
    """
    if role == "faculty" and current_faculty_id is not None:
        sql = _FACULTY_SQL + " WHERE f.faculty_id = %s"
        params: list = [current_faculty_id]
    elif role == "admin":
        sql = _FACULTY_SQL
        params = []
    else:
        return []

    if search:
        like = f"%{search}%"
        sql += " WHERE (" if not params else " AND ("
        sql += (
            "f.employee_id LIKE %s OR f.first_name LIKE %s OR f.last_name LIKE %s "
            "OR f.designation LIKE %s OR d.department_name LIKE %s"
        )
        params.extend([like, like, like, like, like])
        sql += ")"

    sql += " ORDER BY f.employee_id"
    cursor.execute(sql, tuple(params))
    return [dict(row) for row in cursor.fetchall()]


def get_faculty(cursor: MySQLCursor, faculty_id: int) -> dict | None:
    """Return a single faculty record by id, or ``None``."""
    cursor.execute(_FACULTY_SQL + " WHERE f.faculty_id = %s LIMIT 1", (faculty_id,))
    row = cursor.fetchone()
    return dict(row) if row else None


def get_faculty_by_employee_id(cursor: MySQLCursor, employee_id: str) -> dict | None:
    """Return a faculty record by employee id, or ``None``."""
    cursor.execute(
        _FACULTY_SQL + " WHERE f.employee_id = %s LIMIT 1",
        (employee_id,),
    )
    row = cursor.fetchone()
    return dict(row) if row else None


def create_faculty(
    cursor: MySQLCursor,
    *,
    user_id: int,
    department_id: int,
    employee_id: str,
    first_name: str,
    last_name: str,
    designation: str,
    qualification: str | None,
    email: str | None,
    phone: str | None,
    date_of_joining: str | None,
    status: str,
) -> int:
    """Insert a faculty profile linked to an existing user account."""
    cursor.execute(
        """
        INSERT INTO faculty
            (user_id, department_id, employee_id, first_name, last_name,
             designation, qualification, email, phone, date_of_joining, status)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            user_id,
            department_id,
            employee_id,
            first_name,
            last_name,
            designation,
            qualification,
            email,
            phone,
            date_of_joining,
            status,
        ),
    )
    return int(cursor.lastrowid)


def update_faculty(
    cursor: MySQLCursor,
    faculty_id: int,
    *,
    department_id: int,
    employee_id: str,
    first_name: str,
    last_name: str,
    designation: str,
    qualification: str | None,
    email: str | None,
    phone: str | None,
    date_of_joining: str | None,
    status: str,
) -> None:
    """Update all editable columns of a faculty profile."""
    cursor.execute(
        """
        UPDATE faculty SET
            department_id = %s,
            employee_id = %s,
            first_name = %s,
            last_name = %s,
            designation = %s,
            qualification = %s,
            email = %s,
            phone = %s,
            date_of_joining = %s,
            status = %s
        WHERE faculty_id = %s
        """,
        (
            department_id,
            employee_id,
            first_name,
            last_name,
            designation,
            qualification,
            email,
            phone,
            date_of_joining,
            status,
            faculty_id,
        ),
    )


def delete_faculty(cursor: MySQLCursor, faculty_id: int) -> None:
    """Delete a faculty profile by id."""
    cursor.execute("DELETE FROM faculty WHERE faculty_id = %s", (faculty_id,))


def role_id_for_code(cursor: MySQLCursor, role_code: str) -> int | None:
    """Resolve a role id by its stable code instead of assuming a hard-coded id."""
    cursor.execute(
        "SELECT role_id FROM roles WHERE role_code = %s LIMIT 1",
        (role_code,),
    )
    row = cursor.fetchone()
    return int(row["role_id"]) if row else None


def department_exists(cursor: MySQLCursor, department_id: int) -> bool:
    """Return True when the referenced active department exists."""
    cursor.execute(
        "SELECT COUNT(*) AS found FROM departments "
        "WHERE department_id = %s AND status = 'active'",
        (department_id,),
    )
    row = cursor.fetchone()
    return bool(row and int(row["found"]) > 0)


def has_dependencies(cursor: MySQLCursor, faculty_id: int) -> bool:
    """Return True when academic records still reference this faculty member."""
    cursor.execute(
        """
        SELECT
            (SELECT COUNT(*) FROM faculty_subject_assignments WHERE faculty_id = %s)
            + (SELECT COUNT(*) FROM timetable_entries WHERE faculty_id = %s) AS total
        """,
        (faculty_id, faculty_id),
    )
    row = cursor.fetchone()
    return bool(row and int(row["total"]) > 0)


def list_departments(cursor: MySQLCursor) -> list[dict]:
    """Return active departments for dropdowns."""
    cursor.execute(
        "SELECT department_id, department_code, department_name "
        "FROM departments WHERE status = 'active' ORDER BY department_code"
    )
    return [dict(row) for row in cursor.fetchall()]
