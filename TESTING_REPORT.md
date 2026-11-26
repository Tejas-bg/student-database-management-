# Testing Report

This report records tests actually executed during the realtime upgrade. No browser testing has been performed, and no browser results are claimed.

## 1. Test categories

| Category | Files | DB usage |
|---|---|---|
| Unit — realtime security | `tests/unit/test_realtime_security.py` | None; pure functions and injected mocks. |
| Unit — attendance service | `tests/unit/test_attendance_service.py` | None; fake cursor/transaction. |
| Unit — existing password/security | `tests/unit/test_password_reset.py`, `tests/unit/test_set_demo_passwords.py`, `tests/unit/test_security.py` | None; fakes only. |
| Integration — Socket.IO + fallback | `tests/integration/test_realtime.py` | Reads cursor via monkeypatch; no writes. |
| Integration — attendance API | `tests/integration/test_attendance_api.py` | Mocked service; no writes. |
| Integration — isolated E2E | `tests/integration/test_attendance_e2e_isolated.py` | Disposable `gmu_att_e2e_<uuid>` database only. |
| Integration — isolated Student E2E | `tests/integration/test_students_e2e_isolated.py` | Disposable `gmu_stu_e2e_<uuid>` database only. |
| Integration — isolated Faculty E2E | `tests/integration/test_faculty_e2e_isolated.py` | Disposable `gmu_fac_e2e_<uuid>` database only. |
| Integration — isolated Academic E2E | `tests/integration/test_academics_e2e_isolated.py` | Disposable `gmu_acad_e2e_<uuid>` database only. |
| Integration — isolated Exams E2E | `tests/integration/test_exams_e2e_isolated.py` | Disposable `gmu_exam_e2e_<uuid>` database only. |
| Integration — isolated Fees E2E | `tests/integration/test_fees_e2e_isolated.py` | Disposable `gmu_fee_e2e_<uuid>` database only. |
| Integration — isolated Notifications E2E | `tests/integration/test_notifications_e2e_isolated.py` | Disposable `gmu_notif_e2e_<uuid>` database only. |
| Integration — role shells / login | `tests/integration/test_frontend_role_shells.py`, `tests/integration/test_login_flow.py` | Existing safe tests. |

The destructive fixtures in `tests/conftest.py` (`test_user`) and `tests/integration/test_sample_account_setup.py` were **not** invoked.

## 2. Command and result

```bash
python -m pytest -q tests/unit \
  tests/integration/test_realtime.py \
  tests/integration/test_attendance_api.py \
  tests/integration/test_attendance_e2e_isolated.py \
  tests/integration/test_students_e2e_isolated.py \
  tests/integration/test_faculty_e2e_isolated.py \
  tests/integration/test_academics_e2e_isolated.py \
  tests/integration/test_exams_e2e_isolated.py \
  tests/integration/test_fees_e2e_isolated.py \
  tests/integration/test_notifications_e2e_isolated.py \
  tests/integration/test_frontend_role_shells.py \
  tests/integration/test_login_flow.py
```

Result: **124 passed** (30.53 s).

Earlier phase checkpoints:
- Phase 2: `38 passed` for role shells, login flow, realtime security and Socket.IO/fallback tests.
- Phase 3 service/API subset: `15 passed`.
- Isolated attendance E2E subset: `4 passed`.
- Isolated student E2E subset: `5 passed`.
- Full safe suite after Phase 4: `81 passed`.
- Isolated faculty E2E subset: `7 passed`.
- Full safe suite after Phase 5: `88 passed`.
- Isolated academics E2E subset: `7 passed`.
- Full safe suite after Phase 6: `95 passed` (19.52 s).
- Isolated exams E2E subset: `7 passed` (5.27 s).
- Isolated fees E2E subset: `11 passed` (5.37 s).
- Isolated notifications E2E subset: `11 passed` (5.12 s).
- Full safe suite after Phase 9: `124 passed` (30.53 s). Final orphan check: `[]`.

Fixture `isolated` creates a uniquely named database, applies `database/schema/001_schema.sql` with a quote-aware statement splitter, runs both additive migrations through the real runner, seeds a minimal university (roles, users, department, course, academic year, semester, subject, faculty, two students, assignment, two enrolments), builds a Flask app with `DB_NAME` overridden, and drops only that generated database in teardown.

| Test | Assertion |
|---|---|
| `test_e2e_session_creation_bulk_submit_and_postcommit_publication` | Two records inserted; six outbox rows all `published`; three event types; personal events only on `student:<id>` rooms; no `role:student`/`role:faculty` broadcast; two audit actions. |
| `test_e2e_duplicate_and_unauthorized_enrolments_roll_back` | Duplicate enrolment in one payload raises `ValueError` with no new records/events; unauthorized session raises `PermissionError` with no new events. |
| `test_e2e_correction_history_and_reason_enforcement` | Correction without a reason is rejected and leaves the row unchanged; with a reason it writes one `attendance_corrections` row preserving `previous_status`. |
| `test_e2e_scoped_catchup_and_admin_policy_flow` | Admin policy update persists `75.00`; student catch-up returns only their private room and their enrolled subject room, never another student's room; Admin sees no new events from a policy-only change; overview reflects the saved policy and notes. |

Orphaned test databases were checked after the runs; none remained.

## 3a. Student Management isolated E2E

Fixture `students_env` creates a uniquely named `gmu_stu_e2e_<uuid>` database, applies the base schema with the same quote-aware splitter, runs both additive migrations through the real runner, seeds roles, users, an active department/course and an existing student, overrides `DB_NAME` on the Flask app, and drops only that generated database in teardown.

| Test | Assertion |
|---|---|
| `test_create_writes_audit_and_publishes_admin_event_after_commit` | Create writes a pending-reset/must-change user with the role resolved by code; one `student.created` event on `role:admin` is `published` with no personal data in the payload; one audit row is written. |
| `test_update_publishes_admin_and_private_student_events` | Update persists semester and login identifier; two `student.updated` events target `role:admin` and `student:<id>`; one audit row is added. |
| `test_delete_removes_linked_rows_and_notifies_admins_only` | Student and linked user rows are removed; only the admin-scoped `student.deleted` event is published. |
| `test_invalid_reference_and_duplicate_roll_back_without_events` | Invalid department reference and duplicate USN both raise with no new students, users or outbox rows. |
| `test_non_admin_and_cross_student_access_are_denied` | Faculty cannot create/update/delete; a student cannot read another student's record but can read their own; no events are queued. |

## 3b. Faculty Management isolated E2E

Fixture `faculty_env` creates a uniquely named `gmu_fac_e2e_<uuid>` database, applies the base schema with the same quote-aware splitter, runs both additive migrations through the real runner, seeds roles, users, an active department/course, academic year, semester, subject and an existing faculty member, overrides `DB_NAME` on the Flask app, and drops only that generated database in teardown.

| Test | Assertion |
|---|---|
| `test_create_writes_audit_and_publishes_admin_event_after_commit` | Create writes a `pending_reset`/`must_change_password` user with the faculty role resolved by code; one `faculty.created` event on `role:admin` is `published` with no employee ID/email/phone/name in the payload; one audit row is written. |
| `test_update_publishes_admin_and_private_faculty_events` | Update persists designation and status; two `faculty.updated` events target `role:admin` and the private `faculty:<id>` room; one audit row is added. No `role:faculty` event is emitted. |
| `test_delete_removes_linked_rows_and_notifies_admins_only` | Faculty and linked user rows are removed; only the admin-scoped `faculty.deleted` event is published. |
| `test_invalid_reference_and_duplicate_roll_back_without_events` | Invalid department reference and duplicate employee ID both raise with no new faculty, users or outbox rows. |
| `test_non_admin_and_cross_faculty_access_are_denied` | Faculty cannot create/update/delete; a faculty account cannot read another faculty member's record but can read its own; a student cannot read any faculty record; no events are queued. |
| `test_routes_enforce_auth_role_and_csrf` | Unauthenticated request redirects to login; student gets 403; faculty is redirected to its own record; admin list renders real rows; POST without CSRF is rejected with no write, while a valid `X-CSRF-Token` creates the record. |
| `test_delete_is_blocked_when_academic_assignments_exist` | A faculty member referenced by `faculty_subject_assignments` cannot be deleted; the record and outbox are unchanged. |

Fixture cleanup was hardened in all three isolated E2E modules: a finalizer is registered immediately after database creation, so a failure during seeding cannot leave an orphaned database. One orphan left by the earlier failed Phase 4 setup (`gmu_stu_e2e_92b4f9654ec1`) was identified and removed; a final check reported no orphaned `gmu_*_e2e_*` databases.

## 3c. Course/Subject Management isolated E2E

Fixture `academics_env` creates a uniquely named `gmu_acad_e2e_<uuid>` database, applies the base schema with the same quote-aware splitter, runs both additive migrations through the real runner, seeds roles, users, an active department/course, academic year, semester, subject, faculty member, student, assignment and enrolment, overrides `DB_NAME` on the Flask app, and drops only that generated database in teardown.

| Test | Assertion |
|---|---|
| `test_create_writes_audit_and_publishes_admin_event_after_commit` | Course and subject creates persist; `course.created` and `subject.created` are `published` on `role:admin` with sanitized payloads; two audit rows are written. |
| `test_update_publishes_admin_events_and_persists_changes` | Descriptive changes persist; `course.updated`/`subject.updated` are published to `role:admin` only. Changing a dependent subject's semester is deliberately rejected. |
| `test_delete_removes_rows_and_notifies_admins_only` | Created course/subject are removed with `subject.deleted`/`course.deleted` events published to `role:admin` only. |
| `test_invalid_references_duplicates_and_semester_roll_back` | Bad department, duplicate course code and a semester beyond course duration all raise with no new records or outbox rows. |
| `test_role_scoped_reads_and_write_denials` | Faculty/student read only their assigned/enrolled records; admin reads all; faculty/student cannot create/update/delete either entity. |
| `test_delete_is_blocked_when_dependencies_exist` | A subject with enrolments/assignments and a course with semesters/subjects/students cannot be deleted; a dependent subject's course cannot change. No events are queued. |
| `test_routes_enforce_auth_role_and_csrf` | Unauthenticated list redirects to login; student/faculty cannot open add forms; role guard denies a student write with a valid CSRF token; admin list renders real rows; a POST without CSRF is rejected with no write, while a valid `X-CSRF-Token` creates the record. |

## 3d. Examination and Results isolated E2E

Fixture `exams_env` creates a uniquely named `gmu_exam_e2e_<uuid>` database, applies the base schema with the same quote-aware splitter, runs all three additive migrations through the real runner, seeds roles, users (admin, faculty, two students), an active department/course, academic year, semester, two subjects, faculty member, two students, an active section-A assignment, an in-scope section-A enrolment, an out-of-scope section-B enrolment and two exams (one assigned, one unassigned). `DB_NAME` is overridden on the Flask app and the generated database is dropped via a finalizer registered immediately after creation.

| Test | Assertion |
|---|---|
| `test_no_seeded_grading_and_computation_blocked` | `grade_bands` and `exam_publications` are empty; `grading_config()` reports not configured/invalid; publishing raises with no publication row, no event and no audit row. |
| `test_admin_configures_complete_scale_with_scoped_events` | Two Admin bands form a valid scale; `compute_grade()` returns the configured grade/pass; two `grading.configured` events are `published` on `role:admin` with sanitized payloads (no band ranges/labels/points); two audit rows. |
| `test_incomplete_scale_is_detected_and_restored` | Adding an overlapping/gapped band makes the scale invalid; deleting it restores validity. |
| `test_faculty_scoped_entry_grades_and_sanitized_events` | Faculty sees only the assigned exam; roster contains only the section-A student and strips USN; saving marks stores a computed grade and one sanitized, published `exam.marks_entered` event on `role:admin` plus an audit row; unassigned exam/faculty are denied. |
| `test_publish_gate_student_results_and_unpublish` | Before publish the student sees zero results; Admin publish recomputes grades, sets `is_published = 1` and emits `exam.published` to `role:admin` plus the private `student:<id>` room with sanitized payloads; only the marked student sees the result; unpublish emits `exam.unpublished` and hides the result again. |
| `test_invalid_writes_roll_back_without_events` | Invalid exam reference, duplicate band, out-of-scope enrolment, excessive marks and lowering maximum below the highest mark all raise with no new exams/bands/marks and no events. |
| `test_routes_enforce_auth_role_and_csrf` | Unauthenticated page redirects/API returns 401; student cannot open admin/faculty pages or APIs; faculty cannot open grading APIs; admin pages render; POST without CSRF is rejected with no write; invalid data returns 400; a valid `X-CSRF-Token` creates an exam. |

## 3e. Fees and Payments isolated E2E

Fixture `fee_env` creates a uniquely named `gmu_fee_e2e_<uuid>` database, applies the base schema with the same quote-aware splitter (skipping `CREATE DATABASE`/`USE`), runs all four additive migrations through the real runner, seeds roles, users (admin, faculty, two students), an active department, two courses, an academic year and a semester, overrides `DB_NAME` on the Flask app, and drops only that generated database via a finalizer registered immediately after creation.

| Test | Assertion |
|---|---|
| `test_phase8_no_seeded_fee_rules_or_payments` | Fee/payment/correction tables are empty; migration `004` is in the ledger; no rule or payment is seeded. |
| `test_admin_creates_fee_structure_with_admin_only_event` | Admin creates a structure with one audit row and one `fee.structure.created` event on `role:admin` with a sanitized payload; invalid course reference rolls back with no new structure/event. |
| `test_non_admin_cannot_create_structure` | A student cannot create a structure or record a payment; no rows are written. |
| `test_admin_assigns_fees_from_stored_academic_facts` | Preview lists only active students/matching structures in the stored course/semester; assignment creates two active rows and emits four sanitized events (`role:admin` plus each private `student:<id>`); a structure from another course is rejected. |
| `test_manual_payment_is_pending_until_admin_verifies` | Recording creates a `pending` payment with a fingerprint and receipt `NULL`; overview shows no paid amount; receipt is unavailable. Verification sets `success`, issues `RCPT-…`, appends one correction and emits sanitized events to `role:admin` + `student:<id>`. |
| `test_duplicate_payment_records_are_rejected` | Same reference and same natural key (including a reference-less repeat) are both rejected; only one payment row is written. |
| `test_invalid_payment_rolls_back_without_events_or_audit` | Overpayment and missing student raise with no payment/event/audit rows. |
| `test_correction_keeps_audit_history` | Amount correction persists, appends a correction row with previous/new JSON values and a `fee.payment_corrected` audit action; no service/route edits or deletes corrections. |
| `test_student_privacy_and_no_self_payment` | Student reads only their own summary/components/history; another student's receipt returns 404; admin APIs/pages and payment POST are denied (403); own verified receipt renders. |
| `test_routes_enforce_auth_role_and_csrf` | Unauthenticated page redirects/API 401; faculty is denied admin and student APIs/pages; admin pages render; POST without CSRF writes nothing; a valid token creates a structure. |
| `test_overview_filters_and_payload_sanitization` | Department/semester/student/status filters narrow the overview; every outbox event uses an allowed scoped room, starts with `fee.` and has no sensitive payload key. |

## 3f. Notifications and Announcements isolated E2E

Fixture `notif_env` creates a uniquely named `gmu_notif_e2e_<uuid>` database, applies the base schema plus all five additive migrations through the real runner, seeds roles, users (admin, faculty, three students), two departments/courses/semesters, assigned and out-of-scope subject sections, a published exam result, a verified payment and an attendance session. It overrides `DB_NAME` on the Flask app, registers the drop finalizer immediately after database creation, and drops only that generated database.

| Test | Assertion |
|---|---|
| `test_phase9_schema_is_additive_and_starts_empty` | Ledger is `001`–`005`; `notifications`/`notification_reads` exist; the three Phase 9 tables and the two reused tables start empty in the disposable DB. |
| `test_admin_creates_announcement_with_scoped_post_commit_events` | Admin all-students notice persists 1 target and 3 deliveries; events are all `published`, ordered as `role:admin` plus each private `user:<id>` room; payload keys carry no `notification_id`/`action`/`recipient_count` violations or sensitive/private values; one audit row is written. |
| `test_admin_target_types_resolve_only_stored_university_facts` | Department, semester and section targets resolve 2, 2 and 1 stored active recipients; the admin options payload exposes section options with the required `semester_id`. |
| `test_faculty_scope_is_enforced_for_announcements` | Faculty can announce only to an assigned subject/semester/section and reaches exactly its one enrolled student; out-of-scope section and `all_students` requests are denied; options expose only the assigned section. |
| `test_student_inbox_is_private_and_read_state_is_durable` | Student sees only their delivery rows; repeated read is idempotent (`changed: false`), unread count decreases once, read filter/legacy `notification_reads` are written, another student's inbox and 404-protected read are isolated, and announcement APIs are forbidden. |
| `test_admin_edit_archive_and_delivery_stats` | Stats report 2 targeted/delivered/unread before read and 1/1/50% after; faculty cannot edit an admin notice; admin edit replaces targets/deliveries; archive sets `is_published = 0` plus one archive row; stats remain readable after archive; archived notices cannot be edited but remain readable with their reason. |
| `test_unauthorized_access_and_csrf_are_enforced` | CSRF-valid but unauthenticated API call returns 401; anonymous GET redirects; student cannot access options/announcements/stats/pages/write APIs; admin page renders for admin; a write without CSRF is rejected without a row. |
| `test_scoped_socket_delivery_reconnect_catchup_and_deduplication` | Authenticated Socket.IO connect joins default rooms; a cross-user/admin subscription is denied while the owned user room is accepted; a scoped live event has a clean ID/count payload; two HTTP catch-ups are identical, filter by room and dedupe; `event_outbox_reads` is recorded. |
| `test_rollback_removes_notification_target_event_and_audit` | A simulated delivery failure rolls back notification, targets, deliveries, outbox events and audit row with nothing published; a nonexistent department target returns 404 with no write. |
| `test_explicit_operational_triggers_use_stored_facts_only` | Faculty cannot trigger exam/fee notices and admin cannot trigger attendance; published-result and verified-payment notices reach the one stored student with correct categories; faculty attendance trigger reaches the assigned section; unknown record IDs return 404 without writes. |
| `test_notification_assets_and_indicator_are_wired_without_browser_use` | All 35 dashboard pages load notification CSS/JS plus realtime assets; each role workspace has role/list/unread hooks; server dashboard and app shell expose the indicator/dropdown; the section option includes `semester_id`. |

The final read-only live checks after this suite reported no orphaned `gmu_*_e2e_*` databases, ledger `001`–`005`, 3 notification rows and 2 read rows with hashes matching the pre-Phase-9 backup manifest, and 0 rows in each new Phase 9 table.

## 4. Security assertions covered

- Unauthenticated Socket.IO connections are rejected and disconnected.
- Authenticated users join only their own role/user/student rooms.
- `subscribe` accepts owned rooms and denies `student:5`, `user:12`, `role:admin` for a student.
- Role-specific HTTP APIs return 401 without a session and 403 for the wrong role.
- State-changing APIs reject requests without a CSRF token and accept a valid `X-CSRF-Token`.
- Payload sanitization strips confidential keys recursively.
- Notification event payloads contain only `notification_id`, `action` and `recipient_count`; no title, message, name, USN, employee ID, mark, grade, fee amount or personal detail is broadcast.
- Notification HTTP APIs and role shells return 401/403 as appropriate; faculty targeting is checked against active assignments, students cannot manage announcements or view others' read state, and archived notices cannot be edited.
- Migration runner rejects destructive and non-repeatable SQL.
- Frontend API paths `/me` and `/csrf-token` return 200 for an authenticated session.

## 5. Read-only live smoke checks

Using the configured university database with read-only endpoints:

| Endpoint | Role | Result |
|---|---|---|
| `/api/realtime/status` | admin | HTTP 200; namespace `/realtime`, path `/socket.io`, `gmu_socketio` present. |
| `/api/attendance/admin/overview` | admin | HTTP 200 after `timedelta` serialization fix. |
| `/api/attendance/student/summary` | student | HTTP 200; `policy_configured: false` (no invented rule). |
| `/api/attendance/faculty/options` | faculty | HTTP 200 with real assignments. |

## 6. Static checks

- `node --check frontend/static/js/realtime.js`, `app-shell.js`, `dashboard.js`, `attendance.js`, `students.js`, `faculty.js`, `academics.js`, `exams.js`, `fees.js`, `notifications.js` — no syntax errors. The final Phase 9 re-run of `node --check frontend/static/js/notifications.js` also passed.
- `python -m py_compile` on `exam_repository.py`, `exam_validator.py`, `exam_service.py`, `exams.py`, `fee_repository.py`, `fee_validator.py`, `fee_service.py`, `fees.py`, `notification_validator.py`, `notification_repository.py`, `notification_service.py`, `notifications.py`, `backend/app/__init__.py` and `tests/integration/test_notifications_e2e_isolated.py` — no syntax errors.
- `python backend/scripts/apply_migrations.py --dry-run` — all five migrations valid.
- JS/HTML asset counts verified: realtime CSS/JS and notification CSS/JS are present across 35 role pages, `dashboard.html` and the `students/`, `faculty/`, `academics/`, `fees/` and `notifications/` template workspaces. The server dashboard and app shell expose the unread indicator/dropdown. The role-shell regression tests also confirm no hamburger menu or Sample Data banner was reintroduced.

## 7. Test maintenance note

`tests/unit/test_set_demo_passwords.py::test_bulk_reset_commits_after_verifying_all_hashes` had a pre-existing stale expectation of `["start", "commit"]`. The baseline backup and Git history both show the production code already performs a leading `commit()` to close the implicit read transaction before `start_transaction()`. The assertion was updated to `["commit", "start", "commit"]`; no production code was changed for this.

## 8. Not yet tested

- Browser interaction, visual rendering, real WebSocket handshake in a browser. Phase 9 UI wiring was checked statically and through isolated Flask/Socket.IO test clients; no browser results are claimed.
- Multi-worker Redis broadcasting.
- Live read-only HTTP smoke checks for Phase 8 admin/student fee endpoints and Phase 9 notification endpoints (only isolated-DB E2E has been exercised; no browser testing).
- Phase 9 operational notices are explicit authorized triggers only; automatic emission from the completed Phase 3/7/8 services was intentionally not added.
- Phases 10–12 modules (not yet implemented).
