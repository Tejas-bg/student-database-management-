# GM University Management System — Complete Project Audit

Date: 2026-11-18  
Scope: full repository, live schema metadata, backend, frontend, database, tests, configuration and documentation.  
Audit mode: **read-only**. No application code, database rows, schema objects, or configuration files were changed during this audit. The only new file is this audit report.

## 0. Audit method and evidence

- Inspected the complete repository at `C:\Users\tejas\Documents\NEXUS`.
- `git status --short` was empty at the start of the audit.
- Read the application factory, all active route modules, services, repositories, validators, models, security helpers, templates, all 34 role dashboards, all 7 frontend JavaScript files, 9 CSS files, SQL schema/views/triggers/seeds, test suite, dependency pins, configuration and reports.
- Verified the live MySQL schema **read-only** using `SHOW`/`information_schema` and `SELECT COUNT(*)` only. No writes, DDL, deletes, inserts or commits were executed.
- No pytest, browser, or server test was executed during this audit phase.

Live database facts verified directly:

| Item | Value |
|---|---|
| Database | `gmu_management_system` |
| MySQL version | `8.4.9` |
| Session/global time zone | `SYSTEM` / `SYSTEM` |
| Base tables | 24 |
| Views | 2 (`vw_faculty_workload`, `vw_student_profile`) |
| Triggers | 0 |
| Foreign-key columns | 54 |
| Primary-key columns | 24 |
| Unique index columns | 63 |

Live row counts sampled: `users` 6, `students` 3, `faculty` 2, `student_enrolments` 6, `faculty_subject_assignments` 5, `timetable_entries` 4, `attendance_sessions` 3, `attendance_records` 6, `internal_assessments` 3, `internal_marks` 4, `semester_exams` 2, `semester_marks` 3, `fee_structures` 4, `fee_payments` 3, `notifications` 3, `notification_reads` 2, `feedback` 2.

---

## 1. Existing architecture

### 1.1 Application factory and runtime

- Entry point: `backend/wsgi.py:11-21`.
- Factory: `backend/app/__init__.py:12-99`.
- Configuration: `backend/config.py:15-73`, loaded from repository-root `.env` via `python-dotenv` (`backend/config.py:21-22`).
- Flask is configured to use `frontend/templates` and `frontend/static` (`backend/config.py:15-19,61-63`).
- Registered blueprints: `auth`, `dashboard`, `feedback`, `health`, `prototype`, `students` (`backend/app/__init__.py:38-50`).
- Global CSRF validation runs in `before_request` for state-changing methods (`backend/app/__init__.py:33`, `backend/app/auth/security.py:15-38`).
- Security headers and conditional HSTS are present (`backend/app/__init__.py:54-73`).
- Session-derived template globals inject `role`, `role_name`, `display_name`, `login_identifier` and `session_user` (`backend/app/__init__.py:75-97`).
- Error handlers are centralized in `backend/app/errors.py`.

### 1.2 Backend layering

The project uses a manual layered pattern:

- Routes: `backend/app/routes/*.py`
- Services: `backend/app/services/*.py`
- Repositories: `backend/app/repositories/*.py`
- Validators: `backend/app/validators/*.py`
- Models: `backend/app/models/user.py` is a plain dataclass, not an ORM.
- Connection helper: `backend/app/db.py:18-73` uses `mysql.connector`, per-operation connections, `autocommit=False`, explicit commits, rollback on exception and guaranteed close.

There is **no** SQLAlchemy, Flask-Migrate, Celery, Redis, Socket.IO, SSE, scheduler or event bus.

### 1.3 Frontend layers

There are two distinct UI layers:

1. **Server-rendered Jinja pages** under `frontend/templates/`:
   - Login, forgot/reset password, error, prototype sign-out, authenticated dashboard, student list/detail/add/edit.
   - These use real session data and MySQL-backed repositories.

2. **Static prototype workspaces** under `frontend/dashboard/{admin,faculty,student}/`:
   - 34 authored HTML pages (Admin 14, Faculty 10, Student 10).
   - They load `app-shell.js`, `main.js`, `dashboard.js`, `theme-init.js` and `theme.js`.
   - `app-shell.js:788-825` injects sidebar, header, breadcrumb and footer at runtime.
   - Content is mostly hardcoded sample rows/metrics.
   - Flask serves them behind authentication and role gating through `backend/app/routes/prototype.py:22-65`.

Standalone prototypes also exist: `frontend/index.html`, `frontend/login.html`, `frontend/styleguide.html`.

### 1.4 Dependency state

`backend/requirements.txt:1-8` pins:

- `Flask==3.1.2`
- `mysql-connector-python==9.5.0`
- `python-dotenv==1.1.1`
- `pytest==8.4.2` (development/test only)

Installed versions in `.venv` match these pins. There is no lockfile, `pyproject.toml`, requirements-dev split, Docker configuration, CI workflow, or production WSGI server configuration.

---

## 2. Existing working modules

### 2.1 Authentication and session handling

Implemented in `backend/app/routes/auth.py:43-198` and `backend/app/services/auth_service.py`:

- Login/logout with session rotation.
- Werkzeug password hashing and verification (`auth_service.py:9,18-26`).
- Generic failure messages and configurable delay.
- `/me` session identity endpoint (`auth.py:81-102`).
- `/csrf-token` endpoint (`auth.py:105-108`).
- Forgot/reset password flows (`auth.py:111-198`).
- Failed-login counters and password-change metadata in the schema.

RBAC helpers exist:

- `login_required` and `roles_required` at `backend/app/auth/security.py:53-79`.
- `login_required` is widely used.
- `roles_required` is defined but not applied to any active route; authorization is currently manual in routes/services.

### 2.2 Health

- `GET /health` reports DB connectivity, version and schema name (`backend/app/routes/health.py:12-20`).
- Uses `db.ping()` (`backend/app/db.py:65-73`).
- Currently unauthenticated.

### 2.3 Dashboard and search

- Authenticated role dashboard: `backend/app/routes/dashboard.py:60-92`.
- Role-specific DB queries:
  - Admin summary: `backend/app/repositories/dashboard_repository.py:8-21`.
  - Student profile/summary: `:24-61`.
  - Faculty profile/assignments: `:64-97`.
- Server-backed search: `GET /dashboard/search` (`dashboard.py:24-58`), implemented in `backend/app/services/search_service.py:29-162`.
- Frontend calls search from `frontend/static/js/app-shell.js:710-727`.

### 2.4 Student management

Real MySQL-backed CRUD exists through:

- Routes: `backend/app/routes/students.py:41-299`.
- Validation: `backend/app/validators/student_validator.py:20-165`.
- Service: `backend/app/services/student_service.py:18-223`.
- Repository: `backend/app/repositories/student_repository.py:40-224`.
- Templates: `frontend/templates/students/{list,detail,add,edit}.html`.

Features include list/search, add, edit, detail and admin-only mutation checks.

### 2.5 Feedback

The only role workspace with real API-backed interaction:

- `GET /feedback/courses` (`feedback.py:21-35`).
- `GET /feedback/faculty` (`feedback.py:37-49`).
- `POST /feedback` (`feedback.py:52-82`).
- Validation and persistence in `backend/app/services/feedback_service.py:31-93` and `backend/app/repositories/feedback_repository.py:10-142`.
- Frontend wiring in `frontend/static/js/dashboard.js:301-427`.

### 2.6 Prototype hosting

- `backend/app/routes/prototype.py:22-65` authenticates requests, blocks dot segments/backslashes/dotfiles/`templates/`, enforces role-folder access, and serves safe static files.
- Cross-role and traversal checks were hardened previously and are covered by `tests/integration/test_frontend_role_shells.py:121-153`.

---

## 3. Database structure

### 3.1 Designed schema

Authoritative design: `database/schema/001_schema.sql`.

It defines 24 InnoDB tables:

`roles`, `users`, `password_reset_tokens`, `departments`, `courses`, `academic_years`, `semesters`, `subjects`, `students`, `faculty`, `faculty_subject_assignments`, `student_enrolments`, `timetable_entries`, `attendance_sessions`, `attendance_records`, `internal_assessments`, `internal_marks`, `semester_exams`, `semester_marks`, `fee_structures`, `fee_payments`, `notifications`, `notification_reads`, `feedback`.

Design documentation reports 51 foreign keys, 32 unique keys and 29 CHECK constraints (`database/schema/README.md:11`).

### 3.2 Deployed schema

Live database confirms the 24 base tables but only 2 of 8 designed views and 0 triggers.

`scripts/setup.py:51,64,73` applies schema, seeds and views, but never applies `database/triggers/001_integrity_triggers.sql`. Therefore cross-table integrity triggers designed for attendance, marks, fees and notification targeting are **not active**.

Important unique constraints already present live:

- `uk_attendance_session`: `attendance_sessions(assignment_id, session_date, start_time)`.
- `uk_attendance_record`: `attendance_records(session_id, enrolment_id)`.
- `uk_enrolment`: `student_enrolments(student_id, subject_id, semester_id)`.
- `uk_assignment`: `faculty_subject_assignments(faculty_id, subject_id, semester_id, section)`.
- `uk_internal_mark`: `internal_marks(assessment_id, enrolment_id)`.
- `uk_semester_mark`: `semester_marks(exam_id, enrolment_id)`.
- `uk_feedback_once`: `feedback(student_id, category)`.
- `uk_payment_txn` and `uk_payment_receipt` on fee payments.

These are useful for idempotency and duplicate prevention, but the attendance session uniqueness key does not include a timetable/section identity directly.

### 3.3 Relationship map

- `users.role_id -> roles.role_id`.
- `students.user_id -> users.user_id`; `faculty.user_id -> users.user_id`.
- `students.department_id`, `students.course_id`.
- `faculty.department_id`.
- `courses.department_id`; `semesters.course_id`, `semesters.academic_year_id`.
- `subjects.course_id`, `subjects.department_id`.
- `student_enrolments` links student, subject and semester.
- `faculty_subject_assignments` links faculty, subject and semester, with `section`.
- `timetable_entries` links subject, faculty, semester and section.
- `attendance_sessions.assignment_id -> faculty_subject_assignments.assignment_id`.
- `attendance_records` links session and enrolment, with `marked_by_user_id`.
- Marks link assessments/exams to enrolments.
- Fees link students to `fee_structures`.
- Notifications support role/user targeting and `notification_reads`.

**Sections are not a table.** `section VARCHAR(10)` is repeated across assignments, enrolments and timetable entries (`001_schema.sql:226,246,266`). This weakens consistency and makes authorization scoping harder.

### 3.4 Schema gaps for the requested upgrade

| Area | Gap |
|---|---|
| Sections | No canonical `sections`/`course_sections` table; section values are free text. |
| Attendance | No `attendance_corrections` audit table; session not linked to `timetable_entries`; no reason/approver fields for corrections. |
| Results | No grade-scale table, result approval/publication history or grade-change audit. `grade` and `grade_point` are free-form columns. |
| Fees | No invoice/demand ledger, refund records, payment status history, gateway event idempotency or receipt archive. |
| Notifications | No delivery/fan-out table, channel tokens, scheduling state or delivery acknowledgements. |
| Realtime/audit | No generic `audit_log`, no `event_outbox`, no event sequence/version columns, no subscription/delivery tracking. |
| Triggers | Designed integrity triggers exist on disk but are not deployed. |
| Views | Only 2 of 8 designed views are deployed. |
| Datetime | Schema uses naive `DATETIME`; live session/global timezone is `SYSTEM`. Application treats reset-token expiry as UTC in Python, creating drift risk. |

---

## 4. Static versus database-driven features

### 4.1 Database-driven features

| Feature | Evidence |
|---|---|
| Login/logout/session identity | `auth.py:43-108`, `auth_service.py:28-49` |
| Password reset (with a commit bug noted below) | `auth.py:111-198`, `auth_service.py:52-201` |
| Authenticated landing dashboard counts/profile | `dashboard.py:60-92`, `dashboard_repository.py:8-97` |
| Dashboard search | `dashboard.py:24-58`, `search_service.py:29-162` |
| Student list/detail/add/edit/delete | `students.py:41-299`, `student_repository.py:40-224` |
| Feedback submission | `feedback.py:21-82`, `feedback_service.py:31-93` |
| Health check | `health.py:12-20` |

### 4.2 Static or sample features

All 34 role workspace pages under `frontend/dashboard/` are static prototypes with hardcoded tables, metrics and charts. Representative evidence:

- `faculty/attendance.html:3-5` — nothing is saved.
- `student/attendance.html:3` — hardcoded personal attendance.
- `admin/attendance.html:5` — export/open register are toast stubs.
- `faculty/marks-entry.html:4-5` — no marks validated, stored or published.
- `student/results.html:4` — static results.
- `student/fees.html:5` — illustrative amounts; payment processing not implemented.
- `student/notifications.html:4` — static page content, no DB/push.
- `admin/reports.html:3-9` — static data; export not implemented.

`frontend/static/js/dashboard.js:274-283` intentionally prevents all `[data-demo-form]` submissions and only shows a toast. Client-side table filtering and pagination (`dashboard.js:37-178`) operate on DOM rows, not MySQL data.

### 4.3 Pages requiring manual refresh

Effectively every page that shows changing data requires a full reload today:

- Admin dashboard analytics and all static admin workspaces.
- Faculty dashboard, attendance sheet, marks entry, subjects and notifications.
- Student attendance, results, fees, notifications and dashboard summary.
- Notification read state: DOM-only (`main.js:279-291`, `dashboard.js:240-268`).
- Search: only on explicit form submit.
- Feedback: only on explicit load/submit, and currently blocked by a form bug.

There is no polling, SSE, WebSocket or server push.

---

## 5. Current real-time capabilities

**None.**

Verified:

- No `flask-socketio` or `python-socketio` dependency.
- No Socket.IO server setup in `backend/app/__init__.py`.
- No `socket.io-client` script in any HTML/JS file.
- No `WebSocket`, `EventSource`, SSE route, or `setInterval` polling in frontend code.
- No event emitter, pub/sub, outbox, background worker, or realtime audit table.

Current network activity is request/response `fetch()` only:

| Frontend call | Location | Note |
|---|---|---|
| `GET /auth/me` | `app-shell.js:496` | **Wrong path**; backend exposes `/me`. |
| `GET /dashboard/search` | `app-shell.js:710` | Works. |
| `GET /feedback/courses` | `dashboard.js:301` | Works for students. |
| `GET /feedback/faculty` | `dashboard.js:326` | Missing role restriction. |
| `GET /auth/csrf-token` | `dashboard.js:394` | **Wrong path**; backend exposes `/csrf-token`. |
| `POST /feedback` | `dashboard.js:397-414` | Persists to MySQL, but form has a term-select bug. |

Fallback behaviour today is limited: failed identity fetch keeps authored heading, failed search shows an inline error, and failed feedback fetches are silent. There is no connection state indicator or missed-event recovery.

---

## 6. Missing functionality

### 6.1 Attendance

- Faculty cannot load actual enrolled students, select a real session, save attendance, edit attendance, or record corrections.
- No submission confirmation backed by a database commit.
- No daily/subject-wise history from MySQL.
- No student personal attendance view from MySQL.
- No shortage warnings based on configured rules.
- No admin filters, statistics, shortage report, correction audit or real export.
- No scoped realtime event after commit.

### 6.2 Student/Faculty/Course/Subject management

- Static admin/faculty workspaces have dialogs and forms, but most are `data-demo-form` toasts.
- Only student CRUD is real in the Jinja layer.
- No faculty CRUD, workload management, availability, or subject-assignment API.
- No course/subject/semester/section/enrolment mutation APIs.
- No realtime sync after assignment changes.

### 6.3 Examination and results

- Tables exist for exams and marks, but no functional UI/API for scheduling, mark entry, validation, calculation, publication or correction.
- No configured grading rule table; rules must not be invented. Admin configuration is required first.
- No result approval/publication audit history.

### 6.4 Fees and payments

- Fee structure and payment tables exist, but no fee management UI/API, outstanding balance calculation, receipt generation, payment confirmation workflow or realtime updates.
- No payment gateway is configured. Any implementation must be clearly labelled administrative/manual recording, never a simulated successful gateway payment.

### 6.5 Notifications and announcements

- Tables exist, but no authoring API, role-targeted delivery API, read/unread API, persistent history UI, or realtime delivery.
- Header notification count is hardcoded in `app-shell.js:371-379`.

### 6.6 Analytics

- Landing dashboard has real DB counts for three roles.
- All other charts/KPIs in the 34 static pages are authored markup.
- No admin attendance/exam/fee analytics, faculty upcoming-exam data, or student fee/result/announcement aggregation is implemented.

### 6.7 Frontend/API integration

- `/auth/me` and `/auth/csrf-token` path mismatch breaks greeting personalization and feedback CSRF headers.
- Student feedback term select is never populated; `dashboard.js:373` submits an empty `semester_id`, which backend validation rejects (`feedback_service.py:52-53`).
- Search “Clear” button is created dynamically but bound only once at startup (`app-shell.js:540-543,729-747`), so it normally has no listener.
- Search results link to static pages without record IDs.
- Sidebar navigation is ordinary full-page reloads; no SPA-style state preservation. The user requested this be investigated and fixed separately.
- No loading, empty, error or connection-status patterns for realtime data.

---

## 7. Security concerns

### 7.1 High priority

1. **Frontend calls nonexistent endpoints.** `/auth/me` and `/auth/csrf-token` return 404. This is a functional bug and can mask authorization/session issues.
2. **Prototype flag ignored.** `ENABLE_PROTOTYPE` is configured (`config.py:57-58`) but never checked; prototype routes are always registered and served (`backend/app/__init__.py:42,49`, `prototype.py:22-65`).
3. **Root DB account in use.** `.env`, `backend/README.md:137-139`, `scripts/setup.py:20`, `test_mysql.py:3` and `check_views.py:2` use/root-assume MySQL. Least-privilege DB users exist only in demonstration SQL and are unused.
4. **Tracked SQL backups contain user rows and password hashes.** At least 14 tracked `.sql` backup files include `INSERT INTO users` and Werkzeug-style hashes. `.gitignore` cannot untrack existing files.
5. **No trigger enforcement.** Cross-table integrity triggers are designed but not deployed, so attendance/mark/fee/notification invariants are not DB-enforced.
6. **No server-side authorization on Socket.IO yet** — because Socket.IO does not exist. This must be designed before enabling realtime.
7. **Password reset token is not committed.** `backend/app/services/auth_service.py:59-91` writes reset tokens inside `get_cursor()` without `commit=True`; `db.py:44-62` commits only when requested. The emailed/printed token may not be stored.
8. **Reset flow has TOCTOU window.** Verification and consumption occur in separate transactions (`auth_service.py:175,185`); `consume_password_reset_token()` ignores UPDATE row count (`user_repository.py:195-203`).
9. **`roles_required` is unused.** Manual per-route checks are inconsistent and easy to omit in new APIs.
10. **`/health` is public** and exposes DB version/schema (`health.py:12-20`).

### 7.2 Medium priority

- `SESSION_COOKIE_SECURE=0` locally; acceptable for local HTTP only.
- Default `ENABLE_PROTOTYPE=True` if `.env` missing.
- `.env.example` does not reproduce the working `.env` (port, DB name, user, missing keys).
- No rate limiting/lockout enforcement despite failed-login counters.
- `must_change_password` and `pending_reset` states are stored but not enforced.
- Reset tokens are printed to stdout when SMTP is unconfigured (`auth_service.py:96-105`).
- `GET /feedback/faculty` requires login but no student role/relationship (`feedback.py:37-49`).
- Hardcoded `role_id = 1` on student creation (`student_service.py:104`).
- `student_service.delete_student()` hard-deletes and can report success even with no row affected or a restricted FK (`student_service.py:197-211`).
- Template inline `onsubmit="return confirm(...)"` would conflict with a strict CSP.
- Naive `DATETIME` with `SYSTEM` timezone versus UTC-treated Python token expiry.

### 7.3 Test and documentation risk

- Full test suite fixtures create/delete MySQL rows (`tests/conftest.py:51-89`, `test_sample_account_setup.py:45-87`); they are not safe to run casually against the real database.
- `tests/unit/test_set_demo_passwords.py:107-119` fails against `backend/scripts/set_demo_passwords.py:128-131` because an extra commit occurs before `start_transaction()`.
- Repeated “54 tests passed” claims in docs cannot be reconciled with 60 collected cases and the documented failure.
- Multiple docs (`README.md`, `ROADMAP.md`, `TASKS.md`, `CURRENT_STATUS.md`, `docs/*/README.md`) contradict current code and each other.
- `backend/README.md:135` says password reset is not implemented although routes exist.

---

## 8. Recommended implementation plan

The following sequence matches the requested phases. Each phase must end with tests, regression checks and a progress-report update.

### Phase 1 — Audit and backup

- Complete this audit.
- Create a timestamped **full project backup** and a **verified MySQL dump** before any code/schema change.
- Do not drop, recreate or truncate existing tables.

### Phase 2 — Realtime backend foundation

- Add pinned `Flask-SocketIO` and compatible async/client dependencies to `backend/requirements.txt`.
- Initialize Socket.IO on the existing Flask app without replacing the app factory.
- Use MySQL as the only source of truth.
- Emit events only after successful `commit=True`.
- Add a small `event_outbox` or transactional event log so events survive restarts and can be replayed after reconnect.
- Implement authentication during `connect` using the existing Flask session.
- Create scoped rooms, e.g.:
  - `role:admin`, `role:faculty:<id>`, `role:student:<id>`
  - `subject:<id>:semester:<id>:section:<code>` for faculty/admin
  - `student:<id>` for private student events
- Never broadcast student names, USNs, marks, fees or personal attendance to role-wide rooms.
- Add server-side authorization for every event and every subscription.
- Add client connection-status UI, sequence-number deduplication, reconnect refresh and HTTP fallback refetch.

### Phase 3 — Attendance first

- Build canonical section support or a validated section registry before broad UI work.
- Faculty: real enrolled-student list, session selection, statuses `present/absent/late/excused`, bulk save, edit, history, audit corrections.
- Enforce duplicate prevention via existing unique keys plus service-level authorization.
- Transaction flow: validate session and faculty assignment → validate enrolments → write records and correction rows → commit → emit scoped event.
- Student: personal attendance only, by subject/daily view, percentages, counts, shortage warnings from Admin-configured rules.
- Admin: filters across department/semester/section/subject/faculty/date, statistics, shortage report, correction history, realtime monitor and export through the existing report architecture once defined.
- Never show success unless commit succeeded.

### Phase 4 — Student Management

- Replace static admin/student cards with DB-backed APIs where needed, keeping the existing Jinja CRUD as the base.
- Add admission/registration, profile update, department/semester/section assignment, enrolment management, status changes, search/filter/pagination and scoped realtime updates.

### Phase 5 — Faculty Management

- Real faculty profiles, department assignment, subject assignment, workload, availability where supported, attendance/course associations and realtime sync.

### Phase 6 — Course and Subject Management

- Course/subject CRUD, faculty assignment, semester/section management, enrolment management and realtime dashboard refresh after changes.

### Phase 7 — Examination and Results

- Exam scheduling, mark entry, validation, result calculation from **Admin-configured grading rules only**, publication, student visibility, authorized corrections with audit history and realtime publication notifications.
- Do not invent grade boundaries.

### Phase 8 — Fees and Payments

- Fee structures, student fee records, outstanding balance, payment history, receipt generation and authorized manual payment recording.
- If no gateway is configured, label it “Manual administrative recording”; never simulate a successful gateway payment.
- Add idempotency for payment references/receipts and realtime fee status updates.

### Phase 9 — Notifications and Announcements

- Admin/faculty announcement authoring, role/user targeting, persistent history, read/unread state, realtime delivery and scoped rooms.
- Replace hardcoded header count with DB count.

### Phase 10 — Live analytics

- Admin: students, faculty, courses, attendance, exams, fees.
- Faculty: assigned subjects, enrolled students, attendance summaries, upcoming exams, notifications.
- Student: attendance percentage, subjects, results, fees, announcements.
- All figures from MySQL and scoped by role.

### Phase 11 — Security, performance and regression

- Apply `roles_required` consistently.
- Fix endpoint mismatches, reset-token bug, traversal/config issues, rate limiting, account-state enforcement and timezone handling.
- Add indexes guided by actual query plans.
- Run all safe tests; use isolated test database/fixtures for DB tests.

### Phase 12 — Deployment and production readiness

- Add WSGI server guidance, environment template correction, secret handling, backup/restore runbook, migration guide, monitoring and production checklist.
- No Docker/CI/cloud introduction without explicit approval if project rules still restrict it.

---

## 9. Immediate next actions

1. Create and verify project + database backups.
2. Fix the two frontend endpoint mismatches (`/auth/me` → `/me`, `/auth/csrf-token` → `/csrf-token`) as part of Phase 2 integration groundwork.
3. Add pinned Socket.IO dependencies and secure realtime foundation.
4. Implement Attendance end-to-end before other modules.
5. Maintain `REALTIME_IMPLEMENTATION_PROGRESS.md` after every phase.

This audit does **not** claim that any realtime phase is implemented. It establishes the verified baseline from which implementation will begin.

---

## 10. Post-audit status appendix

Sections 0–9 remain the immutable baseline recorded on 2026-11-18. Implementation progress is now tracked in `REALTIME_IMPLEMENTATION_PROGRESS.md`. As of this update:

- Phases 1–8 are complete and verified by the safe test suite (`113 passed`).
- Phases 2–3 apply additive migrations `001_realtime_foundation.sql` and `002_attendance_support.sql`; Phases 4–6 (Student, Faculty and Course/Subject Management) required no new schema migration; Phase 7 applies `003_exam_support.sql`; Phase 8 applies `004_fee_support.sql`.
- Phase 5 added admin faculty CRUD, private `faculty:<id>` notifications for updates, admin-only create/delete notifications, audit rows and post-commit publication. No role-wide faculty broadcast and no simulated authentication or payment behavior was introduced.
- Phase 6 added admin course/subject CRUD with dependency-protected deletes, role-scoped read-only views for faculty/students, audit rows and admin-scoped post-commit events. No grading rule was invented.
- Phase 7 added Admin-configurable grade bands (no defaults seeded), Admin publish gating and faculty scoped mark entry. Result computation is blocked until an Admin defines a complete 0–100 scale, and students see results only after explicit publication. Events are scoped (admins, assigned faculty, affected private student rooms) with sanitized payloads; no grading rule or payment was invented.
- Phase 8 added a database-driven manual fee ledger. The original 4 `fee_structures` and 3 `fee_payments` rows were backed up (`backup/pre_phase8_20261118_222950/`, dump SHA-256 `20960088539e8fa88b93e64668582f087990adf363ccc0f8a3ebbdec7fc9f11a`) and preserved byte-for-byte; migration `004_fee_support.sql` (SHA-256 `4ea7acc215a619597a4b6f5a82402415864b344e61886d7345b02bf1954577be`) only added three empty tables. There is no gateway: a payment is recorded `pending` and becomes `success` only after separate admin verification issues a receipt. Fee rules are never seeded; applicability is derived only from stored academic facts and an Admin-reviewed preview. Duplicate prevention uses reference uniqueness, natural-key matching and a fingerprint table; corrections append audit history. Events are scoped to `role:admin` and affected private `student:<id>` rooms with sanitized payloads, published only after commit; no successful payment is simulated.
- The original baseline finding that "no faculty management module exists" is now resolved by `backend/app/routes/faculty.py`, `backend/app/services/faculty_service.py`, `backend/app/repositories/faculty_repository.py`, `backend/app/validators/faculty_validator.py` and `frontend/templates/faculty/*.html`. The static Course/Subject dashboard pages are now backed by real MySQL workspaces at `/academics/courses/` and `/academics/subjects/`.
