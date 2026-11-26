"""Business rules and transactional writes for Attendance."""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Mapping

from mysql.connector import IntegrityError

from app.db import get_cursor
from app.realtime.audit import record_audit
from app.realtime.events import queue_event, utc_naive_string
from app.realtime.publish import publish_committed_events
from app.realtime.scopes import faculty_room, role_room, student_room, subject_room
from app.repositories import attendance_repository as repo

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
SESSION_TYPES = ("lecture", "lab", "tutorial", "other")
MAX_BULK_RECORDS = 200


def _int(value: Any, field: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} must be a whole number")


def _validate_date(value: Any, field: str) -> str:
    text = str(value or "")
    if not DATE_RE.match(text):
        raise ValueError(f"{field} must be YYYY-MM-DD")
    try:
        date.fromisoformat(text)
    except ValueError:
        raise ValueError(f"{field} is not a valid date")
    return text


def _validate_time(value: Any, field: str, *, required: bool = True) -> str | None:
    if value in (None, "") and not required:
        return None
    text = str(value or "")
    if not TIME_RE.match(text):
        raise ValueError(f"{field} must be HH:MM in 24-hour time")
    return text


def _attended_count(row: Mapping[str, Any], policy: Mapping[str, Any] | None) -> int | None:
    if not policy:
        return None
    total = int(row.get("total") or row.get("total_marked") or 0)
    if not total:
        return None
    def count_for(status: str) -> int:
        return int(row.get(f"{status}_count") or row.get(status) or 0)

    count = count_for("present")
    if policy.get("count_late_as_present"):
        count += count_for("late")
    if policy.get("count_excused_as_present"):
        count += count_for("excused")
    return count


def _percentage(attended: int | None, total: int) -> float | None:
    if attended is None or not total:
        return None
    return round(float(Decimal(attended) * Decimal(100) / Decimal(total)), 2)


def faculty_options(user: Mapping[str, Any]) -> dict[str, Any]:
    with get_cursor() as cursor:
        return repo.faculty_options(cursor, faculty_id=int(user["faculty_id"]))


def faculty_sessions(user: Mapping[str, Any], filters: Mapping[str, Any]) -> list[dict[str, Any]]:
    subject_id = _int(filters.get("subject_id"), "subject_id")
    semester_id = _int(filters.get("semester_id"), "semester_id")
    section = str(filters.get("section") or "").strip()
    with get_cursor() as cursor:
        assignment = repo.find_assignment(
            cursor,
            faculty_id=int(user["faculty_id"]),
            subject_id=subject_id,
            semester_id=semester_id,
            section=section,
        )
        if not assignment:
            raise PermissionError("You are not assigned to this subject, semester and section")
        return repo.sessions(cursor, assignment=assignment)


def roster(user: Mapping[str, Any], filters: Mapping[str, Any]) -> dict[str, Any]:
    session_id = filters.get("session_id")
    with get_cursor() as cursor:
        if session_id:
            session = repo.find_session(
                cursor,
                session_id=_int(session_id, "session_id"),
                faculty_id=int(user["faculty_id"]),
            )
            if not session:
                raise PermissionError("You are not assigned to this attendance session")
            assignment = session
        else:
            assignment = repo.find_assignment(
                cursor,
                faculty_id=int(user["faculty_id"]),
                subject_id=_int(filters.get("subject_id"), "subject_id"),
                semester_id=_int(filters.get("semester_id"), "semester_id"),
                section=str(filters.get("section") or "").strip(),
            )
            if not assignment:
                raise PermissionError("You are not assigned to this subject, semester and section")
            session = None
        students = repo.roster(cursor, assignment=assignment, session_id=session["session_id"] if session else None)
    return {
        "assignment": {
            "assignment_id": assignment["assignment_id"],
            "subject_id": assignment["subject_id"],
            "semester_id": assignment["semester_id"],
            "section": assignment["section"],
        },
        "session": dict(session) if session else None,
        "students": students,
    }


def create_session(user: Mapping[str, Any], payload: Mapping[str, Any]) -> dict[str, Any]:
    session_date = _validate_date(payload.get("session_date"), "session_date")
    start_time = _validate_time(payload.get("start_time"), "start_time")
    end_time = _validate_time(payload.get("end_time"), "end_time", required=False)
    session_type = str(payload.get("session_type") or "lecture")
    if session_type not in SESSION_TYPES:
        raise ValueError("Unsupported session type")

    event_keys: list[str] = []
    with get_cursor(commit=True) as cursor:
        assignment = repo.find_assignment(
            cursor,
            faculty_id=int(user["faculty_id"]),
            subject_id=_int(payload.get("subject_id"), "subject_id"),
            semester_id=_int(payload.get("semester_id"), "semester_id"),
            section=str(payload.get("section") or "").strip(),
        )
        if not assignment:
            raise PermissionError("You are not assigned to this subject, semester and section")
        session_day = date.fromisoformat(session_date)
        if session_day > date.today():
            raise ValueError("Attendance sessions cannot be dated in the future")
        window = repo.semester_window(cursor, semester_id=int(assignment["semester_id"]))
        if window:
            if window.get("start_date") and session_day < date.fromisoformat(str(window["start_date"])):
                raise ValueError("The session date is before the semester start date")
            if window.get("end_date") and session_day > date.fromisoformat(str(window["end_date"])):
                raise ValueError("The session date is after the semester end date")
        try:
            cursor.execute(
                """
                INSERT INTO attendance_sessions
                    (assignment_id, session_date, start_time, end_time, topic,
                     session_type, created_by_user_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    assignment["assignment_id"],
                    session_date,
                    start_time,
                    end_time,
                    (payload.get("topic") or "")[:200] or None,
                    session_type,
                    user["user_id"],
                ),
            )
        except IntegrityError:
            raise ValueError("A session already exists for this subject, date and start time") from None
        session_id = int(cursor.lastrowid)

        event_keys.append(
            queue_event(
                cursor,
                event_type="attendance.session_created",
                aggregate_type="attendance_session",
                aggregate_id=session_id,
                room=role_room("admin"),
                audience_scope="role",
                scope_key="admin",
                payload={
                    "session_id": session_id,
                    "subject_id": assignment["subject_id"],
                    "semester_id": assignment["semester_id"],
                    "section": assignment["section"],
                    "session_date": session_date,
                },
            )
        )
        event_keys.append(
            queue_event(
                cursor,
                event_type="attendance.session_created",
                aggregate_type="attendance_session",
                aggregate_id=session_id,
                room=subject_room(
                    assignment["subject_id"], assignment["semester_id"], assignment["section"]
                ),
                audience_scope="subject",
                payload={
                    "session_id": session_id,
                    "subject_id": assignment["subject_id"],
                    "semester_id": assignment["semester_id"],
                    "section": assignment["section"],
                    "session_date": session_date,
                },
            )
        )
        record_audit(
            cursor=cursor,
            action="attendance.session_created",
            entity_type="attendance_session",
            entity_id=session_id,
            details={"subject_id": assignment["subject_id"], "session_date": session_date},
        )
    publish_committed_events(event_keys)
    return {"session_id": session_id, "event_keys": event_keys}


def submit_bulk(user: Mapping[str, Any], payload: Mapping[str, Any]) -> dict[str, Any]:
    session_id = _int(payload.get("session_id"), "session_id")
    records = payload.get("records")
    if not isinstance(records, list) or not records:
        raise ValueError("At least one attendance record is required")
    if len(records) > MAX_BULK_RECORDS:
        raise ValueError(f"A maximum of {MAX_BULK_RECORDS} records can be submitted at once")

    event_keys: list[str] = []
    counts = {status: 0 for status in repo.VALID_STATUSES}
    inserted = updated = 0

    with get_cursor(commit=True) as cursor:
        session = repo.find_session(
            cursor, session_id=session_id, faculty_id=int(user["faculty_id"])
        )
        if not session:
            raise PermissionError("You are not assigned to this attendance session")
        if session.get("status") == "finalized":
            raise PermissionError("Finalized attendance can only be changed through an approved correction")
        allowed = repo.allowed_enrolments(
            cursor,
            assignment={
                "subject_id": session["subject_id"],
                "semester_id": session["semester_id"],
                "section": session["section"],
            },
        )
        seen_enrolments: set[int] = set()

        for item in records:
            if not isinstance(item, Mapping):
                raise ValueError("Each attendance record must be an object")
            enrolment_id = _int(item.get("enrolment_id"), "enrolment_id")
            if enrolment_id in seen_enrolments:
                raise ValueError("Duplicate enrolment in submission")
            seen_enrolments.add(enrolment_id)
            if enrolment_id not in allowed:
                raise PermissionError("A submitted student is not enrolled in this session")
            status = str(item.get("status") or "")
            if status not in repo.VALID_STATUSES:
                raise ValueError("Unsupported attendance status")
            remarks = (item.get("remarks") or "")[:255] or None

            cursor.execute(
                """
                SELECT attendance_id, status, remarks
                FROM attendance_records
                WHERE session_id = %s AND enrolment_id = %s
                LIMIT 1
                """,
                (session_id, enrolment_id),
            )
            existing = cursor.fetchone()
            if existing:
                changed = existing["status"] != status or (existing["remarks"] or None) != remarks
                if changed:
                    reason = (payload.get("reason") or "").strip()
                    if not reason:
                        raise ValueError("A correction reason is required when editing attendance")
                    cursor.execute(
                        """
                        UPDATE attendance_records
                        SET status = %s, remarks = %s, marked_at = CURRENT_TIMESTAMP,
                            marked_by_user_id = %s
                        WHERE attendance_id = %s
                        """,
                        (status, remarks, user["user_id"], existing["attendance_id"]),
                    )
                    cursor.execute(
                        """
                        INSERT INTO attendance_corrections
                            (attendance_id, session_id, enrolment_id, previous_status,
                             new_status, previous_remarks, new_remarks, reason,
                             corrected_by_user_id, corrected_at)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            existing["attendance_id"],
                            session_id,
                            enrolment_id,
                            existing["status"],
                            status,
                            existing["remarks"],
                            remarks,
                            reason[:255],
                            user["user_id"],
                            utc_naive_string(),
                        ),
                    )
                    updated += 1
            else:
                cursor.execute(
                    """
                    INSERT INTO attendance_records
                        (session_id, enrolment_id, status, remarks, marked_by_user_id)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (session_id, enrolment_id, status, remarks, user["user_id"]),
                )
                inserted += 1
            counts[status] += 1

            event_keys.append(
                queue_event(
                    cursor,
                    event_type="attendance.marked",
                    aggregate_type="attendance_record",
                    aggregate_id=f"{session_id}:{enrolment_id}",
                    room=student_room(allowed[enrolment_id]),
                    audience_scope="student",
                    payload={
                        "session_id": session_id,
                        "subject_id": session["subject_id"],
                        "semester_id": session["semester_id"],
                        "session_date": str(session["session_date"]),
                        "status": status,
                    },
                )
            )

        total = sum(counts.values())
        aggregate_payload = {
            "session_id": session_id,
            "subject_id": session["subject_id"],
            "semester_id": session["semester_id"],
            "section": session["section"],
            "total": total,
            "counts": counts,
        }
        event_keys.append(
            queue_event(
                cursor,
                event_type="attendance.submitted",
                aggregate_type="attendance_session",
                aggregate_id=session_id,
                room=role_room("admin"),
                audience_scope="role",
                scope_key="admin",
                payload=aggregate_payload,
            )
        )
        event_keys.append(
            queue_event(
                cursor,
                event_type="attendance.submitted",
                aggregate_type="attendance_session",
                aggregate_id=session_id,
                room=subject_room(session["subject_id"], session["semester_id"], session["section"]),
                audience_scope="subject",
                payload=aggregate_payload,
            )
        )
        record_audit(
            cursor=cursor,
            action="attendance.submitted",
            entity_type="attendance_session",
            entity_id=session_id,
            details={
                "inserted": inserted,
                "updated": updated,
                "counts": counts,
                "subject_id": session["subject_id"],
            },
        )

    publish_committed_events(event_keys)
    return {
        "session_id": session_id,
        "inserted": inserted,
        "updated": updated,
        "counts": counts,
        "event_keys": event_keys,
    }


def finalize_session(user: Mapping[str, Any], session_id: int) -> dict[str, Any]:
    """Finalize a complete draft session. No attendance record is created here."""
    event_keys: list[str] = []
    with get_cursor(commit=True) as cursor:
        session = repo.find_session(
            cursor, session_id=_int(session_id, "session_id"), faculty_id=int(user["faculty_id"])
        )
        if not session:
            raise PermissionError("You are not assigned to this attendance session")
        if session.get("status") == "finalized":
            raise ValueError("This attendance session is already finalized")
        allowed = repo.allowed_enrolments(
            cursor,
            assignment={
                "subject_id": session["subject_id"],
                "semester_id": session["semester_id"],
                "section": session["section"],
            },
        )
        counts = repo.record_counts(cursor, session_id=session_id)
        marked = int(counts.get("total_marked") or 0)
        if not allowed:
            raise ValueError("There are no active enrolments for this session")
        if marked < len(allowed):
            raise ValueError(
                f"Attendance is incomplete: {marked} of {len(allowed)} enrolled students are marked"
            )
        repo.finalize_session(cursor, session_id=session_id, user_id=int(user["user_id"]))
        audit_details = {
            "total": marked,
            "counts": {key: counts.get(key, 0) for key in ("present_count", "absent_count", "late_count", "excused_count")},
        }
        payload = {
            "session_id": session_id,
            "subject_id": session["subject_id"],
            "semester_id": session["semester_id"],
            "section": session["section"],
            "session_date": str(session["session_date"]),
            "total": marked,
        }
        for room, scope, scope_key in (
            (role_room("admin"), "role", "admin"),
            (subject_room(session["subject_id"], session["semester_id"], session["section"]), "subject", None),
        ):
            event_keys.append(
                queue_event(
                    cursor,
                    event_type="attendance.finalized",
                    aggregate_type="attendance_session",
                    aggregate_id=session_id,
                    room=room,
                    audience_scope=scope,
                    scope_key=scope_key,
                    payload=payload,
                )
            )
        record_audit(
            cursor=cursor,
            action="attendance.finalized",
            entity_type="attendance_session",
            entity_id=session_id,
            details=audit_details,
        )
    publish_committed_events(event_keys)
    return {"session_id": session_id, "status": "finalized", "marked": marked, "event_keys": event_keys}


def correct_record(user: Mapping[str, Any], attendance_id: int, payload: Mapping[str, Any]) -> dict[str, Any]:
    reason = str(payload.get("reason") or "").strip()
    if not reason:
        raise ValueError("A correction reason is required")
    status = str(payload.get("status") or "")
    if status not in repo.VALID_STATUSES:
        raise ValueError("Unsupported attendance status")
    remarks = (payload.get("remarks") or "")[:255] or None

    event_keys: list[str] = []
    with get_cursor(commit=True) as cursor:
        cursor.execute(
            """
            SELECT ar.attendance_id, ar.session_id, ar.enrolment_id, ar.status, ar.remarks,
                   ses.assignment_id, ses.status AS session_status,
                   a.faculty_id, a.subject_id, a.semester_id, a.section,
                   e.student_id
            FROM attendance_records ar
            JOIN attendance_sessions ses ON ses.session_id = ar.session_id
            JOIN faculty_subject_assignments a ON a.assignment_id = ses.assignment_id
            JOIN student_enrolments e ON e.enrolment_id = ar.enrolment_id
            WHERE ar.attendance_id = %s
            LIMIT 1
            """,
            (attendance_id,),
        )
        row = cursor.fetchone()
        if not row:
            raise LookupError("Attendance record not found")
        is_admin = user.get("role") == "admin"
        is_assigned_faculty = (
            user.get("role") == "faculty"
            and int(user.get("faculty_id") or -1) == int(row["faculty_id"])
        )
        if not is_admin and not is_assigned_faculty:
            raise PermissionError("You may not correct this attendance record")
        if not is_admin and row.get("session_status") == "finalized":
            raise PermissionError(
                "Finalized attendance can only be changed through an approved correction"
            )

        previous_status = row["status"]
        previous_remarks = row["remarks"]
        cursor.execute(
            """
            UPDATE attendance_records
            SET status = %s, remarks = %s, marked_at = CURRENT_TIMESTAMP,
                marked_by_user_id = %s
            WHERE attendance_id = %s
            """,
            (status, remarks, user["user_id"], attendance_id),
        )
        cursor.execute(
            """
            INSERT INTO attendance_corrections
                (attendance_id, session_id, enrolment_id, previous_status, new_status,
                 previous_remarks, new_remarks, reason, corrected_by_user_id, corrected_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                attendance_id,
                row["session_id"],
                row["enrolment_id"],
                previous_status,
                status,
                previous_remarks,
                remarks,
                reason[:255],
                user["user_id"],
                utc_naive_string(),
            ),
        )
        aggregate_payload = {
            "attendance_id": attendance_id,
            "session_id": row["session_id"],
            "subject_id": row["subject_id"],
            "previous_status": previous_status,
            "new_status": status,
        }
        event_keys.append(
            queue_event(
                cursor,
                event_type="attendance.corrected",
                aggregate_type="attendance_record",
                aggregate_id=attendance_id,
                room=role_room("admin"),
                audience_scope="role",
                scope_key="admin",
                payload=aggregate_payload,
            )
        )
        event_keys.append(
            queue_event(
                cursor,
                event_type="attendance.corrected",
                aggregate_type="attendance_record",
                aggregate_id=attendance_id,
                room=student_room(row["student_id"]),
                audience_scope="student",
                payload=aggregate_payload,
            )
        )
        record_audit(
            cursor=cursor,
            action="attendance.corrected",
            entity_type="attendance_record",
            entity_id=attendance_id,
            details={
                "previous_status": previous_status,
                "new_status": status,
                "reason": reason[:255],
            },
        )
    publish_committed_events(event_keys)
    return {"attendance_id": attendance_id, "status": status, "event_keys": event_keys}


def request_correction(
    user: Mapping[str, Any], attendance_id: int, payload: Mapping[str, Any]
) -> dict[str, Any]:
    """Create a student/faculty request to change finalized attendance."""
    role = user.get("role")
    if role not in {"student", "faculty"}:
        raise PermissionError("Only the student or assigned faculty may request a correction")
    reason = str(payload.get("reason") or "").strip()
    if not reason:
        raise ValueError("A correction reason is required")
    requested_status = str(payload.get("status") or "")
    if requested_status not in repo.VALID_STATUSES:
        raise ValueError("Unsupported attendance status")

    event_keys: list[str] = []
    with get_cursor(commit=True) as cursor:
        row = repo.attendance_record_details(cursor, attendance_id=_int(attendance_id, "attendance_id"))
        if not row:
            raise LookupError("Attendance record not found")
        if role == "student":
            if int(user.get("student_id") or -1) != int(row["student_id"]):
                raise PermissionError("You may only request corrections to your own attendance")
        elif int(user.get("faculty_id") or -1) != int(row["faculty_id"]):
            raise PermissionError("You are not assigned to this attendance record")
        if row.get("session_status") != "finalized":
            raise ValueError("Corrections may only be requested for finalized attendance")
        if requested_status == row["status"]:
            raise ValueError("The requested status is already recorded")
        if repo.pending_request_exists(cursor, attendance_id=attendance_id):
            raise ValueError("A correction request is already pending for this record")

        request_id = repo.insert_correction_request(
            cursor,
            data={
                "attendance_id": attendance_id,
                "session_id": row["session_id"],
                "enrolment_id": row["enrolment_id"],
                "requested_by_user_id": int(user["user_id"]),
                "requested_status": requested_status,
                "reason": reason,
            },
        )
        event_keys.append(
            queue_event(
                cursor,
                event_type="attendance.correction_requested",
                aggregate_type="attendance_correction_request",
                aggregate_id=request_id,
                room=role_room("admin"),
                audience_scope="role",
                scope_key="admin",
                payload={
                    "request_id": request_id,
                    "session_id": row["session_id"],
                    "subject_id": row["subject_id"],
                },
            )
        )
        record_audit(
            cursor=cursor,
            action="attendance.correction_requested",
            entity_type="attendance_correction_request",
            entity_id=request_id,
            details={"session_id": row["session_id"], "requested_status": requested_status},
        )
    publish_committed_events(event_keys)
    return {"request_id": request_id, "status": "pending", "event_keys": event_keys}


def review_correction(
    user: Mapping[str, Any], request_id: int, payload: Mapping[str, Any]
) -> dict[str, Any]:
    """Admin-only approval or rejection of a finalized-attendance correction."""
    if user.get("role") != "admin":
        raise PermissionError("Only an administrator may authorize attendance corrections")
    decision = str(payload.get("decision") or "").strip().lower()
    if decision not in {"approve", "reject"}:
        raise ValueError("decision must be approve or reject")
    decision_note = str(payload.get("decision_note") or "").strip()

    event_keys: list[str] = []
    with get_cursor(commit=True) as cursor:
        row = repo.correction_request(cursor, request_id=_int(request_id, "request_id"))
        if not row:
            raise LookupError("Correction request not found")
        if row["status"] != "pending":
            raise ValueError("This correction request has already been decided")
        if decision == "approve":
            reason = f"{row['reason']} · {decision_note}" if decision_note else row["reason"]
            cursor.execute(
                """
                UPDATE attendance_records
                SET status = %s, marked_by_user_id = %s, marked_at = CURRENT_TIMESTAMP
                WHERE attendance_id = %s
                """,
                (row["requested_status"], int(user["user_id"]), row["attendance_id"]),
            )
            cursor.execute(
                """
                INSERT INTO attendance_corrections
                    (attendance_id, session_id, enrolment_id, previous_status, new_status,
                     previous_remarks, new_remarks, reason, corrected_by_user_id, corrected_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    row["attendance_id"], row["session_id"], row["enrolment_id"],
                    row["current_status"], row["requested_status"],
                    row["current_remarks"], row["current_remarks"],
                    reason[:255], int(user["user_id"]), utc_naive_string(),
                ),
            )
        repo.decide_correction_request(
            cursor,
            request_id=request_id,
            data={
                "status": "approved" if decision == "approve" else "rejected",
                "decided_by_user_id": int(user["user_id"]),
                "decision_note": decision_note,
            },
        )
        aggregate_payload = {
            "request_id": request_id,
            "session_id": row["session_id"],
            "decision": "approved" if decision == "approve" else "rejected",
        }
        event_keys.append(
            queue_event(
                cursor,
                event_type="attendance.correction_reviewed",
                aggregate_type="attendance_correction_request",
                aggregate_id=request_id,
                room=role_room("admin"),
                audience_scope="role",
                scope_key="admin",
                payload=aggregate_payload,
            )
        )
        event_keys.append(
            queue_event(
                cursor,
                event_type="attendance.correction_reviewed",
                aggregate_type="attendance_correction_request",
                aggregate_id=request_id,
                room=student_room(int(row["student_id"])),
                audience_scope="student",
                payload=aggregate_payload,
            )
        )
        record_audit(
            cursor=cursor,
            action="attendance.correction_reviewed",
            entity_type="attendance_correction_request",
            entity_id=request_id,
            details={"decision": aggregate_payload["decision"], "session_id": row["session_id"]},
        )
    publish_committed_events(event_keys)
    return {"request_id": request_id, "decision": aggregate_payload["decision"], "event_keys": event_keys}


def correction_requests_view(
    user: Mapping[str, Any], filters: Mapping[str, Any]
) -> list[dict[str, Any]]:
    role = user.get("role")
    scoped = dict(filters)
    if role == "faculty":
        scoped["faculty_id"] = int(user["faculty_id"])
    elif role == "student":
        scoped["student_id"] = int(user["student_id"])
    elif role != "admin":
        raise PermissionError("Unsupported role")
    with get_cursor() as cursor:
        return repo.correction_requests(cursor, filters=scoped)


def _empty_counts(subject_id: int, code: str, name: str, total: int = 0) -> dict[str, Any]:
    return {
        "subject_id": subject_id,
        "subject_code": code,
        "subject_name": name,
        "total": total,
        "marked": 0,
        "unmarked": total,
        "present": 0,
        "absent": 0,
        "late": 0,
        "excused": 0,
    }


def student_view(user: Mapping[str, Any]) -> dict[str, Any]:
    """Return a student's own attendance using conducted sessions as denominator."""
    student_id = _int(user.get("student_id"), "student_id")
    with get_cursor() as cursor:
        records = repo.student_records(cursor, student_id=student_id)
        sessions = repo.student_sessions(cursor, student_id=student_id)
        policy = repo.get_policy(cursor)

    grouped: dict[int, dict[str, Any]] = {}
    for row in sessions:
        grouped[int(row["subject_id"])] = _empty_counts(
            int(row["subject_id"]),
            str(row.get("subject_code") or ""),
            str(row.get("subject_name") or ""),
            int(row.get("total_conducted") or 0),
        )

    history = []
    for row in records:
        status = str(row["status"])
        subject = grouped.setdefault(
            int(row["subject_id"]),
            _empty_counts(
                int(row["subject_id"]),
                str(row.get("subject_code") or ""),
                str(row.get("subject_name") or ""),
            ),
        )
        subject["marked"] += 1
        if status in subject:
            subject[status] += 1
        history.append(
            {
                "attendance_id": int(row["attendance_id"]),
                "session_id": row["session_id"],
                "session_date": str(row["session_date"]),
                "start_time": str(row["start_time"]),
                "session_status": str(row.get("session_status") or "draft"),
                "subject_id": row["subject_id"],
                "subject_code": row["subject_code"],
                "subject_name": row["subject_name"],
                "status": status,
                "remarks": row["remarks"],
            }
        )

    subjects = []
    warnings = []
    overall = _empty_counts(0, "", "", 0)
    for subject in grouped.values():
        # If a record exists but its session was removed, never drop that record.
        subject["total"] = max(int(subject["total"]), subject["marked"])
        subject["unmarked"] = max(subject["total"] - subject["marked"], 0)
        subject["attended"] = _attended_count(subject, policy)
        subject["missed"] = subject["absent"]
        subject["percentage"] = _percentage(subject["attended"], subject["total"])
        subject["shortage"] = bool(
            policy
            and subject["percentage"] is not None
            and subject["percentage"] < float(policy["minimum_percentage"])
        )
        subjects.append(subject)
        if subject["shortage"]:
            warnings.append(
                {
                    "subject_id": subject["subject_id"],
                    "subject_code": subject["subject_code"],
                    "percentage": subject["percentage"],
                    "minimum_percentage": float(policy["minimum_percentage"]),
                }
            )
        for key in ("total", "marked", "unmarked", "present", "absent", "late", "excused"):
            overall[key] += int(subject[key])

    overall["attended"] = _attended_count(overall, policy)
    overall["missed"] = overall["absent"]
    return {
        "policy_configured": policy is not None,
        "policy": (
            {
                "minimum_percentage": float(policy["minimum_percentage"]),
                "count_late_as_present": bool(policy["count_late_as_present"]),
                "count_excused_as_present": bool(policy["count_excused_as_present"]),
            }
            if policy
            else None
        ),
        "summary": overall,
        "percentage": _percentage(overall["attended"], overall["total"]),
        "subjects": subjects,
        "warnings": warnings,
        "history": history,
    }


def admin_view(filters: Mapping[str, Any]) -> dict[str, Any]:
    with get_cursor() as cursor:
        options = repo.admin_filter_options(cursor)
        sessions = repo.sessions(cursor, filters=filters)
        policy = repo.get_policy(cursor)
        shortage_rows = repo.shortage_rows(cursor)
        correction_rows = repo.corrections(cursor, filters=filters)
        pending_requests = repo.correction_requests(cursor, filters={"status": "pending"})

    stats = {
        "sessions": len(sessions),
        "records": sum(int(row.get("total_marked") or 0) for row in sessions),
        "present": sum(int(row.get("present_count") or 0) for row in sessions),
        "absent": sum(int(row.get("absent_count") or 0) for row in sessions),
        "late": sum(int(row.get("late_count") or 0) for row in sessions),
        "excused": sum(int(row.get("excused_count") or 0) for row in sessions),
    }

    shortages = []
    if policy:
        minimum = float(policy["minimum_percentage"])
        for row in shortage_rows:
            attended = _attended_count(row, policy)
            percentage = _percentage(attended, int(row["total"] or 0))
            if percentage is not None and percentage < minimum:
                shortages.append(
                    {
                        "student_id": row["student_id"],
                        "usn": row["usn"],
                        "student_name": f"{row['first_name']} {row['last_name']}".strip(),
                        "subject_id": row["subject_id"],
                        "subject_code": row["subject_code"],
                        "subject_name": row["subject_name"],
                        "total": row["total"],
                        "percentage": percentage,
                    }
                )

    return {
        "options": options,
        "sessions": sessions,
        "stats": stats,
        "policy": (
            {
                "minimum_percentage": float(policy["minimum_percentage"]),
                "count_late_as_present": bool(policy["count_late_as_present"]),
                "count_excused_as_present": bool(policy["count_excused_as_present"]),
                "notes": policy["notes"],
            }
            if policy
            else None
        ),
        "shortages": shortages,
        "corrections": correction_rows,
        "correction_requests": pending_requests,
    }


def admin_enrolments(user: Mapping[str, Any], filters: Mapping[str, Any]) -> dict[str, Any]:
    """Read-only enrolment inspection for Administrators.

    Enables an Admin to verify the real subject/section/semester relationships
    behind a register, including completed enrolments that still own saved
    attendance records. No enrolment is created or modified here.
    """
    if user.get("role") != "admin":
        raise PermissionError("Only an administrator may inspect enrolment records")
    with get_cursor() as cursor:
        rows = repo.admin_enrolments(cursor, filters=filters)
    return {
        "enrolments": rows,
        "eligible_statuses": list(repo.ELIGIBLE_ENROLMENT_STATUSES),
    }


def update_policy(user: Mapping[str, Any], payload: Mapping[str, Any]) -> dict[str, Any]:
    try:
        minimum = Decimal(str(payload.get("minimum_percentage")))
    except Exception:
        raise ValueError("minimum_percentage must be a number") from None
    if not (Decimal("0") <= minimum <= Decimal("100")):
        raise ValueError("minimum_percentage must be between 0 and 100")
    with get_cursor(commit=True) as cursor:
        repo.set_policy(
            cursor,
            data={
                "minimum_percentage": minimum,
                "count_late_as_present": bool(payload.get("count_late_as_present")),
                "count_excused_as_present": bool(payload.get("count_excused_as_present")),
                "notes": payload.get("notes"),
            },
            user_id=int(user["user_id"]),
        )
        record_audit(
            cursor=cursor,
            action="attendance.policy_updated",
            entity_type="attendance_policy",
            entity_id="default",
            details={"minimum_percentage": str(minimum)},
        )
    return {"minimum_percentage": float(minimum), "policy_configured": True}


def export_rows(filters: Mapping[str, Any]) -> list[dict[str, Any]]:
    with get_cursor() as cursor:
        return repo.sessions(cursor, filters=filters)
