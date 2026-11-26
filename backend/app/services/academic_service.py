"""Business logic for course and subject management.

Only administrators may change academic structure. Faculty and students receive
read-only lists scoped to their own assignments and enrolments. All writes occur
in one MySQL transaction, write an audit row and a scoped outbox event, and are
published only after the transaction commits.
"""

from __future__ import annotations

from app.db import get_cursor
from app.realtime.audit import record_audit
from app.realtime.events import queue_event
from app.realtime.publish import publish_committed_events
from app.realtime.scopes import role_room
from app.repositories import academic_repository

MANAGE_ROLES = {"admin"}
VIEW_ROLES = {"admin", "faculty", "student"}


def can_manage(role: str | None) -> bool:
    """Return True if the role may add/update/delete academic records."""
    return role in MANAGE_ROLES


def can_view(role: str | None) -> bool:
    """Return True if the role may read academic records."""
    return role in VIEW_ROLES


def _publish(event_keys: list[str]) -> None:
    """Emit only after the caller's transaction has committed."""
    publish_committed_events(event_keys)


def _admin_event(
    cursor,
    event_keys: list[str],
    *,
    event_type: str,
    aggregate_id: int,
    payload: dict,
) -> None:
    """Queue an admin-scoped, sanitized structural-change event."""
    event_keys.append(
        queue_event(
            cursor,
            event_type=event_type,
            aggregate_type=event_type.split(".", 1)[0],
            aggregate_id=aggregate_id,
            room=role_room("admin"),
            audience_scope="role",
            scope_key="admin",
            payload=payload,
        )
    )


def list_departments() -> list[dict]:
    """Return active departments for dropdowns."""
    with get_cursor() as cursor:
        return academic_repository.list_departments(cursor)


def list_active_courses() -> list[dict]:
    """Return active courses for subject dropdowns."""
    with get_cursor() as cursor:
        return academic_repository.list_active_courses(cursor)


# ---------------------------------------------------------------------------
# Courses
# ---------------------------------------------------------------------------


def list_courses(
    role: str | None,
    *,
    current_faculty_id: int | None = None,
    current_student_id: int | None = None,
    search: str | None = None,
) -> list[dict]:
    """Return courses visible to the requesting role."""
    if not can_view(role):
        return []
    with get_cursor() as cursor:
        return academic_repository.list_courses(
            cursor,
            role=role,
            current_faculty_id=current_faculty_id,
            current_student_id=current_student_id,
            search=search,
        )


def get_course(
    role: str | None,
    course_id: int,
    *,
    current_faculty_id: int | None = None,
    current_student_id: int | None = None,
) -> dict | None:
    """Return one course only when the role is entitled to read it."""
    if not can_view(role):
        return None
    with get_cursor() as cursor:
        if not academic_repository.is_course_visible(
            cursor,
            course_id,
            role=role,
            current_faculty_id=current_faculty_id,
            current_student_id=current_student_id,
        ):
            return None
        return academic_repository.get_course(cursor, course_id)


def create_course(role: str | None, *, department_id: int, **fields) -> int | None:
    """Create a course (admin only)."""
    if not can_manage(role):
        return None

    event_keys: list[str] = []
    with get_cursor(commit=True) as cursor:
        if not academic_repository.department_exists(cursor, department_id):
            raise ValueError("Select an active department.")
        course_id = academic_repository.create_course(
            cursor, department_id=department_id, **fields
        )
        _admin_event(
            cursor,
            event_keys,
            event_type="course.created",
            aggregate_id=course_id,
            payload={
                "course_id": course_id,
                "action": "created",
                "department_id": department_id,
                "status": fields["status"],
            },
        )
        record_audit(
            cursor=cursor,
            action="course.created",
            entity_type="course",
            entity_id=course_id,
            details={"department_id": department_id, "status": fields["status"]},
        )
    _publish(event_keys)
    return course_id


def update_course(role: str | None, course_id: int, *, department_id: int, **fields) -> bool:
    """Update a course (admin only)."""
    if not can_manage(role):
        return False

    event_keys: list[str] = []
    with get_cursor(commit=True) as cursor:
        existing = academic_repository.get_course(cursor, course_id)
        if existing is None:
            raise LookupError("Course not found")
        if not academic_repository.department_exists(cursor, department_id):
            raise ValueError("Select an active department.")
        highest = academic_repository.max_subject_semester(cursor, course_id)
        if highest is not None and highest > fields["duration_semesters"]:
            raise ValueError(
                "Duration cannot be shorter than the highest configured subject semester."
            )

        academic_repository.update_course(
            cursor, course_id, department_id=department_id, **fields
        )
        _admin_event(
            cursor,
            event_keys,
            event_type="course.updated",
            aggregate_id=course_id,
            payload={
                "course_id": course_id,
                "action": "updated",
                "department_id": department_id,
                "status": fields["status"],
            },
        )
        record_audit(
            cursor=cursor,
            action="course.updated",
            entity_type="course",
            entity_id=course_id,
            details={"status": fields["status"], "department_id": department_id},
        )
    _publish(event_keys)
    return True


def delete_course(role: str | None, course_id: int) -> bool:
    """Delete a course when no academic records still reference it (admin only)."""
    if not can_manage(role):
        return False

    event_keys: list[str] = []
    with get_cursor(commit=True) as cursor:
        if academic_repository.get_course(cursor, course_id) is None:
            raise LookupError("Course not found")
        if academic_repository.course_has_dependencies(cursor, course_id):
            raise ValueError(
                "This course still has semesters, subjects, students or fee structures. "
                "Set it to inactive instead of deleting it."
            )
        academic_repository.delete_course(cursor, course_id)
        _admin_event(
            cursor,
            event_keys,
            event_type="course.deleted",
            aggregate_id=course_id,
            payload={"course_id": course_id, "action": "deleted"},
        )
        record_audit(
            cursor=cursor,
            action="course.deleted",
            entity_type="course",
            entity_id=course_id,
        )
    _publish(event_keys)
    return True


# ---------------------------------------------------------------------------
# Subjects
# ---------------------------------------------------------------------------


def list_subjects(
    role: str | None,
    *,
    current_faculty_id: int | None = None,
    current_student_id: int | None = None,
    search: str | None = None,
    course_id: int | None = None,
) -> list[dict]:
    """Return subjects visible to the requesting role."""
    if not can_view(role):
        return []
    with get_cursor() as cursor:
        return academic_repository.list_subjects(
            cursor,
            role=role,
            current_faculty_id=current_faculty_id,
            current_student_id=current_student_id,
            search=search,
            course_id=course_id,
        )


def get_subject(
    role: str | None,
    subject_id: int,
    *,
    current_faculty_id: int | None = None,
    current_student_id: int | None = None,
) -> dict | None:
    """Return one subject only when the role is entitled to read it."""
    if not can_view(role):
        return None
    with get_cursor() as cursor:
        if not academic_repository.is_subject_visible(
            cursor,
            subject_id,
            role=role,
            current_faculty_id=current_faculty_id,
            current_student_id=current_student_id,
        ):
            return None
        return academic_repository.get_subject(cursor, subject_id)


def _assert_subject_references(cursor, course_id: int, department_id: int, semester: int) -> None:
    """Validate that the course/department references and semester are consistent."""
    if not academic_repository.course_exists(cursor, course_id):
        raise ValueError("Select an active course.")
    if not academic_repository.department_exists(cursor, department_id):
        raise ValueError("Select an active department.")
    duration = academic_repository.course_duration(cursor, course_id)
    if duration is None or semester > duration:
        raise ValueError("Semester number cannot exceed the course duration.")


def create_subject(
    role: str | None,
    *,
    course_id: int,
    department_id: int,
    semester_number: int,
    **fields,
) -> int | None:
    """Create a subject (admin only)."""
    if not can_manage(role):
        return None

    event_keys: list[str] = []
    with get_cursor(commit=True) as cursor:
        _assert_subject_references(cursor, course_id, department_id, semester_number)
        subject_id = academic_repository.create_subject(
            cursor,
            course_id=course_id,
            department_id=department_id,
            semester_number=semester_number,
            **fields,
        )
        _admin_event(
            cursor,
            event_keys,
            event_type="subject.created",
            aggregate_id=subject_id,
            payload={
                "subject_id": subject_id,
                "action": "created",
                "course_id": course_id,
                "department_id": department_id,
                "semester_number": semester_number,
                "status": fields["status"],
            },
        )
        record_audit(
            cursor=cursor,
            action="subject.created",
            entity_type="subject",
            entity_id=subject_id,
            details={
                "course_id": course_id,
                "department_id": department_id,
                "semester_number": semester_number,
                "status": fields["status"],
            },
        )
    _publish(event_keys)
    return subject_id


def update_subject(
    role: str | None,
    subject_id: int,
    *,
    course_id: int,
    department_id: int,
    semester_number: int,
    **fields,
) -> bool:
    """Update a subject (admin only)."""
    if not can_manage(role):
        return False

    event_keys: list[str] = []
    with get_cursor(commit=True) as cursor:
        existing = academic_repository.get_subject(cursor, subject_id)
        if existing is None:
            raise LookupError("Subject not found")
        _assert_subject_references(cursor, course_id, department_id, semester_number)
        if (
            int(existing["course_id"]) != course_id
            or int(existing["semester_number"]) != semester_number
        ) and academic_repository.subject_has_dependencies(cursor, subject_id):
            raise ValueError(
                "Cannot change the course or semester of a subject that has "
                "enrolments, assignments, timetable slots or exam records."
            )

        academic_repository.update_subject(
            cursor,
            subject_id,
            course_id=course_id,
            department_id=department_id,
            semester_number=semester_number,
            **fields,
        )
        _admin_event(
            cursor,
            event_keys,
            event_type="subject.updated",
            aggregate_id=subject_id,
            payload={
                "subject_id": subject_id,
                "action": "updated",
                "course_id": course_id,
                "department_id": department_id,
                "semester_number": semester_number,
                "status": fields["status"],
            },
        )
        record_audit(
            cursor=cursor,
            action="subject.updated",
            entity_type="subject",
            entity_id=subject_id,
            details={
                "course_id": course_id,
                "department_id": department_id,
                "status": fields["status"],
            },
        )
    _publish(event_keys)
    return True


def delete_subject(role: str | None, subject_id: int) -> bool:
    """Delete a subject when no academic records still reference it (admin only)."""
    if not can_manage(role):
        return False

    event_keys: list[str] = []
    with get_cursor(commit=True) as cursor:
        if academic_repository.get_subject(cursor, subject_id) is None:
            raise LookupError("Subject not found")
        if academic_repository.subject_has_dependencies(cursor, subject_id):
            raise ValueError(
                "This subject still has enrolments, assignments, timetable slots "
                "or exam records. Set it to inactive instead of deleting it."
            )
        academic_repository.delete_subject(cursor, subject_id)
        _admin_event(
            cursor,
            event_keys,
            event_type="subject.deleted",
            aggregate_id=subject_id,
            payload={"subject_id": subject_id, "action": "deleted"},
        )
        record_audit(
            cursor=cursor,
            action="subject.deleted",
            entity_type="subject",
            entity_id=subject_id,
        )
    _publish(event_keys)
    return True
