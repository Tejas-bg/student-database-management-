"""Fees and Payments routes.

A JSON API powers the workspaces and server-rendered pages provide role shells
and printable receipts. Every endpoint re-checks the signed session and role;
a client-supplied role or student id is never trusted.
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

from app.auth.security import api_roles_required, roles_required
from app.services import fee_service as service
from app.validators.fee_validator import (
    validate_correction_form,
    validate_payment_form,
    validate_structure_form,
    validate_verification_form,
)

api_bp = Blueprint("fees_api", __name__, url_prefix="/api/fees")
pages_bp = Blueprint("fees_pages", __name__, url_prefix="/fees")

_FILTER_KEYS = (
    "department_id", "course_id", "academic_year_id", "semester_number",
    "student_id", "fee_structure_id", "payment_status", "status",
    "date_from", "date_to",
)


def _role() -> str | None:
    return session.get("role")


def _body() -> dict[str, Any]:
    if request.is_json:
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            abort(400, description="A JSON object is required")
        return data
    return request.form.to_dict(flat=True)


def _filters() -> dict[str, str]:
    return {
        key: value for key in _FILTER_KEYS
        if (value := request.args.get(key))
    }


def _handle(error: Exception):
    if isinstance(error, IntegrityError):
        abort(400, description="A database constraint rejected this change.")
    if isinstance(error, PermissionError):
        abort(403)
    if isinstance(error, LookupError):
        abort(404)
    abort(400, description=str(error))


def _validation(errors: list[str]):
    return jsonify({"error": "validation_failed", "errors": errors}), 400


# ---------------------------------------------------------------------------
# Admin API
# ---------------------------------------------------------------------------


@api_bp.get("/options")
@api_roles_required("admin")
def options():
    return jsonify(service.options())


@api_bp.get("/structures")
@api_roles_required("admin")
def structures():
    return jsonify({"structures": service.list_structures(_filters())})


@api_bp.post("/structures")
@api_roles_required("admin")
def create_structure():
    cleaned, errors = validate_structure_form(_body())
    if errors:
        return _validation(errors)
    try:
        return jsonify(service.create_structure(_role(), cleaned)), 201
    except (ValueError, PermissionError, LookupError, IntegrityError) as exc:
        return _handle(exc)


@api_bp.put("/structures/<int:structure_id>")
@api_roles_required("admin")
def update_structure(structure_id: int):
    cleaned, errors = validate_structure_form(_body())
    if errors:
        return _validation(errors)
    try:
        service.update_structure(_role(), structure_id, cleaned)
        return jsonify({"fee_structure_id": structure_id, "updated": True})
    except (ValueError, PermissionError, LookupError, IntegrityError) as exc:
        return _handle(exc)


@api_bp.get("/assignments/preview")
@api_roles_required("admin")
def assignment_preview():
    try:
        return jsonify(service.assignment_preview(_role(), _filters()))
    except (ValueError, PermissionError, LookupError) as exc:
        return _handle(exc)


@api_bp.get("/assignments")
@api_roles_required("admin")
def assignments():
    return jsonify({"assignments": service.list_assignments(_filters())})


@api_bp.post("/assignments")
@api_roles_required("admin")
def assign_fees():
    try:
        return jsonify(service.assign_fees(_role(), _body())), 201
    except (ValueError, PermissionError, LookupError, IntegrityError) as exc:
        return _handle(exc)


@api_bp.get("/overview")
@api_roles_required("admin")
def overview():
    return jsonify(service.overview(_filters()))


@api_bp.get("/payments")
@api_roles_required("admin")
def payments():
    return jsonify({"payments": service.payment_history(_filters())})


@api_bp.post("/payments")
@api_roles_required("admin")
def record_payment():
    cleaned, errors = validate_payment_form(_body())
    if errors:
        return _validation(errors)
    try:
        return jsonify(service.record_payment(_role(), cleaned)), 201
    except (ValueError, PermissionError, LookupError, IntegrityError) as exc:
        return _handle(exc)


@api_bp.post("/payments/<int:payment_id>/verify")
@api_roles_required("admin")
def verify_payment(payment_id: int):
    note, errors = validate_verification_form(_body())
    if errors:
        return _validation(errors)
    try:
        return jsonify(service.verify_payment(_role(), payment_id, note))
    except (ValueError, PermissionError, LookupError, IntegrityError) as exc:
        return _handle(exc)


@api_bp.post("/payments/<int:payment_id>/correct")
@api_roles_required("admin")
def correct_payment(payment_id: int):
    cleaned, errors = validate_correction_form(_body())
    if errors:
        return _validation(errors)
    try:
        return jsonify(service.correct_payment(_role(), payment_id, cleaned))
    except (ValueError, PermissionError, LookupError, IntegrityError) as exc:
        return _handle(exc)


@api_bp.get("/payments/<int:payment_id>/detail")
@api_roles_required("admin")
def payment_detail(payment_id: int):
    try:
        return jsonify(service.payment_detail(payment_id))
    except LookupError as exc:
        return _handle(exc)


@api_bp.get("/receipts/<int:payment_id>")
@api_roles_required("admin")
def receipt(payment_id: int):
    try:
        return jsonify(service.receipt_data(payment_id))
    except LookupError as exc:
        return _handle(exc)


# ---------------------------------------------------------------------------
# Student API — identity comes only from the server session
# ---------------------------------------------------------------------------


@api_bp.get("/student/summary")
@api_roles_required("student")
def student_summary():
    try:
        return jsonify(service.student_summary())
    except (ValueError, PermissionError, LookupError) as exc:
        return _handle(exc)


@api_bp.get("/student/history")
@api_roles_required("student")
def student_history():
    try:
        return jsonify({"payments": service.student_history()})
    except (ValueError, PermissionError, LookupError) as exc:
        return _handle(exc)


@api_bp.get("/student/receipt/<int:payment_id>")
@api_roles_required("student")
def student_receipt(payment_id: int):
    try:
        return jsonify(service.student_receipt(payment_id))
    except (ValueError, PermissionError, LookupError) as exc:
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
@roles_required("admin", "student")
def index():
    if _role() == "admin":
        return redirect(url_for("fees_pages.admin_workspace"))
    return redirect(url_for("fees_pages.student_workspace"))


@pages_bp.get("/admin/")
@roles_required("admin")
def admin_workspace():
    return render_template("fees/admin.html", **_page_context(role="admin"))


@pages_bp.get("/student/")
@roles_required("student")
def student_workspace():
    return render_template("fees/student.html", **_page_context(role="student"))


@pages_bp.get("/receipt/<int:payment_id>/")
@roles_required("admin", "student")
def receipt_page(payment_id: int):
    try:
        if _role() == "admin":
            data = service.receipt_data(payment_id)
        else:
            data = service.student_receipt(payment_id)
    except (ValueError, PermissionError, LookupError) as exc:
        return _handle(exc)
    return render_template("fees/receipt.html", **_page_context(role=_role()), **data)
