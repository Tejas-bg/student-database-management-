# Attendance & Student Feedback Workflow Report

**Date:** 2026-11-19  
**Project:** GM University Management System (Phases 1–9 preserved)  
**Status:** Backend, database migration, UI wiring, the earlier browser-reported fixes and the newly reported published-cycle visibility bug are complete. Headless Chrome exercised the authenticated Admin, Student and Faculty feedback workflows against the running Flask server: **8/8 Admin configuration checks** and **15/16 Student/aggregate checks** passed; the single failing check was a test-script expectation of HTTP `200` where the submit API correctly returned `201` with `status: "submitted"` — the submission and all follow-up evidence succeeded, and the assertion was corrected. Automated verification: **20 focused tests** and **187 full-suite tests** passed. No commit, push, review or merge was made. One non-blocking development-server WebSocket limitation is recorded in §14.

---

## 1. Objective and approach

Inspect the existing Attendance and Student Feedback features, then improve them into reliable university ERP workflows with:

- correct role permissions and server-side authorization,
- accurate records with no invented attendance, enrolments or subjects,
- privacy protection for feedback,
- auditable history for changes,
- consistent Admin / Faculty / Student dashboards.

The work is **additive**: existing tables, APIs, components and conventions were reused. One new migration was applied; no destructive SQL, no deletion of student/faculty/attendance/academic records, and no automatic attendance marking was introduced.

---

## 2. Read-only inspection performed before changes

| Area | Inspected | Notes |
| --- | --- | --- |
| Flask backend | `backend/app/__init__.py`, `backend/app/routes/attendance.py`, `backend/app/routes/feedback*.py`, `backend/app/auth/security.py` | Confirmed role decorators, global CSRF ordering and existing blueprint registration. |
| Services | `backend/app/services/attendance_service.py`, `backend/app/services/feedback_service.py` | Confirmed transaction boundaries, validation and event/audit behaviour. |
| Repositories | `backend/app/repositories/attendance_repository.py`, `backend/app/repositories/feedback_repository.py` | Confirmed parameterized queries, scoping joins and existing feedback uniqueness key. |
| Database | `database/migrations/001`–`005`, live MySQL 8.4.9 schema (`gmu_management_system`) | Confirmed existing attendance/feedback tables, migration ledger and absent workflow columns. |
| Frontend | `frontend/dashboard/{admin,faculty,student}/{attendance,feedback}.html`, `frontend/static/js/{attendance,dashboard,app-shell,realtime}.js` | Found live attendance wiring already present but incomplete; feedback pages were static/legacy and no faculty feedback page existed. |
| Auth/roles | Session identity, `api_roles_required`, `roles.role_code`, scoped realtime rooms | Role codes and scoped rooms were left unchanged. |
| Tests | `tests/unit/*`, `tests/integration/*` | Established focused and safe regression commands; identified Phase 9 tests with hard-coded expectations. |

---

## 3. Existing functionality found

### Attendance
- MySQL-backed APIs already existed for faculty options/sessions/roster/save, student summary and admin overview/export/policy.
- Faculty could create sessions and save marks for assigned subject/semester/section rosters.
- Students could view a personal summary; Admin had filters, shortage policy and export.
- Realtime events existed and were emitted after database commits.
- `frontend/static/js/attendance.js` was already loaded on all three attendance pages, but had no lifecycle state, no finalize step, no correction flow, no status badges and no Admin request review.

### Feedback
- Legacy feedback tables, a single-rating submission route (`/feedback`) and static dashboard pages existed.
- `frontend/static/js/dashboard.js` loaded courses/faculty through `/feedback/courses` and `/feedback/faculty` and posted to `/feedback` with a client-supplied `is_anonymous` flag.
- Pages displayed sample figures and text such as “responses are not saved”; there were no cycles, questions, publication controls, privacy-safe aggregates or faculty page.
- The legacy database key `uk_feedback_once` prevents repeated submissions for the same student/category/subject/semester; this was preserved, not removed.

---

## 4. Problems identified

1. No draft/finalized lifecycle: finalized registers were not distinguishable and direct edits remained possible.
2. No reason-bearing correction workflow and no Admin approval decision.
3. Student self-view used total sessions inconsistently and exposed no per-record status or correction path.
4. Unmarked roster rows visually defaulted to “Present”, risking accidental marking.
5. Feedback anonymity came from the student request body instead of cycle configuration.
6. No cycle/question/target administration, publication lifecycle or statistics.
7. Faculty had no feedback page; aggregate APIs needed to guarantee no student identifiers and controlled comment visibility.
8. Legacy form wiring on the student feedback page would still post to `/feedback` once live forms were added.
9. No faculty `feedback` navigation item or page existed in the shared shell.
10. Phase 9 tests hard-coded the old migration ledger and page count.

---

## 5. Implemented changes

### 5.1 Database — one additive migration

`database/migrations/006_attendance_feedback_workflow.sql` (SHA-256 `4d4b5cdc44808e160211c83fd2f619154a9ab4b9328286f5a14b56572306da37`):

- Added `attendance_sessions.status ENUM('draft','finalized') NOT NULL DEFAULT 'draft'`, `submitted_by_user_id` and `submitted_at`.
  - Existing sessions were **not updated**; they are treated as drafts.
- Added attendance correction requests, correction audit history and an Admin-configurable attendance shortage policy.
- Added feedback cycles, targets, questions, responses and cycle lifecycle columns (`cycle_id` on `feedback`).
- All foreign keys are restrictive/cascade as appropriate; no `DROP`, `TRUNCATE` or data-mutating `UPDATE` of existing rows.

### 5.2 Attendance backend

- **Scoped faculty options/sessions/roster:** only assignments belonging to the signed-in faculty member are returned.
- **Session lifecycle:** create, save draft, finalize. Finalization requires every active enrolment to be marked and is rejected for past/out-of-semester dates at creation time.
- **Finalized lock:** faculty cannot directly edit a finalized register. `PUT /api/attendance/records/<id>` is Admin-only for finalized records.
- **Corrections:** students/faculty submit `attendance_id`, requested status and a mandatory reason; only Admin can approve/reject. Approval writes the change plus a correction history row; rejection writes no attendance change. Pending requests are de-duplicated.
- **Audit history:** finalization, direct corrections, correction requests, review decisions and policy updates are recorded in the audit log and/or correction tables.
- **Student self-view:** only own records; history now includes `attendance_id` and `session_status` so the UI can offer correction requests for finalized records. Missing marks are reported as `unmarked`, never converted to absence.
- **Admin oversight:** expanded filters (including session state), stats, shortages, correction history, pending requests and filtered CSV export.
- **Realtime:** events are queued in the same transaction, published only after commit, and carry IDs/counts/actions only — no student names, statuses or comments.
- **Real-enrolment eligibility:** all attendance roster, allowed-enrolment, session, shortage and student-view queries now accept `('enrolled', 'completed')` through `ELIGIBLE_ENROLMENT_STATUSES`; `dropped` and `failed` remain excluded. Roster rows expose `enrolment_status`, and a class with no selected session returns exactly one row per real enrolment instead of duplicates.
- **Admin enrolment inspection:** added read-only, Admin-only `GET /api/attendance/admin/enrolments` plus an Admin table so registrars can see the real records behind a roster. It never creates, edits or auto-registers enrolments.

### 5.3 Feedback backend

New blueprint `backend/app/routes/feedback_api.py` registered in `backend/app/__init__.py`; legacy routes remain as a compatibility wrapper.

- **Admin:** list/create cycles with real semester/subject/faculty/targets/questions; publish draft cycles; close published cycles; view statistics; export aggregate CSV; retrieve configuration options from real schema tables.
- **Student:** `GET /api/feedback/student/forms` returns only published, in-window cycles targeted to real active enrolments; `POST /api/feedback/student/submit` validates window, eligibility, duplicate, question membership and 1–5 ratings.
- **Anonymity:** derived from `feedback_cycles.anonymity_mode`; a client-supplied `is_anonymous` value is ignored.
- **Aggregates:** faculty/admin queries deliberately do not select `student_id` or other student identifiers. Faculty see comments only for identified cycles with `comments_visible_to_faculty = 1`; anonymous-cycle comments are never selected for faculty. Admin export is aggregate-only.
- **Realtime:** cycle/submission events published post-commit with IDs/counts.
- **Completed-enrolment eligibility:** `eligible_targets()` accepts both `enrolled` and `completed` statuses, so a published cycle for a finished semester remains answerable by the student who owns that real enrolment.
- **Target/semester integrity:** cycle creation now rejects any target subject that does not belong to the cycle's semester and course. This closes the configuration path that allowed a published cycle no enrolment could ever match.
- **Publication guard:** publishing rejects a cycle with no saved target or no question, so an empty but apparently successful publication cannot occur.
- **One clock for submission:** the submission window is now checked with MySQL `NOW()`, the same clock used by form visibility, instead of a second local application clock.

### 5.4 Frontend / UX

- `frontend/static/js/attendance.js`
  - Status badges, four-step workflow strip, finalized lock indicators.
  - Finalize button with confirmation; Save disabled and roster inputs read-only when finalized.
  - “Not marked” placeholder prevents accidental Present marking.
  - Faculty and Student correction request forms with mandatory reason.
  - Student self-view summary, subject table, history and own request list.
  - Admin state filter, pending-request review with approve/reject confirmation and decision note, audit table, export link reflecting active filters, and read-only real-enrolment inspection table.
  - Roster error handling no longer leaves a false "no registered students" message; loading, empty and error states are explicit, and realtime events only trigger refetch.
- `frontend/static/js/feedback.js` (new)
  - Student live forms from real enrolments with server-set anonymity notice and consent.
  - Status-aware API errors: an actionable `404` message asks an administrator to restart the application; malformed responses and network failures render an alert, never the empty or success state.
  - Admin cycle builder (dynamic questions/targets using real options), publish/close, statistics, cycle filter and CSV export.
  - Subject options are filtered to the selected semester's course and semester number; a mismatched target is rejected client-side with a clear message before the server also rejects it.
  - The cycle table now includes a **Saved cycle targets** table so the operator can see exactly which subject, section and faculty were stored for every cycle.
  - Faculty aggregate page with permitted comments only.
- `frontend/dashboard/faculty/feedback.html` (new) and script tags on student/admin feedback pages.
- `frontend/static/js/dashboard.js`: legacy feedback form wiring is disabled on `data-page="feedback"` pages so it cannot post to `/feedback` from the live pages.
- `frontend/static/js/app-shell.js`: faculty sidebar now includes Feedback; shared role identity, breadcrumb and visual design unchanged.
- `frontend/static/css/dashboard.css`: scoped styles for workflow steps, live panels, correction panels and the new forms.

### 5.5 Tests added/updated

- `tests/unit/test_attendance_service.py`: history exposes `attendance_id` and `session_status` for correction requests.
- `tests/integration/test_attendance_feedback_workflow_frontend.py` (new): live script inclusion on all three role pages, lifecycle/correction and live-API wiring, no student identifiers in feedback client code, legacy form wiring guard, Admin-only options endpoint.
- `tests/integration/test_frontend_role_shells.py`: faculty page set includes `feedback`.
- `tests/integration/test_notifications_e2e_isolated.py`: Phase 9 expectations updated for ledger `001`–`006` and 36 role pages (35 original + faculty feedback).
- `tests/integration/test_feedback_publication_eligibility.py` (new): rejects a target subject from the wrong semester/course, requires targets and questions before publication, verifies Subject A visibility / Subject B and other-semester exclusion, unpublished/future/expired exclusion, submission, duplicate prevention, unchanged visibility of other eligible targets, and Faculty aggregate scoping. Submission tests deliberately replace the local clock to prove the database clock is authoritative.

---

## 6. Backup, migration and data preservation

| Item | Value |
| --- | --- |
| Verified pre-change backup | `backup/pre_attendance_feedback_20261119_083859/BACKUP_MANIFEST.json` |
| Dump | `backup/pre_attendance_feedback_20261119_083859/database/gmu_management_system_full.sql` |
| Dump SHA-256 | `0a0ee735e8404eda2c0d71066015affbe17ebf3c1b8410fec555761068480266` (re-checked, unchanged) |
| Migration applied | `006_attendance_feedback_workflow.sql` (SHA-256 re-checked, unchanged) |
| Live ledger | `001`, `002`, `003`, `004`, `005`, `006` |
| Live database | MySQL 8.4.9, `gmu_management_system` |

**Preservation check performed after all changes:**

- At the earlier preservation check, `users`, `students`, `faculty`, `student_enrolments`, `attendance_records`, `attendance_corrections`, `attendance_policies` and the two pre-existing `feedback` rows matched the manifest.
- `attendance_sessions` (3 rows) and the two pre-existing `feedback` rows differed **only** because migration 006 added columns. Re-hashing the original column set reproduced the manifest hashes exactly for both tables.
- For this visibility investigation, no enrolment, student, faculty, attendance or academic record was changed. Cycles `1` and `2` and their targets were left as found; cycle `1` was closed by an operator during the investigation, not by a script in this work. One genuinely valid cycle `3` (target `4`, question `4`) and one authorized test submission (`feedback_id = 3`, `response_id = 1`) were deliberately created through the real UI to verify the fix. The two legacy feedback rows remain byte-for-byte unchanged in their original columns.
- Backup dumps contain password hashes and must be treated as sensitive.

---

## 7. API surface

### Attendance (`/api/attendance`)

| Method | Path | Roles | Purpose |
| --- | --- | --- | --- |
| GET | `/faculty/options` | Faculty | Assigned subjects, semesters, sections. |
| GET | `/faculty/sessions` | Faculty | Sessions for an assigned class. |
| GET | `/faculty/roster` | Faculty | Enrolled students for a class/session. |
| POST | `/faculty/sessions` | Faculty | Create a draft session. |
| POST | `/faculty/save` | Faculty | Save/update marks in a draft register. |
| POST | `/faculty/finalize` | Faculty | Finalize a complete register. |
| POST | `/correction-requests` | Student, Faculty | Submit a reason-bearing correction request. |
| GET | `/correction-requests` | Student, Faculty, Admin | Own/scoped request list. |
| POST | `/correction-requests/<id>/review` | Admin | Approve or reject. |
| PUT | `/records/<id>` | Faculty, Admin | Direct correction (Admin required for finalized). |
| GET | `/student/summary` | Student | Own summary, subjects, history, warnings. |
| GET | `/admin/overview` | Admin | Filters, stats, shortages, corrections, pending requests. |
| GET | `/admin/enrolments` | Admin | Read-only inspection of real enrolment records and eligible statuses. |
| GET | `/admin/export.csv` | Admin | Filtered session export. |
| GET/PUT | `/admin/policy` | Admin | Shortage rule configuration. |

### Feedback (`/api/feedback`)

| Method | Path | Roles | Purpose |
| --- | --- | --- | --- |
| GET | `/admin/options` | Admin | Real semesters/subjects/faculty/sections for cycle setup. |
| GET/POST | `/admin/cycles` | Admin | List / create draft cycles. |
| POST | `/admin/cycles/<id>/publish` | Admin | Publish a draft. |
| POST | `/admin/cycles/<id>/close` | Admin | Close a published cycle. |
| GET | `/admin/summary` | Admin | Aggregate statistics and identified comments. |
| GET | `/admin/export.csv` | Admin | Aggregate CSV export. |
| GET | `/student/forms` | Student | Eligible published forms. |
| POST | `/student/submit` | Student | Submit one target response. |
| GET | `/faculty/summary` | Faculty | Privacy-safe aggregates and permitted comments. |

All mutating APIs require the global CSRF token header (`X-CSRF-Token`); CSRF is enforced before route role checks.

---

## 8. Role workflows as wired in the UI

### Faculty — Attendance
1. Open Attendance → live register replaces static preview.
2. Choose assigned subject, semester and section; create a session dated today or earlier in the semester.
3. Mark every student (unmarked rows start as “Not marked”). Save → counts/toast reflect MySQL writes.
4. Finalize → confirmation; status badge changes to Finalized, Save is disabled, roster becomes read-only.
5. To change finalized data, submit a correction request with a reason; it remains pending until Admin review.

### Student — Attendance
1. Open Attendance → only own records are requested and rendered.
2. See conducted-session denominator, marked/unmarked counts, status badges and configured policy (or explicit “no minimum rule”).
3. Open a correction request for a finalized record with a reason; view own request statuses.

### Admin — Attendance
1. Filter by department/semester/subject/faculty/section/state/date; export reflects filters.
2. Review pending correction requests; approve applies the change and writes history, reject does not alter attendance.
3. Inspect audit history, shortage report and configure the minimum rule only when intended.

### Admin — Feedback
1. Create a draft cycle from real semesters/subjects with questions and targets; choose anonymity.
2. Publish when the window opens; close when submissions end.
3. Monitor statistics and download aggregate CSV; identified comments are available only for identified cycles.

### Student — Feedback
1. See only published cycles targeted to real `enrolled` or `completed` enrolments.
2. Select an eligible subject/faculty target, answer questions 1–5, add optional comments, consent and submit.
3. Already-submitted targets are disabled; anonymity is displayed from cycle configuration.

### Faculty — Feedback
1. Open the new Feedback page in the shared sidebar.
2. View aggregate ratings for assigned teaching; comments appear only for identified cycles that explicitly allow faculty visibility. No student identifiers are rendered.

---

## 9. Calculations and policy (documented, not invented)

- **Attendance percentage** uses **conducted sessions** for the student's active enrolment (subject, semester, section) as the denominator. Missing records are `unmarked`, not absences.
- `attended` counts `present` plus `late`/`excused` only when the Admin policy explicitly enables those flags.
- **Shortage** is reported only when an Administrator has saved a minimum percentage. Until then, the UI says “no minimum rule” and no threshold or warning is invented.
- Feedback **average rating** is the arithmetic mean of submitted question ratings per question group, rounded to two decimals; `participation` counts distinct submissions.

---

## 10. Security, permissions and privacy

- Server-side role checks on every API; student identity comes from the session, never from the request body.
- Faculty queries are scoped to assigned classes; student queries to own records; correction review is Admin-only.
- Parameterized SQL throughout; transactions wrap related writes; audit/correction rows record reasons and decisions.
- Feedback anonymity comes from cycle configuration, never from client input.
- Faculty/admin feedback SQL does not select student identifiers; aggregate CSV contains no identities.
- Realtime events are emitted only after commit and carry IDs/counts/actions only; the client refetches authoritative data.
- Existing scoped rooms and `roles.role_code` resolution were left unchanged.

---

## 11. Tests executed and results

| Check | Command | Result |
| --- | --- | --- |
| Python compile | `python -m compileall -q backend/app backend/scripts` | Passed. |
| JavaScript syntax | `node --check` on `attendance.js`, `feedback.js`, `dashboard.js`, `app-shell.js` | All passed. |
| Focused backend + frontend (Phase 10) | `python -m pytest -q tests/unit/test_attendance_service.py tests/integration/test_attendance_api.py tests/integration/test_attendance_e2e_isolated.py tests/integration/test_feedback_e2e_isolated.py tests/integration/test_frontend_role_shells.py tests/integration/test_attendance_feedback_workflow_frontend.py` | **50 passed in 39.50s**. |
| Focused browser-bug regression | `python -m pytest -q tests/integration/test_attendance_feedback_bugfix.py` | **14 passed in 13.53s**. |
| Focused publication/visibility regression | `python -m pytest -q tests/integration/test_feedback_publication_eligibility.py tests/integration/test_attendance_feedback_bugfix.py tests/integration/test_feedback_e2e_isolated.py` | **20 passed in 60.49s**. |
| Full safe regression | `python -m pytest -q` (project root) | **187 passed in 110.16s** on the final run. |
| Earlier real GUI browser verification | `node verify.js` (headless Chrome, authenticated session cookies, restarted Flask server) | **19/19 checks passed**; four screenshots captured. |
| Visibility-fix Admin browser verification | `node verify_feedback_admin.js` | **8/8 checks passed**; cycle `3` created, target verified, published; two screenshots captured. |
| Visibility-fix Student/aggregate browser verification | `node verify_feedback_student.js` | **15/16 checks passed** on the recorded run; the only failure was the script asserting HTTP `200` for a submit that correctly returned `201` with `status: "submitted"`. The assertion was corrected; all substantive checks passed and five screenshots were captured. |

**Automated tests vs. real browser — kept distinct.** Automated tests exercised feedback submission, duplicate prevention, anonymity, role guards and CSRF against disposable MySQL schemas. The browser runs separately confirmed the real authenticated Student Feedback and Faculty Attendance pages, the true empty state and actionable API-failure state, and then the newly reported workflow end to end: Admin created and published a valid cycle, the Student saw and submitted it, the duplicate guard held, and Admin/Faculty aggregates showed the single response without student identity. The earlier browser run had no published cycle; the later run deliberately created one valid cycle through the real Admin UI.

**Intermediate order-dependent failure was fixed, not ignored.** One intermediate full-suite run reported three `RuntimeError: not connected` failures in Socket.IO tests while those tests passed in isolation. Root cause: `backend/app/realtime/socketio_handlers.py` tracked registered apps by integer `id(app)`; CPython reuses ids after garbage collection, so a later app could be treated as already registered and receive no handlers. Replaced with `weakref.WeakSet`; the final full suite is green (187 passed).

**Flask log note.** The development server log also contains `GET /socket.io/?EIO=4&transport=websocket ... 500` with `AssertionError: write() before start_response`. The polling catch-up endpoint (`/api/realtime/events`) returned `200`, Playwright recorded no XHR/fetch HTTP ≥ 400 and no console/page errors during the three verified pages, and neither attendance nor feedback data depends on the WebSocket upgrade. This is documented as a non-blocking limitation in §14; it is not claimed as a clean realtime WebSocket run.

### 11.1 Root causes of the two browser-reported failures (verified)

**Bug 1 — Student Feedback: “Your feedback forms could not be loaded.”**

- The current app already registered `backend/app/routes/feedback_api.py`; an in-process Flask test client returned `200 {"forms":[]}`. The browser was instead reaching stale `python ... wsgi.py` processes (observed PIDs `24780`, `23820`, with `27264`/`25440` also killed) that predated that blueprint and answered every `/api/feedback/*` request with `404`.
- The client also flattened every failure into the generic “could not be loaded” message, so a stale-server `404` produced no actionable instruction. The only workspace mount was named `/prototype/`, which obscured that these are live authenticated pages.
- Fixes: all stale servers were killed and one fresh `backend/wsgi.py` process started; `frontend/static/js/feedback.js` gained status-aware `apiMessage`/`showError`, strict `Array.isArray(payload.forms)` validation, and a specific `404` message: “The feedback service is not available on this server. Ask an administrator to restart the application, then try again.”; `backend/app/routes/prototype.py` now exposes canonical `/workspace/` while keeping `/prototype/` as a compatibility alias; dashboard and notification navigation use `/workspace/`.
- Verified: `/api/feedback/student/forms` returns `200 {"forms":[]}` on the fresh server, the browser shows the true empty state without any failure message, and a simulated stale-server `404` shows the restart instruction and never the empty or success state.

**Bug 2 — Faculty Attendance: “no registered students”.**

- Live data: enrolments `1` and `5` are `completed`, own attendance records in sessions `1`/`2`, and belong to subject `1`, semester `1`, section `A` (assigned faculty `faculty_id = 1`). All attendance queries filtered `e.status = 'enrolled'`, so those real students were invisible. Subject `3` genuinely has no enrolment records, so its empty roster is correct. Subject `4` / semester `2` has two `enrolled` students.
- Fixes: `ELIGIBLE_ENROLMENT_STATUSES = ('enrolled', 'completed')` is now used consistently by `roster`, `allowed_enrolments`, `student_sessions`, `shortage_rows` and feedback eligibility; `dropped`/`failed` remain excluded. Roster rows expose `enrolment_status`, no-session rosters no longer duplicate students, and Admin gets a read-only enrolment-inspection API/table. Permissions were not weakened: unassigned Faculty still receives `403`, and the Admin endpoint returns `403` for Faculty.
- Verified: focused tests cover completed-enrolment rosters with preserved marks, unassigned-faculty `403`, Admin-only read-only inspection and truly empty subjects. HTTP checks returned two real `COMPLETED` students for subject `1`/semester `1`/section `A`, zero for subject `3`, and two for subject `4`/semester `2`. Headless Chrome showed `rows=2` with no placeholder or invented students.

### 11.2 New bug: Admin-published cycle invisible to eligible students (verified)

**Symptom.** Admin published cycle `1` (“sem 2”), but the authenticated Student page showed “No feedback forms are open for your current enrolments.”

#### Live database evidence (read-only)

MySQL `NOW() = 2026-11-19 10:39:50`, `@@session.time_zone = SYSTEM`, `@@system_time_zone = India Standard Time`.

| Fact | Live value |
| --- | --- |
| Cycle `1` status | `published` at first inspection (later closed by an operator during the investigation) |
| Cycle `1` window | `opens_at = 2026-11-19 10:05:00`, `closes_at = 2026-11-20 10:05:00` — open at inspection time |
| Cycle `1` semester | `semester_id = 4`, course `3`, semester number `2`, term “Even” |
| Cycle `1` targets | `target_id 1`: subject `4` / `CS601`, faculty `1`, section `A`; `target_id 2`: subject `1` / `CS501`, faculty `1`, section `A` |
| Subject relationships | Subject `4` belongs to course `1`, semester number `6`; subject `1` belongs to course `1`, semester number `5` |
| Cycle questions | `question_id 1`, `2`; no cycle submissions or responses existed |
| Authenticated student mapping | `users.user_id = 4` → `students.student_id = 1`; account active |
| Student `1` real enrolments | `enrolment_id 1`: subject `1`, semester `1`, section `A`, `completed`; `2`: subject `2`, semester `1`, `completed`; `3`: subject `4`, semester `2`, section `A`, `enrolled`; `4`: subject `5`, semester `2`, `enrolled` |
| Faculty assignment evidence | Faculty `1` is actively assigned subject `1` to semester `1` section `A` and subject `4` to semester `2` section `A` |

During the investigation an operator created cycle `2` through the still-stale server: it was `published`, window `2026-11-18 10:41` → `2026-11-20 10:41`, semester `4`, target subject `1` / faculty `1` / section `A`. It has the same course/semester mismatch and also has zero submissions. Both cycles were left as found.

#### Exact exclusion point

The page, session lookup, publication flag, timezone/window and anonymity were all correct. The cycle disappeared at **target-to-enrolment matching**. `eligible_targets()` contains these relevant predicates:

```sql
JOIN student_enrolments e
       ON e.student_id = %s
      AND e.subject_id = t.subject_id
      AND e.semester_id = c.semester_id
      AND e.status IN ('enrolled', 'completed')
      AND (t.section IS NULL OR t.section = '' OR t.section = e.section)
LEFT JOIN faculty_subject_assignments fa
       ON fa.subject_id = t.subject_id
      AND fa.semester_id = e.semester_id
      AND fa.faculty_id = t.faculty_id
      AND fa.is_active = 1
WHERE c.cycle_id = %s
  AND c.status = 'published'
  AND c.opens_at <= NOW() AND c.closes_at >= NOW()
  AND (t.faculty_id IS NULL OR fa.assignment_id IS NOT NULL)
```

For cycle `1`, `c.semester_id = 4`, while the student's matching enrolments are semesters `1` and `2`. Therefore `e.semester_id = c.semester_id` is false for both targets:

- target `1` (subject `4`): the real enrolment is semester `2`, but the cycle demands semester `4`; the subject itself also belongs to semester number `6` of course `1`, not semester number `2` of course `3`.
- target `2` (subject `1`): the real enrolment is semester `1`, but the cycle demands semester `4`; the subject belongs to semester number `5` of course `1`, not semester number `2` of course `3`.
- the active faculty assignment check would also fail at semester `4`, but the enrolment join already removes both rows.

Result: `eligible_targets()` returned zero rows, `student_forms()` skipped the cycle, and the UI correctly showed its honest empty state. No database join bug, duplicate filter, anonymity setting or date miscalculation was involved.

#### Required Admin correction

Cycle `1` cannot be corrected by changing student enrolments. A cycle has one semester, and these subjects belong to two different semesters/courses. The exact correction is:

1. Leave `student_enrolments` unchanged.
2. Create a **semester `2`** cycle targeting subject `4` / `CS601`, faculty `1`, section `A` for those enrolled students.
3. If subject `1` / `CS501` also needs feedback, create a **separate semester `1`** cycle for it — it cannot be combined into the same cycle.
4. Use a subject shown under the selected semester in the Admin form; the server now rejects any other subject.

#### Fix implemented

- `backend/app/repositories/feedback_repository.py`: added `target_subject_matches_semester()` and `cycle_is_open()`.
- `backend/app/services/feedback_service.py`: creation rejects a target whose subject course/semester does not match the cycle; publication requires at least one target and one question; submission uses the database clock in `cycle_is_open()`.
- `backend/app/repositories/attendance_repository.py`: Admin options now include `course_id` and `semester_number` for semesters and subjects.
- `frontend/static/js/feedback.js`: filters Admin subject options by the selected semester, warns on a mismatch, and shows a **Saved cycle targets** table.
- `tests/integration/test_feedback_publication_eligibility.py`: six new regression tests covering the root cause and all ten requested visibility/submission/aggregation scenarios.
- No enrolment, anonymity, publication, permission or date check was disabled.

---

## 12. Implemented / tested / pending

**Implemented**
- Additive migration, attendance lifecycle, corrections with reasons and Admin review, audit history, scoped views/filters/export.
- Feedback cycle administration, real-enrolment eligibility, duplicate/window/rating validation, configured anonymity, privacy-safe aggregates and export.
- Target subject↔semester/course validation, publication configuration guard, database-clock submission check, filtered Admin subject options and a visible saved-target table.
- Live UI wiring for all three roles, shared sidebar, loading/empty/error states, confirmations, status badges and workflow steps.

**Tested by automated checks**
- Backend service/API/E2E behaviour, role guards, CSRF, migration ledger, page sets, static live-script wiring and no-student-identifier client code.
- Final full regression suite green: **187 passed**. Focused publication/visibility run: **20 passed**; earlier focused browser-bug module: **14 passed**.
- Specifically covered: completed enrolments stay in the roster with their saved marks; unassigned Faculty gets `403`; Admin enrolment inspection is read-only and Admin-only; a subject with no enrolments returns an empty roster; a completed enrolment can answer a published feedback cycle; `/workspace/` is canonical while `/prototype/` still works; role guards were not weakened; feedback failure is never rendered as empty/success; a wrong-semester target is rejected; an empty cycle cannot be published; draft/future/expired cycles stay hidden; one submitted target does not hide another eligible target; a replaced application clock cannot bypass the submission window.

**Tested in a real browser (headless Chrome)**
- Student Feedback: live workspace shell rendered, real `/api/feedback/student/forms` called, true empty state displayed, no load-failure text, no XHR/fetch HTTP ≥ 400, no console/page errors.
- Student Feedback failure path: simulated stale-server `404` produced the actionable restart message and never the empty or success state.
- Faculty Attendance: real roster API returned two real `COMPLETED`-enrolment students with status shown; no “not registered”/“No students” placeholder, no XHR/fetch HTTP ≥ 400, no console/page errors.
- Admin: real `/api/attendance/admin/enrolments` returned six real rows; no XHR/fetch HTTP ≥ 400, no console/page errors.
- Admin Feedback: semesters/subjects filtered correctly; a valid cycle was created and published; the saved target was visible in MySQL and in the Admin table.
- Student Feedback: the valid published cycle appeared, one authorized response was submitted, the target became “already submitted” and disabled, and the misconfigured cycles stayed hidden.
- Admin/Faculty aggregates: one response and a 5.00 average appeared; no student identifier or comment was present in the Faculty payload for the anonymous cycle.

**Pending / not claimed**
- Full interactive attendance lifecycle walkthrough (create/finalize session, correction request/approval, theme switching, narrow viewport) and visual regression were not performed; the remaining plan is in §13.
- A second browser submission attempt was not sent because the UI correctly disabled the submitted target and the duplicate rule is covered by focused automated tests; the live legacy uniqueness key also prevents re-submission for the same student/subject/semester.
- No commit/push/review/merge.
- Pre-existing baseline items remain out of scope: password-reset token commits, reset TOCTOU, `ENABLE_PROTOTYPE` ignored, public `/health`, tracked SQL backups containing password hashes, sidebar reload investigation, rate limiting/account-state enforcement.

---

## 13. Browser verification performed and remaining manual plan

**Environment.** All stale `wsgi.py` processes were terminated and one fresh Flask process was started from `backend/wsgi.py` on `127.0.0.1:5000`; `/api/feedback/admin/options` then exposed the new `course_id` / `semester_number` fields, proving the fixed code was loaded. Real headless Google Chrome was driven by `playwright-core` through `C:\Users\tejas\AppData\Local\Temp\opencode\browser\verify.js`, `verify_feedback_admin.js` and `verify_feedback_student.js`. Signed Flask `session` cookies for the existing Admin (`user_id 1`), Student (`user_id 4` → `student_id 1`) and Faculty (`user_id 2` → `faculty_id 1`) accounts were injected because demo passwords are operator-chosen and not stored in the repository. This authenticates the real accounts without printing credentials. The simulated `404` in the earlier run was Playwright route interception only.

**Earlier run result: 19/19 checks passed.** No console/page errors and no XHR/fetch HTTP ≥ 400 occurred on the three verified pages. The WebSocket upgrade `500` noted in §11 was written to the Werkzeug log but was not surfaced as an XHR/fetch response or a console error during those page loads.

| Earlier workflow | Browser evidence |
| --- | --- |
| Student → Feedback | `/workspace/dashboard/student/feedback.html` rendered the live workspace; real `/api/feedback/student/forms` returned `200`; proper empty state “No feedback forms are open for your current enrolments…”; no “could not be loaded” message. Screenshot: `student_feedback_empty.png`. |
| Student → Feedback failure | Simulated stale-server `404` showed “The feedback service is not available on this server. Ask an administrator to restart the application, then try again.”; no empty state and no success form. Screenshot: `student_feedback_api_error.png`. |
| Faculty → Attendance | `/workspace/dashboard/faculty/attendance.html`; real `/api/attendance/faculty/options`, `/sessions` and `/roster`; selected subject `1` / semester `1` / section `A`; `rows=2`, both real students shown with `COMPLETED` status; no placeholder or invented students. Screenshot: `faculty_attendance_roster.png`. |
| Admin → Attendance | `/workspace/dashboard/admin/attendance.html`; real `/api/attendance/admin/enrolments` returned `rows=6`. Screenshot: `admin_enrolment_inspection.png`. |

**New visibility run: Admin 8/8; Student/aggregates 15/16.** The single recorded failure was a test-script assertion expecting HTTP `200` from the submit API, which correctly returned HTTP `201` with `status: "submitted"`; the assertion was corrected, and the submission, duplicate guard and both aggregate views were independently confirmed in MySQL and in the browser. No other page showed console/page errors or HTTP ≥ 400 (excluding the known `/socket.io/` upgrade probe).

| New workflow | Browser and MySQL evidence |
| --- | --- |
| Admin → cycle setup | Semester `4` offered no unrelated CS subjects; semester `2` offered only subjects `4` and `5`; HTTP `201` created cycle `3`. Screenshot: `admin_feedback_cycle_created.png`. |
| Admin → publication | Publish returned HTTP `200`; the row changed to `Published`; the saved-target table still showed `CS601` / section `A` / faculty `1`. Screenshot: `admin_feedback_cycle_published.png`. |
| MySQL target verification | Cycle `3`: `semester_id = 2`, course `1`, semester number `6`, window `2026-11-19 08:57` → `2026-11-20 10:57`, `published`, `anonymous`. `feedback_cycle_targets.target_id = 4`: subject `4` (`CS601`), faculty `1`, section `A`. `feedback_cycle_questions.question_id = 4`. The eligibility query matched enrolment `3` (subject `4`, semester `2`, section `A`, `enrolled`). |
| Student → form | `/api/feedback/student/forms` returned only cycle `3`; the page showed the `CS601` target, “anonymous cycle” and “Section A”; cycles `1` and `2` remained invisible. Screenshot: `student_feedback_form.png`. |
| Student → submission | The authorized Student submitted rating `5` from the real UI; API returned HTTP `201` / `status: "submitted"`. MySQL stored `feedback_id = 3` (`student_id 1`, `subject_id 4`, `faculty_id 1`, `semester_id 2`, `is_anonymous = 1`) and `response_id = 1` (`rating = 5`). Screenshot: `student_feedback_submitted.png`. |
| Duplicate guard | After refresh the single remaining target was marked “already submitted” and disabled; `/api/feedback/student/forms` reported `already_submitted = 1` while still returning the eligible form data. |
| Admin aggregate | Cycle-filtered summary returned `responses = 1`, `participation = 1`, `average_rating = 5` for question `4`; no identified comments for the anonymous cycle. Screenshot: `admin_feedback_statistics.png`. |
| Faculty aggregate | `/api/feedback/faculty/summary` returned one scoped `CS601` group; the payload contained no `student_id`, no login identifier and no comments. Screenshot: `faculty_feedback_aggregates.png`. |

All screenshots are in `C:\Users\tejas\AppData\Local\Temp\opencode\browser\`.

**Remaining manual plan (not performed).** Use existing demo accounts; do not create invented records. Perform in a non-production browser session.

1. **Faculty → Attendance lifecycle:** create a session, verify “Not marked”, save, finalize, check the lock and submit a reason-bearing correction request. Capture `faculty_attendance_draft.png`, `faculty_attendance_finalized.png`, `faculty_correction_request.png`.
2. **Student → Attendance self-view:** verify only own records, the conducted-session denominator and policy text, and the correction-request list. Capture `student_attendance_self_view.png`, `student_correction_request.png`.
3. **Admin → Attendance review:** filter by session state, approve/reject a request with a decision note, inspect audit history and export with filters. Capture `admin_attendance_filters.png`, `admin_correction_review.png`.
4. **Negative/responsive checks:** direct cross-role URL/API attempts return `403`, unauthenticated `401`, CSRF failures `400`; reload pages, switch light/dark theme and check a narrow viewport for wrapping of workflow steps and tables.

---

## 14. Known limitations

- Feedback E2E tests use a disposable MySQL database because the legacy `uk_feedback_once` key blocks repeated submissions for the same student/category/subject/semester across cycles. This key was retained for data integrity.
- Admin feedback options are sourced from the existing shared attendance filter-options query. That query now also exposes `course_id` and `semester_number`; the Admin UI filters subject choices by the selected semester, and the server rejects any target that does not match the cycle's course/semester. Section choices remain generic; final visibility still depends on real enrolment, publication, window, section, faculty-assignment and duplicate checks.
- `initAdmin()` adds one blank target row before a semester is selected, so that initial row temporarily lists all subjects. Choosing a semester re-filters it; the browser verification removed that auto-created row before measuring the available options. Server-side validation remains authoritative.
- Legacy `/feedback` routes remain for compatibility; the live student page no longer calls them.
- Existing finalized attendance rows created before this migration are treated as drafts; an Admin may choose to finalize them after review.
- At the time of the earlier browser run the live database had no published feedback cycle, so only the empty and API-failure states could be exercised. For this investigation, cycle `3` was created and published through the real Admin UI, and one authorized test submission was made through the real Student UI. The valid cycle and submission remain in the live database; misconfigured cycles `1` and `2`, all enrolments and the two legacy feedback rows were left unchanged.
- Only one live browser submission was sent. A second browser submit attempt was deliberately not sent because the UI correctly disabled the already-submitted target; duplicate prevention was observed in the refreshed form/API and is also covered by focused automated tests and the retained database uniqueness key.
- The recorded Student/aggregate browser run passed 15 of 16 checks. The sole failure was a test-script assertion expecting HTTP `200` from a submit that correctly returned HTTP `201` with `status: "submitted"`. The assertion was corrected in `verify_feedback_student.js`, but the full script was not rerun; the recorded submission, duplicate, aggregate and privacy evidence is from the actual run before that assertion-only edit.
- Browser sessions used injected signed Flask `session` cookies rather than password login because demo passwords are operator-chosen and not in the repository. Login/logout itself remains covered by the existing automated suite.
- The Werkzeug development server logged `GET /socket.io/?EIO=4&transport=websocket ... 500` (`write() before start_response`) during the runs. Socket.IO polling (`/api/realtime/events`) returned `200` and neither verified workflow depends on the WebSocket upgrade. Use the project's production ASGI/WSGI guidance for realtime WebSocket deployment; this was not changed in this fix.
- A stale process holding port `5000` can still reproduce the original feedback `404`. The new client message explicitly asks an Administrator to restart the application; deployment should ensure only the final `backend/wsgi.py` process is running.
- No browser-based accessibility, visual regression, theme-switch or narrow-viewport testing was run.
- No commit, push, review or merge was made; all changes remain in the working tree.
