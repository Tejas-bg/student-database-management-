-- Phase 7: Examination and Results support.
--
-- Additive only. No existing table is altered, dropped or recreated and no row
-- is seeded. Grading bands deliberately stay unconfigured until an
-- Administrator defines them through the Admin grading configuration UI.
-- Result computation is blocked while these tables are empty or incomplete.

CREATE TABLE IF NOT EXISTS grade_bands (
  band_id INT UNSIGNED NOT NULL AUTO_INCREMENT,
  min_percentage DECIMAL(5,2) NOT NULL,
  max_percentage DECIMAL(5,2) NOT NULL,
  grade_label VARCHAR(10) NOT NULL,
  grade_point DECIMAL(3,2) NOT NULL,
  is_pass TINYINT(1) NOT NULL DEFAULT 0,
  sort_order INT UNSIGNED NOT NULL DEFAULT 0,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (band_id),
  UNIQUE KEY uk_grade_bands_label (grade_label),
  KEY idx_grade_bands_range (min_percentage, max_percentage),
  CONSTRAINT chk_grade_bands_range CHECK (
    min_percentage >= 0 AND max_percentage <= 100 AND min_percentage <= max_percentage
  ),
  CONSTRAINT chk_grade_bands_point CHECK (grade_point >= 0 AND grade_point <= 10)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS exam_publications (
  publication_id INT UNSIGNED NOT NULL AUTO_INCREMENT,
  exam_id INT UNSIGNED NOT NULL,
  semester_id INT UNSIGNED NOT NULL,
  subject_id INT UNSIGNED NOT NULL,
  is_published TINYINT(1) NOT NULL DEFAULT 0,
  published_at DATETIME NULL,
  published_by_user_id INT UNSIGNED NULL,
  unpublished_at DATETIME NULL,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (publication_id),
  UNIQUE KEY uk_exam_publications_exam (exam_id),
  KEY idx_exam_publications_semester (semester_id),
  KEY idx_exam_publications_subject (subject_id),
  CONSTRAINT fk_ep_exam FOREIGN KEY (exam_id) REFERENCES semester_exams(exam_id)
    ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT fk_ep_semester FOREIGN KEY (semester_id) REFERENCES semesters(semester_id)
    ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT fk_ep_subject FOREIGN KEY (subject_id) REFERENCES subjects(subject_id)
    ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT fk_ep_user FOREIGN KEY (published_by_user_id) REFERENCES users(user_id)
    ON DELETE SET NULL ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
