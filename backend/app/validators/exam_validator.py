"""Server-side validation for examination configuration forms."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9+\-]{0,4}$")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 .,()/\-]{1,78}$")


def _decimal_field(form: dict, name: str, label: str, errors: list[str]) -> Decimal | None:
    raw = str(form.get(name, "") or "").strip()
    if not raw:
        errors.append(f"Enter the {label}.")
        return None
    try:
        return Decimal(raw)
    except (InvalidOperation, ValueError):
        errors.append(f"Enter a valid {label}.")
        return None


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


def _optional_date(form: dict, name: str, errors: list[str]):
    raw = str(form.get(name, "") or "").strip()
    if not raw:
        return None
    if not DATE_RE.match(raw):
        errors.append(f"{name} must be YYYY-MM-DD.")
        return None
    return raw


def validate_grade_band_form(form: dict) -> tuple[dict, list[str]]:
    """Validate one admin-defined grade band."""
    data: dict = {}
    errors: list[str] = []

    minimum = _decimal_field(form, "min_percentage", "minimum percentage", errors)
    maximum = _decimal_field(form, "max_percentage", "maximum percentage", errors)
    if minimum is not None and maximum is not None:
        if not (Decimal("0") <= minimum <= Decimal("100")):
            errors.append("Minimum percentage must be between 0 and 100.")
        if not (Decimal("0") <= maximum <= Decimal("100")):
            errors.append("Maximum percentage must be between 0 and 100.")
        if minimum > maximum:
            errors.append("Minimum percentage cannot exceed maximum percentage.")
        data["min_percentage"] = minimum
        data["max_percentage"] = maximum

    label = str(form.get("grade_label", "") or "").strip().upper()
    if not LABEL_RE.match(label):
        errors.append("Grade label must be 1-5 letters, digits, '+' or '-'.")
    else:
        data["grade_label"] = label

    point = _decimal_field(form, "grade_point", "grade point", errors)
    if point is not None:
        if not (Decimal("0") <= point <= Decimal("10")):
            errors.append("Grade point must be between 0 and 10.")
        else:
            data["grade_point"] = point

    is_pass_value = str(form.get("is_pass", "") or "").strip().lower()
    if is_pass_value not in {"1", "0", "true", "false", "on", "off", ""}:
        errors.append("Select whether this grade is a pass.")
    data["is_pass"] = is_pass_value in {"1", "true", "on"}

    sort_order = _int_field(form, "sort_order", "display order", errors)
    if sort_order is not None:
        if not 0 <= sort_order <= 9999:
            errors.append("Display order must be between 0 and 9999.")
        else:
            data["sort_order"] = sort_order
    else:
        data["sort_order"] = 0

    return data, errors


def validate_exam_form(form: dict) -> tuple[dict, list[str]]:
    """Validate an admin-created or admin-edited semester exam."""
    data: dict = {}
    errors: list[str] = []

    subject_id = _int_field(form, "subject_id", "subject", errors)
    if subject_id is not None:
        data["subject_id"] = subject_id
    semester_id = _int_field(form, "semester_id", "semester", errors)
    if semester_id is not None:
        data["semester_id"] = semester_id

    name = str(form.get("exam_name", "") or "").strip()
    if not NAME_RE.match(name):
        errors.append("Exam name must be 2-80 letters, digits or common punctuation.")
    else:
        data["exam_name"] = name

    data["exam_date"] = _optional_date(form, "exam_date", errors)

    maximum = _decimal_field(form, "max_marks", "maximum marks", errors)
    passing = _decimal_field(form, "passing_marks", "passing marks", errors)
    if maximum is not None:
        if not (Decimal("0") < maximum <= Decimal("1000")):
            errors.append("Maximum marks must be between 0 and 1000.")
        else:
            data["max_marks"] = maximum
    if passing is not None:
        if not (Decimal("0") <= passing <= Decimal("1000")):
            errors.append("Passing marks must be between 0 and 1000.")
        else:
            data["passing_marks"] = passing
    if maximum is not None and passing is not None and passing > maximum:
        errors.append("Passing marks cannot exceed maximum marks.")

    return data, errors


def validate_internal_assessment_form(form: dict) -> tuple[dict, list[str]]:
    """Validate an admin-created internal assessment."""
    data: dict = {}
    errors: list[str] = []

    for key, label in (("subject_id", "subject"), ("semester_id", "semester")):
        value = _int_field(form, key, label, errors)
        if value is not None:
            data[key] = value

    name = str(form.get("assessment_name", "") or "").strip()
    if not NAME_RE.match(name):
        errors.append("Assessment name must be 2-80 letters, digits or common punctuation.")
    else:
        data["assessment_name"] = name

    data["assessment_date"] = _optional_date(form, "assessment_date", errors)

    maximum = _decimal_field(form, "max_marks", "maximum marks", errors)
    if maximum is not None:
        if not (Decimal("0") < maximum <= Decimal("1000")):
            errors.append("Maximum marks must be between 0 and 1000.")
        else:
            data["max_marks"] = maximum

    weight_raw = str(form.get("weightage_percent", "") or "").strip()
    if weight_raw:
        try:
            weight = Decimal(weight_raw)
            if not (Decimal("0") <= weight <= Decimal("100")):
                errors.append("Weightage must be between 0 and 100 percent.")
            else:
                data["weightage_percent"] = weight
        except (InvalidOperation, ValueError):
            errors.append("Enter a valid weightage.")
    else:
        data["weightage_percent"] = None

    return data, errors
