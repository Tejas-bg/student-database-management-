"""Announcement and notification APIs plus authenticated role shells.

The client never sends a role, user id or sender identity; all authorization is
re-derived from the signed server session. Announcement content is returned only
by these authenticated HTTP endpoints, never in a Socket.IO payload.
"""

from __future__ import annotations

from typing import Any

from flask import (
    Blueprint,
    abort,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from mysql.connector import IntegrityError

from app.auth.security import api_roles_required, login_required, roles_required
from app.services import notification_service as service

api_bp = Blueprint("notifications_api", __name__, url_prefix="/api/notifications")
pages_bp = Blueprint("notifications_pages", __name__, url_prefix="/notifications")

_FILTER_KEYS = ("status", "category", "archived", "q")


def _body() -> dict[str, Any]:
    if request.is_json:
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            abort(400, description="A JSON object is required")
        return data
    return request.form.to_dict(flat=True)


def _filters() -> dict[str, str]:
    return {key: value for key in _FILTER_KEYS if (value := request.args.get(key))}


def _handle(error: Exception):
    if isinstance(error, IntegrityError):
        abort(400, description="A database constraint rejected this change.")
    if isinstance(error, PermissionError):
        abort(403)
    if isinstance(error, LookupError):
        abort(404)
    abort(400, description=str(error))


# ---------------------------------------------------------------------------
# JSON API
# ---------------------------------------------------------------------------


@api_bp.get("/options")
@api_roles_required("admin", "faculty")
def options():
    try:
        return jsonify(service.options())
    except (ValueError, PermissionError, LookupError, IntegrityError) as exc:
        return _handle(exc)


@api_bp.get("/announcements")
@api_roles_required("admin", "faculty")
def announcements():
    try:
        return jsonify({"announcements": service.list_announcements()})
    except (ValueError, PermissionError, LookupError, IntegrityError) as exc:
        return _handle(exc)


@api_bp.post("/announcements")
@api_roles_required("admin", "faculty")
def create_announcement():
    try:
        return jsonify(service.create_announcement(session.get("role"), _body())), 201
    except (ValueError, PermissionError, LookupError, IntegrityError) as exc:
        return _handle(exc)


@api_bp.put("/announcements/<int:notification_id>")
@api_roles_required("admin", "faculty")
def edit_announcement(notification_id: int):
    try:
        return jsonify(service.edit_announcement(session.get("role"), notification_id, _body()))
    except (ValueError, PermissionError, LookupError, IntegrityError) as exc:
        return _handle(exc)


@api_bp.post("/announcements/<int:notification_id>/archive")
@api_roles_required("admin", "faculty")
def archive_announcement(notification_id: int):
    try:
        return jsonify(service.archive_announcement(session.get("role"), notification_id, _body()))
    except (ValueError, PermissionError, LookupError, IntegrityError) as exc:
        return _handle(exc)


@api_bp.get("/inbox")
@login_required
def inbox():
    try:
        return jsonify({
            "notifications": service.inbox(
                _filters(),
                limit=request.args.get("limit", default=50, type=int) or 50,
                offset=request.args.get("offset", default=0, type=int) or 0,
            )
        })
    except (ValueError, PermissionError, LookupError, IntegrityError) as exc:
        return _handle(exc)


@api_bp.get("/unread-count")
@login_required
def unread_count():
    return jsonify({"unread": service.unread_count()})


@api_bp.post("/<int:notification_id>/read")
@login_required
def mark_read(notification_id: int):
    try:
        return jsonify(service.mark_read(notification_id))
    except (ValueError, PermissionError, LookupError, IntegrityError) as exc:
        return _handle(exc)


@api_bp.get("/stats/<int:notification_id>")
@api_roles_required("admin", "faculty")
def stats(notification_id: int):
    try:
        return jsonify(service.stats(notification_id))
    except (ValueError, PermissionError, LookupError, IntegrityError) as exc:
        return _handle(exc)


@api_bp.post("/triggers/exam-results")
@api_roles_required("admin")
def exam_results_trigger():
    try:
        return jsonify(service.create_exam_result_notification(int(_body().get("exam_id") or 0))), 201
    except (ValueError, TypeError, PermissionError, LookupError, IntegrityError) as exc:
        return _handle(exc)


@api_bp.post("/triggers/fee-verification")
@api_roles_required("admin")
def fee_verification_trigger():
    try:
        return jsonify(service.create_fee_verification_notification(int(_body().get("payment_id") or 0))), 201
    except (ValueError, TypeError, PermissionError, LookupError, IntegrityError) as exc:
        return _handle(exc)


@api_bp.post("/triggers/attendance")
@api_roles_required("faculty")
def attendance_trigger():
    try:
        return jsonify(service.create_attendance_notification(int(_body().get("session_id") or 0))), 201
    except (ValueError, TypeError, PermissionError, LookupError, IntegrityError) as exc:
        return _handle(exc)


# ---------------------------------------------------------------------------
# Authenticated role shells
# ---------------------------------------------------------------------------


@pages_bp.get("/")
@login_required
def index():
    role = session.get("role")
    if role in {"admin", "faculty", "student"}:
        return redirect(url_for(f"notifications_pages.{role}_page"))
    abort(403)


@pages_bp.get("/admin/")
@roles_required("admin")
def admin_page():
    return render_template("notifications/admin.html", role="admin")


@pages_bp.get("/faculty/")
@roles_required("faculty")
def faculty_page():
    return render_template("notifications/faculty.html", role="faculty")


@pages_bp.get("/student/")
@roles_required("student")
def student_page():
    return render_template("notifications/student.html", role="student")
