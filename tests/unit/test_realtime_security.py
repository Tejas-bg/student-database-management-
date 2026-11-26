"""DB-free tests for realtime authorization and event safety."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.realtime.events import dedupe_events, sanitize_event_payload  # noqa: E402
from app.realtime.scopes import authorize_room  # noqa: E402
from scripts.apply_migrations import assert_additive  # noqa: E402


STUDENT = {"user_id": 11, "role": "student", "student_id": 4, "faculty_id": None}
FACULTY = {"user_id": 12, "role": "faculty", "student_id": None, "faculty_id": 9}
ADMIN = {"user_id": 13, "role": "admin", "student_id": None, "faculty_id": None}


def test_role_rooms_are_role_specific():
    assert authorize_room(ADMIN, "role:admin") is True
    assert authorize_room(ADMIN, "role:faculty") is False
    assert authorize_room(FACULTY, "role:faculty") is True
    assert authorize_room(STUDENT, "role:student") is True
    assert authorize_room(STUDENT, "role:admin") is False


def test_personal_rooms_cannot_be_guessed():
    assert authorize_room(STUDENT, "user:11") is True
    assert authorize_room(STUDENT, "user:12") is False
    assert authorize_room(STUDENT, "student:4") is True
    assert authorize_room(STUDENT, "student:5") is False
    assert authorize_room(FACULTY, "faculty:9") is True
    assert authorize_room(FACULTY, "faculty:10") is False


def test_private_student_room_is_not_available_to_staff():
    assert authorize_room(FACULTY, "student:4") is False
    assert authorize_room(ADMIN, "student:4") is False


def test_subject_room_uses_injected_access_check(monkeypatch):
    room = "subject:3:semester:2:section:A"
    monkeypatch.setattr(
        "app.realtime.scopes.verify_subject_access",
        lambda user, s, sem, sec, cursor=None: user is FACULTY and (s, sem, sec) == (3, 2, "A"),
    )
    assert authorize_room(FACULTY, room) is True
    assert authorize_room(STUDENT, room) is False
    monkeypatch.undo()
    assert authorize_room(ADMIN, room) is True  # production admin check needs no DB


def test_unknown_and_malformed_rooms_are_denied():
    assert authorize_room(ADMIN, "broadcast:all") is False
    assert authorize_room(ADMIN, "student:abc") is False
    assert authorize_room(None, "role:admin") is False


def test_payload_sanitization_removes_confidential_fields():
    payload = {
        "student_id": 4,
        "count": 5,
        "student": {"usn": "4GM21CS001", "email": "s@example.edu", "present": 5},
        "band": [{"mark": 88, "status": "present"}],
    }
    clean = sanitize_event_payload(payload)
    assert clean["student_id"] == 4
    assert clean["count"] == 5
    assert clean["student"] == {"present": 5}
    assert clean["band"] == [{"status": "present"}]


def test_duplicate_events_are_removed_in_order():
    events = [
        {"event_id": 1, "event_type": "a"},
        {"event_id": 2, "event_type": "b"},
        {"event_id": 1, "event_type": "a"},
        {"event_id": 3, "event_type": "c"},
    ]
    assert [e["event_id"] for e in dedupe_events(events)] == [1, 2, 3]


@pytest.mark.parametrize(
    "statement",
    [
        "DROP TABLE students",
        "TRUNCATE TABLE attendance_records",
        "DELETE FROM users",
        "UPDATE students SET current_semester = 1",
        "ALTER TABLE students DROP COLUMN usn",
        "CREATE TABLE students (id INT)",
    ],
)
def test_migration_runner_rejects_destructive_or_unrepeatable_sql(statement):
    with pytest.raises(ValueError):
        assert_additive(statement)


def test_migration_runner_accepts_repeatable_additive_sql():
    assert_additive(
        "CREATE TABLE IF NOT EXISTS audit_log (audit_id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY)"
    )
