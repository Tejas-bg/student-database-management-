"""Attendance APIs for faculty, students and administrators."""

from __future__ import annotations

import csv
import io
from datetime import datetime, timezone
from typing import Any, Mapping

from flask import Blueprint, Response, abort, jsonify, request, session

from app.auth.security import api_roles_required
from app.services import attendance_service as service

bp = Blueprint("attendance_api", __name__, url_prefix="/api/attendance")

FILTER_KEYS = (
    "department_id", "semester_id", "section", "subject_id", "faculty_id",
    "date_from", "date_to", "session_id", "status",
)


def _current_user() -> dict[str, Any]:
    return {
        "user_id": int(session.get("user_id")),
        "role": session.get("role"),
        "student_id": session.get("student_id"),
        "faculty_id": session.get("faculty_id"),
    }


def _filters() -> dict[str, Any]:
    return {key: request.args.get(key) for key in FILTER_KEYS if request.args.get(key)}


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


@bp.get("/faculty/options")
@api_roles_required("faculty")
def faculty_options():
    return jsonify(service.faculty_options(_current_user()))


@bp.get("/faculty/sessions")
@api_roles_required("faculty")
def faculty_sessions():
    try:
        return jsonify({"sessions": service.faculty_sessions(_current_user(), _filters())})
    except (ValueError, PermissionError) as exc:
        return _handle(exc)


@bp.get("/faculty/roster")
@api_roles_required("faculty")
def faculty_roster():
    try:
        return jsonify(service.roster(_current_user(), _filters()))
    except (ValueError, PermissionError) as exc:
        return _handle(exc)


@bp.post("/faculty/sessions")
@api_roles_required("faculty")
def create_session():
    try:
        return jsonify(service.create_session(_current_user(), _json_body())), 201
    except (ValueError, PermissionError) as exc:
        return _handle(exc)


@bp.post("/faculty/save")
@api_roles_required("faculty")
def save_attendance():
    try:
        return jsonify(service.submit_bulk(_current_user(), _json_body()))
    except (ValueError, PermissionError) as exc:
        return _handle(exc)


@bp.post("/faculty/finalize")
@api_roles_required("faculty")
def finalize_session():
    try:
        return jsonify(service.finalize_session(_current_user(), _json_body().get("session_id")))
    except (ValueError, PermissionError, LookupError) as exc:
        return _handle(exc)


@bp.post("/correction-requests")
@api_roles_required("student", "faculty")
def request_correction():
    payload = _json_body()
    try:
        return jsonify(
            service.request_correction(_current_user(), payload.get("attendance_id"), payload)
        ), 201
    except (ValueError, PermissionError, LookupError) as exc:
        return _handle(exc)


@bp.get("/correction-requests")
@api_roles_required("student", "faculty", "admin")
def correction_requests():
    try:
        return jsonify({"requests": service.correction_requests_view(_current_user(), _filters())})
    except (ValueError, PermissionError) as exc:
        return _handle(exc)


@bp.post("/correction-requests/<int:request_id>/review")
@api_roles_required("admin")
def review_correction(request_id: int):
    try:
        return jsonify(service.review_correction(_current_user(), request_id, _json_body()))
    except (ValueError, PermissionError, LookupError) as exc:
        return _handle(exc)


@bp.put("/records/<int:attendance_id>")
@api_roles_required("faculty", "admin")
def correct_record(attendance_id: int):
    try:
        return jsonify(service.correct_record(_current_user(), attendance_id, _json_body()))
    except (ValueError, PermissionError, LookupError) as exc:
        return _handle(exc)


@bp.get("/student/summary")
@api_roles_required("student")
def student_summary():
    try:
        return jsonify(service.student_view(_current_user()))
    except (ValueError, PermissionError) as exc:
        return _handle(exc)


@bp.get("/admin/overview")
@api_roles_required("admin")
def admin_overview():
    return jsonify(service.admin_view(_filters()))


@bp.get("/admin/enrolments")
@api_roles_required("admin")
def admin_enrolments():
    return jsonify(service.admin_enrolments(_current_user(), _filters()))


@bp.get("/admin/export.csv")
@api_roles_required("admin")
def admin_export():
    try:
        rows = service.export_rows(_filters())
    except (ValueError, PermissionError) as exc:
        return _handle(exc)
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "Session ID", "Date", "Start", "Department", "Subject", "Faculty",
            "Section", "Status", "Marked", "Present", "Absent", "Late", "Excused",
        ]
    )
    for row in rows:
        faculty_name = f"{row.get('faculty_first') or ''} {row.get('faculty_last') or ''}".strip()
        writer.writerow(
            [
                row["session_id"], row["session_date"], row["start_time"],
                row.get("department_name") or "", row.get("subject_code") or "",
                faculty_name, row.get("section") or "", row.get("status") or "draft",
                row.get("total_marked") or 0,
                row.get("present_count") or 0, row.get("absent_count") or 0,
                row.get("late_count") or 0, row.get("excused_count") or 0,
            ]
        )
    filename = "gmu-attendance-" + datetime.now(timezone.utc).strftime("%Y%m%d") + ".csv"
    return Response(
        output.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@bp.get("/admin/policy")
@api_roles_required("admin")
def get_policy():
    return jsonify(service.admin_view({})["policy"])


@bp.put("/admin/policy")
@api_roles_required("admin")
def update_policy():
    try:
        return jsonify(service.update_policy(_current_user(), _json_body()))
    except (ValueError, PermissionError) as exc:
        return _handle(exc)
