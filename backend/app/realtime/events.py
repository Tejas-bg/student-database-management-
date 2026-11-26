"""Event names, payload sanitization and outbox write helpers."""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping

from app.db import get_cursor

NAMESPACE = "/realtime"
EVENT_CONNECTED = "realtime:connected"
EVENT_EVENT = "realtime:event"
EVENT_SUBSCRIBED = "realtime:subscribed"
EVENT_DENIED = "realtime:denied"
EVENT_CATCHUP = "realtime:catchup"
EVENT_PONG = "realtime:pong"

EVENT_TYPE_RE = re.compile(r"^[a-z][a-z0-9_.-]{2,99}$")

# These keys must never leave the server in a Socket.IO payload, even if a
# future module accidentally passes a full ORM/dictionary row to queue_event().
SENSITIVE_KEY_PARTS = (
    "password", "hash", "token", "secret", "usn", "email", "phone",
    "mobile", "address", "dob", "guardian", "aadhaar", "ssn", "mark",
    "grade", "fee", "amount", "balance", "salary", "personal",
)


def utc_naive_string() -> str:
    """Return a MySQL DATETIME-compatible UTC timestamp string."""
    return datetime.now(timezone.utc).replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S.%f")


def new_event_key() -> str:
    return str(uuid.uuid4())


def sanitize_event_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Recursively remove keys that could expose confidential student data."""
    if not isinstance(payload, Mapping):
        return {}
    result: dict[str, Any] = {}
    for key, value in payload.items():
        key = str(key)
        lower = key.lower()
        if any(part in lower for part in SENSITIVE_KEY_PARTS):
            continue
        if isinstance(value, Mapping):
            result[key] = sanitize_event_payload(value)
        elif isinstance(value, (list, tuple)):
            result[key] = [
                sanitize_event_payload(item)
                if isinstance(item, Mapping)
                else item
                for item in value
            ]
        elif isinstance(value, (str, int, float, bool)) or value is None:
            result[key] = value
    return result


def dedupe_events(events: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Remove repeated events by event_id while retaining first-seen order."""
    seen: set[Any] = set()
    unique: list[dict[str, Any]] = []
    for event in events:
        event_id = event.get("event_id")
        if event_id in seen:
            continue
        seen.add(event_id)
        unique.append(dict(event))
    return unique


def queue_event(
    cursor,
    *,
    event_type: str,
    aggregate_type: str,
    aggregate_id: str | int,
    room: str,
    audience_scope: str,
    scope_key: str | None = None,
    payload: Mapping[str, Any] | None = None,
    event_key: str | None = None,
) -> str:
    """Insert an event into the outbox using the caller's open transaction.

    The caller must commit after this helper succeeds. No Socket.IO emission
    happens here; emission is performed only by ``publish_committed_events``.
    """
    if not EVENT_TYPE_RE.match(event_type or ""):
        raise ValueError("invalid event_type")
    if not room or len(room) > 160:
        raise ValueError("invalid room")
    if not audience_scope or len(audience_scope) > 40:
        raise ValueError("invalid audience_scope")

    key = event_key or new_event_key()
    clean_payload = sanitize_event_payload(payload or {})
    cursor.execute(
        """
        INSERT INTO event_outbox
            (event_key, event_type, aggregate_type, aggregate_id, room,
             audience_scope, scope_key, payload, status, attempts, created_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'pending', 0, %s)
        """,
        (
            key,
            event_type,
            aggregate_type[:80],
            str(aggregate_id)[:64],
            room[:160],
            audience_scope[:40],
            str(scope_key or room)[:160],
            __import__("json").dumps(clean_payload, separators=(",", ":")),
            utc_naive_string(),
        ),
    )
    return key


def queue_and_commit_event(**kwargs) -> str:
    """Convenience for a single-event transaction.

    Prefer ``queue_event`` inside the business transaction when multiple
    records are written together.
    """
    with get_cursor(commit=True) as cursor:
        return queue_event(cursor, **kwargs)
