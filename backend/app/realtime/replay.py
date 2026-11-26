"""Reconnect catch-up and HTTP fallback for committed outbox events."""

from __future__ import annotations

import json
from typing import Any, Mapping

from app.db import get_cursor
from .events import utc_naive_string
from .scopes import authorize_room

MAX_PAGE_SIZE = 200


def latest_event_id(*, cursor=None) -> int:
    owns_cursor = cursor is None
    if owns_cursor:
        context = get_cursor()
        cursor = context.__enter__()
    try:
        cursor.execute("SELECT COALESCE(MAX(event_id), 0) AS latest FROM event_outbox")
        row = cursor.fetchone()
        return int(row["latest"] or 0) if row else 0
    finally:
        if owns_cursor:
            context.__exit__(None, None, None)


def authorize_event(
    user: Mapping[str, Any] | None,
    event: Mapping[str, Any],
    *,
    cursor=None,
) -> bool:
    """Apply the same room authorization rule to stored events."""
    return authorize_room(user, event.get("room"), cursor=cursor)


def serialize_event(row: Mapping[str, Any]) -> dict[str, Any]:
    payload = row.get("payload")
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except (TypeError, ValueError):
            payload = {}
    if not isinstance(payload, dict):
        payload = {}
    return {
        "event_id": int(row["event_id"]),
        "event_type": row["event_type"],
        "aggregate_type": row["aggregate_type"],
        "aggregate_id": row["aggregate_id"],
        "room": row["room"],
        "created_at": str(row["created_at"]),
        "payload": payload,
    }


def fetch_events_after(
    after_id: int,
    *,
    user: Mapping[str, Any] | None,
    limit: int = 100,
    cursor=None,
) -> list[dict[str, Any]]:
    """Return authorized events with IDs greater than ``after_id``."""
    after_id = max(0, int(after_id or 0))
    limit = max(1, min(int(limit or 100), MAX_PAGE_SIZE))

    owns_cursor = cursor is None
    if owns_cursor:
        context = get_cursor()
        cursor = context.__enter__()
    try:
        cursor.execute(
            """
            SELECT event_id, event_type, aggregate_type, aggregate_id, room,
                   audience_scope, scope_key, payload, created_at
            FROM event_outbox
            WHERE event_id > %s
            ORDER BY event_id ASC
            LIMIT %s
            """,
            (after_id, limit + 20),
        )
        rows = cursor.fetchall() or []
        events = []
        for row in rows:
            if authorize_event(user, row, cursor=cursor):
                events.append(serialize_event(row))
            if len(events) >= limit:
                break
        return events
    finally:
        if owns_cursor:
            context.__exit__(None, None, None)


def record_delivery(event_id: int, user_id: int, *, cursor=None) -> None:
    """Remember that a user has received an event (idempotent)."""
    owns_cursor = cursor is None
    if owns_cursor:
        context = get_cursor(commit=True)
        cursor = context.__enter__()
    try:
        cursor.execute(
            """
            INSERT IGNORE INTO event_outbox_reads (event_id, user_id, delivered_at)
            VALUES (%s, %s, %s)
            """,
            (int(event_id), int(user_id), utc_naive_string()),
        )
    finally:
        if owns_cursor:
            context.__exit__(None, None, None)
