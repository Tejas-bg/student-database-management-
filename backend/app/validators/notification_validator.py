"""Server-side validation for announcements and notification triggers."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Mapping

SECTION_RE = re.compile(r"^[A-Za-z0-9_-]{1,10}$")
CATEGORIES = {"general", "academic", "exam", "attendance", "fees", "system"}
PRIORITIES = {"low", "normal", "high"}
ADMIN_TARGET_TYPES = {"all_students", "department", "semester", "section", "subject", "role", "user"}
FACULTY_TARGET_TYPES = {"subject"}
FACULTY_CATEGORIES = {"general", "academic", "attendance", "exam"}
ROLES = {"student", "faculty", "admin"}
MAX_TARGETS = 100


def _string(form: Mapping[str, Any], name: str, label: str, errors: list[str],
            *, minimum: int = 1, maximum: int = 255) -> str | None:
    raw = str(form.get(name, "") or "").strip()
    if len(raw) < minimum:
        errors.append(f"Enter a {label} of at least {minimum} characters.")
        return None
    if len(raw) > maximum:
        errors.append(f"{label.capitalize()} must be {maximum} characters or fewer.")
        return None
    return raw


def _positive_int(value: Any, label: str, errors: list[str], *, index: int | None = None) -> int | None:
    raw = str(value if value is not None else "").strip()
    prefix = f"Target {index} " if index is not None else ""
    try:
        parsed = int(raw)
    except (TypeError, ValueError):
        errors.append(f"{prefix}{label.capitalize()} must be a positive integer.")
        return None
    if parsed < 1:
        errors.append(f"{prefix}{label.capitalize()} must be a positive integer.")
        return None
    return parsed


def _expires_at(form: Mapping[str, Any], errors: list[str]) -> str | None:
    raw = str(form.get("expires_at", "") or "").strip()
    if not raw:
        return None
    normalized = raw.replace("T", " ")
    if len(normalized) == 16:
        normalized += ":00"
    for pattern in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            parsed = datetime.strptime(normalized, pattern)
            return parsed.strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
    errors.append("Expiry must be a valid date and time in YYYY-MM-DD HH:MM format.")
    return None


def _targets(form: Mapping[str, Any], role: str, errors: list[str]) -> list[dict[str, Any]]:
    raw_targets = form.get("targets")
    if raw_targets is None:
        # Flat form fallback used by the server-rendered composer.
        single = {key: form.get(key) for key in (
            "target_type", "target_role", "department_id", "course_id",
            "semester_id", "section", "subject_id", "target_user_id",
        )}
        raw_targets = [single]
    if not isinstance(raw_targets, list) or not raw_targets:
        errors.append("Select at least one audience target.")
        return []
    if len(raw_targets) > MAX_TARGETS:
        errors.append(f"An announcement may have at most {MAX_TARGETS} audience targets.")
        return []

    allowed = ADMIN_TARGET_TYPES if role == "admin" else FACULTY_TARGET_TYPES
    cleaned: list[dict[str, Any]] = []
    for index, item in enumerate(raw_targets, start=1):
        if not isinstance(item, Mapping):
            errors.append(f"Target {index} must be an object.")
            continue
        target_type = str(item.get("target_type", "") or "").strip()
        if target_type not in allowed:
            errors.append(f"Target {index} is not an authorized audience type.")
            continue
        target: dict[str, Any] = {"target_type": target_type}

        target_role = str(item.get("target_role", "") or "").strip() or None
        if target_role is not None and target_role not in ROLES | {"all"}:
            errors.append(f"Target {index} has an invalid role.")
            target_role = None
        target["target_role"] = target_role

        for key, label in (
            ("department_id", "department"), ("course_id", "course"),
            ("semester_id", "semester"), ("subject_id", "subject"),
            ("target_user_id", "user"),
        ):
            value = item.get(key)
            target[key] = _positive_int(value, label, errors, index=index) if value not in (None, "") else None

        section = str(item.get("section", "") or "").strip()
        if section and not SECTION_RE.match(section):
            errors.append(f"Target {index} section may contain letters, digits, dashes and underscores only.")
            section = ""
        target["section"] = section or None

        if target_type == "department" and not target["department_id"]:
            errors.append(f"Target {index} needs a department.")
        if target_type in {"semester", "section"} and not target["semester_id"]:
            errors.append(f"Target {index} needs a semester.")
        if target_type == "section" and not target["section"]:
            errors.append(f"Target {index} needs a section.")
        if target_type == "subject" and not (
            target["subject_id"] and target["semester_id"] and target["section"]
        ):
            errors.append(f"Target {index} needs a subject, semester and section.")
        if target_type == "role" and target_role not in ROLES:
            errors.append(f"Target {index} needs a valid role.")
        if target_type == "user" and not (target["target_user_id"] and target_role in ROLES):
            errors.append(f"Target {index} needs a user and matching user role.")
        cleaned.append(target)
    return cleaned


def validate_announcement_form(form: Mapping[str, Any], role: str) -> tuple[dict[str, Any], list[str]]:
    errors: list[str] = []
    title = _string(form, "title", "title", errors, minimum=3, maximum=150)
    message = _string(form, "message", "message", errors, minimum=5, maximum=4000)
    category = str(form.get("category", "general") or "general").strip()
    if category not in CATEGORIES:
        errors.append("Select a valid category.")
    if role == "faculty" and category not in FACULTY_CATEGORIES:
        errors.append("Faculty announcements may only use general, academic, attendance or exam categories.")
    priority = str(form.get("priority", "normal") or "normal").strip()
    if priority not in PRIORITIES:
        errors.append("Select a valid priority.")
    expires_at = _expires_at(form, errors)
    targets = _targets(form, role, errors)
    return {
        "title": title,
        "message": message,
        "category": category,
        "priority": priority,
        "expires_at": expires_at,
        "targets": targets,
    }, errors


def validate_archive_form(form: Mapping[str, Any]) -> tuple[dict[str, Any], list[str]]:
    errors: list[str] = []
    reason = str(form.get("reason", "") or "").strip()
    if len(reason) > 255:
        errors.append("Reason must be 255 characters or fewer.")
    return {"reason": reason or None}, errors


def validate_trigger_form(form: Mapping[str, Any], field: str) -> tuple[dict[str, Any], list[str]]:
    errors: list[str] = []
    value = _positive_int(form.get(field), field.replace("_id", ""), errors)
    return ({field: value} if value else {}), errors
