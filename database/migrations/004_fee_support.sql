-- Phase 8: Fees and Payments support.
--
-- Additive only. No existing table is altered and no row is inserted, updated
-- or deleted by this migration. Reference data and academic rules are never
-- seeded; only an Administrator may create fee structures or assignments.

CREATE TABLE IF NOT EXISTS fee_assignments (
  assignment_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  student_id INT UNSIGNED NOT NULL,
  fee_structure_id INT UNSIGNED NOT NULL,
  assigned_by_user_id INT UNSIGNED NULL,
  assignment_rule ENUM('admin_bulk', 'admin_manual', 'legacy_payment') NOT NULL DEFAULT 'admin_manual',
  status ENUM('active', 'cancelled') NOT NULL DEFAULT 'active',
  assigned_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (assignment_id),
  UNIQUE KEY uk_fee_assignment (student_id, fee_structure_id),
  KEY idx_fee_assign_structure (fee_structure_id),
  KEY idx_fee_assign_status (status),
  CONSTRAINT fk_fee_assign_student FOREIGN KEY (student_id) REFERENCES students(student_id)
    ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT fk_fee_assign_structure FOREIGN KEY (fee_structure_id) REFERENCES fee_structures(fee_structure_id)
    ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT fk_fee_assign_user FOREIGN KEY (assigned_by_user_id) REFERENCES users(user_id)
    ON DELETE SET NULL ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS fee_payment_fingerprints (
  fingerprint CHAR(64) NOT NULL,
  payment_id BIGINT UNSIGNED NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (fingerprint),
  KEY idx_fee_fp_payment (payment_id),
  CONSTRAINT fk_fee_fp_payment FOREIGN KEY (payment_id) REFERENCES fee_payments(payment_id)
    ON DELETE RESTRICT ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS fee_payment_corrections (
  correction_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  payment_id BIGINT UNSIGNED NOT NULL,
  corrected_by_user_id INT UNSIGNED NULL,
  correction_type ENUM('status_change', 'amount_change', 'details_change', 'void') NOT NULL,
  previous_values TEXT NOT NULL,
  new_values TEXT NOT NULL,
  reason VARCHAR(255) NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (correction_id),
  KEY idx_fee_corr_payment (payment_id, correction_id),
  CONSTRAINT fk_fee_corr_payment FOREIGN KEY (payment_id) REFERENCES fee_payments(payment_id)
    ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT fk_fee_corr_user FOREIGN KEY (corrected_by_user_id) REFERENCES users(user_id)
    ON DELETE SET NULL ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
