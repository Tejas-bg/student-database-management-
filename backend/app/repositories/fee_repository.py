"""Data access for Fees and Payments. Every statement is parameterized.

The two original fee tables are never altered by this module. Phase 8 adds only
assignments, payment fingerprints and correction history (migration 004).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

from mysql.connector.cursor import MySQLCursor


def clean(value):
    """Convert MySQL-specific values into JSON-safe Python values."""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (datetime, date, timedelta)):
        return str(value)
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def clean_row(row: dict | None) -> dict:
    return {key: clean(value) for key, value in (row or {}).items()}


def clean_rows(rows) -> list[dict]:
    return [clean_row(row) for row in rows]


def _filters(filters: dict, allowed: tuple[str, ...]) -> tuple[str, list]:
    clauses: list[str] = []
    values: list = []
    for key in allowed:
        value = filters.get(key)
        if value in (None, ""):
            continue
        if key == "status":
            continue
        clauses.append(f"{key} = %s")
        values.append(value)
    return (" AND " + " AND ".join(clauses)) if clauses else "", values


# ---------------------------------------------------------------------------
# Reference data and fee structures
# ---------------------------------------------------------------------------


def list_options(cursor: MySQLCursor) -> dict:
    cursor.execute(
        """SELECT department_id, department_code, department_name, status
           FROM departments ORDER BY department_code"""
    )
    departments = clean_rows(cursor.fetchall())
    cursor.execute(
        """SELECT course_id, department_id, course_code, course_name,
                  duration_semesters, status
           FROM courses ORDER BY course_code"""
    )
    courses = clean_rows(cursor.fetchall())
    cursor.execute(
        """SELECT academic_year_id, year_label, start_date, end_date, is_current, status
           FROM academic_years ORDER BY start_date DESC"""
    )
    years = clean_rows(cursor.fetchall())
    cursor.execute(
        """SELECT semester_id, course_id, academic_year_id, semester_number,
                  term_label, status
           FROM semesters ORDER BY course_id, semester_number"""
    )
    semesters = clean_rows(cursor.fetchall())
    cursor.execute(
        """SELECT student_id, user_id, department_id, course_id, usn,
                  first_name, last_name, current_semester, status
           FROM students ORDER BY usn"""
    )
    students = clean_rows(cursor.fetchall())
    return {
        "departments": departments,
        "courses": courses,
        "academic_years": years,
        "semesters": semesters,
        "students": students,
        "payment_modes": [
            "cash", "upi", "card", "net_banking", "dd", "cheque", "other"
        ],
        "payment_statuses": ["pending", "success", "failed", "refunded"],
    }


def get_course(cursor: MySQLCursor, course_id: int) -> dict | None:
    cursor.execute(
        """SELECT course_id, department_id, course_code, course_name,
                  duration_semesters, status
           FROM courses WHERE course_id = %s LIMIT 1""",
        (course_id,),
    )
    row = cursor.fetchone()
    return dict(row) if row else None


def get_academic_year(cursor: MySQLCursor, year_id: int) -> dict | None:
    cursor.execute(
        """SELECT academic_year_id, year_label, status FROM academic_years
           WHERE academic_year_id = %s LIMIT 1""",
        (year_id,),
    )
    row = cursor.fetchone()
    return dict(row) if row else None


def get_student(cursor: MySQLCursor, student_id: int) -> dict | None:
    cursor.execute(
        """SELECT student_id, user_id, department_id, course_id, usn,
                  first_name, last_name, current_semester, status
           FROM students WHERE student_id = %s LIMIT 1""",
        (student_id,),
    )
    row = cursor.fetchone()
    return dict(row) if row else None


_STRUCTURE_SQL = """
SELECT fs.fee_structure_id, fs.course_id, fs.academic_year_id,
       fs.semester_number, fs.fee_head, fs.amount, fs.due_date, fs.is_mandatory,
       c.course_code, c.course_name, c.department_id, c.duration_semesters,
       d.department_code, d.department_name, ay.year_label, ay.status AS year_status,
       (SELECT COUNT(*) FROM fee_assignments fa
          WHERE fa.fee_structure_id = fs.fee_structure_id AND fa.status = 'active') AS assigned_students,
       (SELECT COUNT(*) FROM fee_payments p
          WHERE p.fee_structure_id = fs.fee_structure_id) AS payment_count
FROM fee_structures AS fs
JOIN courses AS c ON c.course_id = fs.course_id
JOIN departments AS d ON d.department_id = c.department_id
JOIN academic_years AS ay ON ay.academic_year_id = fs.academic_year_id
"""


def list_structures(cursor: MySQLCursor, filters: dict | None = None) -> list[dict]:
    filters = filters or {}
    clauses: list[str] = []
    values: list = []
    if filters.get("department_id"):
        clauses.append("d.department_id = %s")
        values.append(filters["department_id"])
    if filters.get("course_id"):
        clauses.append("fs.course_id = %s")
        values.append(filters["course_id"])
    if filters.get("academic_year_id"):
        clauses.append("fs.academic_year_id = %s")
        values.append(filters["academic_year_id"])
    if filters.get("semester_number"):
        clauses.append("fs.semester_number = %s")
        values.append(filters["semester_number"])
    sql = _STRUCTURE_SQL
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY ay.start_date DESC, fs.semester_number, fs.fee_head"
    cursor.execute(sql, tuple(values))
    return clean_rows(cursor.fetchall())


def get_structure(cursor: MySQLCursor, structure_id: int) -> dict | None:
    cursor.execute(_STRUCTURE_SQL + " WHERE fs.fee_structure_id = %s", (structure_id,))
    row = cursor.fetchone()
    return dict(row) if row else None


def structure_by_head(cursor: MySQLCursor, course_id: int, year_id: int,
                      semester: int, head: str) -> dict | None:
    cursor.execute(
        """SELECT fee_structure_id FROM fee_structures
           WHERE course_id = %s AND academic_year_id = %s
             AND semester_number = %s AND fee_head = %s LIMIT 1""",
        (course_id, year_id, semester, head),
    )
    row = cursor.fetchone()
    return dict(row) if row else None


def insert_structure(cursor: MySQLCursor, *, course_id: int, year_id: int,
                     semester: int, head: str, amount, due_date: str | None,
                     mandatory: bool) -> int:
    cursor.execute(
        """INSERT INTO fee_structures
             (course_id, academic_year_id, semester_number, fee_head, amount,
              due_date, is_mandatory)
           VALUES (%s, %s, %s, %s, %s, %s, %s)""",
        (course_id, year_id, semester, head, amount, due_date, 1 if mandatory else 0),
    )
    return int(cursor.lastrowid)


def update_structure(cursor: MySQLCursor, structure_id: int, *, head: str,
                     amount, due_date: str | None, mandatory: bool) -> None:
    cursor.execute(
        """UPDATE fee_structures
           SET fee_head = %s, amount = %s, due_date = %s, is_mandatory = %s
           WHERE fee_structure_id = %s""",
        (head, amount, due_date, 1 if mandatory else 0, structure_id),
    )


# ---------------------------------------------------------------------------
# Assignments (admin-reviewed, never an invented rule)
# ---------------------------------------------------------------------------


def assignment_preview(cursor: MySQLCursor, filters: dict) -> dict:
    """Return students and structures matching an explicit academic scope.

    This is a read-only preview. It applies only facts already stored in MySQL:
    department, course, current semester, academic year and student status.
    No fee policy is inferred or seeded.
    """
    student_clauses = ["s.status = 'active'"]
    student_values: list = []
    if filters.get("department_id"):
        student_clauses.append("s.department_id = %s")
        student_values.append(filters["department_id"])
    if filters.get("course_id"):
        student_clauses.append("s.course_id = %s")
        student_values.append(filters["course_id"])
    if filters.get("student_id"):
        student_clauses.append("s.student_id = %s")
        student_values.append(filters["student_id"])
    if filters.get("semester_number"):
        student_clauses.append("s.current_semester = %s")
        student_values.append(filters["semester_number"])
    cursor.execute(
        """SELECT s.student_id, s.usn, s.first_name, s.last_name,
                  s.department_id, s.course_id, s.current_semester,
                  d.department_code, c.course_code
           FROM students AS s
           JOIN departments AS d ON d.department_id = s.department_id
           JOIN courses AS c ON c.course_id = s.course_id
           WHERE """ + " AND ".join(student_clauses) + " ORDER BY s.usn",
        tuple(student_values),
    )
    students = clean_rows(cursor.fetchall())

    structure_clauses: list[str] = []
    structure_values: list = []
    if filters.get("department_id"):
        structure_clauses.append("c.department_id = %s")
        structure_values.append(filters["department_id"])
    if filters.get("course_id"):
        structure_clauses.append("fs.course_id = %s")
        structure_values.append(filters["course_id"])
    if filters.get("academic_year_id"):
        structure_clauses.append("fs.academic_year_id = %s")
        structure_values.append(filters["academic_year_id"])
    if filters.get("semester_number"):
        structure_clauses.append("fs.semester_number = %s")
        structure_values.append(filters["semester_number"])
    sql = _STRUCTURE_SQL
    if structure_clauses:
        sql += " WHERE " + " AND ".join(structure_clauses)
    sql += " ORDER BY ay.start_date DESC, fs.semester_number, fs.fee_head"
    cursor.execute(sql, tuple(structure_values))
    return {"students": students, "structures": clean_rows(cursor.fetchall())}


def get_assignment(cursor: MySQLCursor, student_id: int, structure_id: int) -> dict | None:
    cursor.execute(
        """SELECT assignment_id, student_id, fee_structure_id, assignment_rule, status
           FROM fee_assignments WHERE student_id = %s AND fee_structure_id = %s LIMIT 1""",
        (student_id, structure_id),
    )
    row = cursor.fetchone()
    return dict(row) if row else None


def insert_assignment(cursor: MySQLCursor, *, student_id: int, structure_id: int,
                      user_id: int, rule: str) -> int:
    cursor.execute(
        """INSERT INTO fee_assignments
             (student_id, fee_structure_id, assigned_by_user_id, assignment_rule, status)
           VALUES (%s, %s, %s, %s, 'active')""",
        (student_id, structure_id, user_id, rule),
    )
    return int(cursor.lastrowid)


def reactivate_assignment(cursor: MySQLCursor, assignment_id: int, user_id: int,
                          rule: str) -> None:
    cursor.execute(
        """UPDATE fee_assignments
           SET status = 'active', assigned_by_user_id = %s, assignment_rule = %s,
               assigned_at = CURRENT_TIMESTAMP
           WHERE assignment_id = %s""",
        (user_id, rule, assignment_id),
    )


def list_assignments(cursor: MySQLCursor, filters: dict | None = None) -> list[dict]:
    filters = filters or {}
    clauses: list[str] = ["fa.status = 'active'"]
    values: list = []
    if filters.get("student_id"):
        clauses.append("fa.student_id = %s")
        values.append(filters["student_id"])
    if filters.get("department_id"):
        clauses.append("s.department_id = %s")
        values.append(filters["department_id"])
    if filters.get("course_id"):
        clauses.append("fs.course_id = %s")
        values.append(filters["course_id"])
    if filters.get("academic_year_id"):
        clauses.append("fs.academic_year_id = %s")
        values.append(filters["academic_year_id"])
    if filters.get("semester_number"):
        clauses.append("fs.semester_number = %s")
        values.append(filters["semester_number"])
    cursor.execute(
        """SELECT fa.assignment_id, fa.student_id, fa.fee_structure_id,
                  fa.assignment_rule, fa.assigned_at,
                  s.usn, s.first_name, s.last_name, s.current_semester,
                  fs.fee_head, fs.amount, fs.semester_number, fs.due_date,
                  c.course_code, d.department_code, ay.year_label
           FROM fee_assignments AS fa
           JOIN students AS s ON s.student_id = fa.student_id
           JOIN fee_structures AS fs ON fs.fee_structure_id = fa.fee_structure_id
           JOIN courses AS c ON c.course_id = fs.course_id
           JOIN departments AS d ON d.department_id = c.department_id
           JOIN academic_years AS ay ON ay.academic_year_id = fs.academic_year_id
           WHERE """ + " AND ".join(clauses) + " ORDER BY fa.assigned_at DESC, fa.assignment_id DESC",
        tuple(values),
    )
    return clean_rows(cursor.fetchall())


# ---------------------------------------------------------------------------
# Payments and balances
# ---------------------------------------------------------------------------

_PAID_SQL = """
SELECT student_id, fee_structure_id, SUM(amount_paid) AS paid_amount
FROM fee_payments WHERE payment_status = 'success'
GROUP BY student_id, fee_structure_id
"""

_LINK_SQL = """
SELECT student_id, fee_structure_id FROM fee_assignments WHERE status = 'active'
UNION
SELECT student_id, fee_structure_id FROM fee_payments
"""

_OVERVIEW_SQL = """
SELECT s.student_id, s.usn, s.first_name, s.last_name, s.current_semester,
       s.status AS student_status, d.department_id, d.department_code,
       c.course_id, c.course_code,
       COUNT(DISTINCT link.fee_structure_id) AS structure_count,
       COALESCE(SUM(fs.amount), 0) AS total_payable,
       COALESCE(SUM(paid.paid_amount), 0) AS total_paid,
       MIN(fs.due_date) AS earliest_due_date
FROM students AS s
JOIN departments AS d ON d.department_id = s.department_id
JOIN courses AS c ON c.course_id = s.course_id
LEFT JOIN (""" + _LINK_SQL + """) AS link ON link.student_id = s.student_id
LEFT JOIN fee_structures AS fs ON fs.fee_structure_id = link.fee_structure_id
LEFT JOIN (""" + _PAID_SQL + """) AS paid
       ON paid.student_id = s.student_id AND paid.fee_structure_id = fs.fee_structure_id
"""


def overview(cursor: MySQLCursor, filters: dict | None = None) -> list[dict]:
    filters = filters or {}
    clauses: list[str] = []
    values: list = []
    if filters.get("department_id"):
        clauses.append("s.department_id = %s")
        values.append(filters["department_id"])
    if filters.get("course_id"):
        clauses.append("s.course_id = %s")
        values.append(filters["course_id"])
    if filters.get("student_id"):
        clauses.append("s.student_id = %s")
        values.append(filters["student_id"])
    if filters.get("semester_number"):
        clauses.append("fs.semester_number = %s")
        values.append(filters["semester_number"])
    sql = _OVERVIEW_SQL
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " GROUP BY s.student_id ORDER BY s.usn"
    cursor.execute(sql, tuple(values))
    return clean_rows(cursor.fetchall())


def outstanding_for(cursor: MySQLCursor, student_id: int, structure_id: int) -> dict:
    """Return payable, paid and outstanding for one student/structure pair."""
    cursor.execute(
        """SELECT fs.amount,
                  COALESCE((SELECT SUM(p.amount_paid) FROM fee_payments AS p
                            WHERE p.student_id = %s AND p.fee_structure_id = %s
                              AND p.payment_status = 'success'), 0) AS paid
           FROM fee_structures AS fs WHERE fs.fee_structure_id = %s LIMIT 1""",
        (student_id, student_id, structure_id),
    )
    row = cursor.fetchone() or {}
    payable = Decimal(str(row.get("amount") or 0))
    paid = Decimal(str(row.get("paid") or 0))
    return {
        "payable": clean(payable),
        "paid": clean(paid),
        "outstanding": clean(max(Decimal("0"), payable - paid)),
    }


_PAYMENT_SQL = """
SELECT p.payment_id, p.student_id, p.fee_structure_id, p.amount_paid,
       p.payment_date, p.payment_mode, p.transaction_ref, p.receipt_no,
       p.payment_status, p.remarks, p.recorded_by_user_id, p.created_at,
       fs.fee_head, fs.semester_number, fs.due_date, fs.academic_year_id,
       ay.year_label, c.course_code, c.course_id, d.department_code,
       d.department_id, s.usn, s.first_name, s.last_name
FROM fee_payments AS p
JOIN fee_structures AS fs ON fs.fee_structure_id = p.fee_structure_id
JOIN academic_years AS ay ON ay.academic_year_id = fs.academic_year_id
JOIN courses AS c ON c.course_id = fs.course_id
JOIN departments AS d ON d.department_id = c.department_id
JOIN students AS s ON s.student_id = p.student_id
"""


def list_payments(cursor: MySQLCursor, filters: dict | None = None) -> list[dict]:
    filters = filters or {}
    clauses: list[str] = []
    values: list = []
    mapping = {
        "student_id": "p.student_id",
        "department_id": "d.department_id",
        "course_id": "c.course_id",
        "academic_year_id": "fs.academic_year_id",
        "semester_number": "fs.semester_number",
        "fee_structure_id": "p.fee_structure_id",
        "payment_status": "p.payment_status",
    }
    for key, column in mapping.items():
        if filters.get(key):
            clauses.append(f"{column} = %s")
            values.append(filters[key])
    if filters.get("date_from"):
        clauses.append("p.payment_date >= %s")
        values.append(filters["date_from"])
    if filters.get("date_to"):
        clauses.append("p.payment_date <= %s")
        values.append(filters["date_to"])
    sql = _PAYMENT_SQL
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY p.payment_date DESC, p.payment_id DESC"
    cursor.execute(sql, tuple(values))
    return clean_rows(cursor.fetchall())


def get_payment(cursor: MySQLCursor, payment_id: int) -> dict | None:
    cursor.execute(_PAYMENT_SQL + " WHERE p.payment_id = %s", (payment_id,))
    row = cursor.fetchone()
    return dict(row) if row else None


def payment_by_reference(cursor: MySQLCursor, reference: str) -> dict | None:
    cursor.execute(
        """SELECT payment_id, student_id, fee_structure_id, amount_paid, payment_date
           FROM fee_payments WHERE transaction_ref = %s LIMIT 1""",
        (reference,),
    )
    row = cursor.fetchone()
    return dict(row) if row else None


def matching_payment(cursor: MySQLCursor, *, student_id: int, structure_id: int,
                     amount: str, payment_date: str, mode: str,
                     reference: str | None) -> dict | None:
    """Find an existing record with the same natural key, including legacy rows.

    A record with no reference is only weakly identified, so it matches any
    existing record with the same student, structure, amount, date and mode —
    even when that record carries a reference. Two records with *different*
    references remain distinguishable, since those represent distinct
    transactions.
    """
    base = """SELECT payment_id FROM fee_payments
              WHERE student_id = %s AND fee_structure_id = %s
                AND amount_paid = %s AND payment_date = %s AND payment_mode = %s"""
    values = (student_id, structure_id, amount, payment_date, mode)
    if reference:
        cursor.execute(base + " AND transaction_ref = %s LIMIT 1",
                       values + (reference,))
    else:
        cursor.execute(base + " LIMIT 1", values)
    row = cursor.fetchone()
    return dict(row) if row else None


def insert_payment(cursor: MySQLCursor, *, student_id: int, structure_id: int,
                   amount: str, payment_date: str, mode: str, reference: str | None,
                   remarks: str | None, status: str, user_id: int) -> int:
    cursor.execute(
        """INSERT INTO fee_payments
             (student_id, fee_structure_id, amount_paid, payment_date, payment_mode,
              transaction_ref, payment_status, remarks, recorded_by_user_id)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
        (student_id, structure_id, amount, payment_date, mode, reference or None,
         status, remarks or None, user_id),
    )
    return int(cursor.lastrowid)


def set_receipt_number(cursor: MySQLCursor, payment_id: int, number: str) -> None:
    cursor.execute(
        "UPDATE fee_payments SET receipt_no = %s WHERE payment_id = %s",
        (number, payment_id),
    )


def fingerprint_exists(cursor: MySQLCursor, fingerprint: str) -> bool:
    cursor.execute(
        "SELECT payment_id FROM fee_payment_fingerprints WHERE fingerprint = %s LIMIT 1",
        (fingerprint,),
    )
    return cursor.fetchone() is not None


def insert_fingerprint(cursor: MySQLCursor, fingerprint: str, payment_id: int) -> None:
    cursor.execute(
        """INSERT INTO fee_payment_fingerprints (fingerprint, payment_id)
           VALUES (%s, %s)""",
        (fingerprint, payment_id),
    )


def replace_fingerprint(cursor: MySQLCursor, fingerprint: str, payment_id: int) -> None:
    """Refresh the dedupe index after an authorized correction."""
    cursor.execute(
        """UPDATE fee_payment_fingerprints SET fingerprint = %s
           WHERE payment_id = %s""",
        (fingerprint, payment_id),
    )


def correct_payment(cursor: MySQLCursor, payment_id: int, *, amount: str,
                    payment_date: str, mode: str, reference: str | None,
                    status: str, remarks: str | None) -> None:
    cursor.execute(
        """UPDATE fee_payments
           SET amount_paid = %s, payment_date = %s, payment_mode = %s,
               transaction_ref = %s, payment_status = %s, remarks = %s
           WHERE payment_id = %s""",
        (amount, payment_date, mode, reference or None, status, remarks or None,
         payment_id),
    )


def insert_correction(cursor: MySQLCursor, *, payment_id: int, user_id: int,
                      kind: str, previous: str, new: str, reason: str) -> int:
    cursor.execute(
        """INSERT INTO fee_payment_corrections
             (payment_id, corrected_by_user_id, correction_type, previous_values,
              new_values, reason)
           VALUES (%s, %s, %s, %s, %s, %s)""",
        (payment_id, user_id, kind, previous, new, reason),
    )
    return int(cursor.lastrowid)


def list_corrections(cursor: MySQLCursor, payment_id: int) -> list[dict]:
    cursor.execute(
        """SELECT correction_id, payment_id, corrected_by_user_id, correction_type,
                  previous_values, new_values, reason, created_at
           FROM fee_payment_corrections WHERE payment_id = %s
           ORDER BY correction_id DESC""",
        (payment_id,),
    )
    return clean_rows(cursor.fetchall())


def audit_trail(cursor: MySQLCursor, entity_type: str, entity_id: str) -> list[dict]:
    cursor.execute(
        """SELECT audit_id, created_at, user_id, actor_role, action, entity_type,
                  entity_id, outcome, details
           FROM audit_log WHERE entity_type = %s AND entity_id = %s
           ORDER BY audit_id DESC LIMIT 100""",
        (entity_type, entity_id),
    )
    return clean_rows(cursor.fetchall())


# ---------------------------------------------------------------------------
# Student-private reads (student id always comes from the server session)
# ---------------------------------------------------------------------------


def student_components(cursor: MySQLCursor, student_id: int) -> list[dict]:
    cursor.execute(
        """SELECT link.fee_structure_id, fs.fee_head, fs.amount, fs.due_date,
                  fs.semester_number, ay.year_label, c.course_code,
                  COALESCE(paid.paid_amount, 0) AS paid
           FROM (""" + _LINK_SQL + """) AS link
           JOIN fee_structures AS fs ON fs.fee_structure_id = link.fee_structure_id
           JOIN academic_years AS ay ON ay.academic_year_id = fs.academic_year_id
           JOIN courses AS c ON c.course_id = fs.course_id
           LEFT JOIN (""" + _PAID_SQL + """) AS paid
                  ON paid.student_id = link.student_id
                 AND paid.fee_structure_id = link.fee_structure_id
           WHERE link.student_id = %s
           ORDER BY fs.due_date, fs.fee_structure_id""",
        (student_id,),
    )
    rows = clean_rows(cursor.fetchall())
    today = date.today().isoformat()
    for row in rows:
        payable = Decimal(str(row["amount"] or 0))
        paid = Decimal(str(row["paid"] or 0))
        balance = max(Decimal("0"), payable - paid)
        due = row.get("due_date") or ""
        if balance == 0:
            status = "paid"
        elif paid > 0:
            status = "partial"
        elif due and str(due)[:10] < today:
            status = "overdue"
        else:
            status = "pending"
        row["payable"] = clean(payable)
        row["paid_amount"] = clean(paid)
        row["balance"] = clean(balance)
        row["status"] = status
    return rows


def student_receipt(cursor: MySQLCursor, student_id: int, payment_id: int) -> dict | None:
    cursor.execute(_PAYMENT_SQL + " WHERE p.payment_id = %s AND p.student_id = %s",
                   (payment_id, student_id))
    row = cursor.fetchone()
    return dict(row) if row else None
