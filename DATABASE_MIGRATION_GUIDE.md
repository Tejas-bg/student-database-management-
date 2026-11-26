# Database Migration Guide

All schema changes for the realtime upgrade are **versioned, additive and repeatable**. This guide covers the runner, applied migrations, verification and rollback policy.

## 1. Safety rules

- A verified backup must exist before any migration is applied (Phase 1: `backup/realtime_upgrade_20261118_155848/`; Phase 7: `backup/pre_phase7_20261118_220402/`; Phase 8: `backup/pre_phase8_20261118_222950/`; Phase 9: `backup/pre_phase9_20261118_225540/`).
- The runner refuses statements beginning with `DROP`, `TRUNCATE`, `RENAME`, `DELETE`, `REPLACE`, `UPDATE` or `INSERT`.
- `CREATE TABLE` must use `IF NOT EXISTS`; `ALTER TABLE` may only `ADD`; `CREATE INDEX` is allowed.
- An applied migration's checksum is stored in `schema_migrations`. Editing an applied file is rejected; create a new numbered migration instead.
- No existing row is deleted, updated or overwritten by the runner.

## 2. Runner

Location: `backend/scripts/apply_migrations.py` (consolidated there so it shares the existing `backend/scripts` package and does not shadow it).

```bash
# Validate files only; no MySQL connection.
python backend/scripts/apply_migrations.py --dry-run

# Apply to the configured database (DB_NAME in .env).
python backend/scripts/apply_migrations.py

# Apply to a different, explicitly named database (used by isolated tests).
python backend/scripts/apply_migrations.py --database gmu_att_e2e_<id>
python backend/scripts/apply_migrations.py --database gmu_notif_e2e_<id>
```

The runner creates `schema_migrations` on first use if it does not exist, then applies migrations in filename order. Each successful migration is recorded with its SHA-256, UTC timestamp and execution time. Failures roll back that migration's statements.

## 3. Applied migrations

| Migration | Purpose | SHA-256 | Status |
|---|---|---|---|
| `001_realtime_foundation.sql` | Audit log, event outbox, delivery reads | `edd1db69bd0058f34ec9b7900c241b5d5092771253a52672b4b913594d9e5bb9` | Applied |
| `002_attendance_support.sql` | Attendance corrections, configurable shortage policy | `28ecd04c7cab9915a523aed3fac34b9769946639ba13db47e78a74c79cf6eea7` | Applied |
| `003_exam_support.sql` | Admin grade bands, exam publication gating | `9400575832f3edc5bc18c30897dc06f267a7a4251b5256359c5531db9883f012` | Applied |
| `004_fee_support.sql` | Fee assignments, payment dedupe fingerprints, correction history | `4ea7acc215a619597a4b6f5a82402415864b344e61886d7345b02bf1954577be` | Applied |
| `005_notifications_support.sql` | Notification targets, delivery/read state, announcement archives | `af46a294ff8c8c569b2696684c5b4a18fa182fd736de96b937cd2d557bc43773` | Applied |

### 001 — realtime foundation
Creates:
- `audit_log` (indexes on created, actor, entity, action)
- `event_outbox` (unique `event_key`; indexes on status/created, scope, room)
- `event_outbox_reads` (composite PK on `event_id`, `user_id`)
- `schema_migrations` is created by the runner, not by the SQL file.

### 002 — attendance support
Creates:
- `attendance_corrections` with FKs to records, sessions and enrolments.
- `attendance_policies` with a unique `policy_key = 'default'` and a 0–100 percentage check.

**No policy row is seeded.** Shortage warnings remain empty until an Admin saves the rule in the Attendance page. This prevents inventing an academic rule.

### 003 — exam support
Creates:
- `grade_bands` with a unique `grade_label`, 0–100 range and 0–10 grade-point checks. **No band is seeded.**
- `exam_publications` with a unique `exam_id` and FKs to `semester_exams`, `semesters`, `subjects` and `users`. **No publication row is seeded.**

No existing table is altered. Existing `semester_exams` rows were untouched (read-only verified count = 2). Result computation is blocked until an Admin defines a complete, gap-free 0–100 scale; grades are never invented. A verified pre-migration backup exists at `backup/pre_phase7_20261118_220402/` (dump SHA-256 `6a03ac1c050ee8baa8579eb69b1fec0323587ec40bcec39bf02077cf1c1cd67a`).

### 004 — fee support
Creates:
- `fee_assignments` (unique `student_id` + `fee_structure_id`, FKs to students/structures/users, status `active`/`cancelled`).
- `fee_payment_fingerprints` (SHA-256 dedupe index, FK to `fee_payments`).
- `fee_payment_corrections` (append-only previous/new values, reason, actor, FK to `fee_payments`).

**No fee rule, assignment, payment or dedupe row is seeded.** The two original fee tables (`fee_structures`, `fee_payments`) are not altered by this migration; dedupe for legacy rows uses natural-key matching in the service. A verified pre-migration backup exists at `backup/pre_phase8_20261118_222950/` (dump SHA-256 `20960088539e8fa88b93e64668582f087990adf363ccc0f8a3ebbdec7fc9f11a`). After applying, read-only verification confirmed the original 4 structures and 3 payments are byte-for-byte unchanged (fee-state SHA-256 `29f4849aa12e48ad776bcd151645a1c74cd685e577c37dce9f06d2707fb976ab`) and all three new tables are empty.

### `005` — notifications support
Creates:
- `notification_targets` (typed audience rules with FKs to notifications and optional reference tables).
- `notification_deliveries` (unique notification/user pair; `delivered`/`read` status and timestamps).
- `announcement_archives` (unique notification row, actor, reason and timestamp).

**No audience, delivery, archive or reference row is seeded.** The existing `notifications` (3 live rows) and `notification_reads` (2 live rows) tables are reused unchanged. A verified pre-migration backup exists at `backup/pre_phase9_20261118_225540/` (dump SHA-256 `b2d04dd733324dad8aa4c04a5ce480ed83c1b36fedd097192f7a92ffa39660e9`). After applying, read-only verification confirmed the 3 notification rows (SHA-256 `0633d850b33c8603f10f84d40690cf63d97ab341e59844a973b3c60d0efe7d10`) and 2 read rows (SHA-256 `0c8cf55a14a28036722fa36af4dffd4b22b6b06e7c65fcd1298cc561365e8940`) still match the manifest exactly and all three new tables are empty.

### Phases 4, 5 and 6 — no new migration
Student Management (Phase 4), Faculty Management (Phase 5) and Course/Subject Management (Phase 6) reused the existing `users`, `students`/`faculty`/`courses`/`subjects`, `audit_log` and `event_outbox` tables. No `CREATE`, `ALTER` or `DROP` statement was added or applied for any of these phases. Phase 7 added `003_exam_support.sql`, Phase 8 added `004_fee_support.sql` and Phase 9 added `005_notifications_support.sql`; five migration files now exist in `database/migrations/`.

## 4. Verification performed

After applying:
- `information_schema.tables` confirmed the four Phase 2 tables, after Phase 7 `grade_bands`/`exam_publications`, after Phase 8 `fee_assignments`/`fee_payment_fingerprints`/`fee_payment_corrections`, and after Phase 9 `notification_targets`/`notification_deliveries`/`announcement_archives`.
- `schema_migrations` records `001`, `002`, `003`, `004` and `005` with their checksums and UTC timestamps. Final read-only check: `['001', '002', '003', '004', '005']`.
- Earlier runner output: `003_exam_support.sql` applied in 177 ms and `004_fee_support.sql` applied in 206 ms. Phase 9 runner output: `APPLIED 005_notifications_support.sql in 201 ms`.
- `python backend/scripts/apply_migrations.py --dry-run` reported all five files as valid additive statements. Migration `004` was first applied to a disposable database before being applied live; migration `005` was first applied to disposable database `gmu_notif_check_123a20f3e2`, verified and dropped before the live apply.
- Read-only verification after Phase 7: `grade_bands` rows = 0, `exam_publications` rows = 0, `semester_exams` rows = 2 unchanged. After Phase 8: all three new fee tables have 0 rows; `fee_structures` = 4 and `fee_payments` = 3 unchanged (fee-state checksum matches backup). After Phase 9 (repeated after the final test run): all three new notification tables have 0 rows; `notifications` = 3 and `notification_reads` = 2 with SHA-256 values matching the pre-Phase-9 manifest exactly.
- The isolated attendance E2E fixture recreated both migrations from scratch in a disposable database and passed four transactional tests; the Phase 4 student E2E fixture passed five tests, the Phase 5 faculty E2E fixture passed seven, the Phase 6 academics E2E fixture passed seven, the Phase 7 exams E2E fixture passed seven, the Phase 8 fees E2E fixture passed eleven and the Phase 9 notifications E2E fixture passed eleven (including route auth/role/CSRF and scoped Socket.IO checks). All isolated fixtures recreated the migrations they need from scratch.
- After each isolated run, only the uniquely generated `gmu_*_e2e_*` databases were present during the tests and all were dropped in teardown; the final check after Phase 9 reported `orphan_test_databases= []`. The full safe suite after Phase 9 is `124 passed` (30.53 s).

## 5. Rollback policy

There is no destructive down-migration. To revert:
1. Stop the application and Socket.IO workers.
2. Restore the Phase 1 dump:

```bash
mysql -u <user> -p gmu_management_system < backup/realtime_upgrade_20261118_155848/database/gmu_management_system_full.sql
```

3. Remove the code added in Phases 2–9 (or keep the code and re-apply the migrations after restoring, since the SQL is additive and repeatable). Phases 4, 5 and 6 added no migration; `001`–`005` need re-application. For a rollback limited to Phase 7, Phase 8 or Phase 9, use the matching verified pre-phase dump:

```bash
mysql -u <user> -p gmu_management_system < backup/pre_phase7_20261118_220402/database/gmu_management_system_full.sql
mysql -u <user> -p gmu_management_system < backup/pre_phase8_20261118_222950/database/gmu_management_system_full.sql
mysql -u <user> -p gmu_management_system < backup/pre_phase9_20261118_225540/database/gmu_management_system_full.sql
```

Restoring the Phase 1 dump returns the database to its exact pre-upgrade state. The Phase 7 dump returns it to the state immediately before `003_exam_support.sql`; the Phase 8 dump returns it to the state immediately before `004_fee_support.sql`, preserving the original 4 fee structures and 3 fee payments. The Phase 9 dump returns it to the state immediately before `005_notifications_support.sql`, preserving the original 3 notifications and 2 notification-read rows and removing the three Phase 9 tables.

## 6. Adding a new migration

1. Confirm a current backup.
2. Create `database/migrations/NNN_descriptive_name.sql` using only `CREATE TABLE IF NOT EXISTS`, `CREATE INDEX` or `ALTER TABLE … ADD`.
3. Run `--dry-run` and review the output.
4. Apply to an isolated test database first: `python backend/scripts/apply_migrations.py --database <isolated_db>`.
5. Apply to production only after tests pass.
6. Do not edit a migration that has already been applied; add `NNN+1` instead.

## 7. Known baseline issues (not introduced by this upgrade)

These were recorded in `REALTIME_PROJECT_AUDIT.md` and remain open:
- Password-reset token writes in `backend/app/services/auth_service.py` were not committed in the audited baseline.
- `ENABLE_PROTOTYPE` is ignored by the prototype route guard; `/health` is public; some scripts accept a root DB name.
- Tracked SQL backups contain password hashes and must be protected.
- Sidebar reload behaviour is under separate investigation.
