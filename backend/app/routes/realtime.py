"""HTTP fallback endpoints for realtime status and missed-event recovery."""

from __future__ import annotations

from datetime import datetime, timezone

from flask import Blueprint, current_app, jsonify, request

from app.auth.security import login_required
from app.realtime.replay import fetch_events_after, latest_event_id, record_delivery
from app.realtime.scopes import session_user

bp = Blueprint("realtime_api", __name__, url_prefix="/api/realtime")


def _unavailable(exc: Exception):
    current_app.logger.exception("Realtime endpoint unavailable")
    return jsonify({"error": "realtime store unavailable", "details": str(exc)}), 503


@bp.get("/status")
@login_required
def status():
    try:
        latest = latest_event_id()
    except Exception as exc:
        return _unavailable(exc)
    return jsonify(
        {
            "available": True,
            "namespace": current_app.config.get("REALTIME_NAMESPACE", "/realtime"),
            "socket_path": current_app.config.get("SOCKETIO_PATH", "/socket.io"),
            "poll_ms": int(current_app.config.get("REALTIME_POLL_MS", 15000)),
            "page_size": int(current_app.config.get("REALTIME_PAGE_SIZE", 100)),
            "latest_event_id": latest,
            "server_time": datetime.now(timezone.utc).isoformat(),
        }
    )


@bp.get("/events")
@login_required
def events():
    user = session_user()
    if not user:
        return jsonify({"error": "authentication_required"}), 401
    try:
        after = request.args.get("after", default=0, type=int) or 0
        limit = request.args.get("limit", default=100, type=int) or 100
        rows = fetch_events_after(after, user=user, limit=limit)
        for event in rows:
            record_delivery(event["event_id"], user["user_id"])
        latest = latest_event_id()
    except Exception as exc:
        return _unavailable(exc)
    return jsonify({"events": rows, "latest_event_id": latest})
