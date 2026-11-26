-- Phase 9: Notifications and Announcements support.
--
-- Additive only. The existing notifications and notification_reads tables are
-- reused unchanged. No existing table is altered, dropped or recreated, and no
-- reference data or announcement is seeded by this migration.

CREATE TABLE IF NOT EXISTS notification_targets (
  target_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  notification_id BIGINT UNSIGNED NOT NULL,
  target_type ENUM('all_students', 'department', 'semester', 'section', 'subject', 'role', 'user') NOT NULL,
  target_role ENUM('student', 'faculty', 'admin', 'all') NULL,
  department_id INT UNSIGNED NULL,
  course_id INT UNSIGNED NULL,
  semester_id INT UNSIGNED NULL,
  section VARCHAR(10) NULL,
  subject_id INT UNSIGNED NULL,
  target_user_id INT UNSIGNED NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (target_id),
  KEY idx_notif_target_notification (notification_id),
  KEY idx_notif_target_lookup (target_type, department_id, semester_id, section),
  CONSTRAINT fk_nt_notification FOREIGN KEY (notification_id) REFERENCES notifications(notification_id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_nt_department FOREIGN KEY (department_id) REFERENCES departments(department_id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_nt_course FOREIGN KEY (course_id) REFERENCES courses(course_id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_nt_semester FOREIGN KEY (semester_id) REFERENCES semesters(semester_id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_nt_subject FOREIGN KEY (subject_id) REFERENCES subjects(subject_id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_nt_user FOREIGN KEY (target_user_id) REFERENCES users(user_id)
    ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS notification_deliveries (
  delivery_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  notification_id BIGINT UNSIGNED NOT NULL,
  user_id INT UNSIGNED NOT NULL,
  status ENUM('delivered', 'read') NOT NULL DEFAULT 'delivered',
  delivered_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  read_at DATETIME NULL,
  PRIMARY KEY (delivery_id),
  UNIQUE KEY uk_notification_delivery (notification_id, user_id),
  KEY idx_notif_delivery_inbox (user_id, status, notification_id),
  CONSTRAINT fk_nd_notification FOREIGN KEY (notification_id) REFERENCES notifications(notification_id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_nd_user FOREIGN KEY (user_id) REFERENCES users(user_id)
    ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS announcement_archives (
  archive_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  notification_id BIGINT UNSIGNED NOT NULL,
  archived_by_user_id INT UNSIGNED NULL,
  reason VARCHAR(255) NULL,
  archived_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (archive_id),
  UNIQUE KEY uk_announcement_archive (notification_id),
  KEY idx_announcement_archive_time (archived_at),
  CONSTRAINT fk_aa_notification FOREIGN KEY (notification_id) REFERENCES notifications(notification_id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_aa_user FOREIGN KEY (archived_by_user_id) REFERENCES users(user_id)
    ON DELETE SET NULL ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
