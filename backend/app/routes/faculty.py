"""Faculty management CRUD routes.

Access rules:
* Admin: add, view, search, update and delete all faculty records.
* Faculty: view only their own record.
* Student: no access to this module.
"""

from __future__ import annotations

import mysql.connector.errors

from flask import (
    Blueprint,
    abort,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from app.auth.security import login_required
from app.db import get_cursor
from app.repositories import faculty_repository
from app.services import faculty_service
from app.validators.faculty_validator import validate_faculty_form

bp = Blueprint("faculty", __name__, url_prefix="/faculty")


def _role() -> str | None:
    return session.get("role")


def _current_faculty_id() -> int | None:
    return session.get("faculty_id")


def _require_admin() -> str:
    role = _role()
    if not faculty_service.can_manage(role):
        abort(403)
    return role or ""


def _form_context(*, faculty=None, errors=None, form=None, role: str) -> dict:
    return {
        "faculty": faculty,
        "departments": faculty_service.list_departments(),
        "errors": errors or [],
        "form": form or {},
        "role": role,
    }


@bp.get("/")
@login_required
def index():
    """List/search faculty (admin) or redirect to own profile (faculty)."""
    role = _role()
    if not faculty_service.can_view(role):
        abort(403)

    if role == "faculty":
        faculty_id = _current_faculty_id()
        if not faculty_id:
            abort(403)
        return redirect(url_for("faculty.detail", faculty_id=faculty_id))

    search = request.args.get("search", "").strip() or None
    faculty = faculty_service.list_faculty(role, search=search)
    return render_template(
        "faculty/list.html",
        faculty=faculty,
        search=search or "",
        role=role,
    )


@bp.get("/add")
@login_required
def add_form():
    """Show the add-faculty form (admin only)."""
    role = _require_admin()
    return render_template("faculty/add.html", **_form_context(role=role))


@bp.post("/add")
@login_required
def add():
    """Create a new faculty record (admin only)."""
    role = _require_admin()
    cleaned, errors = validate_faculty_form(request.form)
    if errors:
        return (
            render_template("faculty/add.html", **_form_context(errors=errors, form=request.form, role=role)),
            400,
        )

    with get_cursor() as cursor:
        if faculty_repository.get_faculty_by_employee_id(cursor, cleaned["employee_id"]):
            errors.append("A faculty member with this employee ID already exists.")
    if errors:
        return (
            render_template("faculty/add.html", **_form_context(errors=errors, form=request.form, role=role)),
            400,
        )

    try:
        new_id = faculty_service.create_faculty(role, **cleaned)
    except ValueError as exc:
        errors.append(str(exc))
        return (
            render_template("faculty/add.html", **_form_context(errors=errors, form=request.form, role=role)),
            400,
        )
    except mysql.connector.errors.IntegrityError:
        errors.append("A faculty member with this employee ID or email already exists.")
        return (
            render_template("faculty/add.html", **_form_context(errors=errors, form=request.form, role=role)),
            400,
        )
    if new_id is None:
        abort(403)

    flash("Faculty record created successfully.", "success")
    return redirect(url_for("faculty.detail", faculty_id=new_id))


@bp.get("/<int:faculty_id>")
@login_required
def detail(faculty_id: int):
    """View a single faculty record."""
    role = _role()
    if not faculty_service.can_view(role):
        abort(403)
    member = faculty_service.get_faculty(
        role,
        faculty_id,
        current_faculty_id=_current_faculty_id(),
    )
    if member is None:
        abort(404)
    return render_template("faculty/detail.html", faculty=member, role=role)


@bp.get("/<int:faculty_id>/edit")
@login_required
def edit_form(faculty_id: int):
    """Show the edit-faculty form (admin only)."""
    role = _require_admin()
    member = faculty_repository.get_faculty  # local alias for readability
    with get_cursor() as cursor:
        if member(cursor, faculty_id) is None:
            abort(404)
    return render_template(
        "faculty/edit.html",
        **_form_context(faculty=faculty_service.get_faculty(role, faculty_id), role=role),
    )


@bp.post("/<int:faculty_id>/edit")
@login_required
def edit(faculty_id: int):
    """Update a faculty record (admin only)."""
    role = _require_admin()
    cleaned, errors = validate_faculty_form(request.form)
    if errors:
        member = faculty_service.get_faculty(role, faculty_id)
        if member is None:
            abort(404)
        return (
            render_template(
                "faculty/edit.html",
                **_form_context(faculty=member, errors=errors, form=request.form, role=role),
            ),
            400,
        )

    try:
        ok = faculty_service.update_faculty(role, faculty_id, **cleaned)
    except LookupError:
        abort(404)
    except ValueError as exc:
        errors.append(str(exc))
        member = faculty_service.get_faculty(role, faculty_id)
        return (
            render_template(
                "faculty/edit.html",
                **_form_context(faculty=member, errors=errors, form=request.form, role=role),
            ),
            400,
        )
    except mysql.connector.errors.IntegrityError:
        errors.append("A faculty member with this employee ID or email already exists.")
        member = faculty_service.get_faculty(role, faculty_id)
        return (
            render_template(
                "faculty/edit.html",
                **_form_context(faculty=member, errors=errors, form=request.form, role=role),
            ),
            400,
        )
    if not ok:
        abort(403)

    flash("Faculty record updated successfully.", "success")
    return redirect(url_for("faculty.detail", faculty_id=faculty_id))


@bp.post("/<int:faculty_id>/delete")
@login_required
def delete(faculty_id: int):
    """Delete a faculty record (admin only)."""
    role = _require_admin()
    try:
        ok = faculty_service.delete_faculty(role, faculty_id)
    except LookupError:
        abort(404)
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect(url_for("faculty.detail", faculty_id=faculty_id))
    if not ok:
        abort(403)

    flash("Faculty record deleted successfully.", "success")
    return redirect(url_for("faculty.index"))
