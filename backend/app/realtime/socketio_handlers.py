"""Authenticated, scoped Socket.IO event handlers."""

from __future__ import annotations

import weakref
from datetime import datetime, timezone

from flask import current_app, request
from flask_socketio import disconnect, emit, join_room, leave_room

from . import socketio
from .events import (
    EVENT_CATCHUP,
    EVENT_CONNECTED,
    EVENT_DENIED,
    EVENT_EVENT,
    EVENT_PONG,
    EVENT_SUBSCRIBED,
    NAMESPACE,
)
from .replay import fetch_events_after, latest_event_id, record_delivery
from .scopes import authorize_room, rooms_for_user, session_user

MAX_ROOMS_PER_REQUEST = 20
# Track live app objects, not their integer ids: CPython reuses the id of a
# garbage-collected app, which previously made a later app appear "already
# registered" and silently leave it with no Socket.IO connect handlers.
_registered_apps: "weakref.WeakSet" = weakref.WeakSet()


def _safe_latest_event_id() -> int:
    try:
        return latest_event_id()
    except Exception:
        current_app.logger.exception("Unable to read the outbox cursor during connect")
        return 0


def register_handlers(app) -> None:
    """Register handlers for each Flask app initialized with Socket.IO.

    Flask-SocketIO replaces its server object when ``init_app`` is called, so a
    new application instance must receive a fresh set of handlers.
    """
    if app in _registered_apps:
        return
    _registered_apps.add(app)

    @socketio.on("connect", namespace=NAMESPACE)
    def on_connect(auth=None):
        user = session_user()
        if not user:
            emit(EVENT_DENIED, {"reason": "authentication_required"})
            disconnect()
            return False

        for room in rooms_for_user(user):
            join_room(room)
        emit(
            EVENT_CONNECTED,
            {
                "authenticated": True,
                "rooms": rooms_for_user(user),
                "latest_event_id": _safe_latest_event_id(),
                "server_time": datetime.now(timezone.utc).isoformat(),
            },
        )
        return True

    @socketio.on("subscribe", namespace=NAMESPACE)
    def on_subscribe(data):
        user = session_user()
        if not user:
            emit(EVENT_DENIED, {"reason": "authentication_required"})
            return
        requested = (data or {}).get("rooms") if isinstance(data, dict) else None
        if not isinstance(requested, list) or not requested:
            emit(EVENT_DENIED, {"reason": "invalid_rooms"})
            return
        if len(requested) > MAX_ROOMS_PER_REQUEST:
            emit(EVENT_DENIED, {"reason": "too_many_rooms"})
            return

        accepted = []
        denied = []
        for room in requested:
            if isinstance(room, str) and authorize_room(user, room):
                join_room(room)
                accepted.append(room)
            else:
                denied.append(room if isinstance(room, str) else "")
        emit(EVENT_SUBSCRIBED, {"rooms": accepted, "denied": denied})

    @socketio.on("unsubscribe", namespace=NAMESPACE)
    def on_unsubscribe(data):
        requested = (data or {}).get("rooms") if isinstance(data, dict) else None
        if not isinstance(requested, list):
            return
        for room in requested:
            if isinstance(room, str):
                leave_room(room)
        emit(EVENT_SUBSCRIBED, {"rooms": [], "unsubscribed": requested})

    @socketio.on("catchup", namespace=NAMESPACE)
    def on_catchup(data):
        user = session_user()
        if not user:
            emit(EVENT_DENIED, {"reason": "authentication_required"})
            return
        try:
            after = int((data or {}).get("after", 0) or 0)
            limit = int((data or {}).get("limit", 100) or 100)
        except (TypeError, ValueError):
            emit(EVENT_DENIED, {"reason": "invalid_cursor"})
            return

        try:
            events = fetch_events_after(after, user=user, limit=limit)
            for event in events:
                record_delivery(event["event_id"], user["user_id"])
            emit(
                EVENT_CATCHUP,
                {
                    "events": events,
                    "latest_event_id": _safe_latest_event_id(),
                },
            )
        except Exception:
            current_app.logger.exception("Socket.IO catch-up failed")
            emit(EVENT_CATCHUP, {"events": [], "latest_event_id": 0, "error": "unavailable"})

    @socketio.on("ping", namespace=NAMESPACE)
    def on_ping(data=None):
        emit(EVENT_PONG, {"server_time": datetime.now(timezone.utc).isoformat()})

    @socketio.on("disconnect", namespace=NAMESPACE)
    def on_disconnect(reason=None):
        return None


__all__ = ["register_handlers", "EVENT_EVENT"]
