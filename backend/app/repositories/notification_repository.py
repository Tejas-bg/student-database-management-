"""MySQL access for announcements, targeted delivery and notification inboxes.

Every query is parameterized. Recipients are derived only from stored university
facts (roles, departments, semesters, enrolments and faculty assignments); no
recipient rule is invented and no private student value is returned to callers.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable, Mapping

from app.db import get_cursor


def _now() -> str:
    return datetime.now(timezone.utc).replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S")


def options(cursor, *, role: str, faculty_id: int | None = None) -> dict[str, Any]:
    cursor.execute(
        "SELECT department_id, department_code, department_name FROM departments "
        "WHERE status = 'active' ORDER BY department_name"
    )
    departments = cursor.fetchall()

    cursor.execute(
        "SELECT course_id, department_id, course_code, course_name FROM courses "
        "WHERE status = 'active' ORDER BY course_code"
    )
    courses = cursor.fetchall()

    cursor.execute(
        "SELECT s.semester_id, s.course_id, s.semester_number, s.term_label, c.course_code "
        "FROM semesters s JOIN courses c ON c.course_id = s.course_id "
        "WHERE s.status = 'active' ORDER BY c.course_code, s.semester_number"
    )
    semesters = cursor.fetchall()

    cursor.execute("SELECT role_code, role_name FROM roles ORDER BY role_code")
    roles = cursor.fetchall()

    if role == "faculty":
        cursor.execute(
            """
            SELECT DISTINCT sub.subject_id, sub.subject_code, sub.subject_name,
                   a.semester_id, a.section, c.course_code, sem.semester_number
            FROM faculty_subject_assignments a
            JOIN subjects sub ON sub.subject_id = a.subject_id
            JOIN courses c ON c.course_id = sub.course_id
            JOIN semesters sem ON sem.semester_id = a.semester_id
            WHERE a.faculty_id = %s AND a.is_active = 1 AND sub.status = 'active'
            ORDER BY c.course_code, sem.semester_number, sub.subject_code, a.section
            """,
            (faculty_id,),
        )
        assignments = cursor.fetchall()
        sections = sorted({str(row["section"]) for row in assignments})
        return {
            "departments": departments,
            "courses": courses,
            "semesters": semesters,
            "roles": roles,
            "assignments": assignments,
            "sections": sections,
        }

    cursor.execute(
        """
        SELECT DISTINCT e.semester_id, e.section, c.course_code, sem.semester_number
        FROM student_enrolments e
        JOIN students s ON s.student_id = e.student_id
        JOIN semesters sem ON sem.semester_id = e.semester_id
        JOIN courses c ON c.course_id = sem.course_id
        WHERE e.status = 'enrolled' AND s.status = 'active'
        ORDER BY c.course_code, sem.semester_number, e.section
        """
    )
    sections = cursor.fetchall()
    cursor.execute(
        "SELECT subject_id, course_id, subject_code, subject_name, semester_number "
        "FROM subjects WHERE status = 'active' ORDER BY subject_code"
    )
    subjects = cursor.fetchall()
    return {
        "departments": departments,
        "courses": courses,
        "semesters": semesters,
        "roles": roles,
        "subjects": subjects,
        "sections": sections,
    }


def insert_notification(
    cursor,
    *,
    sender_user_id: int | None,
    target_role: str,
    title: str,
    message: str,
    category: str,
    priority: str,
    expires_at: str | None,
) -> int:
    cursor.execute(
        """
        INSERT INTO notifications
            (sender_user_id, target_role, target_user_id, title, message,
             category, priority, is_published, published_at, expires_at)
        VALUES (%s, %s, NULL, %s, %s, %s, %s, 1, %s, %s)
        """,
        (sender_user_id, target_role, title, message, category, priority, _now(), expires_at),
    )
    return int(cursor.lastrowid)


def update_notification(cursor, notification_id: int, cleaned: Mapping[str, Any]) -> None:
    cursor.execute(
        """
        UPDATE notifications
        SET title = %s, message = %s, category = %s, priority = %s, expires_at = %s
        WHERE notification_id = %s
        """,
        (
            cleaned["title"], cleaned["message"], cleaned["category"],
            cleaned["priority"], cleaned["expires_at"], notification_id,
        ),
    )


def get_notification(cursor, notification_id: int) -> dict | None:
    cursor.execute(
        """
        SELECT n.notification_id, n.sender_user_id, n.target_role, n.target_user_id,
               n.title, n.message, n.category, n.priority, n.is_published,
               n.published_at, n.expires_at, a.archive_id, a.archived_at,
               a.archived_by_user_id, a.reason AS archive_reason
        FROM notifications n
        LEFT JOIN announcement_archives a ON a.notification_id = n.notification_id
        WHERE n.notification_id = %s
        """,
        (notification_id,),
    )
    return cursor.fetchone()


def insert_target(cursor, notification_id: int, target: Mapping[str, Any]) -> None:
    cursor.execute(
        """
        INSERT INTO notification_targets
            (notification_id, target_type, target_role, department_id, course_id,
             semester_id, section, subject_id, target_user_id)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            notification_id, target["target_type"], target.get("target_role"),
            target.get("department_id"), target.get("course_id"),
            target.get("semester_id"), target.get("section"),
            target.get("subject_id"), target.get("target_user_id"),
        ),
    )


def delete_targets(cursor, notification_id: int) -> None:
    cursor.execute(
        "DELETE FROM notification_targets WHERE notification_id = %s", (notification_id,)
    )


def list_targets(cursor, notification_id: int) -> list[dict]:
    cursor.execute(
        """
        SELECT target_id, target_type, target_role, department_id, course_id,
               semester_id, section, subject_id, target_user_id
        FROM notification_targets WHERE notification_id = %s ORDER BY target_id
        """,
        (notification_id,),
    )
    return cursor.fetchall()


def target_exists(cursor, target: Mapping[str, Any]) -> bool:
    kind = target["target_type"]
    if kind == "all_students":
        return True
    checks: dict[str, tuple[str, tuple]] = {
        "department": (
            "SELECT COUNT(*) AS n FROM departments WHERE department_id = %s AND status = 'active'",
            (target["department_id"],),
        ),
        "course": (
            "SELECT COUNT(*) AS n FROM courses WHERE course_id = %s AND status = 'active'",
            (target["course_id"],),
        ),
        "semester": (
            "SELECT COUNT(*) AS n FROM semesters WHERE semester_id = %s AND status = 'active'",
            (target["semester_id"],),
        ),
        "section": (
            "SELECT COUNT(*) AS n FROM student_enrolments WHERE semester_id = %s AND section = %s",
            (target["semester_id"], target["section"]),
        ),
        "subject": (
            """
            SELECT COUNT(*) AS n FROM student_enrolments
            WHERE subject_id = %s AND semester_id = %s AND section = %s AND status = 'enrolled'
            """,
            (target["subject_id"], target["semester_id"], target["section"]),
        ),
        "role": (
            "SELECT COUNT(*) AS n FROM roles WHERE role_code = %s",
            (target.get("target_role"),),
        ),
        "user": (
            "SELECT COUNT(*) AS n FROM users WHERE user_id = %s AND is_active = 1",
            (target["target_user_id"],),
        ),
    }
    if kind not in checks:
        return False
    query, params = checks[kind]
    cursor.execute(query, params)
    row = cursor.fetchone()
    return bool(row and int(row["n"]) > 0)


def user_role_code(cursor, user_id: int) -> str | None:
    cursor.execute(
        """
        SELECT r.role_code
        FROM users u JOIN roles r ON r.role_id = u.role_id
        WHERE u.user_id = %s
        """,
        (user_id,),
    )
    row = cursor.fetchone()
    return str(row["role_code"]) if row else None


def faculty_assignment(cursor, faculty_id: int, target: Mapping[str, Any]) -> dict | None:
    if target["target_type"] != "subject":
        return None
    cursor.execute(
        """
        SELECT assignment_id, faculty_id, subject_id, semester_id, section
        FROM faculty_subject_assignments
        WHERE faculty_id = %s AND subject_id = %s AND semester_id = %s
          AND section = %s AND is_active = 1
        """,
        (faculty_id, target["subject_id"], target["semester_id"], target["section"]),
    )
    return cursor.fetchone()


def resolve_recipients(cursor, targets: Iterable[Mapping[str, Any]]) -> list[int]:
    """Resolve distinct active user IDs from the supplied stored-fact targets."""
    user_ids: set[int] = set()
    active_student_join = (
        "FROM students s JOIN users u ON u.user_id = s.user_id "
        "WHERE s.status = 'active' AND u.is_active = 1"
    )
    for target in targets:
        kind = target["target_type"]
        if kind == "all_students":
            cursor.execute("SELECT DISTINCT u.user_id " + active_student_join)
        elif kind == "department":
            cursor.execute(
                "SELECT DISTINCT u.user_id " + active_student_join + " AND s.department_id = %s",
                (target["department_id"],),
            )
        elif kind == "semester":
            cursor.execute(
                """
                SELECT DISTINCT u.user_id
                FROM student_enrolments e
                JOIN students s ON s.student_id = e.student_id
                JOIN users u ON u.user_id = s.user_id
                WHERE e.semester_id = %s AND e.status = 'enrolled'
                  AND s.status = 'active' AND u.is_active = 1
                """,
                (target["semester_id"],),
            )
        elif kind == "section":
            cursor.execute(
                """
                SELECT DISTINCT u.user_id
                FROM student_enrolments e
                JOIN students s ON s.student_id = e.student_id
                JOIN users u ON u.user_id = s.user_id
                WHERE e.semester_id = %s AND e.section = %s AND e.status = 'enrolled'
                  AND s.status = 'active' AND u.is_active = 1
                """,
                (target["semester_id"], target["section"]),
            )
        elif kind == "subject":
            cursor.execute(
                """
                SELECT DISTINCT u.user_id
                FROM student_enrolments e
                JOIN students s ON s.student_id = e.student_id
                JOIN users u ON u.user_id = s.user_id
                WHERE e.subject_id = %s AND e.semester_id = %s AND e.section = %s
                  AND e.status = 'enrolled' AND s.status = 'active' AND u.is_active = 1
                """,
                (target["subject_id"], target["semester_id"], target["section"]),
            )
        elif kind == "role":
            cursor.execute(
                """
                SELECT u.user_id FROM users u
                JOIN roles r ON r.role_id = u.role_id
                WHERE r.role_code = %s AND u.is_active = 1
                """,
                (target.get("target_role"),),
            )
        elif kind == "user":
            cursor.execute(
                "SELECT user_id FROM users WHERE user_id = %s AND is_active = 1",
                (target["target_user_id"],),
            )
        else:
            continue
        user_ids.update(int(row["user_id"]) for row in cursor.fetchall())
    return sorted(user_ids)


def insert_deliveries(cursor, notification_id: int, user_ids: Iterable[int]) -> int:
    inserted = 0
    for user_id in user_ids:
        cursor.execute(
            """
            INSERT IGNORE INTO notification_deliveries
                (notification_id, user_id, status, delivered_at, read_at)
            VALUES (%s, %s, 'delivered', %s, NULL)
            """,
            (notification_id, user_id, _now()),
        )
        inserted += cursor.rowcount
    return inserted


def prune_deliveries(cursor, notification_id: int, user_ids: Iterable[int]) -> None:
    keep = sorted(set(int(value) for value in user_ids))
    if keep:
        placeholders = ",".join(["%s"] * len(keep))
        params = [notification_id, *keep]
        cursor.execute(
            f"DELETE FROM notification_deliveries WHERE notification_id = %s "
            f"AND user_id NOT IN ({placeholders})",
            tuple(params),
        )
        cursor.execute(
            f"DELETE FROM notification_reads WHERE notification_id = %s "
            f"AND user_id NOT IN ({placeholders})",
            tuple(params),
        )
    else:
        cursor.execute("DELETE FROM notification_deliveries WHERE notification_id = %s", (notification_id,))
        cursor.execute("DELETE FROM notification_reads WHERE notification_id = %s", (notification_id,))


def recipient_user_ids(cursor, notification_id: int) -> list[int]:
    cursor.execute(
        "SELECT user_id FROM notification_deliveries WHERE notification_id = %s ORDER BY user_id",
        (notification_id,),
    )
    return [int(row["user_id"]) for row in cursor.fetchall()]


def mark_read(cursor, notification_id: int, user_id: int) -> bool:
    cursor.execute(
        """
        SELECT delivery_id FROM notification_deliveries
        WHERE notification_id = %s AND user_id = %s
        """,
        (notification_id, user_id),
    )
    if not cursor.fetchone():
        raise LookupError("This notification was not delivered to this account.")
    now = _now()
    cursor.execute(
        """
        UPDATE notification_deliveries
        SET status = 'read', read_at = %s
        WHERE notification_id = %s AND user_id = %s AND status = 'delivered'
        """,
        (now, notification_id, user_id),
    )
    updated = cursor.rowcount > 0
    cursor.execute(
        """
        INSERT IGNORE INTO notification_reads (notification_id, user_id, read_at)
        VALUES (%s, %s, %s)
        """,
        (notification_id, user_id, now),
    )
    return updated


def unread_count(cursor, user_id: int) -> int:
    cursor.execute(
        "SELECT COUNT(*) AS n FROM notification_deliveries WHERE user_id = %s AND status = 'delivered'",
        (user_id,),
    )
    row = cursor.fetchone()
    return int(row["n"]) if row else 0


def inbox(cursor, user_id: int, filters: Mapping[str, Any] | None = None,
          limit: int = 50, offset: int = 0) -> list[dict]:
    filters = filters or {}
    clauses = ["d.user_id = %s"]
    params: list[Any] = [user_id]
    if filters.get("status") in {"read", "delivered"}:
        wanted = "read" if filters["status"] == "read" else "delivered"
        clauses.append("d.status = %s")
        params.append(wanted)
    elif filters.get("status") == "unread":
        clauses.append("d.status = 'delivered'")
    if filters.get("category") in {"general", "academic", "exam", "attendance", "fees", "system"}:
        clauses.append("n.category = %s")
        params.append(filters["category"])
    if filters.get("archived") in {"0", 0, False}:
        clauses.append("a.archive_id IS NULL")
    elif filters.get("archived") in {"1", 1, True}:
        clauses.append("a.archive_id IS NOT NULL")
    query = filters.get("q", "").strip() if filters.get("q") else ""
    if query:
        clauses.append("(LOCATE(%s, n.title) > 0 OR LOCATE(%s, n.message) > 0)")
        params.extend([query, query])
    params.extend([max(1, min(int(limit), 100)), max(0, int(offset))])
    cursor.execute(
        """
        SELECT n.notification_id, n.title, n.message, n.category, n.priority,
               n.published_at, n.expires_at, n.is_published,
               d.status, d.delivered_at, d.read_at,
               CASE WHEN a.archive_id IS NULL THEN 0 ELSE 1 END AS archived,
               a.reason AS archive_reason
        FROM notification_deliveries d
        JOIN notifications n ON n.notification_id = d.notification_id
        LEFT JOIN announcement_archives a ON a.notification_id = n.notification_id
        WHERE """ + " AND ".join(clauses) + """
        ORDER BY n.published_at DESC, n.notification_id DESC
        LIMIT %s OFFSET %s
        """,
        tuple(params),
    )
    return cursor.fetchall()


def archive(cursor, notification_id: int, archived_by_user_id: int | None, reason: str | None) -> None:
    cursor.execute(
        "UPDATE notifications SET is_published = 0 WHERE notification_id = %s",
        (notification_id,),
    )
    cursor.execute(
        """
        INSERT IGNORE INTO announcement_archives
            (notification_id, archived_by_user_id, reason, archived_at)
        VALUES (%s, %s, %s, %s)
        """,
        (notification_id, archived_by_user_id, reason, _now()),
    )


def list_announcements(cursor, *, role: str, user_id: int | None,
                       filters: Mapping[str, Any] | None = None,
                       limit: int = 50, offset: int = 0) -> list[dict]:
    filters = filters or {}
    clauses: list[str] = []
    params: list[Any] = []
    if role == "faculty":
        clauses.append("n.sender_user_id = %s")
        params.append(user_id)
    if filters.get("archived") in {"0", 0, False}:
        clauses.append("a.archive_id IS NULL")
    elif filters.get("archived") in {"1", 1, True}:
        clauses.append("a.archive_id IS NOT NULL")
    if filters.get("category") in {"general", "academic", "exam", "attendance", "fees", "system"}:
        clauses.append("n.category = %s")
        params.append(filters["category"])
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    params.extend([max(1, min(int(limit), 100)), max(0, int(offset))])
    cursor.execute(
        """
        SELECT n.notification_id, n.title, n.message, n.category, n.priority, n.published_at,
               n.expires_at, n.is_published, n.sender_user_id,
               CASE WHEN a.archive_id IS NULL THEN 0 ELSE 1 END AS archived,
               (SELECT COUNT(*) FROM notification_deliveries d
                WHERE d.notification_id = n.notification_id) AS recipient_count,
               (SELECT COUNT(*) FROM notification_deliveries d
                WHERE d.notification_id = n.notification_id AND d.status = 'read') AS read_count
        FROM notifications n
        LEFT JOIN announcement_archives a ON a.notification_id = n.notification_id
        """ + where + """
        ORDER BY n.published_at DESC, n.notification_id DESC
        LIMIT %s OFFSET %s
        """,
        tuple(params),
    )
    return cursor.fetchall()


def stats(cursor, notification_id: int) -> dict[str, Any]:
    cursor.execute(
        """
        SELECT COUNT(*) AS targeted,
               SUM(CASE WHEN status = 'delivered' THEN 1 ELSE 0 END) AS unread,
               SUM(CASE WHEN status = 'read' THEN 1 ELSE 0 END) AS read_count
        FROM notification_deliveries WHERE notification_id = %s
        """,
        (notification_id,),
    )
    row = cursor.fetchone() or {}
    targeted = int(row.get("targeted") or 0)
    read_count = int(row.get("read_count") or 0)
    return {
        "notification_id": notification_id,
        "targeted": targeted,
        "delivered": targeted,
        "unread": int(row.get("unread") or 0),
        "read": read_count,
        "read_percent": round((read_count * 100.0 / targeted), 1) if targeted else 0.0,
    }


def exam_publication_recipients(cursor, exam_id: int) -> tuple[list[int], int | None, int | None]:
    cursor.execute(
        """
        SELECT p.subject_id, p.semester_id
        FROM exam_publications p
        WHERE p.exam_id = %s AND p.is_published = 1
        """,
        (exam_id,),
    )
    publication = cursor.fetchone()
    if not publication:
        raise LookupError("This examination result is not published.")
    cursor.execute(
        """
        SELECT DISTINCT u.user_id
        FROM semester_marks m
        JOIN student_enrolments e ON e.enrolment_id = m.enrolment_id
        JOIN students s ON s.student_id = e.student_id
        JOIN users u ON u.user_id = s.user_id
        WHERE m.exam_id = %s AND s.status = 'active' AND u.is_active = 1
        """,
        (exam_id,),
    )
    return [int(row["user_id"]) for row in cursor.fetchall()], int(publication["subject_id"]), int(publication["semester_id"])


def verified_payment_recipient(cursor, payment_id: int) -> int | None:
    cursor.execute(
        """
        SELECT s.user_id
        FROM fee_payments p
        JOIN students s ON s.student_id = p.student_id
        JOIN users u ON u.user_id = s.user_id
        WHERE p.payment_id = %s AND p.payment_status = 'success'
          AND s.status = 'active' AND u.is_active = 1
        """,
        (payment_id,),
    )
    row = cursor.fetchone()
    return int(row["user_id"]) if row else None


def attendance_session_context(cursor, faculty_id: int, session_id: int) -> dict | None:
    cursor.execute(
        """
        SELECT a.faculty_id, a.subject_id, a.semester_id, a.section, ses.session_date
        FROM attendance_sessions ses
        JOIN faculty_subject_assignments a ON a.assignment_id = ses.assignment_id
        WHERE ses.session_id = %s
        """,
        (session_id,),
    )
    return cursor.fetchone()
