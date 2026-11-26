# Realtime Architecture

This document describes the live-update design of the GM University Management System. It reflects the code as implemented in Phases 2 through 9. MySQL is the source of truth; Socket.IO is a notification transport only.

## 1. Design principles

1. **MySQL is authoritative.** No browser event ever mutates the UI's idea of "saved" state without a subsequent successful HTTP read from the database.
2. **Commit before publish.** Business writes and their `event_outbox` rows are inserted in one transaction. `publish_committed_events()` runs only after `commit()`. A Socket.IO failure marks the outbox row `failed`; it never rolls back the business write.
3. **Authenticated subscriptions.** Every HTTP API checks the Flask session. Every Socket.IO connection uses the same signed session; room subscriptions are re-authorized server-side.
4. **Scoped delivery.** Notifications are addressed to explicit rooms. There is no global role-wide broadcast of personal data.
5. **Recoverable.** Reconnect and polling catch-up replay missed events by `event_id`, with client-side de-duplication.

## 2. Components

| Component | Location | Responsibility |
|---|---|---|
| Socket.IO server | `backend/app/realtime/__init__.py` | Holds the shared `SocketIO` instance, initialized per Flask app by `init_app()`. |
| Event helpers | `backend/app/realtime/events.py` | Event names, UUID idempotency keys, payload sanitization, `queue_event()` inside a caller's transaction, `dedupe_events()`. |
| Room authorization | `backend/app/realtime/scopes.py` | Parses room names and verifies identity/DB enrolment before joining. |
| Handlers | `backend/app/realtime/socketio_handlers.py` | `connect`, `subscribe`, `unsubscribe`, `catchup`, `ping`, `disconnect`. Registered per app. |
| Publisher | `backend/app/realtime/publish.py` | Reads committed outbox rows, emits to a room, records `published`/`failed` status. |
| Replay | `backend/app/realtime/replay.py` | `fetch_events_after()`, `latest_event_id()`, `record_delivery()`. |
| Audit | `backend/app/realtime/audit.py` | Writes `audit_log` using the same transaction as the business write. |
| HTTP fallback | `backend/app/routes/realtime.py` | `/api/realtime/status`, `/api/realtime/events`. |
| Client | `frontend/static/js/realtime.js` | Connection status, subscribe, catch-up, de-duplication, polling fallback. |
| Status CSS | `frontend/static/css/realtime.css` | Fixed live-status badge. |
| Attendance service | `backend/app/services/attendance_service.py` | Attendance transactions, authorization, corrections and event queueing. |
| Attendance API | `backend/app/routes/attendance.py` | JSON endpoints for faculty, students and admins. |
| Student service | `backend/app/services/student_service.py` | Admin student CRUD transactions, reference validation, audit and scoped event queueing. |
| Student repository | `backend/app/repositories/student_repository.py` | Parameterized student queries plus role/department/course existence checks. |
| Student notice | `frontend/static/js/students.js` | Non-disruptive refresh notice; refetches from the server, never renders payload data. |
| Faculty service | `backend/app/services/faculty_service.py` | Admin faculty CRUD transactions, role/department validation, audit and scoped event queueing. |
| Faculty repository | `backend/app/repositories/faculty_repository.py` | Parameterized faculty queries plus role/department/dependency existence checks. |
| Faculty validator | `backend/app/validators/faculty_validator.py` | Server-side add/edit form validation and sanitization. |
| Faculty routes | `backend/app/routes/faculty.py` | `/faculty` admin CRUD and private self-view with server-side auth/CSRF. |
| Faculty notice | `frontend/static/js/faculty.js` | Non-disruptive refresh notice; refetches from the server, never renders payload data. |
| Academic service | `backend/app/services/academic_service.py` | Admin course/subject CRUD, role-scoped reads, reference/dependency checks, audit and admin-scoped event queueing. |
| Academic repository | `backend/app/repositories/academic_repository.py` | Parameterized course/subject queries plus visibility, reference and dependency checks. |
| Academic validator | `backend/app/validators/academic_validator.py` | Server-side course/subject form validation and sanitization. |
| Academic routes | `backend/app/routes/academics.py` | `/academics/courses` and `/academics/subjects` admin CRUD with role-scoped reads and CSRF-protected writes. |
| Academic notice | `frontend/static/js/academics.js` | Non-disruptive refresh notice; refetches from the server, never renders payload data. |
| Exam service | `backend/app/services/exam_service.py` | Grading config, scoped mark entry, publish gating, audit and scoped event queueing. |
| Exam repository | `backend/app/repositories/exam_repository.py` | Parameterized exam/mark/grade-band queries. |
| Exam routes | `backend/app/routes/exams.py` | `/api/exams` and `/exams` with server-side auth/CSRF. |
| Exam notice | `frontend/static/js/exams.js` | Refresh-only notice; refetches from MySQL. |
| Fee service | `backend/app/services/fee_service.py` | Manual payment ledger: structures, stored-fact assignment, pending→verified flow, corrections, receipts, audit and scoped event queueing. |
| Fee repository | `backend/app/repositories/fee_repository.py` | Parameterized fee/payment/correction queries plus JSON-safe row cleaning. |
| Fee validator | `backend/app/validators/fee_validator.py` | Server-side structure/payment/verification/correction validation. |
| Fee routes | `backend/app/routes/fees.py` | `/api/fees` and `/fees` admin + student workspaces with server-side auth/CSRF. |
| Fee notice | `frontend/static/js/fees.js` | Refresh-only notice; refetches from MySQL, never renders broadcast data. |
| Notification validator | `backend/app/validators/notification_validator.py` | Server-side announcement/target/archive validation with role-specific target and category limits. |
| Notification repository | `backend/app/repositories/notification_repository.py` | Parameterized queries for audiences, delivery rows, private inboxes, read state, archives and delivery statistics; recipients come only from stored university facts. |
| Notification service | `backend/app/services/notification_service.py` | Announcement lifecycle, ownership/archive rules, operational triggers, transactional outbox/audit queueing and post-commit publication. |
| Notification routes | `backend/app/routes/notifications.py` | `/api/notifications` JSON API and `/notifications` role shells with session/role/CSRF enforcement. |
| Notification workspace | `frontend/templates/notifications/{_base,admin,faculty,student}.html`, `frontend/static/css/notifications.css`, `frontend/static/js/notifications.js` | Role-specific notification centre; authenticated refetch, durable read actions, details, filters, module navigation and live refresh indicator. |

## 3. Data model (additive migrations)

### `001_realtime_foundation.sql`
- `audit_log` — actor, action, entity, outcome, details JSON, IP and user agent.
- `event_outbox` — `event_key` (unique), type, aggregate, room, audience scope, payload JSON, status, attempts, timestamps.
- `event_outbox_reads` — per-user delivery marker (`event_id`, `user_id`).
- `schema_migrations` — checksum ledger created by the runner.

### `002_attendance_support.sql`
- `attendance_corrections` — previous/new status and remarks, reason, actor, timestamp.
- `attendance_policies` — single `default` row containing an Admin-configured minimum percentage and late/excused counting flags. **No row is seeded**, so no threshold is assumed.

### `003_exam_support.sql`
- `grade_bands` — Admin-configured 0–100 scale; **no band is seeded**.
- `exam_publications` — per-exam publish gate; **no row is seeded**.

### `004_fee_support.sql`
- `fee_assignments` — admin-reviewed student/fee-structure pairs derived from stored facts (unique pair, status `active`/`cancelled`).
- `fee_payment_fingerprints` — SHA-256 dedupe index keyed to a payment.
- `fee_payment_corrections` — append-only previous/new values, reason and actor.

### `005_notifications_support.sql`
- `notification_targets` — typed audience rules (`all_students`, `department`, `semester`, `section`, `subject`, `role`, `user`) attached to an announcement.
- `notification_deliveries` — one row per notification/recipient with `delivered`/`read` status and timestamps; source of delivery/read statistics.
- `announcement_archives` — one optional row per announcement with actor, reason and timestamp; archive state also sets `notifications.is_published = 0`.

The existing `notifications` and `notification_reads` tables are reused unchanged; no row is seeded. All tables use `CREATE TABLE IF NOT EXISTS`; no existing table was altered, dropped or recreated. Phases 4, 5 and 6 added no migration at all. The original `fee_structures` and `fee_payments` tables were not altered by `004`; their 4 and 3 live rows are unchanged. The live migration ledger records `001`–`005`.

## 4. Rooms and authorization

| Room | Meaning | Authorization |
|---|---|---|
| `role:admin`, `role:faculty`, `role:student` | Coarse role room | Only the matching session role may join. |
| `user:<id>` | Private per-account room | Only the matching `user_id`. |
| `student:<id>` | Private student record room | Only the linked student account; staff and admins are denied. |
| `faculty:<id>` | Private faculty room | Only the linked faculty account. |
| `subject:<id>:semester:<id>:section:<code>` | Class-scoped room | Admin; or faculty with an active assignment; or a student enrolled in that subject/semester/section. |

`rooms_for_user()` joins the role and user rooms plus the linked `student:`/`faculty:` room at connect time. Additional rooms require an explicit `subscribe` event, which re-checks authorization. `authorize_event()` applies the same rule to stored events during catch-up, so an attacker cannot read another user's outbox rows by guessing an event ID.

## 5. Payload sanitization

`SENSITIVE_KEY_PARTS` removes keys containing password, hash, token, secret, usn, email, phone, address, dob, guardian, aadhaar, ssn, mark, grade, fee, amount, balance, salary or personal. Sanitization is recursive for nested dictionaries and lists. Attendance broadcasts carry IDs, dates, counts and status only — never names, USNs or marks.

## 6. Event flow (example: attendance submission)

```
Faculty clicks Save
  -> POST /api/attendance/faculty/save (CSRF + role check)
  -> service.submit_bulk()
       BEGIN
         verify assignment + enrolments
         INSERT/UPDATE attendance_records
         INSERT attendance_corrections (when changed, reason required)
         INSERT event_outbox rows:
           student:<id>  attendance.marked
           role:admin    attendance.submitted (aggregate counts)
           subject:...   attendance.submitted (aggregate counts)
         INSERT audit_log
       COMMIT
  -> publish_committed_events(keys)
       socketio.emit(...) to each room
       UPDATE event_outbox SET status='published'
  -> HTTP 200 {inserted, updated, counts}
```

If any statement fails, the transaction rolls back and no event keys are published. If Socket.IO is unavailable after commit, outbox rows are marked `failed` and are still recoverable through the HTTP catch-up endpoint.

### Student Management (Phase 4)

```
Admin submits add/edit/delete
  -> POST students/add|edit|delete (CSRF + admin role check)
  -> service.create_student()/update_student()/delete_student()
       BEGIN
         resolve student role_id by role_code (not a hard-coded 1)
         verify active department/course references
         INSERT/UPDATE/DELETE users + students (+ audit_log)
         INSERT event_outbox:
           create/delete -> role:admin
           update        -> role:admin AND student:<id>
         COMMIT
  -> publish_committed_events(keys) only after commit
```

- Payloads contain IDs, status, department/course IDs and semester only; no names, USNs, emails, phone numbers or addresses.
- Updates never notify `role:student` or `role:faculty`. Deletes notify admins only because the deleted account can no longer authorize its private room.
- Invalid references, duplicate USNs and any SQL failure roll back the whole transaction with zero published events.
- The student-facing script only shows a refresh notice on `student.*` events; the follow-up reload fetches fresh data from MySQL.

### Faculty Management (Phase 5)

```
Admin submits add/edit/delete
  -> POST faculty/add|edit|delete (CSRF + admin role check)
  -> service.create_faculty()/update_faculty()/delete_faculty()
       BEGIN
         resolve faculty role_id by role_code (not a hard-coded 2)
         verify active department reference; check dependencies before delete
         INSERT/UPDATE/DELETE users + faculty (+ audit_log)
         INSERT event_outbox:
           create/delete -> role:admin
           update        -> role:admin AND faculty:<id>
         COMMIT
  -> publish_committed_events(keys) only after commit
```

- No migration was required; the existing `users`, `faculty`, `audit_log` and `event_outbox` tables were reused.
- Faculty accounts may view only their own record; students and unauthenticated users are denied server-side. All writes require the per-session CSRF token.
- New accounts use the employee ID as `login_identifier`, a sentinel password hash and `pending_reset`/`must_change_password`; no password is simulated.
- Payloads contain IDs, status and department ID only; no employee ID, name, email, phone or qualification is broadcast.
- Updates never notify `role:faculty`. Deletes notify admins only because the deleted account can no longer authorize its private room. Deletion is refused while `faculty_subject_assignments` or `timetable_entries` still reference the member.
- The faculty-facing script only shows a refresh notice on `faculty.*` events; the follow-up reload fetches fresh data from MySQL.

### Course and Subject Management (Phase 6)

```
Admin submits add/edit/delete
  -> POST academics/courses|subjects add|edit|delete (CSRF + admin role check)
  -> service.create_*/update_*/delete_*()
       BEGIN
         verify active department/course references
         verify semester <= course duration; no shortened duration below subjects
         refuse delete while dependent semesters/subjects/enrolments/assignments exist
         INSERT/UPDATE/DELETE courses|subjects (+ audit_log)
         INSERT event_outbox: course.* / subject.* -> role:admin
         COMMIT
  -> publish_committed_events(keys) only after commit
```

- No migration was required. Course/subject events target only `role:admin` because there is no single per-course or per-subject private room without a semester/section context, and no confidential data is included in the payload.
- Faculty read only subjects on their active assignments and the parent courses; students read only subjects they are enrolled in and the parent courses. Neither role can write, and no `role:faculty`/`role:student` event is emitted.
- Payloads contain IDs, status, department/course IDs and semester only; no names or codes are broadcast.
- Deletes are protected by dependency counts; a dependent subject's course or semester cannot be changed. Records may be set inactive instead.
- The academic script only shows a refresh notice on `course.*`/`subject.*` events; the follow-up reload fetches fresh data from MySQL.

### Examination and Results (Phase 7)

```
Admin configures grading bands (or faculty enters marks)
  -> POST /api/exams/grading/bands | POST /api/exams/<id>/marks (CSRF + role check)
  -> service.add_grade_band() / save_marks()
       BEGIN
         validate band ranges or mark scope/values
         if scale incomplete: store result_status='withheld' (never invent a grade)
         INSERT/UPDATE grade_bands|semester_marks (+ audit_log)
         INSERT event_outbox: grading.configured|exam.marks_entered -> role:admin
         COMMIT
  -> publish_committed_events(keys) only after commit

Admin publishes
  -> POST /api/exams/<id>/publish (CSRF + admin role check)
  -> service.publish_exam()
       BEGIN
         require a complete, gap-free 0-100 grading scale (else ValueError)
         recompute grades for all non-absent marks from the Admin scale
         UPSERT exam_publications.is_published = 1
         INSERT event_outbox: exam.published -> role:admin + student:<id> (only students with a mark)
         COMMIT
  -> publish_committed_events(keys) only after commit
```

- Additive migration `003_exam_support.sql` added `grade_bands` and `exam_publications` only; both start empty. No existing table or row was altered.
- Grades are never invented: bands must start at 0, end at 100 and be gap-free/non-overlapping at two-decimal precision. Until then, computation and publishing are blocked. Manual `absent` marks skip grade computation.
- Faculty mark entry is limited to subjects/sections in active `faculty_subject_assignments`; every submitted enrolment is re-checked against subject/semester/section inside the transaction.
- Students read results only over an authenticated HTTP API when `exam_publications.is_published = 1`; unpublishing hides them again. No results are rendered from Socket.IO payloads.
- Events: `grading.configured` and assessment/marks events → `role:admin`; exam create/update → `role:admin` + assigned `faculty:<id>`; publish/unpublish → `role:admin` + affected private `student:<id>` rooms. No `role:student`/`role:faculty` broadcast; payloads contain only IDs/status/counts.
- `exams.js` shows only a refresh notice on `exam.*`/`grading.*` events and refetches from MySQL.

### Fees and Payments (Phase 8)

```
Admin records manual payment details
  -> POST /api/fees/payments (CSRF + admin role check)
  -> service.record_payment()
       BEGIN
         validate student/structure, reference uniqueness and outstanding balance
         reject natural-key/fingerprint duplicate (legacy rows included)
         INSERT fee_payments(payment_status='pending') (+ fingerprint + audit_log)
         INSERT event_outbox: fee.payment.recorded -> role:admin + student:<id>
         COMMIT
  -> publish_committed_events(keys) only after commit

Admin verifies separately
  -> POST /api/fees/payments/<id>/verify (CSRF + admin role check)
  -> service.verify_payment()
       BEGIN
         require payment_status='pending'
         issue RCPT-<year>-<id>, append fee_payment_corrections (+ audit_log)
         set payment_status='success'
         INSERT event_outbox: fee.payment.verified -> role:admin + student:<id>
         COMMIT
  -> publish_committed_events(keys) only after commit
```

- No payment gateway exists. A payment is never `success` at recording time; only a separate admin verification issues a receipt. Students cannot mark their own fees paid.
- Additive migration `004_fee_support.sql` created only `fee_assignments`, `fee_payment_fingerprints` and `fee_payment_corrections`; all start empty. Fee applicability comes only from stored course/semester/year/status facts, reviewed by an Admin before any assignment write.
- Duplicate prevention uses `transaction_ref`, natural-key matching (a reference-less record also matches one with a reference) and a SHA-256 fingerprint table refreshed on correction. Corrections are append-only; no route/service edits or deletes them.
- Events: structure events → `role:admin`; assignment events → `role:admin` plus one private `student:<id>` notice per affected student; payment recorded/verified/corrected → `role:admin` plus the affected private `student:<id>` room. No `role:student`/`role:faculty` broadcast.
- Because `SENSITIVE_KEY_PARTS` strips `fee`/`amount`/`balance` keys, event payloads contain only IDs/status/action. `fees.js` shows a refresh-only notice and re-fetches all amounts, names and references from authenticated HTTP APIs.

### Notifications and Announcements (Phase 9)

```
Admin/Faculty submits announcement
  -> POST /api/notifications/announcements (CSRF + role check)
  -> service.create_announcement()/edit_announcement()
       BEGIN
         verify ownership + archive state for edits
         validate role-specific audience/category rules
         verify target references; faculty must own an active assignment
         resolve distinct active recipients from stored university facts
         INSERT/UPDATE notifications + notification_targets + deliveries
         INSERT event_outbox: notification.created/updated -> role:admin + user:<id>
         INSERT audit_log
       COMMIT
  -> publish_committed_events(keys) only after commit

Recipient marks notification read
  -> POST /api/notifications/<id>/read (CSRF + session check)
  -> service.mark_read()
       BEGIN
         require a matching notification_deliveries row for this user
         UPDATE delivery status/read_at; INSERT IGNORE notification_reads
         INSERT event_outbox: notification.read -> user:<id>
       COMMIT
  -> publish_committed_events(keys) only after commit
```

- Admin audiences: `all_students`, `department`, `semester`, `section`, `subject`, `role` and `user`. Faculty audiences are restricted to `subject` targets whose subject/semester/section match an active `faculty_subject_assignments` row. Each audience reference is re-checked inside the transaction; no recipient rule is invented.
- Archive is represented by `notifications.is_published = 0` plus one `announcement_archives` row. Archived announcements remain readable and their statistics remain queryable, but `_can_manage()` rejects any later write by admin or faculty. Faculty can edit/archive only announcements they sent.
- Delivery statistics come from `notification_deliveries`; `notification_reads` is also written for compatibility. A repeated read is idempotent (`changed: false`).
- Event payloads are limited to `notification_id`, `action` and `recipient_count`. The browser always fetches titles, messages, categories and personal read state over authenticated HTTP; `notifications.js` treats `notification.*` events solely as a refresh signal.
- `notification.read` is private to the reader. Creation/update/archive events target `role:admin` plus each affected `user:<id>` room; no broad student or faculty role room is used for announcement content.
- Explicit operational triggers create notices from published exam results, verified payments and the authenticated faculty member's assigned attendance session. They are not automatically invoked by the completed Phase 3/7/8 services, preserving those services' transaction contracts.
- A simulated failure while inserting deliveries rolls back the notification, targets, deliveries, outbox events and audit row; nothing is published because no commit occurred.

## 7. Reconnect and fallback

- The client stores the last accepted `event_id` in `localStorage` keyed by user ID.
- On connect it emits `catchup {after, limit}`; the server returns authorized events with higher IDs.
- `/api/realtime/events?after=&limit=` provides the same data over plain HTTP when WebSockets are blocked.
- Polling starts on disconnect/connect error and stops on reconnect.
- `seenEventIds` suppresses duplicates between Socket.IO delivery, Socket.IO catch-up and HTTP polling.
- `visibilitychange` triggers a catch-up when the tab becomes active again.
- The status badge exposes `connecting`, `live`, `reconnecting`, `offline` and `limited` states.

## 8. Operational notes

- `backend/wsgi.py` runs `socketio.run(...)` with `allow_unsafe_werkzeug=True` for local use. Production should run behind a WebSocket-capable proxy and a multi-worker setup with a Redis message queue (see `PRODUCTION_DEPLOYMENT_GUIDE.md`).
- `SOCKETIO_ASYNC_MODE`, `SOCKETIO_PATH`, `SOCKETIO_CORS_ORIGINS`, `REALTIME_POLL_MS` and `REALTIME_PAGE_SIZE` are configurable via Flask config/environment.
- The vendored client is `frontend/static/vendor/socket.io.min.js` v4.8.1 (SHA-256 `b0e735814f8dcfecd6cdb8a7ce95a297a7e1e5f2727a29e6f5901801d52fa0c5`); no CDN at runtime.

## 9. Known limitations

- No browser/E2E UI testing has been performed; verification is via pytest and read-only HTTP smoke checks.
- Multi-process Socket.IO broadcasting requires Redis; without it, events emitted by one worker are not seen by clients connected to another worker.
- The shortage rule is deliberately unconfigured until an Admin saves it through the Attendance UI.
- The grading scale is deliberately empty until an Admin defines a complete 0–100 band set through the Examination UI; result computation and publishing remain blocked and no grade is invented.
- Phase 9 operational notices are explicit authorized actions; publishing a result, verifying a payment or recording attendance does not automatically create a notification because the completed Phase 3/7/8 services were intentionally left unchanged.
- `notification_deliveries` records application-level delivery/read state; it is not a proof that a particular browser rendered the notice. Socket.IO failures leave the committed notice intact and the HTTP catch-up/polling fallback remains authoritative for recovery.
