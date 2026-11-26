"""Server-side authorization for Socket.IO rooms and outbox events."""

from __future__ import annotations

import re
from typing import Any, Mapping

from flask import session

from app.db import get_cursor

ROLE_ROOM_RE = re.compile(r"^role:(admin|faculty|student)$")
USER_ROOM_RE = re.compile(r"^user:(\d+)$")
STUDENT_ROOM_RE = re.compile(r"^student:(\d+)$")
FACULTY_ROOM_RE = re.compile(r"^faculty:(\d+)$")
SUBJECT_ROOM_RE = re.compile(
    r"^subject:(\d+):semester:(\d+):section:([A-Za-z0-9_-]{1,10})$"
)


def session_user() -> dict[str, Any] | None:
    """Return only identity facts stored in the signed server session."""
    user_id = session.get("user_id")
    if not user_id:
        return None
    return {
        "user_id": int(user_id),
        "role": session.get("role"),
        "student_id": session.get("student_id"),
        "faculty_id": session.get("faculty_id"),
        "display_name": session.get("display_name"),
    }


def role_room(role: str) -> str:
    return f"role:{role}"


def user_room(user_id: int) -> str:
    return f"user:{int(user_id)}"


def student_room(student_id: int) -> str:
    return f"student:{int(student_id)}"


def faculty_room(faculty_id: int) -> str:
    return f"faculty:{int(faculty_id)}"


def subject_room(subject_id: int, semester_id: int, section: str) -> str:
    return f"subject:{int(subject_id)}:semester:{int(semester_id)}:section:{section}"


def rooms_for_user(user: Mapping[str, Any]) -> list[str]:
    """Rooms joined automatically at Socket.IO connect time."""
    rooms = [role_room(str(user.get("role"))), user_room(int(user["user_id"]))]
    if user.get("faculty_id"):
        rooms.append(faculty_room(int(user["faculty_id"])))
    if user.get("student_id"):
        rooms.append(student_room(int(user["student_id"])))
    return rooms


def verify_subject_access(
    user: Mapping[str, Any],
    subject_id: int,
    semester_id: int,
    section: str,
    *,
    cursor=None,
) -> bool:
    """Verify that a user is entitled to a subject/semester/section room."""
    role = user.get("role")
    if role == "admin":
        return True

    owns_cursor = cursor is None
    if owns_cursor:
        context = get_cursor()
        cursor = context.__enter__()
    try:
        if role == "faculty" and user.get("faculty_id"):
            cursor.execute(
                """
                SELECT COUNT(*) AS allowed
                FROM faculty_subject_assignments
                WHERE faculty_id = %s AND subject_id = %s AND semester_id = %s
                  AND section = %s
                """,
                (user["faculty_id"], subject_id, semester_id, section),
            )
            row = cursor.fetchone()
            return bool(row and int(row.get("allowed", 0)) > 0)
        if role == "student" and user.get("student_id"):
            cursor.execute(
                """
                SELECT COUNT(*) AS allowed
                FROM student_enrolments
                WHERE student_id = %s AND subject_id = %s AND semester_id = %s
                  AND section = %s
                """,
                (user["student_id"], subject_id, semester_id, section),
            )
            row = cursor.fetchone()
            return bool(row and int(row.get("allowed", 0)) > 0)
        return False
    finally:
        if owns_cursor:
            context.__exit__(None, None, None)


def authorize_room(
    user: Mapping[str, Any] | None,
    room: str | None,
    *,
    cursor=None,
) -> bool:
    """Return True only when this authenticated user may subscribe to ``room``."""
    if not user or not user.get("user_id") or not room or not isinstance(room, str):
        return False

    match = ROLE_ROOM_RE.match(room)
    if match:
        return match.group(1) == user.get("role")

    match = USER_ROOM_RE.match(room)
    if match:
        return int(match.group(1)) == int(user["user_id"])

    # Private academic rooms are never joined by role-wide broadcasts. Only the
    # linked account may subscribe.
    match = STUDENT_ROOM_RE.match(room)
    if match:
        return (
            user.get("role") == "student"
            and user.get("student_id") is not None
            and int(match.group(1)) == int(user["student_id"])
        )

    match = FACULTY_ROOM_RE.match(room)
    if match:
        return (
            user.get("role") == "faculty"
            and user.get("faculty_id") is not None
            and int(match.group(1)) == int(user["faculty_id"])
        )

    match = SUBJECT_ROOM_RE.match(room)
    if match:
        subject_id, semester_id, section = int(match.group(1)), int(match.group(2)), match.group(3)
        return verify_subject_access(
            user, subject_id, semester_id, section, cursor=cursor
        )

    return False


def room_audience(room: str) -> tuple[str, str]:
    """Derive outbox indexing fields from a validated room name."""
    if not room or ":" not in room:
        raise ValueError("invalid room")
    prefix, key = room.split(":", 1)
    return prefix[:40], room[:160]
