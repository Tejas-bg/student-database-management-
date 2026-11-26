"""Business logic for student CRUD operations with permission enforcement."""

from __future__ import annotations

from app.db import get_cursor
from app.realtime.audit import record_audit
from app.realtime.events import queue_event
from app.realtime.publish import publish_committed_events
from app.realtime.scopes import role_room, student_room
from app.repositories import student_repository

# Roles allowed to manage (add/update/delete) student records
MANAGE_ROLES = {"admin"}

# Roles allowed to view/search student records
VIEW_ROLES = {"admin", "faculty", "student"}

# Sentinel hash for new student accounts (no real password set yet)
SENTINEL_PASSWORD_HASH = "!NO_LOGIN_HASH_SET"


def can_manage(role: str) -> bool:
    """Return True if the role can add/update/delete students."""
    return role in MANAGE_ROLES


def can_view(role: str) -> bool:
    """Return True if the role can view/search student records."""
    return role in VIEW_ROLES


def is_own_record(role: str, current_student_id: int | None, student_id: int) -> bool:
    """Return True if the student is viewing their own record."""
    return role == "student" and current_student_id is not None and current_student_id == student_id


def _assert_references(cursor, department_id: int, course_id: int) -> None:
    """Reject foreign keys that do not resolve to active reference rows."""
    if not student_repository.department_exists(cursor, department_id):
        raise ValueError("Select an active department.")
    if not student_repository.course_exists(cursor, course_id):
        raise ValueError("Select an active course.")


def _publish(event_keys: list[str]) -> None:
    """Emit only after the caller's transaction has committed."""
    publish_committed_events(event_keys)


def list_students(
    role: str,
    *,
    current_student_id: int | None = None,
    search: str | None = None,
) -> list[dict]:
    """Return students visible to the requesting role."""
    if not can_view(role):
        return []
    with get_cursor() as cursor:
        return student_repository.list_students(
            cursor,
            role=role,
            current_student_id=current_student_id,
            search=search,
        )


def get_student(
    role: str,
    student_id: int,
    *,
    current_student_id: int | None = None,
) -> dict | None:
    """Return a single student if the role is allowed to view it."""
    if not can_view(role):
        return None
    if role == "student" and not is_own_record(role, current_student_id, student_id):
        return None
    with get_cursor() as cursor:
        return student_repository.get_student(cursor, student_id)


def create_student(
    role: str,
    *,
    department_id: int,
    course_id: int,
    usn: str,
    first_name: str,
    last_name: str,
    date_of_birth: str | None,
    gender: str | None,
    email: str | None,
    phone: str | None,
    address_line1: str | None,
    city: str | None,
    state: str | None,
    pincode: str | None,
    admission_year: int,
    current_semester: int,
    status: str = "active",
) -> int | None:
    """Create a student record. Only admins may create students.

    Creates both the ``users`` account (with the USN as login identifier and a
    sentinel password hash) and the ``students`` profile in one transaction.
    Returns the new ``student_id`` or ``None`` if not authorized.
    """
    if not can_manage(role):
        return None

    event_keys: list[str] = []
    with get_cursor(commit=True) as cursor:
        _assert_references(cursor, department_id, course_id)
        role_id = student_repository.role_id_for_code(cursor, "student")
        if role_id is None:
            raise ValueError("The student role is not configured.")

        # 1. Create the user account
        cursor.execute(
            """
            INSERT INTO users
                (role_id, login_identifier, email, password_hash,
                 account_status, is_active, must_change_password)
            VALUES (%s, %s, %s, %s, 'pending_reset', 1, 1)
            """,
            (
                role_id,
                usn,
                email,
                SENTINEL_PASSWORD_HASH,
            ),
        )
        user_id = int(cursor.lastrowid)

        # 2. Create the student profile linked to the user
        student_id = student_repository.create_student(
            cursor,
            user_id=user_id,
            department_id=department_id,
            course_id=course_id,
            usn=usn,
            first_name=first_name,
            last_name=last_name,
            date_of_birth=date_of_birth,
            gender=gender,
            email=email,
            phone=phone,
            address_line1=address_line1,
            city=city,
            state=state,
            pincode=pincode,
            admission_year=admission_year,
            current_semester=current_semester,
            status=status,
        )

        # 3. Queue a minimal admin notification and an audit row in the same
        #    transaction. No name, USN, email or contact data is broadcast.
        event_keys.append(
            queue_event(
                cursor,
                event_type="student.created",
                aggregate_type="student",
                aggregate_id=student_id,
                room=role_room("admin"),
                audience_scope="role",
                scope_key="admin",
                payload={
                    "student_id": student_id,
                    "action": "created",
                    "department_id": department_id,
                    "course_id": course_id,
                    "status": status,
                },
            )
        )
        record_audit(
            cursor=cursor,
            action="student.created",
            entity_type="student",
            entity_id=student_id,
            details={"department_id": department_id, "course_id": course_id, "status": status},
        )
    _publish(event_keys)
    return student_id


def update_student(
    role: str,
    student_id: int,
    *,
    current_student_id: int | None = None,
    department_id: int,
    course_id: int,
    usn: str,
    first_name: str,
    last_name: str,
    date_of_birth: str | None,
    gender: str | None,
    email: str | None,
    phone: str | None,
    address_line1: str | None,
    city: str | None,
    state: str | None,
    pincode: str | None,
    admission_year: int,
    current_semester: int,
    status: str,
) -> bool:
    """Update a student record. Only admins may update."""
    if not can_manage(role):
        return False

    event_keys: list[str] = []
    with get_cursor(commit=True) as cursor:
        existing = student_repository.get_student(cursor, student_id)
        if existing is None:
            raise LookupError("Student record not found")
        _assert_references(cursor, department_id, course_id)

        # Update the student profile
        student_repository.update_student(
            cursor,
            student_id,
            department_id=department_id,
            course_id=course_id,
            usn=usn,
            first_name=first_name,
            last_name=last_name,
            date_of_birth=date_of_birth,
            gender=gender,
            email=email,
            phone=phone,
            address_line1=address_line1,
            city=city,
            state=state,
            pincode=pincode,
            admission_year=admission_year,
            current_semester=current_semester,
            status=status,
        )
        # Keep the user login_identifier in sync with the USN
        user_id = int(existing["user_id"])
        cursor.execute(
            "UPDATE users SET login_identifier = %s, email = %s WHERE user_id = %s",
            (usn, email, user_id),
        )

        payload = {
            "student_id": student_id,
            "action": "updated",
            "status": status,
            "current_semester": current_semester,
        }
        # Admins need to refresh their lists; the student is notified only on
        # their own private room. Never broadcast to role:student or faculty.
        event_keys.append(
            queue_event(
                cursor,
                event_type="student.updated",
                aggregate_type="student",
                aggregate_id=student_id,
                room=role_room("admin"),
                audience_scope="role",
                scope_key="admin",
                payload=payload,
            )
        )
        event_keys.append(
            queue_event(
                cursor,
                event_type="student.updated",
                aggregate_type="student",
                aggregate_id=student_id,
                room=student_room(student_id),
                audience_scope="student",
                payload=payload,
            )
        )
        record_audit(
            cursor=cursor,
            action="student.updated",
            entity_type="student",
            entity_id=student_id,
            details={
                "status": status,
                "current_semester": current_semester,
                "department_id": department_id,
                "course_id": course_id,
            },
        )
    _publish(event_keys)
    return True


def delete_student(role: str, student_id: int) -> bool:
    """Delete a student record and its linked user account. Only admins may delete."""
    if not can_manage(role):
        return False

    event_keys: list[str] = []
    with get_cursor(commit=True) as cursor:
        existing = student_repository.get_student(cursor, student_id)
        if existing is None:
            raise LookupError("Student record not found")
        user_id = int(existing["user_id"])

        student_repository.delete_student(cursor, student_id)
        cursor.execute("DELETE FROM users WHERE user_id = %s", (user_id,))

        # The deleted account can no longer authorize a private room, so only
        # administrators receive this minimal notification.
        event_keys.append(
            queue_event(
                cursor,
                event_type="student.deleted",
                aggregate_type="student",
                aggregate_id=student_id,
                room=role_room("admin"),
                audience_scope="role",
                scope_key="admin",
                payload={"student_id": student_id, "action": "deleted"},
            )
        )
        record_audit(
            cursor=cursor,
            action="student.deleted",
            entity_type="student",
            entity_id=student_id,
            details={"user_id": user_id},
        )
    _publish(event_keys)
    return True


def list_departments() -> list[dict]:
    """Return active departments for dropdowns."""
    with get_cursor() as cursor:
        return student_repository.list_departments(cursor)


def list_courses() -> list[dict]:
    """Return active courses for dropdowns."""
    with get_cursor() as cursor:
        return student_repository.list_courses(cursor)