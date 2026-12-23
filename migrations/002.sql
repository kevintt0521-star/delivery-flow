CREATE TABLE IF NOT EXISTS events (
 event_id BIGINT AUTO_INCREMENT PRIMARY KEY,
 change_id VARCHAR(64) NOT NULL,
 action VARCHAR(32) NOT NULL,
 stage VARCHAR(20),
 revision INT,
 state VARCHAR(32),
 result VARCHAR(32),
 actor VARCHAR(128),
 detail JSON,
 created_at DATETIME(6) DEFAULT CURRENT_TIMESTAMP(6),
 INDEX idx_events_change (change_id, event_id)
);

CREATE TABLE IF NOT EXISTS stage_attempts (
 attempt_id BIGINT AUTO_INCREMENT PRIMARY KEY,
 change_id VARCHAR(64) NOT NULL,
 stage VARCHAR(20) NOT NULL,
 revision INT NOT NULL,
 attempt INT NOT NULL,
 record VARCHAR(32),
 input_ref JSON,
 input_digest CHAR(64),
 gate_ref VARCHAR(64),
 evidence_ref JSON,
 approved_by VARCHAR(128),
 approved_at DATETIME(6),
 created_at DATETIME(6) DEFAULT CURRENT_TIMESTAMP(6),
 INDEX idx_attempts_change (change_id, attempt_id),
 INDEX idx_attempts_stage (change_id, stage, revision)
);
