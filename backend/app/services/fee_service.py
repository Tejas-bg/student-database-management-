"""Business logic for Fees and Payments.

There is no payment gateway. Administrators record a payment as ``pending``
and then explicitly verify it; only verification marks it ``success`` and
issues a receipt number. All writes are transactional, audited and published
to scoped rooms only after commit. Students never authorize their own fees.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from decimal import Decimal
from typing import Any, Mapping

from flask import has_request_context, session
from mysql.connector import IntegrityError

from app.db import get_cursor
from app.realtime.audit import record_audit
from app.realtime.events import queue_event, utc_naive_string
from app.realtime.publish import publish_committed_events
from app.realtime.scopes import role_room, student_room
from app.repositories import fee_repository as repo
from app.validators.fee_validator import parse_id_list

ADMIN_ROLE = "admin"


def _require_admin(role: str | None) -> None:
    if role != ADMIN_ROLE:
        raise PermissionError("Only an administrator may perform this action")


def _actor_user_id() -> int | None:
    if not has_request_context():
        return None
    value = session.get("user_id")
    return int(value) if value else None


def _session_student_id() -> int:
    if not has_request_context():
        raise PermissionError("A signed-in student session is required")
    value = session.get("student_id")
    if not value:
        raise PermissionError("This account is not linked to a student record")
    return int(value)


def _number(value) -> float:
    return float(value) if value is not None else 0.0


def _queue_event(cursor, event_keys: list[str], *, event_type: str,
                 aggregate_id: int, payload: dict, student_id: int | None = None) -> None:
    """Queue an admin notice and, when relevant, one private student notice.

    Payloads contain IDs, status and counts only. No amount, balance, fee head,
    name, USN or reference number is ever present in a broadcast.
    """
    event_keys.append(
        queue_event(
            cursor,
            event_type=event_type,
            aggregate_type="fee",
            aggregate_id=aggregate_id,
            room=role_room(ADMIN_ROLE),
            audience_scope="role",
            scope_key=ADMIN_ROLE,
            payload=payload,
        )
    )
    if student_id:
        event_keys.append(
            queue_event(
                cursor,
                event_type=event_type,
                aggregate_type="fee",
                aggregate_id=aggregate_id,
                room=student_room(student_id),
                audience_scope="student",
                scope_key=str(student_id),
                payload=payload,
            )
        )


def _json(value) -> str:
    return json.dumps(value, separators=(",", ":"), sort_keys=True, default=str)


# ---------------------------------------------------------------------------
# Fee structures
# ---------------------------------------------------------------------------


def options() -> dict[str, Any]:
    with get_cursor() as cursor:
        return repo.list_options(cursor)


def list_structures(filters: dict | None = None) -> list[dict]:
    with get_cursor() as cursor:
        return repo.list_structures(cursor, filters)


def _check_structure_references(cursor, data: Mapping[str, Any]) -> None:
    course = repo.get_course(cursor, int(data["course_id"]))
    if course is None:
        raise ValueError("The selected course does not exist.")
    if str(course.get("status")) != "active":
        raise ValueError("Fees cannot be configured for an inactive course.")
    year = repo.get_academic_year(cursor, int(data["academic_year_id"]))
    if year is None:
        raise ValueError("The selected academic year does not exist.")
    if str(year.get("status")) != "active":
        raise ValueError("Fees cannot be configured for a closed academic year.")
    semester = int(data["semester_number"])
    duration = int(course.get("duration_semesters") or 0)
    if not 1 <= semester <= max(duration, 1):
        raise ValueError("Semester must be within the course duration.")
    if Decimal(str(data["amount"])) < Decimal("0"):
        raise ValueError("Amount cannot be negative.")


def create_structure(role: str | None, data: Mapping[str, Any]) -> dict[str, Any]:
    _require_admin(role)
    event_keys: list[str] = []
    with get_cursor(commit=True) as cursor:
        _check_structure_references(cursor, data)
        head = str(data["fee_head"]).strip()
        if repo.structure_by_head(cursor, int(data["course_id"]),
                                  int(data["academic_year_id"]),
                                  int(data["semester_number"]), head):
            raise ValueError("A fee head with these academic details already exists.")
        structure_id = repo.insert_structure(
            cursor,
            course_id=int(data["course_id"]),
            year_id=int(data["academic_year_id"]),
            semester=int(data["semester_number"]),
            head=head,
            amount=data["amount"],
            due_date=data.get("due_date"),
            mandatory=bool(data.get("is_mandatory")),
        )
        _queue_event(cursor, event_keys, event_type="fee.structure.created",
                     aggregate_id=structure_id,
                     payload={"structure_id": structure_id, "action": "created"})
        record_audit(cursor=cursor, action="fee.structure_created",
                     entity_type="fee_structure", entity_id=structure_id,
                     details={"course_id": int(data["course_id"]),
                              "semester_number": int(data["semester_number"])})
    publish_committed_events(event_keys)
    return {"fee_structure_id": structure_id}


def update_structure(role: str | None, structure_id: int,
                     data: Mapping[str, Any]) -> None:
    _require_admin(role)
    event_keys: list[str] = []
    with get_cursor(commit=True) as cursor:
        existing = repo.get_structure(cursor, structure_id)
        if existing is None:
            raise LookupError("Fee structure not found")
        head = str(data["fee_head"]).strip()
        clash = repo.structure_by_head(
            cursor, int(existing["course_id"]), int(existing["academic_year_id"]),
            int(existing["semester_number"]), head,
        )
        if clash and int(clash["fee_structure_id"]) != structure_id:
            raise ValueError("A fee head with these academic details already exists.")
        repo.update_structure(
            cursor, structure_id, head=head, amount=data["amount"],
            due_date=data.get("due_date"), mandatory=bool(data.get("is_mandatory")),
        )
        _queue_event(cursor, event_keys, event_type="fee.structure.updated",
                     aggregate_id=structure_id,
                     payload={"structure_id": structure_id, "action": "updated"})
        record_audit(cursor=cursor, action="fee.structure_updated",
                     entity_type="fee_structure", entity_id=structure_id,
                     details={"fee_head": head, "amount": str(data["amount"])})
    publish_committed_events(event_keys)


# ---------------------------------------------------------------------------
# Assignment (admin-reviewed, derived only from stored academic facts)
# ---------------------------------------------------------------------------


def assignment_preview(role: str | None, filters: dict | None) -> dict[str, Any]:
    _require_admin(role)
    with get_cursor() as cursor:
        return repo.assignment_preview(cursor, filters or {})


def list_assignments(filters: dict | None = None) -> list[dict]:
    with get_cursor() as cursor:
        return repo.list_assignments(cursor, filters)


def assign_fees(role: str | None, data: Mapping[str, Any]) -> dict[str, Any]:
    _require_admin(role)
    student_ids = parse_id_list(data.get("student_ids"))
    structure_ids = parse_id_list(data.get("structure_ids"))
    if not student_ids or not structure_ids:
        raise ValueError("Select at least one student and one fee structure.")

    event_keys: list[str] = []
    created = reactivated = skipped = 0
    user_id = _actor_user_id()
    with get_cursor(commit=True) as cursor:
        students = {}
        for student_id in student_ids:
            student = repo.get_student(cursor, student_id)
            if student is None:
                raise LookupError(f"Student {student_id} was not found")
            if str(student.get("status")) != "active":
                raise ValueError("Only active students can be assigned fees in bulk.")
            students[student_id] = student

        structures = {}
        for structure_id in structure_ids:
            structure = repo.get_structure(cursor, structure_id)
            if structure is None:
                raise LookupError(f"Fee structure {structure_id} was not found")
            structures[structure_id] = structure

        notified: set[int] = set()
        for student_id, student in students.items():
            for structure_id, structure in structures.items():
                if int(student["course_id"]) != int(structure["course_id"]):
                    raise ValueError(
                        "Every selected fee structure must belong to the selected students' course."
                    )
                existing = repo.get_assignment(cursor, student_id, structure_id)
                if existing and str(existing["status"]) == "active":
                    skipped += 1
                    continue
                if existing:
                    repo.reactivate_assignment(cursor, int(existing["assignment_id"]),
                                               user_id, "admin_bulk")
                    reactivated += 1
                else:
                    repo.insert_assignment(cursor, student_id=student_id,
                                           structure_id=structure_id,
                                           user_id=user_id, rule="admin_bulk")
                    created += 1
                notified.add(student_id)

        if created + reactivated == 0:
            raise ValueError("Every selected fee is already assigned to these students.")

        for student_id in sorted(notified):
            _queue_event(cursor, event_keys, event_type="fee.assignment.created",
                         aggregate_id=student_id,
                         payload={"action": "assigned", "student_id": student_id},
                         student_id=student_id)
        record_audit(cursor=cursor, action="fee.assignment_created",
                     entity_type="fee_assignment", entity_id="bulk",
                     details={"created": created, "reactivated": reactivated,
                              "skipped": skipped, "students": len(students),
                              "structures": len(structures)})
    publish_committed_events(event_keys)
    return {"created": created, "reactivated": reactivated, "skipped": skipped,
            "student_count": len(students), "structure_count": len(structures)}


# ---------------------------------------------------------------------------
# Money helpers
# ---------------------------------------------------------------------------


def _fingerprint(student_id: int, structure_id: int, amount: Decimal,
                 payment_date: str, mode: str, reference: str | None) -> str:
    source = "|".join([
        str(student_id), str(structure_id), f"{amount:.2f}",
        payment_date, mode, (reference or "").strip().upper(),
    ])
    return hashlib.sha256(source.encode("utf-8")).hexdigest()


def _receipt_number(cursor, payment_id: int, structure_id: int) -> str:
    cursor.execute(
        """SELECT receipt_no FROM fee_payments WHERE payment_id = %s""",
        (payment_id,),
    )
    row = cursor.fetchone() or {}
    if row.get("receipt_no"):
        return str(row["receipt_no"])
    cursor.execute(
        """SELECT ay.year_label FROM fee_structures AS fs
           JOIN academic_years AS ay ON ay.academic_year_id = fs.academic_year_id
           WHERE fs.fee_structure_id = %s""",
        (structure_id,),
    )
    year_row = cursor.fetchone() or {}
    year = str(year_row.get("year_label") or date.today().year)[:4]
    if not year.isdigit():
        year = str(date.today().year)
    return f"RCPT-{year}-{int(payment_id):06d}"


# ---------------------------------------------------------------------------
# Payment recording, verification and corrections
# ---------------------------------------------------------------------------


def record_payment(role: str | None, data: Mapping[str, Any]) -> dict[str, Any]:
    """Record an authorized but UNVERIFIED manual payment.

    The row is created with status ``pending``. A receipt number is issued only
    after a separate admin verification step.
    """
    _require_admin(role)
    amount = Decimal(str(data["amount_paid"]))
    student_id = int(data["student_id"])
    structure_id = int(data["fee_structure_id"])
    reference = data.get("transaction_ref") or None
    payment_date = str(data["payment_date"])
    mode = str(data["payment_mode"])

    event_keys: list[str] = []
    with get_cursor(commit=True) as cursor:
        if repo.get_student(cursor, student_id) is None:
            raise LookupError("Student not found")
        if repo.get_structure(cursor, structure_id) is None:
            raise LookupError("Fee structure not found")
        if reference and repo.payment_by_reference(cursor, str(reference)):
            raise ValueError("That transaction reference is already recorded.")

        balance = repo.outstanding_for(cursor, student_id, structure_id)
        outstanding = Decimal(str(balance["outstanding"]))
        if outstanding <= 0:
            raise ValueError("There is no outstanding balance for this fee.")
        if amount > outstanding:
            raise ValueError("Amount cannot exceed the outstanding balance.")

        duplicate = repo.matching_payment(
            cursor, student_id=student_id, structure_id=structure_id,
            amount=f"{amount:.2f}", payment_date=payment_date, mode=mode,
            reference=reference,
        )
        if duplicate:
            raise ValueError("A matching payment record already exists.")

        fingerprint = _fingerprint(student_id, structure_id, amount,
                                   payment_date, mode, reference)
        if repo.fingerprint_exists(cursor, fingerprint):
            raise ValueError("A matching payment record already exists.")

        assignment = repo.get_assignment(cursor, student_id, structure_id)
        if assignment is None:
            repo.insert_assignment(cursor, student_id=student_id,
                                   structure_id=structure_id,
                                   user_id=_actor_user_id(), rule="admin_manual")

        payment_id = repo.insert_payment(
            cursor, student_id=student_id, structure_id=structure_id,
            amount=f"{amount:.2f}", payment_date=payment_date, mode=mode,
            reference=reference, remarks=data.get("remarks"),
            status="pending", user_id=_actor_user_id(),
        )
        repo.insert_fingerprint(cursor, fingerprint, payment_id)
        _queue_event(cursor, event_keys, event_type="fee.payment.recorded",
                     aggregate_id=payment_id,
                     payload={"payment_id": payment_id, "status": "pending",
                              "action": "recorded"},
                     student_id=student_id)
        record_audit(cursor=cursor, action="fee.payment_recorded",
                     entity_type="fee_payment", entity_id=payment_id,
                     details={"student_id": student_id,
                              "structure_id": structure_id,
                              "status": "pending"})
    publish_committed_events(event_keys)
    return {"payment_id": payment_id, "status": "pending",
            "message": "Payment recorded as pending. It is not counted as paid until verified."}


def verify_payment(role: str | None, payment_id: int,
                   note: str) -> dict[str, Any]:
    _require_admin(role)
    event_keys: list[str] = []
    user_id = _actor_user_id()
    with get_cursor(commit=True) as cursor:
        payment = repo.get_payment(cursor, payment_id)
        if payment is None:
            raise LookupError("Payment record not found")
        if str(payment["payment_status"]) != "pending":
            raise ValueError("Only a pending manual payment can be verified.")

        receipt_no = _receipt_number(cursor, payment_id,
                                     int(payment["fee_structure_id"]))
        repo.set_receipt_number(cursor, payment_id, receipt_no)
        previous = _json({"payment_status": payment["payment_status"],
                          "receipt_no": payment["receipt_no"]})
        new = _json({"payment_status": "success", "receipt_no": receipt_no})
        repo.correct_payment(
            cursor, payment_id,
            amount=f"{Decimal(str(payment['amount_paid'])):.2f}",
            payment_date=str(payment["payment_date"])[:10],
            mode=str(payment["payment_mode"]),
            reference=payment.get("transaction_ref"),
            status="success", remarks=payment.get("remarks"),
        )
        repo.insert_correction(
            cursor, payment_id=payment_id, user_id=user_id,
            kind="status_change", previous=previous, new=new,
            reason=f"Verified manual payment: {note}",
        )
        _queue_event(cursor, event_keys, event_type="fee.payment.verified",
                     aggregate_id=payment_id,
                     payload={"payment_id": payment_id, "status": "success",
                              "action": "verified"},
                     student_id=int(payment["student_id"]))
        record_audit(cursor=cursor, action="fee.payment_verified",
                     entity_type="fee_payment", entity_id=payment_id,
                     details={"receipt_issued": True, "note": note})
    publish_committed_events(event_keys)
    return {"payment_id": payment_id, "status": "success", "receipt_no": receipt_no}


def correct_payment(role: str | None, payment_id: int,
                    data: Mapping[str, Any]) -> dict[str, Any]:
    _require_admin(role)
    amount = Decimal(str(data["amount_paid"]))
    status = str(data["payment_status"])
    reference = data.get("transaction_ref") or None
    event_keys: list[str] = []
    user_id = _actor_user_id()

    with get_cursor(commit=True) as cursor:
        payment = repo.get_payment(cursor, payment_id)
        if payment is None:
            raise LookupError("Payment record not found")
        if status != "success" and not data["reason"]:
            raise ValueError("A reason is required for this correction.")

        if reference:
            clash = repo.payment_by_reference(cursor, str(reference))
            if clash and int(clash["payment_id"]) != payment_id:
                raise ValueError("That transaction reference belongs to another payment.")

        balance = repo.outstanding_for(cursor, int(payment["student_id"]),
                                       int(payment["fee_structure_id"]))
        payable = Decimal(str(balance["payable"]))
        paid = Decimal(str(balance["paid"]))
        current = Decimal(str(payment["amount_paid"]))
        if str(payment["payment_status"]) == "success":
            paid -= current
        if amount > max(Decimal("0"), payable - paid):
            raise ValueError("Corrected amount cannot exceed the outstanding balance.")

        duplicate = repo.matching_payment(
            cursor, student_id=int(payment["student_id"]),
            structure_id=int(payment["fee_structure_id"]),
            amount=f"{amount:.2f}", payment_date=str(data["payment_date"]),
            mode=str(data["payment_mode"]), reference=reference,
        )
        if duplicate and int(duplicate["payment_id"]) != payment_id:
            raise ValueError("The correction would duplicate another payment record.")

        previous = _json({
            "amount_paid": str(payment["amount_paid"]),
            "payment_date": str(payment["payment_date"])[:10],
            "payment_mode": payment["payment_mode"],
            "transaction_ref": payment["transaction_ref"],
            "payment_status": payment["payment_status"],
            "remarks": payment["remarks"],
        })
        new = _json({
            "amount_paid": f"{amount:.2f}",
            "payment_date": str(data["payment_date"]),
            "payment_mode": str(data["payment_mode"]),
            "transaction_ref": reference,
            "payment_status": status,
            "remarks": data.get("remarks"),
        })

        if str(payment["payment_status"]) != status:
            kind = "status_change"
        elif Decimal(str(payment["amount_paid"])) != amount:
            kind = "amount_change"
        else:
            kind = "details_change"

        repo.correct_payment(
            cursor, payment_id, amount=f"{amount:.2f}",
            payment_date=str(data["payment_date"]), mode=str(data["payment_mode"]),
            reference=reference, status=status, remarks=data.get("remarks"),
        )
        new_fingerprint = _fingerprint(
            int(payment["student_id"]), int(payment["fee_structure_id"]), amount,
            str(data["payment_date"]), str(data["payment_mode"]), reference,
        )
        if repo.fingerprint_exists(cursor, new_fingerprint):
            raise ValueError("The correction would duplicate another payment record.")
        repo.replace_fingerprint(cursor, new_fingerprint, payment_id)

        repo.insert_correction(
            cursor, payment_id=payment_id, user_id=user_id, kind=kind,
            previous=previous, new=new, reason=str(data["reason"]),
        )
        _queue_event(cursor, event_keys, event_type="fee.payment.corrected",
                     aggregate_id=payment_id,
                     payload={"payment_id": payment_id, "status": status,
                              "action": "corrected"},
                     student_id=int(payment["student_id"]))
        record_audit(cursor=cursor, action="fee.payment_corrected",
                     entity_type="fee_payment", entity_id=payment_id,
                     details={"kind": kind, "reason": str(data["reason"])})
    publish_committed_events(event_keys)
    return {"payment_id": payment_id, "status": status, "correction_type": kind}


def payment_history(filters: dict | None = None) -> list[dict]:
    with get_cursor() as cursor:
        return repo.list_payments(cursor, filters)


def payment_detail(payment_id: int) -> dict[str, Any]:
    with get_cursor() as cursor:
        payment = repo.get_payment(cursor, payment_id)
        if payment is None:
            raise LookupError("Payment record not found")
        return {
            "payment": payment,
            "corrections": repo.list_corrections(cursor, payment_id),
            "audit": repo.audit_trail(cursor, "fee_payment", str(payment_id)),
        }


# ---------------------------------------------------------------------------
# Overviews, receipts and student-private reads
# ---------------------------------------------------------------------------


def _with_status(row: dict) -> dict:
    payable = Decimal(str(row.get("total_payable") or 0))
    paid = Decimal(str(row.get("total_paid") or 0))
    balance = max(Decimal("0"), payable - paid)
    due = str(row.get("earliest_due_date") or "")[:10]
    if int(row.get("structure_count") or 0) == 0:
        status = "unassigned"
    elif balance == 0:
        status = "paid"
    elif paid > 0:
        status = "partial"
    elif due and due < date.today().isoformat():
        status = "overdue"
    else:
        status = "pending"
    row["outstanding"] = _number(balance)
    row["status"] = status
    return row


def overview(filters: dict | None = None) -> dict[str, Any]:
    filters = filters or {}
    with get_cursor() as cursor:
        rows = [_with_status(row) for row in repo.overview(cursor, filters)]
    requested = str(filters.get("status") or "").strip()
    if requested:
        rows = [row for row in rows if row["status"] == requested]
    return {
        "rows": rows,
        "totals": {
            "total_payable": round(sum(float(row["total_payable"]) for row in rows), 2),
            "total_paid": round(sum(float(row["total_paid"]) for row in rows), 2),
            "outstanding": round(sum(float(row["outstanding"]) for row in rows), 2),
            "paid": sum(1 for row in rows if row["status"] == "paid"),
            "partial": sum(1 for row in rows if row["status"] == "partial"),
            "pending": sum(1 for row in rows if row["status"] == "pending"),
            "overdue": sum(1 for row in rows if row["status"] == "overdue"),
            "unassigned": sum(1 for row in rows if row["status"] == "unassigned"),
        },
    }


def receipt_data(payment_id: int, *, student_id: int | None = None) -> dict[str, Any]:
    with get_cursor() as cursor:
        if student_id is None:
            payment = repo.get_payment(cursor, payment_id)
        else:
            payment = repo.student_receipt(cursor, student_id, payment_id)
        if payment is None:
            raise LookupError("Receipt not found")
        if str(payment["payment_status"]) != "success" or not payment.get("receipt_no"):
            raise LookupError("A receipt is available only after a payment is verified.")
        corrections = repo.list_corrections(cursor, payment_id)
    return {"payment": payment, "corrections": corrections}


def student_summary() -> dict[str, Any]:
    student_id = _session_student_id()
    with get_cursor() as cursor:
        if repo.get_student(cursor, student_id) is None:
            raise LookupError("Linked student record not found")
        components = repo.student_components(cursor, student_id)
    payable = sum(Decimal(str(row["amount"] or 0)) for row in components)
    paid = sum(Decimal(str(row["paid_amount"] or 0)) for row in components)
    balance = max(Decimal("0"), payable - paid)
    statuses = {row["status"] for row in components}
    if balance == 0 and components:
        overall = "paid"
    elif "overdue" in statuses:
        overall = "overdue"
    elif paid > 0:
        overall = "partial"
    else:
        overall = "pending"
    return {
        "student_id": student_id,
        "total_payable": _number(payable),
        "total_paid": _number(paid),
        "outstanding": _number(balance),
        "status": overall,
        "components": components,
        "receipt_count": sum(
            1 for row in components if row["status"] in {"paid", "partial"}
        ),
    }


def student_history() -> list[dict]:
    student_id = _session_student_id()
    with get_cursor() as cursor:
        return repo.list_payments(cursor, {"student_id": student_id})


def student_receipt(payment_id: int) -> dict[str, Any]:
    return receipt_data(payment_id, student_id=_session_student_id())
