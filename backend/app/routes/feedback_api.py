"""Role-scoped feedback cycle APIs for Admin, Faculty and Students."""

from __future__ import annotations

import csv
import io
from datetime import datetime, timezone
from typing import Any

from flask import Blueprint, Response, abort, jsonify, request, session

from app.auth.security import api_roles_required
from app.services import feedback_service as service

bp = Blueprint("feedback_api", __name__, url_prefix="/api/feedback")


def _current_user() -> dict[str, Any]:
    return {
        "user_id": int(session.get("user_id")),
        "role": session.get("role"),
        "student_id": session.get("student_id"),
        "faculty_id": session.get("faculty_id"),
    }


def _json_body() -> dict[str, Any]:
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400, description="A JSON object is required")
    return data


def _handle(error: Exception):
    if isinstance(error, PermissionError):
        abort(403)
    if isinstance(error, LookupError):
        abort(404)
    abort(400, description=str(error))


@bp.get("/admin/options")
@api_roles_required("admin")
def admin_options():
    return jsonify(service.admin_options())


@bp.get("/admin/cycles")
@api_roles_required("admin")
def admin_cycles():
    try:
        return jsonify({"cycles": service.admin_cycles(_current_user())})
    except (ValueError, PermissionError) as exc:
        return _handle(exc)


@bp.post("/admin/cycles")
@api_roles_required("admin")
def create_cycle():
    try:
        return jsonify(service.create_cycle(_current_user(), _json_body())), 201
    except (ValueError, PermissionError) as exc:
        return _handle(exc)


@bp.post("/admin/cycles/<int:cycle_id>/publish")
@api_roles_required("admin")
def publish_cycle(cycle_id: int):
    try:
        return jsonify(service.publish_cycle(_current_user(), cycle_id))
    except (ValueError, PermissionError, LookupError) as exc:
        return _handle(exc)


@bp.post("/admin/cycles/<int:cycle_id>/close")
@api_roles_required("admin")
def close_cycle(cycle_id: int):
    try:
        return jsonify(service.close_cycle(_current_user(), cycle_id))
    except (ValueError, PermissionError, LookupError) as exc:
        return _handle(exc)


@bp.get("/admin/summary")
@api_roles_required("admin")
def admin_summary():
    cycle_id = request.args.get("cycle_id", type=int)
    return jsonify(service.admin_summary(cycle_id=cycle_id))


@bp.get("/admin/export.csv")
@api_roles_required("admin")
def admin_export():
    payload = service.admin_summary()
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        ["Cycle", "Subject", "Question", "Responses", "Participation", "Average rating"]
    )
    for row in payload["aggregates"]:
        writer.writerow(
            [
                row["cycle_title"], row["subject_code"], row["question_text"],
                row["responses"], row["participation"], row["average_rating"],
            ]
        )
    filename = "gmu-feedback-" + datetime.now(timezone.utc).strftime("%Y%m%d") + ".csv"
    return Response(
        output.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@bp.get("/student/forms")
@api_roles_required("student")
def student_forms():
    try:
        return jsonify({"forms": service.student_forms(_current_user())})
    except (ValueError, PermissionError) as exc:
        return _handle(exc)


@bp.post("/student/submit")
@api_roles_required("student")
def student_submit():
    body = _json_body()
    try:
        return jsonify(
            service.submit_cycle_feedback(
                _current_user(),
                body.get("cycle_id"),
                body.get("target_id"),
                body.get("answers") or {},
                body.get("comments"),
            )
        ), 201
    except (ValueError, PermissionError, LookupError) as exc:
        return _handle(exc)


@bp.get("/faculty/summary")
@api_roles_required("faculty")
def faculty_summary():
    try:
        return jsonify(service.faculty_summary(_current_user(), request.args.get("cycle_id", type=int)))
    except (ValueError, PermissionError) as exc:
        return _handle(exc)
