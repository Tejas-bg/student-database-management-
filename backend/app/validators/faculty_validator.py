"""Server-side validation for faculty add/edit forms."""

from __future__ import annotations

from datetime import date

MAX_EMPLOYEE_ID_LENGTH = 30
MAX_NAME_LENGTH = 60
MAX_DESIGNATION_LENGTH = 80
MAX_QUALIFICATION_LENGTH = 120
MAX_EMAIL_LENGTH = 150
MAX_PHONE_LENGTH = 20

VALID_STATUSES = {"active", "inactive", "on_leave"}


def validate_faculty_form(form: dict) -> tuple[dict, list[str]]:
    """Validate and sanitize faculty add/edit form data.

    Returns ``(cleaned_data, errors)``. The cleaned dictionary never echoes a
    password or any other authentication secret.
    """
    data: dict = {}
    errors: list[str] = []

    def field(name: str) -> str:
        return str(form.get(name, "") or "").strip()

    employee_id = field("employee_id")
    if not employee_id:
        errors.append("Enter the employee ID.")
    elif len(employee_id) > MAX_EMPLOYEE_ID_LENGTH:
        errors.append("Employee ID is too long.")
    else:
        data["employee_id"] = employee_id

    for key, label in (("first_name", "first name"), ("last_name", "last name")):
        value = field(key)
        if not value:
            errors.append(f"Enter the faculty member's {label}.")
        elif len(value) > MAX_NAME_LENGTH:
            errors.append(f"{label.capitalize()} is too long.")
        else:
            data[key] = value

    designation = field("designation")
    if not designation:
        errors.append("Enter the designation.")
    elif len(designation) > MAX_DESIGNATION_LENGTH:
        errors.append("Designation is too long.")
    else:
        data["designation"] = designation

    qualification = field("qualification")
    if len(qualification) > MAX_QUALIFICATION_LENGTH:
        errors.append("Qualification is too long.")
    else:
        data["qualification"] = qualification or None

    email = field("email")
    if email and len(email) > MAX_EMAIL_LENGTH:
        errors.append("Email address is too long.")
    elif email and "@" not in email:
        errors.append("Enter a valid email address.")
    else:
        data["email"] = email or None

    phone = field("phone")
    if phone and len(phone) > MAX_PHONE_LENGTH:
        errors.append("Phone number is too long.")
    else:
        data["phone"] = phone or None

    joining_raw = field("date_of_joining")
    if joining_raw:
        try:
            joining = date.fromisoformat(joining_raw)
            if joining > date.today():
                errors.append("Date of joining cannot be in the future.")
            else:
                data["date_of_joining"] = joining_raw
        except ValueError:
            errors.append("Enter a valid date of joining.")
    else:
        data["date_of_joining"] = None

    department_raw = str(form.get("department_id", "") or "").strip()
    if not department_raw:
        errors.append("Select a department.")
    else:
        try:
            data["department_id"] = int(department_raw)
        except ValueError:
            errors.append("Select a valid department.")

    status = field("status")
    if status not in VALID_STATUSES:
        errors.append("Select a valid status.")
    else:
        data["status"] = status

    return data, errors
