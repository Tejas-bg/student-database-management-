-- Phase 10: reliable Attendance and Student Feedback workflows.
--
-- Additive only. Existing students, faculty, enrolments, attendance sessions,
-- attendance records and feedback rows are never updated or deleted. Attendance
-- sessions gain a lifecycle status; feedback cycles/questions/responses are new
-- tables that reuse the existing feedback header table as the submission record.

ALTER TABLE attendance_sessions
  ADD COLUMN status ENUM('draft', 'finalized') NOT NULL DEFAULT 'draft' AFTER session_type,
  ADD COLUMN submitted_by_user_id INT UNSIGNED NULL AFTER created_by_user_id,
  ADD COLUMN submitted_at DATETIME NULL AFTER submitted_by_user_id,
  ADD KEY idx_attendance_session_status (status, session_date),
  ADD CONSTRAINT fk_attendance_session_submitter FOREIGN KEY (submitted_by_user_id)
    REFERENCES users(user_id) ON DELETE SET NULL ON UPDATE CASCADE;

CREATE TABLE IF NOT EXISTS attendance_correction_requests (
  request_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  attendance_id BIGINT UNSIGNED NOT NULL,
  session_id INT UNSIGNED NOT NULL,
  enrolment_id INT UNSIGNED NOT NULL,
  requested_by_user_id INT UNSIGNED NOT NULL,
  requested_status ENUM('present', 'absent', 'late', 'excused') NOT NULL,
  reason VARCHAR(255) NOT NULL,
  status ENUM('pending', 'approved', 'rejected') NOT NULL DEFAULT 'pending',
  decided_by_user_id INT UNSIGNED NULL,
  decision_note VARCHAR(255) NULL,
  created_at DATETIME(6) NOT NULL,
  decided_at DATETIME(6) NULL,
  PRIMARY KEY (request_id),
  KEY idx_acr_status_time (status, created_at),
  KEY idx_acr_session (session_id, status),
  KEY idx_acr_record (attendance_id, status),
  CONSTRAINT fk_acr_record FOREIGN KEY (attendance_id)
    REFERENCES attendance_records(attendance_id) ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_acr_session FOREIGN KEY (session_id)
    REFERENCES attendance_sessions(session_id) ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_acr_enrolment FOREIGN KEY (enrolment_id)
    REFERENCES student_enrolments(enrolment_id) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT fk_acr_requester FOREIGN KEY (requested_by_user_id)
    REFERENCES users(user_id) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT fk_acr_decider FOREIGN KEY (decided_by_user_id)
    REFERENCES users(user_id) ON DELETE SET NULL ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS feedback_cycles (
  cycle_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  title VARCHAR(150) NOT NULL,
  description TEXT NULL,
  semester_id INT UNSIGNED NOT NULL,
  academic_period VARCHAR(80) NULL,
  opens_at DATETIME NOT NULL,
  closes_at DATETIME NOT NULL,
  anonymity_mode ENUM('anonymous', 'identified') NOT NULL DEFAULT 'anonymous',
  comments_visible_to_faculty TINYINT(1) NOT NULL DEFAULT 0,
  status ENUM('draft', 'published', 'closed') NOT NULL DEFAULT 'draft',
  created_by_user_id INT UNSIGNED NOT NULL,
  published_by_user_id INT UNSIGNED NULL,
  closed_by_user_id INT UNSIGNED NULL,
  created_at DATETIME(6) NOT NULL,
  published_at DATETIME(6) NULL,
  closed_at DATETIME(6) NULL,
  PRIMARY KEY (cycle_id),
  KEY idx_feedback_cycle_status (status, closes_at),
  KEY idx_feedback_cycle_semester (semester_id),
  CONSTRAINT chk_feedback_cycle_window CHECK (closes_at > opens_at),
  CONSTRAINT chk_feedback_cycle_comments CHECK (comments_visible_to_faculty IN (0, 1)),
  CONSTRAINT fk_fcycle_semester FOREIGN KEY (semester_id)
    REFERENCES semesters(semester_id) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT fk_fcycle_creator FOREIGN KEY (created_by_user_id)
    REFERENCES users(user_id) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT fk_fcycle_publisher FOREIGN KEY (published_by_user_id)
    REFERENCES users(user_id) ON DELETE SET NULL ON UPDATE CASCADE,
  CONSTRAINT fk_fcycle_closer FOREIGN KEY (closed_by_user_id)
    REFERENCES users(user_id) ON DELETE SET NULL ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS feedback_cycle_targets (
  target_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  cycle_id BIGINT UNSIGNED NOT NULL,
  subject_id INT UNSIGNED NOT NULL,
  faculty_id INT UNSIGNED NULL,
  section VARCHAR(10) NULL,
  created_at DATETIME(6) NOT NULL,
  PRIMARY KEY (target_id),
  KEY idx_fcycle_target_cycle (cycle_id),
  KEY idx_fcycle_target_subject (subject_id, faculty_id),
  CONSTRAINT fk_fct_cycle FOREIGN KEY (cycle_id)
    REFERENCES feedback_cycles(cycle_id) ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_fct_subject FOREIGN KEY (subject_id)
    REFERENCES subjects(subject_id) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT fk_fct_faculty FOREIGN KEY (faculty_id)
    REFERENCES faculty(faculty_id) ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS feedback_cycle_questions (
  question_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  cycle_id BIGINT UNSIGNED NOT NULL,
  question_text VARCHAR(300) NOT NULL,
  sort_order SMALLINT UNSIGNED NOT NULL DEFAULT 0,
  is_required TINYINT(1) NOT NULL DEFAULT 1,
  created_at DATETIME(6) NOT NULL,
  PRIMARY KEY (question_id),
  KEY idx_fcq_cycle (cycle_id, sort_order),
  CONSTRAINT chk_fcq_required CHECK (is_required IN (0, 1)),
  CONSTRAINT fk_fcq_cycle FOREIGN KEY (cycle_id)
    REFERENCES feedback_cycles(cycle_id) ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

ALTER TABLE feedback
  ADD COLUMN cycle_id BIGINT UNSIGNED NULL AFTER feedback_id,
  ADD KEY idx_feedback_cycle (cycle_id),
  ADD CONSTRAINT fk_feedback_cycle FOREIGN KEY (cycle_id)
    REFERENCES feedback_cycles(cycle_id) ON DELETE RESTRICT ON UPDATE CASCADE;

CREATE TABLE IF NOT EXISTS feedback_responses (
  response_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  feedback_id BIGINT UNSIGNED NOT NULL,
  question_id BIGINT UNSIGNED NOT NULL,
  rating TINYINT UNSIGNED NOT NULL,
  created_at DATETIME(6) NOT NULL,
  PRIMARY KEY (response_id),
  UNIQUE KEY uk_feedback_response (feedback_id, question_id),
  KEY idx_fresponse_question (question_id),
  CONSTRAINT chk_fresponse_rating CHECK (rating BETWEEN 1 AND 5),
  CONSTRAINT fk_fresponse_feedback FOREIGN KEY (feedback_id)
    REFERENCES feedback(feedback_id) ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_fresponse_question FOREIGN KEY (question_id)
    REFERENCES feedback_cycle_questions(question_id) ON DELETE RESTRICT ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
