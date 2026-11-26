-- Migration 001: realtime foundation
-- Purpose: add audit logging and a transactional event outbox for scoped
--          Socket.IO delivery, reconnect catch-up and HTTP fallback.
-- Safety: additive only. No existing table is altered, dropped or recreated.

CREATE TABLE IF NOT EXISTS audit_log (
    audit_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    created_at DATETIME(6) NOT NULL,
    user_id INT UNSIGNED NULL,
    actor_role VARCHAR(32) NULL,
    action VARCHAR(100) NOT NULL,
    entity_type VARCHAR(80) NOT NULL,
    entity_id VARCHAR(64) NULL,
    outcome ENUM('success', 'failure') NOT NULL DEFAULT 'success',
    details JSON NULL,
    ip_address VARCHAR(45) NULL,
    user_agent VARCHAR(255) NULL,
    PRIMARY KEY (audit_id),
    INDEX idx_audit_created (created_at),
    INDEX idx_audit_actor (user_id, created_at),
    INDEX idx_audit_entity (entity_type, entity_id, created_at),
    INDEX idx_audit_action (action, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS event_outbox (
    event_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    event_key CHAR(36) NOT NULL,
    event_type VARCHAR(100) NOT NULL,
    aggregate_type VARCHAR(80) NOT NULL,
    aggregate_id VARCHAR(64) NOT NULL,
    room VARCHAR(160) NOT NULL,
    audience_scope VARCHAR(40) NOT NULL,
    scope_key VARCHAR(160) NOT NULL,
    payload JSON NOT NULL,
    status ENUM('pending', 'published', 'failed') NOT NULL DEFAULT 'pending',
    attempts SMALLINT UNSIGNED NOT NULL DEFAULT 0,
    created_at DATETIME(6) NOT NULL,
    published_at DATETIME(6) NULL,
    last_error VARCHAR(500) NULL,
    PRIMARY KEY (event_id),
    UNIQUE KEY uq_event_key (event_key),
    INDEX idx_outbox_status_created (status, created_at),
    INDEX idx_outbox_scope (audience_scope, scope_key, event_id),
    INDEX idx_outbox_room (room, event_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS event_outbox_reads (
    event_id BIGINT UNSIGNED NOT NULL,
    user_id INT UNSIGNED NOT NULL,
    delivered_at DATETIME(6) NOT NULL,
    PRIMARY KEY (event_id, user_id),
    INDEX idx_outbox_reads_user (user_id, delivered_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
