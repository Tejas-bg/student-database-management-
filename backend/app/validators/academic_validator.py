"""Server-side validation for course and subject forms."""

from __future__ import annotations

import re

MAX_CODE_LENGTH = 20
MAX_NAME_LENGTH = 150

COURSE_LEVELS = {"UG", "PG", "Diploma", "PhD"}
ACADEMIC_STATUSES = {"active", "inactive"}
SUBJECT_TYPES = {"theory", "practical", "lab", "project", "elective"}
CODE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-/]{0,19}$")


def _int_field(form: dict, name: str, label: str, errors: list[str]) -> int | None:
    raw = str(form.get(name, "") or "").strip()
    if not raw:
        errors.append(f"Enter the {label}.")
        return None
    try:
        return int(raw)
    except ValueError:
        errors.append(f"Enter a valid {label}.")
        return None


def validate_course_form(form: dict) -> tuple[dict, list[str]]:
    """Validate and sanitize a course add/edit form."""
    data: dict = {}
    errors: list[str] = []

    department_id = _int_field(form, "department_id", "department", errors)
    if department_id is not None:
        data["department_id"] = department_id

    code = str(form.get("course_code", "") or "").strip()
    if not code:
        errors.append("Enter the course code.")
    elif len(code) > MAX_CODE_LENGTH or not CODE_RE.match(code):
        errors.append("Course code may contain letters, digits, '.', '_', '-' or '/' (max 20).")
    else:
        data["course_code"] = code

    name = str(form.get("course_name", "") or "").strip()
    if not name:
        errors.append("Enter the course name.")
    elif len(name) > MAX_NAME_LENGTH:
        errors.append("Course name is too long.")
    else:
        data["course_name"] = name

    level = str(form.get("level", "") or "").strip()
    if level not in COURSE_LEVELS:
        errors.append("Select a valid course level.")
    else:
        data["level"] = level

    duration = _int_field(form, "duration_semesters", "course duration", errors)
    if duration is not None:
        if not 1 <= duration <= 12:
            errors.append("Course duration must be between 1 and 12 semesters.")
        else:
            data["duration_semesters"] = duration

    credits_raw = str(form.get("total_credits", "") or "").strip()
    if credits_raw:
        try:
            credits = int(credits_raw)
            if not 0 <= credits <= 300:
                errors.append("Total credits must be between 0 and 300.")
            else:
                data["total_credits"] = credits
        except ValueError:
            errors.append("Enter valid total credits.")
    else:
        data["total_credits"] = None

    status = str(form.get("status", "active") or "active").strip()
    if status not in ACADEMIC_STATUSES:
        errors.append("Select a valid status.")
    else:
        data["status"] = status

    return data, errors


def validate_subject_form(form: dict) -> tuple[dict, list[str]]:
    """Validate and sanitize a subject add/edit form.

    The course's configured duration is checked by the service, which can read
    it from MySQL during the same transaction.
    """
    data: dict = {}
    errors: list[str] = []

    for key, label in (("course_id", "course"), ("department_id", "department")):
        value = _int_field(form, key, label, errors)
        if value is not None:
            data[key] = value

    semester = _int_field(form, "semester_number", "semester number", errors)
    if semester is not None:
        if not 1 <= semester <= 12:
            errors.append("Semester number must be between 1 and 12.")
        else:
            data["semester_number"] = semester

    code = str(form.get("subject_code", "") or "").strip()
    if not code:
        errors.append("Enter the subject code.")
    elif len(code) > MAX_CODE_LENGTH or not CODE_RE.match(code):
        errors.append("Subject code may contain letters, digits, '.', '_', '-' or '/' (max 20).")
    else:
        data["subject_code"] = code

    name = str(form.get("subject_name", "") or "").strip()
    if not name:
        errors.append("Enter the subject name.")
    elif len(name) > MAX_NAME_LENGTH:
        errors.append("Subject name is too long.")
    else:
        data["subject_name"] = name

    subject_type = str(form.get("subject_type", "theory") or "theory").strip()
    if subject_type not in SUBJECT_TYPES:
        errors.append("Select a valid subject type.")
    else:
        data["subject_type"] = subject_type

    credits = _int_field(form, "credits", "credits", errors)
    if credits is not None:
        if not 0 <= credits <= 30:
            errors.append("Credits must be between 0 and 30.")
        else:
            data["credits"] = credits

    status = str(form.get("status", "active") or "active").strip()
    if status not in ACADEMIC_STATUSES:
        errors.append("Select a valid status.")
    else:
        data["status"] = status

    return data, errors
