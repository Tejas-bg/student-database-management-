"""Business logic for Examination and Results.

Grading rules are never invented. Grade bands are configured by an
Administrator and result computation is blocked until those bands form a
complete, gap-free 0-100 scale. Students see results only after an
Administrator explicitly publishes the exam. All writes are transactional,
audited and published to scoped rooms only after the database commit.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any, Mapping

from mysql.connector import IntegrityError

from app.db import get_cursor
from app.realtime.audit import record_audit
from app.realtime.events import queue_event, utc_naive_string
from app.realtime.publish import publish_committed_events
from app.realtime.scopes import faculty_room, role_room, student_room
from app.repositories import exam_repository as repo

MANAGE_ROLES = {"admin"}
ENTRY_ROLES = {"admin", "faculty"}
ABSENT = "absent"
WITHHELD = "withheld"

WITHHELD_REASON = (
    "Result computation is blocked: an administrator must define a complete "
    "0-100 grading scale before grades can be calculated."
)


def _int(value: Any, field: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} must be a whole number") from None


def _decimal(value: Any, field: str) -> Decimal:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError(f"{field} must be a number") from None
    if not result.is_finite():
        raise ValueError(f"{field} must be a finite number")
    return result


def _number(value) -> float | None:
    return None if value is None else float(value)


def _require_admin(role: str | None) -> None:
    if role not in MANAGE_ROLES:
        raise PermissionError("Only an administrator may perform this action")


def _queue_admin_event(cursor, event_keys: list[str], event_type: str, **payload) -> None:
    """Queue a confidential-data-free notification for administrators."""
    event_keys.append(
        queue_event(
            cursor,
            event_type=event_type,
            aggregate_type="exam",
            aggregate_id=payload.get("exam_id", "grading"),
            room=role_room("admin"),
            audience_scope="role",
            scope_key="admin",
            payload=payload,
        )
    )


# ---------------------------------------------------------------------------
# Grading configuration
# ---------------------------------------------------------------------------


def _validate_band_rows(bands: list[dict]) -> list[dict]:
    """Return bands sorted by range, or raise if they do not cover 0-100."""
    if not bands:
        raise ValueError(WITHHELD_REASON)

    ordered = sorted(bands, key=lambda band: Decimal(str(band["min_percentage"])))
    first_min = Decimal(str(ordered[0]["min_percentage"]))
    if first_min != Decimal("0"):
        raise ValueError("Grade bands must start at 0 percent.")

    previous_max: Decimal | None = None
    for band in ordered:
        low = Decimal(str(band["min_percentage"]))
        high = Decimal(str(band["max_percentage"]))
        if previous_max is not None and low != previous_max + Decimal("0.01"):
            raise ValueError(
                "Grade bands must cover every percentage exactly once, "
                "with no gaps or overlaps."
            )
        previous_max = high

    if previous_max != Decimal("100"):
        raise ValueError("Grade bands must end at 100 percent.")
    return ordered


def _configured_bands(cursor) -> list[dict]:
    """Return a valid, sorted grading scale or raise a clear ValueError."""
    return _validate_band_rows(repo.list_grade_bands(cursor))


def _serialize_band(band: dict) -> dict:
    return {
        "band_id": int(band["band_id"]),
        "min_percentage": _number(band["min_percentage"]),
        "max_percentage": _number(band["max_percentage"]),
        "grade_label": band["grade_label"],
        "grade_point": _number(band["grade_point"]),
        "is_pass": bool(band["is_pass"]),
        "sort_order": int(band["sort_order"]),
    }


def grading_config() -> dict[str, Any]:
    """Report whether a complete grading scale has been configured."""
    with get_cursor() as cursor:
        bands = repo.list_grade_bands(cursor)
    reason: str | None = None
    try:
        _validate_band_rows(bands)
        valid = True
    except ValueError as exc:
        valid = False
        reason = str(exc)
    return {
        "configured": bool(bands),
        "valid": valid,
        "reason": reason,
        "bands": [_serialize_band(band) for band in bands],
    }


def _band_change_event(cursor, event_keys: list[str], action: str, band_id: int) -> None:
    event_keys.append(
        queue_event(
            cursor,
            event_type="grading.configured",
            aggregate_type="grade_band",
            aggregate_id=band_id,
            room=role_room("admin"),
            audience_scope="role",
            scope_key="admin",
            payload={"band_id": band_id, "action": action},
        )
    )


def add_grade_band(role: str | None, data: Mapping[str, Any]) -> dict[str, Any]:
    """Add one admin-defined grade band."""
    _require_admin(role)
    event_keys: list[str] = []
    with get_cursor(commit=True) as cursor:
        label = data["grade_label"]
        if repo.get_grade_band_by_label(cursor, label):
            raise ValueError("A grade band with this label already exists.")
        band_id = repo.insert_grade_band(
            cursor,
            min_percentage=data["min_percentage"],
            max_percentage=data["max_percentage"],
            grade_label=label,
            grade_point=data["grade_point"],
            is_pass=1 if data["is_pass"] else 0,
            sort_order=data["sort_order"],
        )
        _band_change_event(cursor, event_keys, "created", band_id)
        record_audit(
            cursor=cursor,
            action="grading.band_created",
            entity_type="grade_band",
            entity_id=band_id,
            details={"grade_label": label},
        )
    publish_committed_events(event_keys)
    return {"band_id": band_id}


def update_grade_band(
    role: str | None, band_id: int, data: Mapping[str, Any]
) -> bool:
    """Update one admin-defined grade band."""
    _require_admin(role)
    event_keys: list[str] = []
    with get_cursor(commit=True) as cursor:
        existing = repo.get_grade_band(cursor, band_id)
        if existing is None:
            raise LookupError("Grade band not found")
        label = data["grade_label"]
        clash = repo.get_grade_band_by_label(cursor, label)
        if clash and int(clash["band_id"]) != band_id:
            raise ValueError("A grade band with this label already exists.")
        repo.update_grade_band(
            cursor,
            band_id,
            min_percentage=data["min_percentage"],
            max_percentage=data["max_percentage"],
            grade_label=label,
            grade_point=data["grade_point"],
            is_pass=1 if data["is_pass"] else 0,
            sort_order=data["sort_order"],
        )
        _band_change_event(cursor, event_keys, "updated", band_id)
        record_audit(
            cursor=cursor,
            action="grading.band_updated",
            entity_type="grade_band",
            entity_id=band_id,
            details={"grade_label": label},
        )
    publish_committed_events(event_keys)
    return True


def delete_grade_band(role: str | None, band_id: int) -> bool:
    """Delete one admin-defined band when no stored result uses it."""
    _require_admin(role)
    event_keys: list[str] = []
    with get_cursor(commit=True) as cursor:
        existing = repo.get_grade_band(cursor, band_id)
        if existing is None:
            raise LookupError("Grade band not found")
        if repo.grade_label_in_use(cursor, existing["grade_label"]):
            raise ValueError(
                "This grade is already used by stored results. Edit the band "
                "instead of deleting it."
            )
        repo.delete_grade_band(cursor, band_id)
        _band_change_event(cursor, event_keys, "deleted", band_id)
        record_audit(
            cursor=cursor,
            action="grading.band_deleted",
            entity_type="grade_band",
            entity_id=band_id,
            details={"grade_label": existing["grade_label"]},
        )
    publish_committed_events(event_keys)
    return True


def compute_grade(bands: list[dict], marks_obtained, maximum) -> tuple[str, str, str]:
    """Return ``(grade_label, grade_point, result_status)`` for a mark.

    The percentage is rounded to two decimals, the same precision as the
    configured bands. Band ranges are inclusive at both ends.
    """
    percentage = (
        Decimal(str(marks_obtained)) * Decimal("100") / Decimal(str(maximum))
    ).quantize(Decimal("0.01"))
    for band in bands:
        if (
            Decimal(str(band["min_percentage"]))
            <= percentage
            <= Decimal(str(band["max_percentage"]))
        ):
            status = "pass" if bool(band["is_pass"]) else "fail"
            return band["grade_label"], band["grade_point"], status
    raise ValueError(
        f"No configured grade band covers {percentage} percent. "
        "An administrator must complete the grading scale."
    )


# ---------------------------------------------------------------------------
# Exams
# ---------------------------------------------------------------------------


def _serialize_exam(exam: dict) -> dict:
    return {
        "exam_id": int(exam["exam_id"]),
        "subject_id": int(exam["subject_id"]),
        "semester_id": int(exam["semester_id"]),
        "exam_name": exam["exam_name"],
        "exam_date": str(exam["exam_date"]) if exam.get("exam_date") else None,
        "max_marks": _number(exam["max_marks"]),
        "passing_marks": _number(exam["passing_marks"]),
        "subject_code": exam["subject_code"],
        "subject_name": exam["subject_name"],
        "semester_number": int(exam["semester_number"]),
        "term_label": exam["term_label"],
        "course_id": int(exam["course_id"]),
        "course_code": exam["course_code"],
        "course_name": exam["course_name"],
        "is_published": bool(exam.get("is_published")),
        "published_at": str(exam["published_at"]) if exam.get("published_at") else None,
    }


def admin_exams(filters: Mapping[str, Any]) -> list[dict]:
    """Return exams for the admin workspace."""
    with get_cursor() as cursor:
        rows = repo.list_exams(cursor, {**dict(filters), "role": "admin"})
    return [_serialize_exam(row) for row in rows]


def faculty_exams(user: Mapping[str, Any], filters: Mapping[str, Any]) -> list[dict]:
    """Return only exams for subjects this faculty member is assigned to."""
    with get_cursor() as cursor:
        rows = repo.list_exams(
            cursor,
            {
                **dict(filters),
                "role": "faculty",
                "faculty_id": int(user["faculty_id"]),
            },
        )
    return [_serialize_exam(row) for row in rows]


def exam_detail(user: Mapping[str, Any], exam_id: int) -> dict[str, Any]:
    """Return one exam with context, scoped by the caller's role."""
    role = user.get("role")
    with get_cursor() as cursor:
        exam = repo.get_exam(cursor, exam_id)
        if exam is None:
            raise LookupError("Exam not found")
        if role == "faculty":
            sections = repo.faculty_sections(
                cursor,
                int(user["faculty_id"]),
                int(exam["subject_id"]),
                int(exam["semester_id"]),
            )
            if not sections:
                raise PermissionError("You are not assigned to this exam's subject")
        elif role == "admin":
            sections = []
        else:
            raise PermissionError("This role cannot open the exam workspace")

        assessments = repo.list_internal_assessments(
            cursor, int(exam["subject_id"]), int(exam["semester_id"])
        )
        publication = repo.get_publication(cursor, exam_id)

    return {
        "exam": _serialize_exam(exam),
        "sections": sections,
        "internal_assessments": [
            {
                "assessment_id": int(row["assessment_id"]),
                "assessment_name": row["assessment_name"],
                "max_marks": _number(row["max_marks"]),
                "weightage_percent": _number(row["weightage_percent"]),
                "assessment_date": (
                    str(row["assessment_date"]) if row["assessment_date"] else None
                ),
            }
            for row in assessments
        ],
        "publication": (
            {
                "is_published": bool(publication["is_published"]),
                "published_at": (
                    str(publication["published_at"])
                    if publication["published_at"]
                    else None
                ),
            }
            if publication
            else {"is_published": False, "published_at": None}
        ),
        "grading": grading_config(),
    }


def _queue_exam_event(
    cursor, event_keys: list[str], event_type: str, exam: dict, **extra
) -> None:
    """Notify admins and assigned faculty with IDs only."""
    payload = {
        "exam_id": int(exam["exam_id"]),
        "subject_id": int(exam["subject_id"]),
        "semester_id": int(exam["semester_id"]),
        **extra,
    }
    event_keys.append(
        queue_event(
            cursor,
            event_type=event_type,
            aggregate_type="exam",
            aggregate_id=int(exam["exam_id"]),
            room=role_room("admin"),
            audience_scope="role",
            scope_key="admin",
            payload=payload,
        )
    )
    for faculty_id in repo.assigned_faculty_ids(
        cursor, int(exam["subject_id"]), int(exam["semester_id"])
    ):
        event_keys.append(
            queue_event(
                cursor,
                event_type=event_type,
                aggregate_type="exam",
                aggregate_id=int(exam["exam_id"]),
                room=faculty_room(faculty_id),
                audience_scope="faculty",
                payload=payload,
            )
        )


def create_exam(role: str | None, data: Mapping[str, Any]) -> dict[str, Any]:
    """Create a semester exam (admin only)."""
    _require_admin(role)
    event_keys: list[str] = []
    with get_cursor(commit=True) as cursor:
        if not repo.subject_semester_exists(
            cursor, data["subject_id"], data["semester_id"]
        ):
            raise ValueError("The subject must belong to the selected semester's course.")
        if repo.exam_name_exists(
            cursor, data["subject_id"], data["semester_id"], data["exam_name"]
        ):
            raise ValueError("An exam with this name already exists for this subject and semester.")
        try:
            exam_id = repo.insert_exam(
                cursor,
                subject_id=data["subject_id"],
                semester_id=data["semester_id"],
                exam_name=data["exam_name"],
                exam_date=data["exam_date"],
                max_marks=data["max_marks"],
                passing_marks=data["passing_marks"],
            )
        except IntegrityError:
            raise ValueError("An exam with this name already exists.") from None
        repo.ensure_publication(
            cursor,
            exam_id=exam_id,
            semester_id=data["semester_id"],
            subject_id=data["subject_id"],
        )
        exam = repo.get_exam(cursor, exam_id)
        _queue_exam_event(cursor, event_keys, "exam.created", exam, action="created")
        record_audit(
            cursor=cursor,
            action="exam.created",
            entity_type="exam",
            entity_id=exam_id,
            details={
                "subject_id": data["subject_id"],
                "semester_id": data["semester_id"],
            },
        )
    publish_committed_events(event_keys)
    return {"exam_id": exam_id}


def update_exam(role: str | None, exam_id: int, data: Mapping[str, Any]) -> bool:
    """Update an exam (admin only)."""
    _require_admin(role)
    event_keys: list[str] = []
    with get_cursor(commit=True) as cursor:
        exam = repo.get_exam(cursor, exam_id)
        if exam is None:
            raise LookupError("Exam not found")
        if repo.exam_name_exists(
            cursor,
            int(exam["subject_id"]),
            int(exam["semester_id"]),
            data["exam_name"],
            exclude_exam_id=exam_id,
        ):
            raise ValueError("An exam with this name already exists for this subject and semester.")
        highest = repo.max_recorded_mark(cursor, exam_id)
        if highest is not None and Decimal(str(highest)) > data["max_marks"]:
            raise ValueError(
                "Maximum marks cannot be lower than the highest recorded mark."
            )
        repo.update_exam(
            cursor,
            exam_id,
            exam_name=data["exam_name"],
            exam_date=data["exam_date"],
            max_marks=data["max_marks"],
            passing_marks=data["passing_marks"],
        )
        updated = repo.get_exam(cursor, exam_id)
        _queue_exam_event(cursor, event_keys, "exam.updated", updated, action="updated")
        record_audit(
            cursor=cursor,
            action="exam.updated",
            entity_type="exam",
            entity_id=exam_id,
            details={"max_marks": str(data["max_marks"])},
        )
    publish_committed_events(event_keys)
    return True


def create_internal_assessment(
    role: str | None, data: Mapping[str, Any]
) -> dict[str, Any]:
    """Create an internal assessment (admin only)."""
    _require_admin(role)
    event_keys: list[str] = []
    with get_cursor(commit=True) as cursor:
        if not repo.subject_semester_exists(
            cursor, data["subject_id"], data["semester_id"]
        ):
            raise ValueError("The subject must belong to the selected semester's course.")
        if repo.internal_assessment_exists(
            cursor, data["subject_id"], data["semester_id"], data["assessment_name"]
        ):
            raise ValueError("An internal assessment with this name already exists.")
        try:
            assessment_id = repo.insert_internal_assessment(
                cursor,
                subject_id=data["subject_id"],
                semester_id=data["semester_id"],
                assessment_name=data["assessment_name"],
                max_marks=data["max_marks"],
                weightage_percent=data["weightage_percent"],
                assessment_date=data["assessment_date"],
            )
        except IntegrityError:
            raise ValueError("An internal assessment with this name already exists.") from None
        record_audit(
            cursor=cursor,
            action="exam.internal_assessment_created",
            entity_type="internal_assessment",
            entity_id=assessment_id,
            details={"subject_id": data["subject_id"]},
        )
        _queue_admin_event(
            cursor,
            event_keys,
            "exam.internal_assessment_created",
            assessment_id=assessment_id,
            subject_id=data["subject_id"],
            semester_id=data["semester_id"],
        )
    publish_committed_events(event_keys)
    return {"assessment_id": assessment_id}


def delete_internal_assessment(role: str | None, assessment_id: int) -> bool:
    """Delete an internal assessment with no recorded marks (admin only)."""
    _require_admin(role)
    event_keys: list[str] = []
    with get_cursor(commit=True) as cursor:
        assessment = repo.get_internal_assessment(cursor, assessment_id)
        if assessment is None:
            raise LookupError("Internal assessment not found")
        if repo.internal_assessment_has_marks(cursor, assessment_id):
            raise ValueError(
                "This assessment already has marks. Delete is not allowed; "
                "set a zero weightage instead."
            )
        repo.remove_internal_assessment(cursor, assessment_id)
        record_audit(
            cursor=cursor,
            action="exam.internal_assessment_deleted",
            entity_type="internal_assessment",
            entity_id=assessment_id,
        )
        _queue_admin_event(
            cursor,
            event_keys,
            "exam.internal_assessment_deleted",
            assessment_id=assessment_id,
            subject_id=int(assessment["subject_id"]),
            semester_id=int(assessment["semester_id"]),
        )
    publish_committed_events(event_keys)
    return True


# ---------------------------------------------------------------------------
# Mark entry
# ---------------------------------------------------------------------------


def exam_roster(user: Mapping[str, Any], exam_id: int) -> dict[str, Any]:
    """Return the roster and existing marks for a faculty member or admin."""
    role = user.get("role")
    with get_cursor() as cursor:
        exam = repo.get_exam(cursor, exam_id)
        if exam is None:
            raise LookupError("Exam not found")
        if role == "faculty":
            sections = repo.faculty_sections(
                cursor,
                int(user["faculty_id"]),
                int(exam["subject_id"]),
                int(exam["semester_id"]),
            )
            if not sections:
                raise PermissionError("You are not assigned to this exam's subject")
        else:
            sections = []

        students = repo.roster(
            cursor,
            subject_id=int(exam["subject_id"]),
            semester_id=int(exam["semester_id"]),
            sections=sections,
        )
        semester_marks = repo.semester_mark_map(cursor, exam_id)
        assessments = repo.list_internal_assessments(
            cursor, int(exam["subject_id"]), int(exam["semester_id"])
        )
        internal = {
            int(row["assessment_id"]): repo.internal_mark_map(
                cursor, int(row["assessment_id"])
            )
            for row in assessments
        }
        publication = repo.get_publication(cursor, exam_id)

    return {
        "exam": _serialize_exam(exam),
        "students": students,
        "semester_marks": semester_marks,
        "internal_assessments": [
            {
                "assessment_id": int(row["assessment_id"]),
                "assessment_name": row["assessment_name"],
                "max_marks": _number(row["max_marks"]),
            }
            for row in assessments
        ],
        "internal_marks": internal,
        "is_published": bool(publication and publication["is_published"]),
        "grading": grading_config(),
    }


def save_marks(
    user: Mapping[str, Any], exam_id: int, payload: Mapping[str, Any]
) -> dict[str, Any]:
    """Save a batch of semester and internal marks with full authorization."""
    role = user.get("role")
    if role not in ENTRY_ROLES:
        raise PermissionError("This role may not enter marks")

    semester_rows = payload.get("semester_marks", [])
    internal_rows = payload.get("internal_marks", [])
    if not isinstance(semester_rows, list) or not isinstance(internal_rows, list):
        raise ValueError("Marks must be submitted as lists")
    if not semester_rows and not internal_rows:
        raise ValueError("At least one mark is required")
    if len(semester_rows) + len(internal_rows) > 300:
        raise ValueError("A maximum of 300 marks can be saved at once")

    event_keys: list[str] = []
    with get_cursor(commit=True) as cursor:
        exam = repo.get_exam(cursor, exam_id)
        if exam is None:
            raise LookupError("Exam not found")
        if role == "faculty":
            sections = repo.faculty_sections(
                cursor,
                int(user["faculty_id"]),
                int(exam["subject_id"]),
                int(exam["semester_id"]),
            )
            if not sections:
                raise PermissionError("You are not assigned to this exam's subject")
        else:
            sections = []

        publication = repo.get_publication(cursor, exam_id)
        published_at = (
            publication["published_at"]
            if publication and publication["published_at"]
            else (utc_naive_string() if publication and publication["is_published"] else None)
        )

        # The scale is resolved once, before any write. An incomplete scale does
        # not block recording marks; it defers grade calculation to publish time
        # and stores the honest 'withheld' status instead of inventing a rule.
        try:
            bands = _configured_bands(cursor)
        except ValueError:
            bands = []

        existing_marks = repo.semester_mark_map(cursor, exam_id)
        saved_semester = 0
        seen_semester: set[int] = set()
        for item in semester_rows:
            if not isinstance(item, Mapping):
                raise ValueError("Each semester mark must be an object")
            enrolment_id = _int(item.get("enrolment_id"), "enrolment_id")
            if enrolment_id in seen_semester:
                raise ValueError("Duplicate enrolment in submission")
            seen_semester.add(enrolment_id)
            if not repo.enrolment_allowed(
                cursor,
                enrolment_id,
                subject_id=int(exam["subject_id"]),
                semester_id=int(exam["semester_id"]),
                sections=sections,
            ):
                raise PermissionError("A submitted student is not in this exam's scope")

            absent = bool(item.get("absent"))
            raw_mark = item.get("marks_obtained")
            if absent and (raw_mark is None or str(raw_mark).strip() == ""):
                mark = Decimal("0")
            else:
                mark = _decimal(raw_mark, "marks_obtained")
            if not (Decimal("0") <= mark <= Decimal(str(exam["max_marks"]))):
                raise ValueError("Marks must be between 0 and the exam maximum")

            if absent:
                grade = grade_point = None
                status = ABSENT
            elif bands:
                grade, grade_point, status = compute_grade(
                    bands, mark, Decimal(str(exam["max_marks"]))
                )
            else:
                grade = grade_point = None
                status = WITHHELD

            existing = existing_marks.get(enrolment_id)
            effective_published_at = (
                existing["published_at"] if existing and existing["published_at"] else published_at
            )
            repo.save_semester_mark(
                cursor,
                exam_id=exam_id,
                enrolment_id=enrolment_id,
                marks_obtained=mark,
                grade=grade,
                grade_point=grade_point,
                result_status=status,
                published_at=effective_published_at,
                user_id=int(user["user_id"]),
            )
            saved_semester += 1

        saved_internal = 0
        seen_internal: set[tuple[int, int]] = set()
        for item in internal_rows:
            if not isinstance(item, Mapping):
                raise ValueError("Each internal mark must be an object")
            assessment_id = _int(item.get("assessment_id"), "assessment_id")
            enrolment_id = _int(item.get("enrolment_id"), "enrolment_id")
            key = (assessment_id, enrolment_id)
            if key in seen_internal:
                raise ValueError("Duplicate internal mark in submission")
            seen_internal.add(key)

            assessment = repo.get_internal_assessment(cursor, assessment_id)
            if assessment is None:
                raise LookupError("Internal assessment not found")
            if (
                int(assessment["subject_id"]) != int(exam["subject_id"])
                or int(assessment["semester_id"]) != int(exam["semester_id"])
            ):
                raise ValueError("The assessment does not belong to this exam")
            if not repo.enrolment_allowed(
                cursor,
                enrolment_id,
                subject_id=int(exam["subject_id"]),
                semester_id=int(exam["semester_id"]),
                sections=sections,
            ):
                raise PermissionError("A submitted student is not in this exam's scope")

            mark = _decimal(item.get("marks_obtained"), "marks_obtained")
            if not (Decimal("0") <= mark <= Decimal(str(assessment["max_marks"]))):
                raise ValueError("Marks must be between 0 and the assessment maximum")
            remarks = str(item.get("remarks") or "")[:255] or None
            repo.save_internal_mark(
                cursor,
                assessment_id=assessment_id,
                enrolment_id=enrolment_id,
                marks_obtained=mark,
                remarks=remarks,
                user_id=int(user["user_id"]),
            )
            saved_internal += 1

        _queue_admin_event(
            cursor,
            event_keys,
            "exam.marks_entered",
            exam_id=exam_id,
            subject_id=int(exam["subject_id"]),
            semester_id=int(exam["semester_id"]),
            count=saved_semester + saved_internal,
        )
        record_audit(
            cursor=cursor,
            action="exam.marks_entered",
            entity_type="exam",
            entity_id=exam_id,
            details={"semester_marks": saved_semester, "internal_marks": saved_internal},
        )
    publish_committed_events(event_keys)
    return {
        "exam_id": exam_id,
        "semester_marks_saved": saved_semester,
        "internal_marks_saved": saved_internal,
    }


# ---------------------------------------------------------------------------
# Publication
# ---------------------------------------------------------------------------


def publish_exam(role: str | None, user: Mapping[str, Any], exam_id: int) -> dict[str, Any]:
    """Publish an exam after recomputing grades from the configured scale."""
    _require_admin(role)
    event_keys: list[str] = []
    with get_cursor(commit=True) as cursor:
        exam = repo.get_exam(cursor, exam_id)
        if exam is None:
            raise LookupError("Exam not found")
        bands = _configured_bands(cursor)
        marks = repo.marks_for_exam(cursor, exam_id)

        for mark in marks:
            if str(mark["result_status"]) == ABSENT:
                continue
            obtained = mark["marks_obtained"]
            if obtained is None:
                continue
            grade, grade_point, status = compute_grade(
                bands, obtained, Decimal(str(exam["max_marks"]))
            )
            repo.set_mark_grade(
                cursor,
                int(mark["semester_mark_id"]),
                grade=grade,
                grade_point=grade_point,
                result_status=status,
            )

        repo.ensure_publication(
            cursor,
            exam_id=exam_id,
            semester_id=int(exam["semester_id"]),
            subject_id=int(exam["subject_id"]),
        )
        published_at = utc_naive_string()
        repo.set_publication_state(
            cursor,
            exam_id=exam_id,
            is_published=True,
            published_at=published_at,
            user_id=int(user["user_id"]),
        )

        payload = {
            "exam_id": exam_id,
            "subject_id": int(exam["subject_id"]),
            "semester_id": int(exam["semester_id"]),
            "action": "published",
        }
        event_keys.append(
            queue_event(
                cursor,
                event_type="exam.published",
                aggregate_type="exam",
                aggregate_id=exam_id,
                room=role_room("admin"),
                audience_scope="role",
                scope_key="admin",
                payload=payload,
            )
        )
        for student_id in repo.published_student_ids(cursor, exam_id):
            event_keys.append(
                queue_event(
                    cursor,
                    event_type="exam.published",
                    aggregate_type="exam",
                    aggregate_id=exam_id,
                    room=student_room(student_id),
                    audience_scope="student",
                    payload=payload,
                )
            )
        record_audit(
            cursor=cursor,
            action="exam.published",
            entity_type="exam",
            entity_id=exam_id,
            details={"published_at": published_at, "graded": len(marks)},
        )
    publish_committed_events(event_keys)
    return {"exam_id": exam_id, "published_at": published_at, "graded": len(marks)}


def unpublish_exam(
    role: str | None, user: Mapping[str, Any], exam_id: int
) -> dict[str, Any]:
    """Hide an exam's results from students again (admin only)."""
    _require_admin(role)
    event_keys: list[str] = []
    with get_cursor(commit=True) as cursor:
        exam = repo.get_exam(cursor, exam_id)
        if exam is None:
            raise LookupError("Exam not found")
        repo.ensure_publication(
            cursor,
            exam_id=exam_id,
            semester_id=int(exam["semester_id"]),
            subject_id=int(exam["subject_id"]),
        )
        repo.set_publication_state(
            cursor,
            exam_id=exam_id,
            is_published=False,
            published_at=None,
            user_id=int(user["user_id"]),
        )
        payload = {
            "exam_id": exam_id,
            "subject_id": int(exam["subject_id"]),
            "semester_id": int(exam["semester_id"]),
            "action": "unpublished",
        }
        event_keys.append(
            queue_event(
                cursor,
                event_type="exam.unpublished",
                aggregate_type="exam",
                aggregate_id=exam_id,
                room=role_room("admin"),
                audience_scope="role",
                scope_key="admin",
                payload=payload,
            )
        )
        for student_id in repo.published_student_ids(cursor, exam_id):
            event_keys.append(
                queue_event(
                    cursor,
                    event_type="exam.unpublished",
                    aggregate_type="exam",
                    aggregate_id=exam_id,
                    room=student_room(student_id),
                    audience_scope="student",
                    payload=payload,
                )
            )
        record_audit(
            cursor=cursor,
            action="exam.unpublished",
            entity_type="exam",
            entity_id=exam_id,
        )
    publish_committed_events(event_keys)
    return {"exam_id": exam_id, "is_published": False}


# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------


def student_results(user: Mapping[str, Any]) -> dict[str, Any]:
    """Return only published results belonging to the signed-in student."""
    with get_cursor() as cursor:
        rows = repo.student_results(cursor, int(user["student_id"]))
    return {
        "results": [
            {
                "exam_id": int(row["exam_id"]),
                "exam_name": row["exam_name"],
                "exam_date": str(row["exam_date"]) if row["exam_date"] else None,
                "subject_id": int(row["subject_id"]),
                "subject_code": row["subject_code"],
                "subject_name": row["subject_name"],
                "semester_id": int(row["semester_id"]),
                "semester_number": int(row["semester_number"]),
                "marks_obtained": _number(row["marks_obtained"]),
                "max_marks": _number(row["max_marks"]),
                "grade": row["grade"],
                "grade_point": _number(row["grade_point"]),
                "result_status": row["result_status"],
                "published_at": (
                    str(row["published_at"]) if row["published_at"] else None
                ),
            }
            for row in rows
        ],
        "count": len(rows),
    }


def admin_results(exam_id: int) -> dict[str, Any]:
    """Return marks for one exam to an administrator (identifiers only)."""
    with get_cursor() as cursor:
        exam = repo.get_exam(cursor, exam_id)
        if exam is None:
            raise LookupError("Exam not found")
        marks = repo.marks_for_exam(cursor, exam_id)
    return {
        "exam": _serialize_exam(exam),
        "marks": [
            {
                "semester_mark_id": int(row["semester_mark_id"]),
                "enrolment_id": int(row["enrolment_id"]),
                "student_id": int(row["student_id"]),
                "marks_obtained": _number(row["marks_obtained"]),
                "grade": row["grade"],
                "grade_point": _number(row["grade_point"]),
                "result_status": row["result_status"],
                "published_at": (
                    str(row["published_at"]) if row["published_at"] else None
                ),
            }
            for row in marks
        ],
    }
