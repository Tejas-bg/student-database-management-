"""Course and subject management routes.

Access rules:
* Admin: create, view, search, update and delete courses and subjects.
* Faculty: read-only access to subjects assigned to them and their courses.
* Student: read-only access to subjects they are enrolled in and their courses.
* Unauthenticated / other roles: no access.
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
from app.repositories import academic_repository
from app.services import academic_service
from app.validators.academic_validator import validate_course_form, validate_subject_form

bp = Blueprint("academics", __name__, url_prefix="/academics")


def _role() -> str | None:
    return session.get("role")


def _faculty_id() -> int | None:
    return session.get("faculty_id")


def _student_id() -> int | None:
    return session.get("student_id")


def _require_admin() -> str:
    role = _role()
    if not academic_service.can_manage(role):
        abort(403)
    return role or ""


def _read_context() -> dict:
    return {
        "role": _role(),
        "current_faculty_id": _faculty_id(),
        "current_student_id": _student_id(),
    }


def _course_form_context(*, course=None, errors=None, form=None, role: str) -> dict:
    return {
        "course": course,
        "departments": academic_service.list_departments(),
        "errors": errors or [],
        "form": form or {},
        "role": role,
    }


def _subject_form_context(*, subject=None, errors=None, form=None, role: str) -> dict:
    return {
        "subject": subject,
        "departments": academic_service.list_departments(),
        "courses": academic_service.list_active_courses(),
        "errors": errors or [],
        "form": form or {},
        "role": role,
    }


# ---------------------------------------------------------------------------
# Courses
# ---------------------------------------------------------------------------


@bp.get("/courses/")
@login_required
def courses():
    """List/search courses according to the caller's role."""
    role = _role()
    if not academic_service.can_view(role):
        abort(403)
    search = request.args.get("search", "").strip() or None
    course_list = academic_service.list_courses(
        role,
        current_faculty_id=_faculty_id(),
        current_student_id=_student_id(),
        search=search,
    )
    return render_template(
        "academics/courses_list.html",
        courses=course_list,
        search=search or "",
        role=role,
    )


@bp.get("/courses/add")
@login_required
def course_add_form():
    """Show the add-course form (admin only)."""
    role = _require_admin()
    return render_template("academics/course_form.html", **_course_form_context(role=role))


@bp.post("/courses/add")
@login_required
def course_add():
    """Create a course (admin only)."""
    role = _require_admin()
    cleaned, errors = validate_course_form(request.form)
    if errors:
        return (
            render_template(
                "academics/course_form.html",
                **_course_form_context(errors=errors, form=request.form, role=role),
            ),
            400,
        )

    with get_cursor() as cursor:
        if academic_repository.get_course_by_code(cursor, cleaned["course_code"]):
            errors.append("A course with this code already exists.")
    if errors:
        return (
            render_template(
                "academics/course_form.html",
                **_course_form_context(errors=errors, form=request.form, role=role),
            ),
            400,
        )

    try:
        new_id = academic_service.create_course(role, **cleaned)
    except ValueError as exc:
        errors.append(str(exc))
        return (
            render_template(
                "academics/course_form.html",
                **_course_form_context(errors=errors, form=request.form, role=role),
            ),
            400,
        )
    except mysql.connector.errors.IntegrityError:
        errors.append("A course with this code already exists.")
        return (
            render_template(
                "academics/course_form.html",
                **_course_form_context(errors=errors, form=request.form, role=role),
            ),
            400,
        )
    if new_id is None:
        abort(403)

    flash("Course created successfully.", "success")
    return redirect(url_for("academics.course_detail", course_id=new_id))


@bp.get("/courses/<int:course_id>")
@login_required
def course_detail(course_id: int):
    """View one course when the caller is entitled to read it."""
    course = academic_service.get_course(
        _role(),
        course_id,
        current_faculty_id=_faculty_id(),
        current_student_id=_student_id(),
    )
    if course is None:
        abort(404)
    return render_template("academics/course_detail.html", course=course, role=_role())


@bp.get("/courses/<int:course_id>/edit")
@login_required
def course_edit_form(course_id: int):
    """Show the edit-course form (admin only)."""
    role = _require_admin()
    course = academic_repository.get_course  # local alias for readability
    with get_cursor() as cursor:
        if course(cursor, course_id) is None:
            abort(404)
    return render_template(
        "academics/course_form.html",
        **_course_form_context(course=academic_service.get_course(role, course_id), role=role),
    )


@bp.post("/courses/<int:course_id>/edit")
@login_required
def course_edit(course_id: int):
    """Update a course (admin only)."""
    role = _require_admin()
    cleaned, errors = validate_course_form(request.form)
    if errors:
        course = academic_service.get_course(role, course_id)
        if course is None:
            abort(404)
        return (
            render_template(
                "academics/course_form.html",
                **_course_form_context(course=course, errors=errors, form=request.form, role=role),
            ),
            400,
        )

    try:
        ok = academic_service.update_course(role, course_id, **cleaned)
    except LookupError:
        abort(404)
    except (ValueError, mysql.connector.errors.IntegrityError) as exc:
        errors.append(str(exc) or "The course could not be saved.")
        course = academic_service.get_course(role, course_id)
        return (
            render_template(
                "academics/course_form.html",
                **_course_form_context(course=course, errors=errors, form=request.form, role=role),
            ),
            400,
        )
    if not ok:
        abort(403)

    flash("Course updated successfully.", "success")
    return redirect(url_for("academics.course_detail", course_id=course_id))


@bp.post("/courses/<int:course_id>/delete")
@login_required
def course_delete(course_id: int):
    """Delete a course when it has no dependent records (admin only)."""
    role = _require_admin()
    try:
        ok = academic_service.delete_course(role, course_id)
    except LookupError:
        abort(404)
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect(url_for("academics.course_detail", course_id=course_id))
    if not ok:
        abort(403)

    flash("Course deleted successfully.", "success")
    return redirect(url_for("academics.courses"))


# ---------------------------------------------------------------------------
# Subjects
# ---------------------------------------------------------------------------


@bp.get("/subjects/")
@login_required
def subjects():
    """List/search subjects according to the caller's role."""
    role = _role()
    if not academic_service.can_view(role):
        abort(403)
    search = request.args.get("search", "").strip() or None
    course_raw = request.args.get("course_id", "").strip()
    course_id: int | None = None
    if course_raw:
        try:
            course_id = int(course_raw)
        except ValueError:
            abort(400)
    subject_list = academic_service.list_subjects(
        role,
        current_faculty_id=_faculty_id(),
        current_student_id=_student_id(),
        search=search,
        course_id=course_id,
    )
    return render_template(
        "academics/subjects_list.html",
        subjects=subject_list,
        search=search or "",
        course_id=course_id,
        courses=academic_service.list_active_courses(),
        role=role,
    )


@bp.get("/subjects/add")
@login_required
def subject_add_form():
    """Show the add-subject form (admin only)."""
    role = _require_admin()
    return render_template("academics/subject_form.html", **_subject_form_context(role=role))


@bp.post("/subjects/add")
@login_required
def subject_add():
    """Create a subject (admin only)."""
    role = _require_admin()
    cleaned, errors = validate_subject_form(request.form)
    if errors:
        return (
            render_template(
                "academics/subject_form.html",
                **_subject_form_context(errors=errors, form=request.form, role=role),
            ),
            400,
        )

    with get_cursor() as cursor:
        if academic_repository.get_subject_by_code(cursor, cleaned["subject_code"]):
            errors.append("A subject with this code already exists.")
    if errors:
        return (
            render_template(
                "academics/subject_form.html",
                **_subject_form_context(errors=errors, form=request.form, role=role),
            ),
            400,
        )

    try:
        new_id = academic_service.create_subject(role, **cleaned)
    except ValueError as exc:
        errors.append(str(exc))
        return (
            render_template(
                "academics/subject_form.html",
                **_subject_form_context(errors=errors, form=request.form, role=role),
            ),
            400,
        )
    except mysql.connector.errors.IntegrityError:
        errors.append("A subject with this code already exists.")
        return (
            render_template(
                "academics/subject_form.html",
                **_subject_form_context(errors=errors, form=request.form, role=role),
            ),
            400,
        )
    if new_id is None:
        abort(403)

    flash("Subject created successfully.", "success")
    return redirect(url_for("academics.subject_detail", subject_id=new_id))


@bp.get("/subjects/<int:subject_id>")
@login_required
def subject_detail(subject_id: int):
    """View one subject when the caller is entitled to read it."""
    subject = academic_service.get_subject(
        _role(),
        subject_id,
        current_faculty_id=_faculty_id(),
        current_student_id=_student_id(),
    )
    if subject is None:
        abort(404)
    return render_template("academics/subject_detail.html", subject=subject, role=_role())


@bp.get("/subjects/<int:subject_id>/edit")
@login_required
def subject_edit_form(subject_id: int):
    """Show the edit-subject form (admin only)."""
    role = _require_admin()
    subject = academic_repository.get_subject  # local alias for readability
    with get_cursor() as cursor:
        if subject(cursor, subject_id) is None:
            abort(404)
    return render_template(
        "academics/subject_form.html",
        **_subject_form_context(
            subject=academic_service.get_subject(role, subject_id), role=role
        ),
    )


@bp.post("/subjects/<int:subject_id>/edit")
@login_required
def subject_edit(subject_id: int):
    """Update a subject (admin only)."""
    role = _require_admin()
    cleaned, errors = validate_subject_form(request.form)
    if errors:
        subject = academic_service.get_subject(role, subject_id)
        if subject is None:
            abort(404)
        return (
            render_template(
                "academics/subject_form.html",
                **_subject_form_context(
                    subject=subject, errors=errors, form=request.form, role=role
                ),
            ),
            400,
        )

    try:
        ok = academic_service.update_subject(role, subject_id, **cleaned)
    except LookupError:
        abort(404)
    except (ValueError, mysql.connector.errors.IntegrityError) as exc:
        errors.append(str(exc) or "The subject could not be saved.")
        subject = academic_service.get_subject(role, subject_id)
        return (
            render_template(
                "academics/subject_form.html",
                **_subject_form_context(
                    subject=subject, errors=errors, form=request.form, role=role
                ),
            ),
            400,
        )
    if not ok:
        abort(403)

    flash("Subject updated successfully.", "success")
    return redirect(url_for("academics.subject_detail", subject_id=subject_id))


@bp.post("/subjects/<int:subject_id>/delete")
@login_required
def subject_delete(subject_id: int):
    """Delete a subject when it has no dependent records (admin only)."""
    role = _require_admin()
    try:
        ok = academic_service.delete_subject(role, subject_id)
    except LookupError:
        abort(404)
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect(url_for("academics.subject_detail", subject_id=subject_id))
    if not ok:
        abort(403)

    flash("Subject deleted successfully.", "success")
    return redirect(url_for("academics.subjects"))
