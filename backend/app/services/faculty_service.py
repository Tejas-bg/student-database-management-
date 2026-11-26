"""Business logic for faculty CRUD with server-side permission enforcement."""

from __future__ import annotations

from app.db import get_cursor
from app.realtime.audit import record_audit
from app.realtime.events import queue_event
from app.realtime.publish import publish_committed_events
from app.realtime.scopes import faculty_room, role_room
from app.repositories import faculty_repository

# Roles allowed to manage (add/update/delete) faculty records.
MANAGE_ROLES = {"admin"}

# Roles allowed to view faculty records. Students use the assigned-faculty
# views elsewhere and are intentionally excluded from this management module.
VIEW_ROLES = {"admin", "faculty"}

# Sentinel hash for new faculty accounts (no real password set yet).
SENTINEL_PASSWORD_HASH = "!NO_LOGIN_HASH_SET"


def can_manage(role: str | None) -> bool:
    """Return True if the role can add/update/delete faculty records."""
    return role in MANAGE_ROLES


def can_view(role: str | None) -> bool:
    """Return True if the role can view faculty records."""
    return role in VIEW_ROLES


def is_own_record(
    role: str | None, current_faculty_id: int | None, faculty_id: int
) -> bool:
    """Return True if the faculty member is viewing their own record."""
    return (
        role == "faculty"
        and current_faculty_id is not None
        and current_faculty_id == faculty_id
    )


def _assert_references(cursor, department_id: int) -> None:
    """Reject foreign keys that do not resolve to an active reference row."""
    if not faculty_repository.department_exists(cursor, department_id):
        raise ValueError("Select an active department.")


def _publish(event_keys: list[str]) -> None:
    """Emit only after the caller's transaction has committed."""
    publish_committed_events(event_keys)


def list_faculty(
    role: str | None,
    *,
    current_faculty_id: int | None = None,
    search: str | None = None,
) -> list[dict]:
    """Return faculty visible to the requesting role."""
    if not can_view(role):
        return []
    with get_cursor() as cursor:
        return faculty_repository.list_faculty(
            cursor,
            role=role,
            current_faculty_id=current_faculty_id,
            search=search,
        )


def get_faculty(
    role: str | None,
    faculty_id: int,
    *,
    current_faculty_id: int | None = None,
) -> dict | None:
    """Return a single faculty record when the role is allowed to view it."""
    if not can_view(role):
        return None
    if role == "faculty" and not is_own_record(role, current_faculty_id, faculty_id):
        return None
    with get_cursor() as cursor:
        return faculty_repository.get_faculty(cursor, faculty_id)


def create_faculty(
    role: str | None,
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
    status: str = "active",
) -> int | None:
    """Create a faculty profile and its linked user account. Admin only.

    The user account uses the employee ID as its login identifier and a
    sentinel password hash; no password is ever simulated or invented.
    Returns the new ``faculty_id`` or ``None`` when not authorized.
    """
    if not can_manage(role):
        return None

    event_keys: list[str] = []
    with get_cursor(commit=True) as cursor:
        _assert_references(cursor, department_id)
        role_id = faculty_repository.role_id_for_code(cursor, "faculty")
        if role_id is None:
            raise ValueError("The faculty role is not configured.")

        cursor.execute(
            """
            INSERT INTO users
                (role_id, login_identifier, email, password_hash,
                 account_status, is_active, must_change_password)
            VALUES (%s, %s, %s, %s, 'pending_reset', 1, 1)
            """,
            (role_id, employee_id, email, SENTINEL_PASSWORD_HASH),
        )
        user_id = int(cursor.lastrowid)

        faculty_id = faculty_repository.create_faculty(
            cursor,
            user_id=user_id,
            department_id=department_id,
            employee_id=employee_id,
            first_name=first_name,
            last_name=last_name,
            designation=designation,
            qualification=qualification,
            email=email,
            phone=phone,
            date_of_joining=date_of_joining,
            status=status,
        )

        event_keys.append(
            queue_event(
                cursor,
                event_type="faculty.created",
                aggregate_type="faculty",
                aggregate_id=faculty_id,
                room=role_room("admin"),
                audience_scope="role",
                scope_key="admin",
                payload={
                    "faculty_id": faculty_id,
                    "action": "created",
                    "department_id": department_id,
                    "status": status,
                },
            )
        )
        record_audit(
            cursor=cursor,
            action="faculty.created",
            entity_type="faculty",
            entity_id=faculty_id,
            details={"department_id": department_id, "status": status},
        )
    _publish(event_keys)
    return faculty_id


def update_faculty(
    role: str | None,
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
) -> bool:
    """Update a faculty record and its login identity. Admin only."""
    if not can_manage(role):
        return False

    event_keys: list[str] = []
    with get_cursor(commit=True) as cursor:
        existing = faculty_repository.get_faculty(cursor, faculty_id)
        if existing is None:
            raise LookupError("Faculty record not found")
        _assert_references(cursor, department_id)

        faculty_repository.update_faculty(
            cursor,
            faculty_id,
            department_id=department_id,
            employee_id=employee_id,
            first_name=first_name,
            last_name=last_name,
            designation=designation,
            qualification=qualification,
            email=email,
            phone=phone,
            date_of_joining=date_of_joining,
            status=status,
        )
        if existing["user_id"] is not None:
            cursor.execute(
                "UPDATE users SET login_identifier = %s, email = %s WHERE user_id = %s",
                (employee_id, email, int(existing["user_id"])),
            )

        payload = {
            "faculty_id": faculty_id,
            "action": "updated",
            "status": status,
            "department_id": department_id,
        }
        # Staff are notified only on their own private room, never role:faculty.
        event_keys.append(
            queue_event(
                cursor,
                event_type="faculty.updated",
                aggregate_type="faculty",
                aggregate_id=faculty_id,
                room=role_room("admin"),
                audience_scope="role",
                scope_key="admin",
                payload=payload,
            )
        )
        event_keys.append(
            queue_event(
                cursor,
                event_type="faculty.updated",
                aggregate_type="faculty",
                aggregate_id=faculty_id,
                room=faculty_room(faculty_id),
                audience_scope="faculty",
                payload=payload,
            )
        )
        record_audit(
            cursor=cursor,
            action="faculty.updated",
            entity_type="faculty",
            entity_id=faculty_id,
            details={"status": status, "department_id": department_id},
        )
    _publish(event_keys)
    return True


def delete_faculty(role: str | None, faculty_id: int) -> bool:
    """Delete a faculty record and its linked user account. Admin only.

    Academic records with restrictive foreign keys (assignments, timetable
    slots) block deletion instead of being silently removed.
    """
    if not can_manage(role):
        return False

    event_keys: list[str] = []
    with get_cursor(commit=True) as cursor:
        existing = faculty_repository.get_faculty(cursor, faculty_id)
        if existing is None:
            raise LookupError("Faculty record not found")
        if faculty_repository.has_dependencies(cursor, faculty_id):
            raise ValueError(
                "This faculty member still has assignments or timetable slots. "
                "Set the record to inactive instead of deleting it."
            )
        user_id = existing["user_id"]

        faculty_repository.delete_faculty(cursor, faculty_id)
        if user_id is not None:
            cursor.execute("DELETE FROM users WHERE user_id = %s", (int(user_id),))

        # The deleted account can no longer authorize its private room, so only
        # administrators receive the notification.
        event_keys.append(
            queue_event(
                cursor,
                event_type="faculty.deleted",
                aggregate_type="faculty",
                aggregate_id=faculty_id,
                room=role_room("admin"),
                audience_scope="role",
                scope_key="admin",
                payload={"faculty_id": faculty_id, "action": "deleted"},
            )
        )
        record_audit(
            cursor=cursor,
            action="faculty.deleted",
            entity_type="faculty",
            entity_id=faculty_id,
            details={"user_id": int(user_id) if user_id is not None else None},
        )
    _publish(event_keys)
    return True


def list_departments() -> list[dict]:
    """Return active departments for dropdowns."""
    with get_cursor() as cursor:
        return faculty_repository.list_departments(cursor)
