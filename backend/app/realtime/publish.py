"""Publish outbox events only after their database transaction committed."""

from __future__ import annotations

import json
from typing import Iterable

from flask import current_app

from app.db import get_cursor
from . import socketio
from .events import EVENT_EVENT, NAMESPACE, sanitize_event_payload, utc_naive_string


def _row_to_event(row) -> dict:
    payload = row.get("payload")
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except (TypeError, ValueError):
            payload = {}
    payload = sanitize_event_payload(payload if isinstance(payload, dict) else {})
    payload.update(
        {
            "event_id": int(row["event_id"]),
            "event_type": row["event_type"],
            "aggregate_type": row["aggregate_type"],
            "aggregate_id": row["aggregate_id"],
        }
    )
    return {
        "id": int(row["event_id"]),
        "event_key": row["event_key"],
        "event_type": row["event_type"],
        "room": row["room"],
        "payload": payload,
    }


def publish_committed_event(event_key: str) -> bool:
    """Emit one already-committed event and update its delivery state."""
    with get_cursor() as cursor:
        cursor.execute(
            """
            SELECT event_id, event_key, event_type, aggregate_type, aggregate_id,
                   room, payload
            FROM event_outbox
            WHERE event_key = %s
            """,
            (event_key,),
        )
        row = cursor.fetchone()
    if not row:
        return False

    event = _row_to_event(row)
    error = None
    try:
        socketio.emit(
            EVENT_EVENT,
            event["payload"],
            room=event["room"],
            namespace=NAMESPACE,
        )
    except Exception as exc:  # realtime failure must not undo a committed write
        error = str(exc)[:500]
        current_app.logger.exception("Socket.IO delivery failed for event %s", event["id"])

    with get_cursor(commit=True) as cursor:
        if error:
            cursor.execute(
                """
                UPDATE event_outbox
                SET status = 'failed', attempts = attempts + 1, last_error = %s
                WHERE event_key = %s
                """,
                (error, event_key),
            )
        else:
            cursor.execute(
                """
                UPDATE event_outbox
                SET status = 'published', attempts = attempts + 1,
                    published_at = %s, last_error = NULL
                WHERE event_key = %s
                """,
                (utc_naive_string(), event_key),
            )
    return error is None


def publish_committed_events(event_keys: Iterable[str]) -> list[tuple[str, bool]]:
    """Publish a batch; individual failures never mask a successful DB commit."""
    results = []
    for key in event_keys or []:
        try:
            results.append((key, publish_committed_event(key)))
        except Exception as exc:
            current_app.logger.exception("Unable to process outbox event %s", key)
            results.append((key, False))
    return results
