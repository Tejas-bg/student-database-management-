# Production Deployment Guide

This guide covers deploying the existing Flask + MySQL application with the Phase 2 realtime foundation, Phase 3 Attendance, Phase 4 Student Management, Phase 5 Faculty Management, Phase 6 Course/Subject Management, Phase 7 Examination and Results, and Phase 8 Fees and Payments. It focuses on changes introduced by the upgrade; the pre-existing application setup is unchanged.

## 1. Pre-deployment checklist

- [ ] Verify the Phase 1 backup exists and its checksum matches:

```bash
sha256sum backup/realtime_upgrade_20261118_155848/database/gmu_management_system_full.sql
# expected: c65d75278cdd302997fec3ef3a9c6cc5a5bd5ed57a4a8bbc2011f9b58b1b6fa1

# For a Phase-7-only rollback, also verify the pre-Phase-7 dump:
sha256sum backup/pre_phase7_20261118_220402/database/gmu_management_system_full.sql
# expected: 6a03ac1c050ee8baa8579eb69b1fec0323587ec40bcec39bf02077cf1c1cd67a
```

- [ ] `FLASK_SECRET_KEY` is set to a long random value in the repository-root `.env`.
- [ ] DB credentials point to the intended database; `DB_NAME = gmu_management_system`.
- [ ] Dependencies installed: `pip install -r backend/requirements.txt` (includes Flask-SocketIO 5.5.1, python-socketio 5.13.0, python-engineio 4.12.2, simple-websocket 1.1.0, wsproto 1.3.2, h11 0.16.0, bidict 0.23.1).
- [ ] Safe test suite passes (see `TESTING_REPORT.md`).
- [ ] Migrations validated with `--dry-run`.
- [ ] No tracked SQL backup containing password hashes is web-accessible.

## 2. Migrations

```bash
python backend/scripts/apply_migrations.py --dry-run
python backend/scripts/apply_migrations.py
```

Expected output: all four migrations `SKIP … already applied` if Phases 2/3/7/8 were already installed, or `APPLIED …` on a fresh database. Verify the ledger:

```sql
SELECT migration_id, name, checksum FROM schema_migrations ORDER BY migration_id;
SELECT table_name FROM information_schema.tables
WHERE table_schema = DATABASE()
  AND table_name IN ('audit_log','event_outbox','event_outbox_reads',
                     'attendance_corrections','attendance_policies',
                     'grade_bands','exam_publications',
                     'fee_assignments','fee_payment_fingerprints','fee_payment_corrections');
SELECT COUNT(*) FROM grade_bands;        -- expected 0 until an Admin configures grading
SELECT COUNT(*) FROM exam_publications;  -- expected 0 until an Admin publishes an exam
SELECT COUNT(*) FROM fee_assignments;    -- expected 0 until an Admin assigns fees
SELECT COUNT(*) FROM fee_payment_fingerprints; -- expected 0 until a payment is recorded
SELECT COUNT(*) FROM fee_payment_corrections;  -- expected 0 until verification/correction
SELECT COUNT(*) FROM fee_structures;     -- expected 4 in the current live database (preserved)
SELECT COUNT(*) FROM fee_payments;       -- expected 3 in the current live database (preserved)
```

Do not edit applied migration files; add a new numbered migration instead (see `DATABASE_MIGRATION_GUIDE.md`).

## 3. Running the application

Development / single process:

```bash
cd backend
python wsgi.py
```

`wsgi.py` calls `socketio.run(app, ...)`. For production, run behind a reverse proxy that supports WebSocket upgrade and use a production ASGI/WSGI server compatible with Flask-SocketIO.

### Multi-worker requirement

With more than one worker, outbox events emitted by one process must reach clients connected to another. Configure a Redis message queue:

```python
# example production addition (not committed to the current config)
socketio.init_app(
    app,
    message_queue="redis://localhost:6379/0",
    async_mode="gevent_uwsgi",  # or gevent/eventlet per deployment
)
```

The shared `app.realtime.socketio` instance is initialized by `init_app(app)` in the factory; configuration keys such as `SOCKETIO_ASYNC_MODE`, `SOCKETIO_CORS_ORIGINS`, `REALTIME_POLL_MS` and `REALTIME_PAGE_SIZE` can be set via `app.config`/environment. Keep `SOCKETIO_CORS_ORIGINS` empty for same-origin deployments; add explicit origins only if the client is on a different domain.

### Reverse proxy (nginx) essentials

- Proxy `/socket.io/` with `Upgrade: websocket`, `Connection: Upgrade`, and a read timeout long enough for polling fallback.
- Serve the Flask app on an internal port only.
- Enable HTTPS; session cookies are HTTP-only and SameSite (see `backend/config.py`).

## 4. Static assets

The Socket.IO client is vendored, not CDN-loaded:

```
frontend/static/vendor/socket.io.min.js   # v4.8.1, SHA-256 b0e735814f8dcfecd6cdb8a7ce95a297a7e1e5f2727a29e6f5901801d52fa0c5
frontend/static/js/realtime.js
frontend/static/css/realtime.css
frontend/static/js/attendance.js
frontend/static/js/students.js
frontend/static/js/faculty.js
frontend/static/js/academics.js
frontend/static/js/exams.js
```

All 34 role dashboards, `frontend/templates/dashboard.html`, the four `students/*.html` templates, the four `faculty/*.html` templates, the six `academics/*.html` templates and the four `exams/*.html` templates load the realtime client exactly once. The attendance client loads only on attendance pages; `students.js` loads only on student record pages; `faculty.js` loads only on faculty record pages; `academics.js` loads only on course/subject record pages; `exams.js` loads only on examination workspaces.

## 5. Security configuration

- Session cookie: HTTP-only, SameSite, short idle lifetime; rotate on login (`app/auth/security.py`).
- CSRF: every POST/PUT/PATCH/DELETE must supply `X-CSRF-Token` or the form field; client obtains it from `/csrf-token`.
- Password hashing: Werkzeug (existing behavior preserved).
- Rate limiting and account-state enforcement remain open baseline items (see audit); do not assume they are active.
- `ENABLE_PROTOTYPE` is currently ignored by the prototype route guard — restrict access at the proxy until that is fixed.
- `/health` is public; keep it behind an internal health-check path if it exposes details.

## 6. Attendance configuration

No shortage rule is seeded. An Admin must open the Attendance page and save the minimum percentage (and whether late/excused count as present) in the **Shortage rule (Admin configuration)** form. Until then:

- `policy_configured` is `false` in `/api/attendance/student/summary`.
- `/api/attendance/admin/overview` reports the rule as not configured.
- No shortage warnings are generated. This is intentional; no academic rule is invented by the system.

Faculty must have an active `faculty_subject_assignments` row to create sessions or mark attendance. Students must have a `student_enrolments` row with `status = 'enrolled'` for the subject/semester/section.

## 6a. Examination configuration and publish gating

No grade band is seeded. An Administrator must open the Examination → Grading configuration page (`/exams/grading/`) and define a complete 0–100 scale: bands must start at 0, end at 100 and be gap-free/non-overlapping at two-decimal precision. Until then:

- `/api/exams/grading` reports `configured: false` / `valid: false` with a reason; no grade has been invented.
- Marks entered by Faculty are stored honestly with `result_status = 'withheld'` and empty grade fields.
- Publishing is blocked with a clear error; grades are recomputed from the Admin scale when an exam is published. A manual `absent` mark skips grade computation.

Students see results only after an Administrator publishes an exam (`POST /api/exams/<id>/publish`); unpublishing hides them again. Socket.IO events are refresh prompts only — no mark, grade or personal data is delivered in a broadcast. Faculty may enter marks only for subjects/sections in their active `faculty_subject_assignments`.

## 7. Monitoring

- Watch `event_outbox`: rows stuck in `pending`/`failed` indicate publisher or transport problems. They remain recoverable through `/api/realtime/events`.
- `event_outbox_reads` records per-user delivery for catch-up idempotency.
- `audit_log` holds attendance creates, submissions, corrections, policy updates, student/faculty creates/updates/deletes, course/subject creates/updates/deletes and exam grading/marks/publish actions.
- Faculty updates emit `role:admin` and private `faculty:<id>` notifications; creates and deletes notify admins only. No role-wide faculty broadcast occurs.
- Course/subject changes emit `role:admin` only; no faculty/student role-wide broadcast occurs.
- Exam config/marks events target `role:admin` (and assigned `faculty:<id>` for exam create/update); publish/unpublish target `role:admin` plus only the private `student:<id>` rooms of affected students. No role-wide confidential broadcast occurs.
- The browser badge reports `live`, `reconnecting`, `offline` or `limited` connection state; users still receive data via polling when WebSockets are blocked.

## 8. Rollback

See `DATABASE_MIGRATION_GUIDE.md` section 5. In short: stop workers, restore the Phase 1 dump, then redeploy the previous code. The dump predates all realtime/attendance/exam/fee migrations; Phases 4, 5 and 6 added no schema migration, so the Phase 2, Phase 3, Phase 7 and Phase 8 SQL files (`001`–`004`) need re-application. For a rollback limited to Phase 7, restore the verified pre-Phase-7 dump at `backup/pre_phase7_20261118_220402/database/gmu_management_system_full.sql`. For a rollback limited to Phase 8, restore the verified pre-Phase-8 dump at `backup/pre_phase8_20261118_222950/database/gmu_management_system_full.sql` (dump SHA-256 `20960088539e8fa88b93e64668582f087990adf363ccc0f8a3ebbdec7fc9f11a`), which preserves the original fee records.

## 9. Known limitations

- No browser testing has been performed.
- Without Redis and a compatible async mode, multi-worker realtime delivery is not reliable; HTTP polling still works because it reads MySQL directly.
- Phases 9–12 are not implemented; this guide will be extended as those phases land. Phase 8 is implemented as a manual fee ledger with no gateway.
- No grading rule is seeded; result computation stays blocked until an Administrator defines a complete scale (see section 6a). Fees remain manual administrative recording only.
