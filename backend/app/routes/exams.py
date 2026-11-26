"""Examination and Results routes.

A JSON API powers the workspaces, and a small set of server-rendered pages
provides the role shells. Every endpoint re-checks the signed session and the
role on the server; no client-supplied role is ever trusted.
"""

from __future__ import annotations

from typing import Any, Mapping

from flask import (
    Blueprint,
    abort,
    jsonify,
    render_template,
    request,
    session,
)

from app.auth.security import api_roles_required, roles_required
from app.services import exam_service as service
from app.validators.exam_validator import (
    validate_exam_form,
    validate_grade_band_form,
    validate_internal_assessment_form,
)

api_bp = Blueprint("exams_api", __name__, url_prefix="/api/exams")
pages_bp = Blueprint("exams_pages", __name__, url_prefix="/exams")


def _user() -> dict[str, Any]:
    return {
        "user_id": int(session.get("user_id")),
        "role": session.get("role"),
        "student_id": session.get("student_id"),
        "faculty_id": session.get("faculty_id"),
    }


def _role() -> str | None:
    return session.get("role")


def _json() -> dict[str, Any]:
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400, description="A JSON object is required")
    return data


def _body() -> dict[str, Any]:
    """Accept either a JSON object or a regular form post."""
    if request.is_json:
        return _json()
    return request.form.to_dict(flat=True)


def _handle(error: Exception):
    if isinstance(error, PermissionError):
        abort(403)
    if isinstance(error, LookupError):
        abort(404)
    abort(400, description=str(error))


# ---------------------------------------------------------------------------
# Grading configuration API (admin only)
# ---------------------------------------------------------------------------


@api_bp.get("/grading")
@api_roles_required("admin")
def grading_config():
    return jsonify(service.grading_config())


@api_bp.post("/grading/bands")
@api_roles_required("admin")
def add_grade_band():
    cleaned, errors = validate_grade_band_form(_body())
    if errors:
        return jsonify({"error": "validation_failed", "errors": errors}), 400
    try:
        return jsonify(service.add_grade_band(_role(), cleaned)), 201
    except (ValueError, PermissionError, LookupError) as exc:
        return _handle(exc)


@api_bp.put("/grading/bands/<int:band_id>")
@api_roles_required("admin")
def update_grade_band(band_id: int):
    cleaned, errors = validate_grade_band_form(_body())
    if errors:
        return jsonify({"error": "validation_failed", "errors": errors}), 400
    try:
        service.update_grade_band(_role(), band_id, cleaned)
        return jsonify({"band_id": band_id})
    except (ValueError, PermissionError, LookupError) as exc:
        return _handle(exc)


@api_bp.delete("/grading/bands/<int:band_id>")
@api_roles_required("admin")
def delete_grade_band(band_id: int):
    try:
        service.delete_grade_band(_role(), band_id)
        return jsonify({"band_id": band_id, "deleted": True})
    except (ValueError, PermissionError, LookupError) as exc:
        return _handle(exc)


# ---------------------------------------------------------------------------
# Exam API
# ---------------------------------------------------------------------------


@api_bp.get("/list")
@api_roles_required("admin", "faculty")
def list_exams():
    filters = {key: request.args.get(key) for key in ("subject_id", "semester_id", "course_id", "published") if request.args.get(key)}
    try:
        if _role() == "faculty":
            exams = service.faculty_exams(_user(), filters)
        else:
            exams = service.admin_exams(filters)
        return jsonify({"exams": exams, "grading": service.grading_config()})
    except (ValueError, PermissionError) as exc:
        return _handle(exc)


@api_bp.post("/create")
@api_roles_required("admin")
def create_exam():
    cleaned, errors = validate_exam_form(_body())
    if errors:
        return jsonify({"error": "validation_failed", "errors": errors}), 400
    try:
        return jsonify(service.create_exam(_role(), cleaned)), 201
    except (ValueError, PermissionError, LookupError) as exc:
        return _handle(exc)


@api_bp.put("/<int:exam_id>")
@api_roles_required("admin")
def update_exam(exam_id: int):
    cleaned, errors = validate_exam_form(_body())
    if errors:
        return jsonify({"error": "validation_failed", "errors": errors}), 400
    try:
        service.update_exam(_role(), exam_id, cleaned)
        return jsonify({"exam_id": exam_id})
    except (ValueError, PermissionError, LookupError) as exc:
        return _handle(exc)


@api_bp.get("/<int:exam_id>/detail")
@api_roles_required("admin", "faculty")
def exam_detail(exam_id: int):
    try:
        return jsonify(service.exam_detail(_user(), exam_id))
    except (ValueError, PermissionError, LookupError) as exc:
        return _handle(exc)


@api_bp.post("/<int:exam_id>/assessments")
@api_roles_required("admin")
def create_internal_assessment(exam_id: int):
    body = _body()
    try:
        with_exam = service.exam_detail(_user(), exam_id)
    except (ValueError, PermissionError, LookupError) as exc:
        return _handle(exc)
    body.setdefault("subject_id", with_exam["exam"]["subject_id"])
    body.setdefault("semester_id", with_exam["exam"]["semester_id"])
    cleaned, errors = validate_internal_assessment_form(body)
    if errors:
        return jsonify({"error": "validation_failed", "errors": errors}), 400
    try:
        return jsonify(service.create_internal_assessment(_role(), cleaned)), 201
    except (ValueError, PermissionError, LookupError) as exc:
        return _handle(exc)


@api_bp.delete("/assessments/<int:assessment_id>")
@api_roles_required("admin")
def delete_internal_assessment(assessment_id: int):
    try:
        service.delete_internal_assessment(_role(), assessment_id)
        return jsonify({"assessment_id": assessment_id, "deleted": True})
    except (ValueError, PermissionError, LookupError) as exc:
        return _handle(exc)


@api_bp.get("/<int:exam_id>/roster")
@api_roles_required("admin", "faculty")
def exam_roster(exam_id: int):
    try:
        return jsonify(service.exam_roster(_user(), exam_id))
    except (ValueError, PermissionError, LookupError) as exc:
        return _handle(exc)


@api_bp.post("/<int:exam_id>/marks")
@api_roles_required("admin", "faculty")
def save_marks(exam_id: int):
    try:
        return jsonify(service.save_marks(_user(), exam_id, _body()))
    except (ValueError, PermissionError, LookupError) as exc:
        return _handle(exc)


@api_bp.post("/<int:exam_id>/publish")
@api_roles_required("admin")
def publish_exam(exam_id: int):
    try:
        return jsonify(service.publish_exam(_role(), _user(), exam_id))
    except (ValueError, PermissionError, LookupError) as exc:
        return _handle(exc)


@api_bp.post("/<int:exam_id>/unpublish")
@api_roles_required("admin")
def unpublish_exam(exam_id: int):
    try:
        return jsonify(service.unpublish_exam(_role(), _user(), exam_id))
    except (ValueError, PermissionError, LookupError) as exc:
        return _handle(exc)


@api_bp.get("/<int:exam_id>/results")
@api_roles_required("admin")
def admin_results(exam_id: int):
    try:
        return jsonify(service.admin_results(exam_id))
    except (ValueError, PermissionError, LookupError) as exc:
        return _handle(exc)


@api_bp.get("/student/results")
@api_roles_required("student")
def student_results():
    try:
        return jsonify(service.student_results(_user()))
    except (ValueError, PermissionError) as exc:
        return _handle(exc)


# ---------------------------------------------------------------------------
# Server-rendered workspaces
# ---------------------------------------------------------------------------


def _page_context(**extra):
    context = {
        "role_name": session.get("role_name"),
        "display_name": session.get("display_name"),
        "login_identifier": session.get("login_identifier"),
    }
    context.update(extra)
    return context


@pages_bp.get("/")
@roles_required("admin", "faculty")
def index():
    """Landing workspace that redirects to the role's exam page."""
    if _role() == "admin":
        from flask import redirect, url_for

        return redirect(url_for("exams_pages.exam_list"))
    from flask import redirect, url_for

    return redirect(url_for("exams_pages.exam_list"))


@pages_bp.get("/list/")
@roles_required("admin", "faculty")
def exam_list():
    """List exams visible to an admin or an assigned faculty member."""
    return render_template("exams/list.html", **_page_context(role=_role()))


@pages_bp.get("/grading/")
@roles_required("admin")
def grading_page():
    """Admin-only grading configuration page."""
    return render_template("exams/grading.html", **_page_context(role="admin"))


@pages_bp.get("/<int:exam_id>/")
@roles_required("admin", "faculty")
def exam_detail_page(exam_id: int):
    """Admin exam detail or faculty marks-entry workspace."""
    try:
        detail = service.exam_detail(_user(), exam_id)
    except (ValueError, PermissionError, LookupError) as exc:
        return _handle(exc)
    return render_template(
        "exams/detail.html",
        exam=detail["exam"],
        role=_role(),
        grading=detail["grading"],
        **_page_context(),
    )


@pages_bp.get("/results/")
@roles_required("student")
def student_results_page():
    """Student-only published results page."""
    return render_template("exams/results.html", **_page_context(role="student"))
