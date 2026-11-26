"""DB-free unit tests for Attendance business rules and transaction flow."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from app.services import attendance_service as service

FACULTY = {"user_id": 12, "role": "faculty", "faculty_id": 9, "student_id": None}
STUDENT = {"user_id": 11, "role": "student", "faculty_id": None, "student_id": 4}
ADMIN = {"user_id": 13, "role": "admin", "faculty_id": None, "student_id": None}


class FakeCursor:
    def __init__(self, responses=None):
        self.responses = list(responses or [])
        self.executed: list[tuple[str, tuple | None]] = []
        self.lastrowid = 500
        self._next = None
        self.raise_on = None

    def execute(self, sql, params=None):
        compact = " ".join(sql.split())
        self.executed.append((compact, params))
        if self.raise_on and self.raise_on in compact:
            raise RuntimeError("simulated database failure")
        for marker, result in self.responses:
            if marker in compact:
                self._next = result
                return
        self._next = None

    def fetchone(self):
        return self._next

    def fetchall(self):
        return self._next if isinstance(self._next, list) else []


class FakeTransaction:
    def __init__(self, cursor):
        self.cursor = cursor
        self.committed = False
        self.rolled_back = False

    def __enter__(self):
        return self.cursor

    def __exit__(self, exc_type, exc, tb):
        if exc_type:
            self.rolled_back = True
        else:
            self.committed = True
        return False


def install_cursor(monkeypatch, cursor):
    transaction = FakeTransaction(cursor)
    monkeypatch.setattr(service, "get_cursor", lambda commit=False: transaction)
    return transaction


def session_row():
    return {
        "session_id": 5,
        "assignment_id": 3,
        "session_date": date(2026, 11, 18),
        "start_time": "09:00",
        "faculty_id": 9,
        "subject_id": 3,
        "semester_id": 2,
        "section": "A",
        "subject_code": "CS301",
        "subject_name": "Database Systems",
    }


def test_bulk_submit_commits_and_publishes_only_after_commit(monkeypatch):
    cursor = FakeCursor([
        ("FROM attendance_sessions", session_row()),
        ("SELECT enrolment_id, student_id", [{"enrolment_id": 10, "student_id": 4}]),
        ("WHERE session_id = %s AND enrolment_id = %s", None),
    ])
    transaction = install_cursor(monkeypatch, cursor)
    published = []
    monkeypatch.setattr(
        service, "publish_committed_events", lambda keys: published.append(list(keys))
    )

    result = service.submit_bulk(
        FACULTY,
        {
            "session_id": 5,
            "records": [{"enrolment_id": 10, "status": "present", "remarks": ""}],
        },
    )

    assert transaction.committed is True
    assert result["inserted"] == 1
    assert result["counts"]["present"] == 1
    assert published and len(published[0]) == 3  # student, admin and subject events
    assert any("INSERT INTO attendance_records" in sql for sql, _ in cursor.executed)
    assert any("INSERT INTO event_outbox" in sql for sql, _ in cursor.executed)


def test_bulk_submit_creates_correction_history(monkeypatch):
    cursor = FakeCursor([
        ("FROM attendance_sessions", session_row()),
        ("SELECT enrolment_id, student_id", [{"enrolment_id": 10, "student_id": 4}]),
        (
            "WHERE session_id = %s AND enrolment_id = %s",
            {"attendance_id": 77, "status": "absent", "remarks": None},
        ),
    ])
    transaction = install_cursor(monkeypatch, cursor)
    monkeypatch.setattr(service, "publish_committed_events", lambda keys: None)

    result = service.submit_bulk(
        FACULTY,
        {
            "session_id": 5,
            "reason": "Verified medical leave",
            "records": [{"enrolment_id": 10, "status": "present"}],
        },
    )

    assert result["updated"] == 1
    assert any("UPDATE attendance_records" in sql for sql, _ in cursor.executed)
    assert any("INSERT INTO attendance_corrections" in sql for sql, _ in cursor.executed)
    assert transaction.committed is True


def test_bulk_submit_requires_reason_for_correction(monkeypatch):
    cursor = FakeCursor([
        ("FROM attendance_sessions", session_row()),
        ("SELECT enrolment_id, student_id", [{"enrolment_id": 10, "student_id": 4}]),
        (
            "WHERE session_id = %s AND enrolment_id = %s",
            {"attendance_id": 77, "status": "absent", "remarks": None},
        ),
    ])
    transaction = install_cursor(monkeypatch, cursor)
    monkeypatch.setattr(service, "publish_committed_events", lambda keys: None)

    with pytest.raises(ValueError, match="correction reason"):
        service.submit_bulk(
            FACULTY,
            {"session_id": 5, "records": [{"enrolment_id": 10, "status": "present"}]},
        )
    assert transaction.rolled_back is True


def test_bulk_submit_rolls_back_without_publishing_on_db_failure(monkeypatch):
    cursor = FakeCursor([
        ("FROM attendance_sessions", session_row()),
        ("SELECT enrolment_id, student_id", [{"enrolment_id": 10, "student_id": 4}]),
        ("WHERE session_id = %s AND enrolment_id = %s", None),
    ])
    cursor.raise_on = "INSERT INTO attendance_records"
    transaction = install_cursor(monkeypatch, cursor)
    published = []
    monkeypatch.setattr(service, "publish_committed_events", lambda keys: published.append(keys))

    with pytest.raises(RuntimeError, match="simulated"):
        service.submit_bulk(
            FACULTY,
            {"session_id": 5, "records": [{"enrolment_id": 10, "status": "present"}]},
        )
    assert transaction.rolled_back is True
    assert published == []


def test_faculty_cannot_use_a_session_they_are_not_assigned_to(monkeypatch):
    cursor = FakeCursor([("FROM attendance_sessions", None)])
    install_cursor(monkeypatch, cursor)
    with pytest.raises(PermissionError):
        service.submit_bulk(
            FACULTY,
            {"session_id": 999, "records": [{"enrolment_id": 10, "status": "present"}]},
        )


def test_student_view_applies_configured_shortage_rule(monkeypatch):
    def record(day, status):
        return {
            "attendance_id": 1,
            "status": status,
            "remarks": None,
            "marked_at": datetime.now(timezone.utc),
            "session_id": 5,
            "session_date": date(2026, 11, int(day)),
            "start_time": "09:00",
            "subject_id": 3,
            "subject_code": "CS301",
            "subject_name": "Database Systems",
            "semester_number": 3,
        }

    monkeypatch.setattr(
        service.repo,
        "student_records",
        lambda cursor, student_id: [record(16, "present"), record(17, "present"), record(18, "late")],
    )
    monkeypatch.setattr(
        service.repo,
        "student_sessions",
        lambda cursor, student_id: [
            {
                "subject_id": 3,
                "subject_code": "CS301",
                "subject_name": "Database Systems",
                "semester_id": 2,
                "semester_number": 3,
                "total_conducted": 4,
            }
        ],
    )
    monkeypatch.setattr(
        service.repo,
        "get_policy",
        lambda cursor: {
            "minimum_percentage": 80,
            "count_late_as_present": 0,
            "count_excused_as_present": 0,
        },
    )
    cursor = FakeCursor()
    install_cursor(monkeypatch, cursor)

    view = service.student_view(STUDENT)
    assert view["summary"]["total"] == 4
    assert view["summary"]["marked"] == 3
    assert view["summary"]["unmarked"] == 1
    assert view["summary"]["present"] == 2
    assert view["summary"]["absent"] == 0
    assert view["summary"]["late"] == 1
    assert view["summary"]["excused"] == 0
    assert view["summary"]["attended"] == 2
    assert view["summary"]["missed"] == 0
    assert view["percentage"] == 50.0
    assert view["subjects"][0]["shortage"] is True
    assert view["warnings"][0]["subject_id"] == 3


def test_student_view_without_policy_does_not_invent_a_rule(monkeypatch):
    monkeypatch.setattr(service.repo, "student_records", lambda cursor, student_id: [])
    monkeypatch.setattr(service.repo, "get_policy", lambda cursor: None)
    install_cursor(monkeypatch, FakeCursor())
    view = service.student_view(STUDENT)
    assert view["policy_configured"] is False
    assert view["percentage"] is None
    assert view["warnings"] == []


@pytest.mark.parametrize(
    "payload",
    [
        {"session_date": "18/11/2026", "start_time": "09:00"},
        {"session_date": "2026-11-18", "start_time": "9:00"},
    ],
)
def test_session_validation_rejects_invalid_dates_and_times(payload):
    with pytest.raises(ValueError):
        service.create_session(FACULTY, {"subject_id": 3, "semester_id": 2, "section": "A", **payload})


def test_faculty_options_are_scoped_to_signed_in_faculty(monkeypatch):
    seen = {}
    monkeypatch.setattr(
        service.repo,
        "faculty_options",
        lambda cursor, *, faculty_id: seen.setdefault("faculty_id", faculty_id) or {},
    )
    install_cursor(monkeypatch, FakeCursor())
    service.faculty_options(FACULTY)
    assert seen["faculty_id"] == 9


def test_finalized_session_rejects_further_bulk_edits(monkeypatch):
    row = session_row()
    row["status"] = "finalized"
    cursor = FakeCursor([("FROM attendance_sessions", row)])
    transaction = install_cursor(monkeypatch, cursor)
    with pytest.raises(PermissionError, match="Finalized"):
        service.submit_bulk(
            FACULTY,
            {"session_id": 5, "records": [{"enrolment_id": 10, "status": "present"}]},
        )
    assert transaction.rolled_back is True
    assert not any("INSERT INTO attendance_records" in sql for sql, _ in cursor.executed)


def test_faculty_cannot_directly_correct_finalized_attendance(monkeypatch):
    cursor = FakeCursor(
        [
            (
                "FROM attendance_records ar",
                {
                    "attendance_id": 77,
                    "session_id": 5,
                    "enrolment_id": 10,
                    "status": "absent",
                    "remarks": None,
                    "session_status": "finalized",
                    "faculty_id": 9,
                    "student_id": 4,
                },
            )
        ]
    )
    install_cursor(monkeypatch, cursor)
    with pytest.raises(PermissionError, match="Finalized"):
        service.correct_record(FACULTY, 77, {"status": "present", "reason": "Reviewed"})
    assert not any("UPDATE attendance_records" in sql for sql, _ in cursor.executed)


def test_student_view_handles_no_conducted_sessions_without_dividing_by_zero(monkeypatch):
    monkeypatch.setattr(service.repo, "student_records", lambda cursor, student_id: [])
    monkeypatch.setattr(service.repo, "student_sessions", lambda cursor, student_id: [])
    monkeypatch.setattr(
        service.repo,
        "get_policy",
        lambda cursor: {"minimum_percentage": 80, "count_late_as_present": 0, "count_excused_as_present": 0},
    )
    install_cursor(monkeypatch, FakeCursor())
    view = service.student_view(STUDENT)
    assert view["summary"]["total"] == 0
    assert view["percentage"] is None
    assert view["warnings"] == []


def test_session_creation_rejects_future_dates(monkeypatch):
    monkeypatch.setattr(
        service.repo,
        "find_assignment",
        lambda cursor, **kwargs: {"assignment_id": 3, "semester_id": 2},
    )
    install_cursor(monkeypatch, FakeCursor())
    with pytest.raises(ValueError, match="future"):
        service.create_session(
            FACULTY,
            {
                "subject_id": 3, "semester_id": 2, "section": "A",
                "session_date": "2099-01-01", "start_time": "09:00",
            },
        )


def test_student_view_history_exposes_ids_and_session_state_for_requests(monkeypatch):
    record = {
        "attendance_id": 77,
        "status": "absent",
        "remarks": None,
        "marked_at": datetime.now(timezone.utc),
        "session_id": 5,
        "session_date": date(2026, 11, 18),
        "start_time": "09:00",
        "session_status": "finalized",
        "subject_id": 3,
        "subject_code": "CS301",
        "subject_name": "Database Systems",
        "semester_number": 5,
    }
    monkeypatch.setattr(service.repo, "student_records", lambda cursor, student_id: [record])
    monkeypatch.setattr(service.repo, "student_sessions", lambda cursor, student_id: [])
    monkeypatch.setattr(service.repo, "get_policy", lambda cursor: None)
    install_cursor(monkeypatch, FakeCursor())

    history = service.student_view(STUDENT)["history"]
    assert len(history) == 1
    assert history[0]["attendance_id"] == 77
    assert history[0]["session_status"] == "finalized"
    assert history[0]["status"] == "absent"
