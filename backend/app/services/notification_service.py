"""Announcement lifecycle, targeted delivery and notification inbox logic.

All writes happen in one MySQL transaction. Outbox rows are queued inside that
transaction and emitted only after it commits. Event payloads contain IDs and
counts only; announcement text is fetched by the browser over authenticated
HTTP, never from a Socket.IO broadcast.
"""

from __future__ import annotations

from typing import Any, Mapping

from flask import has_request_context, session

from app.db import get_cursor
from app.realtime.audit import record_audit
from app.realtime.events import queue_event
from app.realtime.publish import publish_committed_events
from app.realtime.scopes import role_room, user_room
from app.repositories import notification_repository as repo

ADMIN_ROLE = "admin"
FACULTY_ROLE = "faculty"
STUDENT_ROLE = "student"


def _actor() -> tuple[int | None, str | None, int | None]:
    if not has_request_context():
        return None, None, None
    user_id = session.get("user_id")
    role = session.get("role")
    faculty_id = session.get("faculty_id")
    return (
        int(user_id) if user_id else None,
        role,
        int(faculty_id) if faculty_id else None,
    )


def _require_admin(role: str | None) -> None:
    if role != ADMIN_ROLE:
        raise PermissionError("Only an administrator may perform this action")


def _require_faculty(role: str | None, faculty_id: int | None) -> int:
    if role != FACULTY_ROLE or not faculty_id:
        raise PermissionError("An assigned faculty account is required")
    return int(faculty_id)


def _target_role_for(targets: list[dict[str, Any]], role: str) -> str:
    if role == FACULTY_ROLE:
        return STUDENT_ROLE
    declared = {target.get("target_role") for target in targets if target.get("target_role")}
    if len(declared) == 1 and declared <= {STUDENT_ROLE, FACULTY_ROLE, ADMIN_ROLE}:
        return declared.pop()
    return STUDENT_ROLE


def _validate_targets(cursor, role: str, faculty_id: int | None,
                      targets: list[dict[str, Any]]) -> None:
    for target in targets:
        if not repo.target_exists(cursor, target):
            raise LookupError("One or more audience references do not exist or are inactive.")
        if role == FACULTY_ROLE:
            assignment = repo.faculty_assignment(cursor, _require_faculty(role, faculty_id), target)
            if not assignment:
                raise PermissionError("This subject, semester and section is not assigned to you.")
        if role == ADMIN_ROLE and target["target_type"] in {"user", "role"}:
            expected = target.get("target_role")
            if target["target_type"] == "user":
                actual = repo.user_role_code(cursor, target["target_user_id"])
                if actual != expected:
                    raise ValueError("The selected user role does not match the account role.")


def _queue_event(cursor, event_keys: list[str], *, event_type: str,
                 notification_id: int, user_ids: list[int]) -> None:
    action = event_type.rsplit(".", 1)[-1]
    payload = {
        "notification_id": notification_id,
        "action": action,
        "recipient_count": len(user_ids),
    }
    event_keys.append(
        queue_event(
            cursor,
            event_type=event_type,
            aggregate_type="notification",
            aggregate_id=notification_id,
            room=role_room(ADMIN_ROLE),
            audience_scope="role",
            scope_key=ADMIN_ROLE,
            payload=payload,
        )
    )
    for user_id in user_ids:
        event_keys.append(
            queue_event(
                cursor,
                event_type=event_type,
                aggregate_type="notification",
                aggregate_id=notification_id,
                room=user_room(user_id),
                audience_scope="user",
                scope_key=str(user_id),
                payload=payload,
            )
        )


def _create_validated(cleaned: Mapping[str, Any], targets: list[dict[str, Any]],
                      *, role: str) -> dict[str, Any]:
    user_id, _, faculty_id = _actor()
    with get_cursor(commit=True) as cursor:
        _validate_targets(cursor, role, faculty_id, targets)
        recipients = repo.resolve_recipients(cursor, targets)
        notification_id = repo.insert_notification(
            cursor,
            sender_user_id=user_id,
            target_role=_target_role_for(targets, role),
            title=cleaned["title"],
            message=cleaned["message"],
            category=cleaned["category"],
            priority=cleaned["priority"],
            expires_at=cleaned.get("expires_at"),
        )
        for target in targets:
            repo.insert_target(cursor, notification_id, target)
        repo.insert_deliveries(cursor, notification_id, recipients)
        event_keys: list[str] = []
        _queue_event(cursor, event_keys, event_type="notification.created",
                     notification_id=notification_id, user_ids=recipients)
        record_audit(
            cursor=cursor,
            action="notification.announcement_created",
            entity_type="announcement",
            entity_id=notification_id,
            details={"category": cleaned["category"], "recipient_count": len(recipients)},
        )
    publish_committed_events(event_keys)
    return {"notification_id": notification_id, "recipient_count": len(recipients)}


def create_announcement(role: str | None, form: Mapping[str, Any]) -> dict[str, Any]:
    """Create an announcement. Admin and assigned faculty are allowed."""
    from app.validators.notification_validator import validate_announcement_form

    if role not in {ADMIN_ROLE, FACULTY_ROLE}:
        raise PermissionError("Only an administrator or faculty member may create announcements.")
    cleaned, errors = validate_announcement_form(form, role)
    if errors:
        raise ValueError("; ".join(errors))
    return _create_validated(cleaned, cleaned["targets"], role=role)


def _require_notification_access(cursor, notification_id: int) -> dict:
    """Return a notification only when the caller owns it (or is an admin)."""
    notification = repo.get_notification(cursor, notification_id)
    if notification is None:
        raise LookupError("Announcement not found.")
    user_id, role, _ = _actor()
    if role == ADMIN_ROLE:
        return notification
    if role == FACULTY_ROLE and user_id and notification["sender_user_id"] == user_id:
        return notification
    raise PermissionError("You may only manage your own announcements.")


def _can_manage(cursor, notification_id: int) -> dict:
    """Authorize a write; archived announcements remain readable but immutable."""
    notification = _require_notification_access(cursor, notification_id)
    if notification["archive_id"] is not None:
        raise PermissionError("An archived announcement cannot be changed.")
    return notification


def edit_announcement(role: str | None, notification_id: int,
                      form: Mapping[str, Any]) -> dict[str, Any]:
    from app.validators.notification_validator import validate_announcement_form

    if role not in {ADMIN_ROLE, FACULTY_ROLE}:
        raise PermissionError("Only an administrator or faculty member may edit announcements.")
    _, _, faculty_id = _actor()
    with get_cursor(commit=True) as cursor:
        # Check ownership and archive state before validating submitted content so
        # unauthorized callers cannot probe validation rules for another notice.
        _can_manage(cursor, notification_id)
        cleaned, errors = validate_announcement_form(form, role)
        if errors:
            raise ValueError("; ".join(errors))
        _validate_targets(cursor, role, faculty_id, cleaned["targets"])
        recipients = repo.resolve_recipients(cursor, cleaned["targets"])
        repo.update_notification(cursor, notification_id, cleaned)
        repo.delete_targets(cursor, notification_id)
        for target in cleaned["targets"]:
            repo.insert_target(cursor, notification_id, target)
        repo.insert_deliveries(cursor, notification_id, recipients)
        repo.prune_deliveries(cursor, notification_id, recipients)
        event_keys: list[str] = []
        _queue_event(cursor, event_keys, event_type="notification.updated",
                     notification_id=notification_id, user_ids=recipients)
        record_audit(
            cursor=cursor,
            action="notification.announcement_updated",
            entity_type="announcement",
            entity_id=notification_id,
            details={"recipient_count": len(recipients)},
        )
    publish_committed_events(event_keys)
    return {"notification_id": notification_id, "recipient_count": len(recipients)}


def archive_announcement(role: str | None, notification_id: int,
                         form: Mapping[str, Any] | None = None) -> dict[str, Any]:
    from app.validators.notification_validator import validate_archive_form

    if role not in {ADMIN_ROLE, FACULTY_ROLE}:
        raise PermissionError("Only an administrator or faculty member may archive announcements.")
    reason, errors = validate_archive_form(form or {})
    if errors:
        raise ValueError("; ".join(errors))
    user_id, _, _ = _actor()
    with get_cursor(commit=True) as cursor:
        _can_manage(cursor, notification_id)
        recipients = repo.recipient_user_ids(cursor, notification_id)
        repo.archive(cursor, notification_id, user_id, reason["reason"])
        event_keys: list[str] = []
        _queue_event(cursor, event_keys, event_type="notification.archived",
                     notification_id=notification_id, user_ids=recipients)
        record_audit(
            cursor=cursor,
            action="notification.announcement_archived",
            entity_type="announcement",
            entity_id=notification_id,
            details={"recipient_count": len(recipients)},
        )
    publish_committed_events(event_keys)
    return {"notification_id": notification_id, "archived": True}


def options() -> dict[str, Any]:
    user_id, role, faculty_id = _actor()
    if role not in {ADMIN_ROLE, FACULTY_ROLE}:
        raise PermissionError("Announcement options are available to admin and faculty only.")
    with get_cursor() as cursor:
        return repo.options(cursor, role=role, faculty_id=faculty_id)


def list_announcements() -> list[dict]:
    user_id, role, _ = _actor()
    if role not in {ADMIN_ROLE, FACULTY_ROLE}:
        raise PermissionError("Students cannot manage announcements.")
    with get_cursor() as cursor:
        return repo.list_announcements(cursor, role=role, user_id=user_id)


def inbox(filters: Mapping[str, Any] | None = None, limit: int = 50,
          offset: int = 0) -> list[dict]:
    user_id, _, _ = _actor()
    if not user_id:
        raise PermissionError("A signed-in account is required.")
    with get_cursor() as cursor:
        return repo.inbox(cursor, user_id, filters, limit, offset)


def unread_count() -> int:
    user_id, _, _ = _actor()
    if not user_id:
        return 0
    with get_cursor() as cursor:
        return repo.unread_count(cursor, user_id)


def mark_read(notification_id: int) -> dict[str, Any]:
    user_id, _, _ = _actor()
    if not user_id:
        raise PermissionError("A signed-in account is required.")
    event_keys: list[str] = []
    with get_cursor(commit=True) as cursor:
        changed = repo.mark_read(cursor, notification_id, user_id)
        if changed:
            event_keys.append(
                queue_event(
                    cursor,
                    event_type="notification.read",
                    aggregate_type="notification",
                    aggregate_id=notification_id,
                    room=user_room(user_id),
                    audience_scope="user",
                    scope_key=str(user_id),
                    payload={"notification_id": notification_id, "action": "read"},
                )
            )
    publish_committed_events(event_keys)
    return {"notification_id": notification_id, "read": True, "changed": changed}


def stats(notification_id: int) -> dict[str, Any]:
    user_id, role, _ = _actor()
    if role not in {ADMIN_ROLE, FACULTY_ROLE}:
        raise PermissionError("Delivery statistics are restricted to admin and faculty.")
    with get_cursor() as cursor:
        notification = _require_notification_access(cursor, notification_id)
        result = repo.stats(cursor, notification_id)
    result["archived"] = notification["archive_id"] is not None
    return result


# ---------------------------------------------------------------------------
# Explicit, authorized triggers for operational notices.
#
# These functions derive recipients from stored Phase 3/7/8 facts. They are
# deliberately not wired into those completed services so their transactional
# and event contracts remain unchanged; an authorized admin or faculty member
# triggers them from the notification workspace.
# ---------------------------------------------------------------------------


def create_exam_result_notification(exam_id: int) -> dict[str, Any]:
    _require_admin(_actor()[1])
    with get_cursor() as cursor:
        recipients, subject_id, semester_id = repo.exam_publication_recipients(cursor, exam_id)
    if not recipients:
        raise LookupError("No published result recipients were found for this examination.")
    targets = [
        {"target_type": "user", "target_role": STUDENT_ROLE, "target_user_id": user_id,
         "department_id": None, "course_id": None, "semester_id": semester_id,
         "section": None, "subject_id": subject_id}
        for user_id in recipients
    ]
    cleaned = {
        "title": "Semester result published",
        "message": "Your result for a semester examination is now available. Open Semester Results to review it.",
        "category": "exam",
        "priority": "normal",
        "expires_at": None,
    }
    return _create_validated(cleaned, targets, role=ADMIN_ROLE)


def create_fee_verification_notification(payment_id: int) -> dict[str, Any]:
    _require_admin(_actor()[1])
    with get_cursor() as cursor:
        user_id = repo.verified_payment_recipient(cursor, payment_id)
    if not user_id:
        raise LookupError("No verified payment recipient was found.")
    targets = [{
        "target_type": "user", "target_role": STUDENT_ROLE, "target_user_id": user_id,
        "department_id": None, "course_id": None, "semester_id": None,
        "section": None, "subject_id": None,
    }]
    cleaned = {
        "title": "Fee payment verified",
        "message": "A fee payment linked to your account has been verified. Open Fee Details for your current balance.",
        "category": "fees",
        "priority": "normal",
        "expires_at": None,
    }
    return _create_validated(cleaned, targets, role=ADMIN_ROLE)


def create_attendance_notification(session_id: int) -> dict[str, Any]:
    _, role, faculty_id = _actor()
    faculty_id = _require_faculty(role, faculty_id)
    with get_cursor() as cursor:
        context = repo.attendance_session_context(cursor, faculty_id, session_id)
    if not context:
        raise PermissionError("This attendance session is not assigned to you.")
    targets = [{
        "target_type": "subject",
        "target_role": STUDENT_ROLE,
        "target_user_id": None,
        "department_id": None,
        "course_id": None,
        "semester_id": int(context["semester_id"]),
        "section": str(context["section"]),
        "subject_id": int(context["subject_id"]),
    }]
    cleaned = {
        "title": "Attendance session recorded",
        "message": "Attendance for one of your assigned classes has been recorded. Open Attendance to review your record.",
        "category": "attendance",
        "priority": "normal",
        "expires_at": None,
    }
    return _create_validated(cleaned, targets, role=FACULTY_ROLE)
