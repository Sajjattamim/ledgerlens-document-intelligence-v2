-- Initial schema: PostgreSQL. Generated from ledgerlens.db.meta; do not edit by hand.

CREATE TABLE browser_sessions (
	token_hash VARCHAR(64) NOT NULL,
	username VARCHAR(80) NOT NULL,
	account_version VARCHAR(64) NOT NULL,
	issued_at FLOAT NOT NULL,
	last_seen FLOAT NOT NULL,
	expires_at FLOAT NOT NULL,
	PRIMARY KEY (token_hash)
);

CREATE INDEX ix_browser_sessions_expires_at ON browser_sessions (expires_at);

CREATE INDEX ix_browser_sessions_username ON browser_sessions (username);

CREATE TABLE documents (
	id VARCHAR(36) NOT NULL,
	filename VARCHAR(200) NOT NULL,
	format VARCHAR(8) NOT NULL,
	sha256 VARCHAR(64) NOT NULL,
	bytes INTEGER NOT NULL,
	created_at VARCHAR(32) NOT NULL,
	status VARCHAR(16) NOT NULL,
	stage VARCHAR(40) NOT NULL,
	pages_done INTEGER NOT NULL,
	invoice_count INTEGER NOT NULL,
	needs_review BOOLEAN NOT NULL,
	error VARCHAR(400),
	attempts INTEGER NOT NULL,
	lease_id VARCHAR(36),
	lease_until FLOAT,
	PRIMARY KEY (id),
	UNIQUE (sha256)
);

CREATE INDEX ix_docs_claim ON documents (status, lease_until, created_at);

CREATE INDEX ix_documents_needs_review ON documents (needs_review);

CREATE INDEX ix_documents_status ON documents (status);

CREATE TABLE integration_keys (
	id VARCHAR(36) NOT NULL,
	prefix VARCHAR(30) NOT NULL,
	secret_hash VARCHAR(64) NOT NULL,
	name VARCHAR(80) NOT NULL,
	scopes JSON NOT NULL,
	created_by VARCHAR(80) NOT NULL,
	created_at FLOAT NOT NULL,
	expires_at FLOAT NOT NULL,
	last_used_at FLOAT,
	revoked_at FLOAT,
	window_bucket INTEGER NOT NULL,
	window_count INTEGER NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (prefix)
);

CREATE INDEX ix_integration_keys_created_by ON integration_keys (created_by);

CREATE INDEX ix_integration_keys_expires_at ON integration_keys (expires_at);

CREATE TABLE schema_version (
	version SERIAL NOT NULL,
	PRIMARY KEY (version)
);

CREATE TABLE assistant_proposals (
	session_hash VARCHAR(64) NOT NULL,
	proposal_hash VARCHAR(64) NOT NULL,
	actor VARCHAR(80) NOT NULL,
	expires_at FLOAT NOT NULL,
	payload JSON NOT NULL,
	PRIMARY KEY (session_hash),
	FOREIGN KEY(session_hash) REFERENCES browser_sessions (token_hash) ON DELETE CASCADE,
	UNIQUE (proposal_hash)
);

CREATE INDEX ix_assistant_proposals_expires_at ON assistant_proposals (expires_at);

CREATE TABLE events (
	id SERIAL NOT NULL,
	document_id VARCHAR(36) NOT NULL,
	at VARCHAR(32) NOT NULL,
	stage VARCHAR(40) NOT NULL,
	message VARCHAR(400) NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(document_id) REFERENCES documents (id) ON DELETE CASCADE
);

CREATE INDEX ix_events_document_id ON events (document_id);

CREATE TABLE integration_key_audit (
	id SERIAL NOT NULL,
	key_id VARCHAR(36) NOT NULL,
	at FLOAT NOT NULL,
	event VARCHAR(16) NOT NULL,
	actor VARCHAR(100) NOT NULL,
	operation VARCHAR(72) NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(key_id) REFERENCES integration_keys (id)
);

CREATE INDEX ix_integration_key_audit_at ON integration_key_audit (at);

CREATE INDEX ix_integration_key_audit_key_id ON integration_key_audit (key_id);

CREATE TABLE invoices (
	id VARCHAR(36) NOT NULL,
	document_id VARCHAR(36) NOT NULL,
	original_fields JSON NOT NULL,
	fields JSON NOT NULL,
	line_items JSON NOT NULL,
	evidence JSON NOT NULL,
	issues JSON NOT NULL,
	method VARCHAR(120) NOT NULL,
	first_page INTEGER NOT NULL,
	last_page INTEGER NOT NULL,
	version INTEGER NOT NULL,
	identity VARCHAR(64),
	PRIMARY KEY (id),
	FOREIGN KEY(document_id) REFERENCES documents (id) ON DELETE CASCADE
);

CREATE INDEX ix_invoices_document_id ON invoices (document_id);

CREATE INDEX ix_invoices_identity ON invoices (identity);

CREATE TABLE pages (
	id VARCHAR(36) NOT NULL,
	document_id VARCHAR(36) NOT NULL,
	number INTEGER NOT NULL,
	label VARCHAR(300) NOT NULL,
	method VARCHAR(32) NOT NULL,
	text TEXT NOT NULL,
	details JSON NOT NULL,
	embedding JSON,
	PRIMARY KEY (id),
	UNIQUE (document_id, number),
	FOREIGN KEY(document_id) REFERENCES documents (id) ON DELETE CASCADE
);

CREATE INDEX ix_pages_document_id ON pages (document_id);

CREATE TABLE processing_runs (
	id VARCHAR(36) NOT NULL,
	document_id VARCHAR(36) NOT NULL,
	kind VARCHAR(12) NOT NULL,
	status VARCHAR(16) NOT NULL,
	stage VARCHAR(32) NOT NULL,
	actor VARCHAR(100) NOT NULL,
	reason VARCHAR(400) NOT NULL,
	request_key VARCHAR(36),
	created_at VARCHAR(32) NOT NULL,
	started_at VARCHAR(32),
	stage_at VARCHAR(32),
	finished_at VARCHAR(32),
	attempts INTEGER NOT NULL,
	lease_id VARCHAR(36),
	lease_until FLOAT,
	pages_done INTEGER NOT NULL,
	invoice_count INTEGER,
	unmatched_current INTEGER,
	error VARCHAR(400),
	PRIMARY KEY (id),
	UNIQUE (document_id, actor, request_key),
	FOREIGN KEY(document_id) REFERENCES documents (id) ON DELETE CASCADE
);

CREATE INDEX ix_processing_run_claim ON processing_runs (kind, status, created_at);

CREATE INDEX ix_processing_run_history ON processing_runs (document_id, created_at, id);

CREATE INDEX ix_processing_runs_document_id ON processing_runs (document_id);

CREATE UNIQUE INDEX uq_processing_run_active ON processing_runs (document_id) WHERE status IN ('queued', 'processing');

CREATE TABLE integration_feed (
	id SERIAL NOT NULL,
	event_id INTEGER NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (event_id),
	FOREIGN KEY(event_id) REFERENCES events (id) ON DELETE CASCADE
);

CREATE TABLE processing_candidates (
	run_id VARCHAR(36) NOT NULL,
	number INTEGER NOT NULL,
	entry JSON NOT NULL,
	PRIMARY KEY (run_id, number),
	FOREIGN KEY(run_id) REFERENCES processing_runs (id) ON DELETE CASCADE
);

CREATE TABLE reconciliations (
	id VARCHAR(36) NOT NULL,
	left_id VARCHAR(36) NOT NULL,
	right_id VARCHAR(36) NOT NULL,
	left_version INTEGER NOT NULL,
	right_version INTEGER NOT NULL,
	at VARCHAR(32) NOT NULL,
	actor VARCHAR(100) NOT NULL,
	result JSON NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(left_id) REFERENCES invoices (id),
	FOREIGN KEY(right_id) REFERENCES invoices (id)
);

CREATE TABLE revisions (
	id SERIAL NOT NULL,
	invoice_id VARCHAR(36) NOT NULL,
	at VARCHAR(32) NOT NULL,
	actor VARCHAR(100) NOT NULL,
	reason VARCHAR(400) NOT NULL,
	before JSON NOT NULL,
	after JSON NOT NULL,
	version INTEGER NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(invoice_id) REFERENCES invoices (id)
);

CREATE INDEX ix_revisions_invoice_id ON revisions (invoice_id);
