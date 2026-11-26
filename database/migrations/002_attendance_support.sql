-- Migration 002: attendance correction history and configurable shortage rule
-- Purpose: support authorized attendance corrections and an Admin-configured
--          shortage threshold. No rule value is seeded by this migration.
-- Safety: additive only. Existing attendance rows are untouched.

CREATE TABLE IF NOT EXISTS attendance_corrections (
    correction_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    attendance_id BIGINT UNSIGNED NOT NULL,
    session_id INT UNSIGNED NOT NULL,
    enrolment_id INT UNSIGNED NOT NULL,
    previous_status ENUM('present', 'absent', 'late', 'excused') NOT NULL,
    new_status ENUM('present', 'absent', 'late', 'excused') NOT NULL,
    previous_remarks VARCHAR(255) NULL,
    new_remarks VARCHAR(255) NULL,
    reason VARCHAR(255) NOT NULL,
    corrected_by_user_id INT UNSIGNED NULL,
    corrected_at DATETIME(6) NOT NULL,
    PRIMARY KEY (correction_id),
    KEY idx_att_corr_session (session_id, corrected_at),
    KEY idx_att_corr_enrolment (enrolment_id, corrected_at),
    KEY idx_att_corr_user (corrected_by_user_id, corrected_at),
    CONSTRAINT fk_att_corr_record FOREIGN KEY (attendance_id)
        REFERENCES attendance_records(attendance_id) ON DELETE CASCADE ON UPDATE CASCADE,
    CONSTRAINT fk_att_corr_session FOREIGN KEY (session_id)
        REFERENCES attendance_sessions(session_id) ON DELETE CASCADE ON UPDATE CASCADE,
    CONSTRAINT fk_att_corr_enrolment FOREIGN KEY (enrolment_id)
        REFERENCES student_enrolments(enrolment_id) ON DELETE RESTRICT ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS attendance_policies (
    policy_id TINYINT UNSIGNED NOT NULL AUTO_INCREMENT,
    policy_key VARCHAR(40) NOT NULL,
    minimum_percentage DECIMAL(5,2) NOT NULL,
    count_late_as_present TINYINT(1) NOT NULL DEFAULT 0,
    count_excused_as_present TINYINT(1) NOT NULL DEFAULT 0,
    notes VARCHAR(255) NULL,
    updated_by_user_id INT UNSIGNED NULL,
    updated_at DATETIME(6) NOT NULL,
    PRIMARY KEY (policy_id),
    UNIQUE KEY uq_attendance_policy_key (policy_key),
    CONSTRAINT chk_attendance_policy_percentage CHECK (minimum_percentage BETWEEN 0 AND 100),
    CONSTRAINT chk_attendance_policy_flags CHECK (
        count_late_as_present IN (0, 1) AND count_excused_as_present IN (0, 1)
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
