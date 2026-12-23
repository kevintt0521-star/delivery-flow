CREATE TABLE IF NOT EXISTS runs (
 change_id VARCHAR(64) PRIMARY KEY, route VARCHAR(20), spec_required BOOLEAN,
 current_stage VARCHAR(20), state VARCHAR(32), current_revision INT, run_version BIGINT,
 owner_host VARCHAR(255), payload JSON, created_at DATETIME(6) DEFAULT CURRENT_TIMESTAMP(6)
);
CREATE TABLE IF NOT EXISTS stage_runs (
 change_id VARCHAR(64), stage VARCHAR(20), revision INT, input_ref JSON, input_digest CHAR(64),
 state VARCHAR(32), gate_ref VARCHAR(64), evidence_ref JSON, approved_by VARCHAR(128), approved_at DATETIME(6),
 created_at DATETIME(6) DEFAULT CURRENT_TIMESTAMP(6),PRIMARY KEY(change_id,stage,revision)
);
CREATE TABLE IF NOT EXISTS transitions (
 change_id VARCHAR(64), from_stage VARCHAR(20), revision INT, to_stage VARCHAR(20),
 gate_ref VARCHAR(64), result JSON, created_at DATETIME(6) DEFAULT CURRENT_TIMESTAMP(6),
 PRIMARY KEY(change_id,from_stage,revision)
);
CREATE TABLE IF NOT EXISTS repo_scopes (
 change_id VARCHAR(64),scope_revision INT,repo_id VARCHAR(64),access_mode VARCHAR(16),base_commit CHAR(40),details JSON,
 PRIMARY KEY(change_id,scope_revision,repo_id)
);
CREATE TABLE IF NOT EXISTS dispatch_choices (
 change_id VARCHAR(64),plan_revision INT,repo_id VARCHAR(64),work_item_id VARCHAR(64),node_id VARCHAR(64),attempt INT,
 model VARCHAR(64),selected_by VARCHAR(128),created_at DATETIME(6) DEFAULT CURRENT_TIMESTAMP(6),state VARCHAR(32),dispatch_id CHAR(32),
 PRIMARY KEY(change_id,plan_revision,repo_id,work_item_id,node_id,attempt)
);
CREATE TABLE IF NOT EXISTS dispatch_requests (
 change_id VARCHAR(64),request_id VARCHAR(64),request_digest CHAR(64),plan_revision INT,PRIMARY KEY(change_id,request_id)
);
CREATE TABLE IF NOT EXISTS jobs (
 dispatch_id CHAR(32) PRIMARY KEY,change_id VARCHAR(64),request_id VARCHAR(64),plan_revision INT,repo_id VARCHAR(64),
 work_item_id VARCHAR(64),node_id VARCHAR(64),attempt INT,policy_version CHAR(64),default_model VARCHAR(128),
 requested_model VARCHAR(255),reported_model VARCHAR(255),alias VARCHAR(64),source VARCHAR(24),operator_name VARCHAR(128),
 thread_id VARCHAR(128),input_digest CHAR(64),start_commit CHAR(40),end_commit CHAR(40),pgid INT,start_marker VARCHAR(128),
 state VARCHAR(32),log_ref TEXT,inputs JSON,created_at DATETIME(6) DEFAULT CURRENT_TIMESTAMP(6),finished_at DATETIME(6),
 UNIQUE(change_id,plan_revision,repo_id,work_item_id,node_id,attempt)
);
CREATE TABLE IF NOT EXISTS gate_reviews (
 review_id CHAR(32) PRIMARY KEY,change_id VARCHAR(64),stage VARCHAR(20),scope VARCHAR(128),revision INT,input_digest CHAR(64),
 rules_version CHAR(64),model VARCHAR(255),thread_id VARCHAR(128) UNIQUE,verdict VARCHAR(16),receipt_ref TEXT,
 created_at DATETIME(6) DEFAULT CURRENT_TIMESTAMP(6),finished_at DATETIME(6)
);
CREATE TABLE IF NOT EXISTS candidates (
 candidate_id CHAR(32) PRIMARY KEY,change_id VARCHAR(64),revision INT,commits JSON,artifacts JSON,environment TEXT,integration JSON,qa JSON,state VARCHAR(32),
 created_at DATETIME(6) DEFAULT CURRENT_TIMESTAMP(6),qa_at DATETIME(6)
);
CREATE TABLE IF NOT EXISTS rollouts (
 operation_id VARCHAR(255) PRIMARY KEY,change_id VARCHAR(64),candidate_id CHAR(32),revision INT,repo_id VARCHAR(64),environment VARCHAR(64),
 action VARCHAR(16),provider_run_id VARCHAR(255),expected TEXT,actual TEXT,state VARCHAR(32),receipt JSON
);
CREATE TABLE IF NOT EXISTS resource_leases (
 resource_key VARCHAR(255) PRIMARY KEY,owner VARCHAR(64),lease_until DATETIME(6),fencing_token BIGINT
);
