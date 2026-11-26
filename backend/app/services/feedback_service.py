"""Business logic for student feedback with permission and privacy enforcement."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Mapping

from app.db import get_cursor
from app.realtime.audit import record_audit
from app.realtime.events import queue_event
from app.realtime.publish import publish_committed_events
from app.realtime.scopes import role_room
from app.repositories import attendance_repository as attendance_repo
from app.repositories import feedback_repository as repo

FEEDBACK_CATEGORY_COURSE = "course"
MAX_RATING = 5
MAX_COMMENTS_LENGTH = 2000
ANONYMITY_MODES = ("anonymous", "identified")
CYCLE_STATUSES = ("draft", "published", "closed")


def _int(value: Any, field: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} must be a whole number") from None


def _datetime(value: Any, field: str) -> str:
    text = str(value or "").strip().replace("T", " ")
    for pattern in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(text, pattern).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
    raise ValueError(f"{field} must be a valid date and time")


def _rating(value: Any, field: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a rating from 1 to 5")
    try:
        rating = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} must be a rating from 1 to 5") from None
    if not 1 <= rating <= MAX_RATING:
        raise ValueError(f"{field} must be a rating from 1 to 5")
    return rating


def _clean_comments(value: Any) -> str:
    comments = str(value or "").strip()
    if len(comments) > MAX_COMMENTS_LENGTH:
        raise ValueError("Comments must be under 2000 characters")
    return comments


def can_submit_feedback(role: str) -> bool:
    """Only students may submit course feedback."""
    return role == "student"


def list_courses_for_student(role: str, student_id: int | None) -> list[dict]:
    """Return the signed-in student's enrolled courses with assigned faculty."""
    if not can_submit_feedback(role) or not student_id:
        return []
    with get_cursor() as cursor:
        return repo.list_student_courses(cursor, student_id)


def list_faculty_for_subject(cursor, subject_id: int, semester_id: int) -> list[dict]:
    """Return the faculty assigned to a subject for a semester."""
    return repo.list_faculty_for_subject(cursor, subject_id, semester_id)


# ---------------------------------------------------------------------------
# Admin cycle management
# ---------------------------------------------------------------------------

def create_cycle(user: Mapping[str, Any], payload: Mapping[str, Any]) -> dict[str, Any]:
    if user.get("role") != "admin":
        raise PermissionError("Only an administrator may create feedback cycles")
    title = str(payload.get("title") or "").strip()
    if not title or len(title) > 150:
        raise ValueError("A cycle title of 150 characters or fewer is required")
    semester_id = _int(payload.get("semester_id"), "semester_id")
    opens_at = _datetime(payload.get("opens_at"), "opens_at")
    closes_at = _datetime(payload.get("closes_at"), "closes_at")
    if closes_at <= opens_at:
        raise ValueError("closes_at must be after opens_at")
    anonymity_mode = str(payload.get("anonymity_mode") or "anonymous")
    if anonymity_mode not in ANONYMITY_MODES:
        raise ValueError("anonymity_mode must be anonymous or identified")

    questions = payload.get("questions")
    targets = payload.get("targets")
    if not isinstance(questions, list) or not questions:
        raise ValueError("At least one feedback question is required")
    if not isinstance(targets, list) or not targets:
        raise ValueError("At least one subject target is required")

    clean_questions = []
    for index, item in enumerate(questions, start=1):
        if not isinstance(item, Mapping):
            raise ValueError("Each question must be an object")
        text = str(item.get("question_text") or "").strip()
        if not text:
            raise ValueError("Question text is required")
        clean_questions.append(
            {
                "question_text": text[:300],
                "sort_order": _int(item.get("sort_order") or index, "sort_order"),
                "is_required": bool(item.get("is_required", True)),
            }
        )
    clean_targets = []
    for item in targets:
        if not isinstance(item, Mapping):
            raise ValueError("Each target must be an object")
        target = {"subject_id": _int(item.get("subject_id"), "subject_id")}
        faculty_id = item.get("faculty_id")
        target["faculty_id"] = _int(faculty_id, "faculty_id") if faculty_id not in (None, "") else None
        section = str(item.get("section") or "").strip()
        target["section"] = section[:10] or None
        clean_targets.append(target)

    event_keys: list[str] = []
    with get_cursor(commit=True) as cursor:
        # A cycle has one semester; every target subject must belong to that
        # semester. Otherwise no real enrolment can ever match the target and
        # an apparently published cycle is silently invisible to students.
        for target in clean_targets:
            if not repo.target_subject_matches_semester(
                cursor, semester_id=semester_id, subject_id=target["subject_id"]
            ):
                raise ValueError(
                    f"Subject {target['subject_id']} does not belong to semester {semester_id}"
                )
        cycle_id = repo.create_cycle(
            cursor,
            data={
                "title": title,
                "description": str(payload.get("description") or "")[:4000] or None,
                "semester_id": semester_id,
                "academic_period": str(payload.get("academic_period") or "")[:80] or None,
                "opens_at": opens_at,
                "closes_at": closes_at,
                "anonymity_mode": anonymity_mode,
                "comments_visible_to_faculty": payload.get("comments_visible_to_faculty", False),
                "created_by_user_id": int(user["user_id"]),
            },
        )
        for target in clean_targets:
            repo.add_cycle_target(cursor, cycle_id=cycle_id, **target)
        for question in clean_questions:
            repo.add_cycle_question(cursor, cycle_id=cycle_id, **question)
        event_keys.append(
            queue_event(
                cursor,
                event_type="feedback.cycle_created",
                aggregate_type="feedback_cycle",
                aggregate_id=cycle_id,
                room=role_room("admin"),
                audience_scope="role",
                scope_key="admin",
                payload={"cycle_id": cycle_id, "semester_id": semester_id},
            )
        )
        record_audit(
            cursor=cursor,
            action="feedback.cycle_created",
            entity_type="feedback_cycle",
            entity_id=cycle_id,
            details={"semester_id": semester_id, "anonymity_mode": anonymity_mode},
        )
    publish_committed_events(event_keys)
    return {"cycle_id": cycle_id, "status": "draft", "event_keys": event_keys}


def admin_options() -> dict[str, Any]:
    """Real semesters, subjects and assignments for Admin cycle configuration."""
    with get_cursor() as cursor:
        return attendance_repo.admin_filter_options(cursor)


def admin_cycles(user: Mapping[str, Any]) -> list[dict[str, Any]]:
    if user.get("role") != "admin":
        raise PermissionError("Only an administrator may manage feedback cycles")
    with get_cursor() as cursor:
        cycles = repo.list_cycles(cursor)
        for cycle in cycles:
            cycle["questions"] = repo.cycle_questions(cursor, cycle_id=cycle["cycle_id"])
            cycle["targets"] = repo.cycle_targets(cursor, cycle_id=cycle["cycle_id"])
    return cycles


def _set_cycle_status(user: Mapping[str, Any], cycle_id: int, status: str) -> dict[str, Any]:
    if user.get("role") != "admin":
        raise PermissionError("Only an administrator may change feedback cycle status")
    event_keys: list[str] = []
    with get_cursor(commit=True) as cursor:
        cycle = repo.get_cycle(cursor, cycle_id=_int(cycle_id, "cycle_id"))
        if not cycle:
            raise LookupError("Feedback cycle not found")
        if cycle["status"] == status:
            raise ValueError(f"This cycle is already {status}")
        if status == "published" and cycle["status"] != "draft":
            raise ValueError("Only draft cycles can be published")
        if status == "closed" and cycle["status"] != "published":
            raise ValueError("Only published cycles can be closed")
        if status == "published" and (
            not repo.cycle_targets(cursor, cycle_id=cycle_id)
            or not repo.cycle_questions(cursor, cycle_id=cycle_id)
        ):
            raise ValueError("A cycle needs at least one target and one question before publication")
        repo.set_cycle_status(cursor, cycle_id=cycle_id, status=status, user_id=int(user["user_id"]))
        event_keys.append(
            queue_event(
                cursor,
                event_type=f"feedback.cycle_{status}",
                aggregate_type="feedback_cycle",
                aggregate_id=cycle_id,
                room=role_room("admin"),
                audience_scope="role",
                scope_key="admin",
                payload={"cycle_id": cycle_id, "status": status},
            )
        )
        record_audit(
            cursor=cursor,
            action=f"feedback.cycle_{status}",
            entity_type="feedback_cycle",
            entity_id=cycle_id,
            details={"previous_status": cycle["status"]},
        )
    publish_committed_events(event_keys)
    return {"cycle_id": cycle_id, "status": status, "event_keys": event_keys}


def publish_cycle(user: Mapping[str, Any], cycle_id: int) -> dict[str, Any]:
    return _set_cycle_status(user, cycle_id, "published")


def close_cycle(user: Mapping[str, Any], cycle_id: int) -> dict[str, Any]:
    return _set_cycle_status(user, cycle_id, "closed")


# ---------------------------------------------------------------------------
# Student forms and submission
# ---------------------------------------------------------------------------

def student_forms(user: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Return only open cycles targeted to the student's real enrolments."""
    if not can_submit_feedback(user.get("role") or ""):
        raise PermissionError("Only students may view feedback forms")
    student_id = _int(user.get("student_id"), "student_id")
    with get_cursor() as cursor:
        cycles = repo.list_cycles(cursor)
        forms = []
        for cycle in cycles:
            if cycle["status"] != "published":
                continue
            targets = repo.eligible_targets(
                cursor, student_id=student_id, cycle_id=cycle["cycle_id"]
            )
            if not targets:
                continue
            forms.append(
                {
                    "cycle_id": cycle["cycle_id"],
                    "title": cycle["title"],
                    "description": cycle["description"],
                    "academic_period": cycle["academic_period"],
                    "opens_at": cycle["opens_at"],
                    "closes_at": cycle["closes_at"],
                    "anonymity_mode": cycle["anonymity_mode"],
                    "semester_id": cycle["semester_id"],
                    "semester_label": f"Semester {cycle['semester_number']} · {cycle['term_label']} · {cycle['year_label']}",
                    "questions": repo.cycle_questions(cursor, cycle_id=cycle["cycle_id"]),
                    "targets": targets,
                }
            )
        return forms


def submit_cycle_feedback(
    user: Mapping[str, Any], cycle_id: int, target_id: int,
    answers: Mapping[str, Any], comments: Any
) -> dict[str, Any]:
    if not can_submit_feedback(user.get("role") or ""):
        raise PermissionError("Only students may submit feedback")
    student_id = _int(user.get("student_id"), "student_id")
    cleaned_comments = _clean_comments(comments)
    normalized_answers: dict[int, Any] = {}
    for key, value in (answers or {}).items():
        normalized_answers[_int(key, "question_id")] = value
    answers = normalized_answers
    event_keys: list[str] = []

    with get_cursor(commit=True) as cursor:
        cycle = repo.get_cycle(cursor, cycle_id=_int(cycle_id, "cycle_id"))
        if not cycle:
            raise LookupError("Feedback cycle not found")
        if cycle["status"] != "published":
            raise ValueError("This feedback cycle is not open for submissions")
        # Visibility and submission must use the same clock. The eligibility
        # query uses MySQL NOW(), so submit must not use a second local clock.
        if not repo.cycle_is_open(cursor, cycle_id=cycle["cycle_id"]):
            raise ValueError("This feedback cycle is outside its submission window")

        targets = repo.eligible_targets(
            cursor, student_id=student_id, cycle_id=cycle["cycle_id"]
        )
        target = next(
            (row for row in targets if int(row["target_id"]) == _int(target_id, "target_id")),
            None,
        )
        if not target:
            raise PermissionError("You are not eligible to submit feedback for this target")
        if target.get("already_submitted"):
            raise ValueError("Feedback has already been submitted for this target")

        questions = repo.cycle_questions(cursor, cycle_id=cycle["cycle_id"])
        valid_ids = repo.submission_questions(cursor, cycle_id=cycle["cycle_id"])
        ratings: dict[int, int] = {}
        for question in questions:
            question_id = int(question["question_id"])
            if question_id not in valid_ids:
                raise ValueError("A submitted question does not belong to this cycle")
            if question_id in answers:
                ratings[question_id] = _rating(answers[question_id], "rating")
            elif question["is_required"]:
                raise ValueError("Please answer every required question")
        if not set(answers).issubset(valid_ids):
            raise ValueError("A submitted question does not belong to this cycle")
        if not ratings:
            raise ValueError("At least one rating is required")

        overall = float(
            (Decimal(sum(ratings.values())) / Decimal(len(ratings))).quantize(Decimal("0.01"))
        )
        feedback_id = repo.insert_submission(
            cursor,
            data={
                "cycle_id": cycle["cycle_id"],
                "student_id": student_id,
                "subject_id": target["subject_id"],
                "faculty_id": target.get("faculty_id"),
                "semester_id": target["semester_id"],
                "rating": overall,
                "comments": cleaned_comments,
                # Anonymity is a cycle policy, never a student-supplied flag.
                "is_anonymous": cycle["anonymity_mode"] == "anonymous",
            },
        )
        for question_id, rating in ratings.items():
            repo.insert_response(
                cursor, feedback_id=feedback_id, question_id=question_id, rating=rating
            )
        event_keys.append(
            queue_event(
                cursor,
                event_type="feedback.submitted",
                aggregate_type="feedback_cycle",
                aggregate_id=cycle["cycle_id"],
                room=role_room("admin"),
                audience_scope="role",
                scope_key="admin",
                payload={"cycle_id": cycle["cycle_id"], "subject_id": target["subject_id"], "questions": len(ratings)},
            )
        )
        record_audit(
            cursor=cursor,
            action="feedback.submitted",
            entity_type="feedback_cycle",
            entity_id=cycle["cycle_id"],
            details={"subject_id": target["subject_id"], "question_count": len(ratings)},
        )
    publish_committed_events(event_keys)
    return {"status": "submitted", "cycle_id": cycle["cycle_id"], "subject_id": target["subject_id"]}


def submit_feedback(
    role: str, *, student_id: int | None, subject_id: int | None,
    faculty_id: int | None, semester_id: int | None, rating: int | None,
    comments: str | None, is_anonymous: bool,
) -> tuple[bool, str]:
    """Compatibility wrapper for the original single-rating feedback form."""
    if not can_submit_feedback(role) or not student_id:
        return False, "You must be signed in as a student to submit feedback."
    if not subject_id or not semester_id:
        return False, "Course and semester are required."
    try:
        rating_value = _rating(rating, "rating")
        forms = student_forms({"role": role, "student_id": student_id})
        for form in forms:
            if int(form["semester_id"]) != int(semester_id):
                continue
            for target in form["targets"]:
                if int(target["subject_id"]) != int(subject_id):
                    continue
                if faculty_id and int(target.get("faculty_id") or 0) != int(faculty_id):
                    continue
                if target.get("already_submitted"):
                    return False, "You have already submitted feedback for this course."
                answers = {q["question_id"]: rating_value for q in form["questions"]}
                submit_cycle_feedback(
                    {"role": role, "student_id": student_id, "user_id": None},
                    form["cycle_id"], target["target_id"], answers, comments,
                )
                return True, ""
        return False, "No open feedback form is available for this course."
    except (ValueError, PermissionError, LookupError) as exc:
        return False, str(exc)


# ---------------------------------------------------------------------------
# Aggregated reporting
# ---------------------------------------------------------------------------

def _aggregate(rows: list[Mapping[str, Any]], *, allow_comments: bool) -> list[dict[str, Any]]:
    grouped: dict[tuple, dict[str, Any]] = {}
    for row in rows:
        key = (
            row["cycle_id"], row["cycle_title"], row["subject_id"],
            row["subject_code"], row["subject_name"], row["question_id"],
            row["question_text"],
        )
        entry = grouped.setdefault(
            key,
            {
                "cycle_id": row["cycle_id"],
                "cycle_title": row["cycle_title"],
                "subject_id": row["subject_id"],
                "subject_code": row["subject_code"],
                "subject_name": row["subject_name"],
                "question_id": row["question_id"],
                "question_text": row["question_text"],
                "responses": 0,
                "rating_sum": 0,
                "comments": [],
                "participants": set(),
            },
        )
        entry["responses"] += 1
        entry["rating_sum"] += int(row["rating"])
        entry["participants"].add(row["feedback_id"])
        if allow_comments and row.get("comments"):
            entry["comments"].append(str(row["comments"]))

    result = []
    for entry in grouped.values():
        result.append(
            {
                "cycle_id": entry["cycle_id"],
                "cycle_title": entry["cycle_title"],
                "subject_id": entry["subject_id"],
                "subject_code": entry["subject_code"],
                "subject_name": entry["subject_name"],
                "question_id": entry["question_id"],
                "question_text": entry["question_text"],
                "responses": entry["responses"],
                "participation": len(entry["participants"]),
                "average_rating": round(
                    float(Decimal(entry["rating_sum"]) / Decimal(entry["responses"])), 2
                ),
                "comments": entry["comments"][:20],
            }
        )
    return result


def faculty_summary(user: Mapping[str, Any], cycle_id: int | None = None) -> dict[str, Any]:
    if user.get("role") != "faculty":
        raise PermissionError("Only faculty may view faculty feedback summaries")
    faculty_id = _int(user.get("faculty_id"), "faculty_id")
    with get_cursor() as cursor:
        rows = repo.response_rows(cursor, faculty_id=faculty_id, cycle_id=cycle_id)
    # Anonymous-cycle comments are never selected for faculty visibility.
    visible_rows = [
        row for row in rows
        if row["anonymity_mode"] == "identified" and bool(row["comments_visible_to_faculty"])
    ]
    return {
        "aggregates": _aggregate(rows, allow_comments=False),
        "comments": _aggregate(visible_rows, allow_comments=True),
        "privacy": "Comments are shown only for identified cycles that explicitly allow faculty visibility.",
    }


def admin_summary(cycle_id: int | None = None) -> dict[str, Any]:
    with get_cursor() as cursor:
        rows = repo.response_rows(cursor, cycle_id=cycle_id)
        cycles = repo.list_cycles(cursor)
    return {
        "cycles": cycles,
        "aggregates": _aggregate(rows, allow_comments=False),
        "identified_comments": _aggregate(
            [row for row in rows if row["anonymity_mode"] == "identified"],
            allow_comments=True,
        ),
    }
