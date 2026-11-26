"""Server-side validation for Fees and Payments forms."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
HEAD_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 .,()/\-&]{1,98}$")
REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-:/]{0,78}$")
PAYMENT_MODES = {"cash", "upi", "card", "net_banking", "dd", "cheque", "other"}
PAYMENT_STATUSES = {"pending", "success", "failed", "refunded"}


def _int(form: dict, name: str, label: str, errors: list[str], *, required=True):
    raw = str(form.get(name, "") or "").strip()
    if not raw:
        if required:
            errors.append(f"Enter the {label}.")
        return None
    try:
        value = int(raw)
    except ValueError:
        errors.append(f"Enter a valid {label}.")
        return None
    if value < 1:
        errors.append(f"{label.capitalize()} must be positive.")
        return None
    return value


def _decimal(form: dict, name: str, label: str, errors: list[str], *, allow_zero=False):
    raw = str(form.get(name, "") or "").strip()
    if not raw:
        errors.append(f"Enter the {label}.")
        return None
    try:
        value = Decimal(raw)
    except (InvalidOperation, ValueError):
        errors.append(f"Enter a valid {label}.")
        return None
    if not value.is_finite():
        errors.append(f"Enter a finite {label}.")
        return None
    minimum = Decimal("0") if allow_zero else Decimal("0.01")
    if value < minimum:
        errors.append(f"{label.capitalize()} must be at least {minimum}.")
        return None
    if value > Decimal("99999999.99"):
        errors.append(f"{label.capitalize()} is too large.")
        return None
    return value.quantize(Decimal("0.01"))


def _date(form: dict, name: str, label: str, errors: list[str]):
    raw = str(form.get(name, "") or "").strip()
    if not raw:
        errors.append(f"Enter the {label}.")
        return None
    if not DATE_RE.match(raw):
        errors.append(f"{label.capitalize()} must be YYYY-MM-DD.")
        return None
    return raw


def _optional_date(form: dict, name: str, errors: list[str]):
    raw = str(form.get(name, "") or "").strip()
    if not raw:
        return None
    if not DATE_RE.match(raw):
        errors.append(f"{name} must be YYYY-MM-DD.")
        return None
    return raw


def _mode(form: dict, errors: list[str]) -> str | None:
    value = str(form.get("payment_mode", "") or "").strip().lower()
    if value not in PAYMENT_MODES:
        errors.append("Select a valid payment mode.")
        return None
    return value


def _reference(form: dict, errors: list[str]) -> str | None:
    raw = str(form.get("transaction_ref", "") or "").strip()
    if not raw:
        return None
    if not REF_RE.match(raw):
        errors.append("Reference may contain letters, digits, dots, dashes, slashes, colons and underscores only.")
        return None
    return raw


def _remarks(form: dict, errors: list[str]) -> str | None:
    raw = str(form.get("remarks", "") or "").strip()
    if len(raw) > 255:
        errors.append("Remarks must be 255 characters or fewer.")
        return None
    return raw or None


def validate_structure_form(form: dict) -> tuple[dict, list[str]]:
    data: dict = {}
    errors: list[str] = []
    for key, label in (
        ("course_id", "course"),
        ("academic_year_id", "academic year"),
        ("semester_number", "semester"),
    ):
        data[key] = _int(form, key, label, errors)
    head = str(form.get("fee_head", "") or "").strip()
    if not HEAD_RE.match(head):
        errors.append("Fee head must be 2-99 letters, digits or common punctuation.")
    else:
        data["fee_head"] = head
    amount = _decimal(form, "amount", "amount", errors, allow_zero=True)
    if amount is not None:
        data["amount"] = amount
    data["due_date"] = _optional_date(form, "due_date", errors)
    raw_flag = str(form.get("is_mandatory", "1") or "").strip().lower()
    data["is_mandatory"] = raw_flag not in {"0", "false", "off", "no"}
    return data, errors


def validate_payment_form(form: dict) -> tuple[dict, list[str]]:
    data: dict = {}
    errors: list[str] = []
    data["student_id"] = _int(form, "student_id", "student", errors)
    data["fee_structure_id"] = _int(form, "fee_structure_id", "fee structure", errors)
    amount = _decimal(form, "amount_paid", "amount", errors)
    if amount is not None:
        data["amount_paid"] = amount
    data["payment_date"] = _date(form, "payment_date", "payment date", errors)
    data["payment_mode"] = _mode(form, errors)
    data["transaction_ref"] = _reference(form, errors)
    data["remarks"] = _remarks(form, errors)
    return data, errors


def validate_verification_form(form: dict) -> tuple[str, list[str]]:
    errors: list[str] = []
    note = str(form.get("verification_note", "") or "").strip()
    if len(note) < 8:
        errors.append("Enter a verification note of at least 8 characters.")
    elif len(note) > 255:
        errors.append("Verification note must be 255 characters or fewer.")
    return note, errors


def validate_correction_form(form: dict) -> tuple[dict, list[str]]:
    data: dict = {}
    errors: list[str] = []
    reason = str(form.get("reason", "") or "").strip()
    if len(reason) < 8:
        errors.append("A correction reason of at least 8 characters is required.")
    elif len(reason) > 255:
        errors.append("Correction reason must be 255 characters or fewer.")
    else:
        data["reason"] = reason
    amount = _decimal(form, "amount_paid", "amount", errors)
    if amount is not None:
        data["amount_paid"] = amount
    data["payment_date"] = _date(form, "payment_date", "payment date", errors)
    data["payment_mode"] = _mode(form, errors)
    data["transaction_ref"] = _reference(form, errors)
    status = str(form.get("payment_status", "") or "").strip().lower()
    if status not in PAYMENT_STATUSES:
        errors.append("Select a valid payment status.")
    else:
        data["payment_status"] = status
    data["remarks"] = _remarks(form, errors)
    return data, errors


def parse_id_list(value) -> list[int]:
    """Accept a JSON list or a repeated/comma-separated form field."""
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        raw_items = list(value)
    elif isinstance(value, str):
        raw_items = value.split(",")
    else:
        return []
    result: list[int] = []
    for item in raw_items:
        try:
            number = int(str(item).strip())
        except (TypeError, ValueError):
            continue
        if number > 0 and number not in result:
            result.append(number)
    return result
