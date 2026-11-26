"""Small audit-log helper shared by business services."""

from __future__ import annotations

import json
from typing import Any, Mapping

from flask import has_request_context, request, session

from app.db import get_cursor
from .events import utc_naive_string


def _actor() -> tuple[int | None, str | None]:
    if not has_request_context():
        return None, None
    user_id = session.get("user_id")
    return (int(user_id) if user_id else None), session.get("role")


def record_audit(
    *,
    action: str,
    entity_type: str,
    entity_id: str | int | None = None,
    details: Mapping[str, Any] | None = None,
    outcome: str = "success",
    cursor=None,
    commit: bool = False,
) -> None:
    """Write an audit row, optionally inside the caller's transaction."""
    user_id, actor_role = _actor()
    payload = json.dumps(dict(details or {}), separators=(",", ":"), default=str)
    ip_address = user_agent = None
    if has_request_context():
        ip_address = (request.remote_addr or "")[:45] or None
        user_agent = (request.headers.get("User-Agent") or "")[:255] or None

    owns_cursor = cursor is None
    if owns_cursor:
        context = get_cursor(commit=commit)
        cursor = context.__enter__()
    try:
        cursor.execute(
            """
            INSERT INTO audit_log
                (created_at, user_id, actor_role, action, entity_type, entity_id,
                 outcome, details, ip_address, user_agent)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                utc_naive_string(),
                user_id,
                actor_role,
                action[:100],
                entity_type[:80],
                str(entity_id)[:64] if entity_id is not None else None,
                "success" if outcome != "failure" else "failure",
                payload,
                ip_address,
                user_agent,
            ),
        )
    finally:
        if owns_cursor:
            context.__exit__(None, None, None)
