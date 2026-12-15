-- Reference DDL; managed by python -m app.migrate. Do not apply separately.
BEGIN;
CREATE TABLE evening_drafts (
	id VARCHAR(36) NOT NULL, 
	shift_id VARCHAR(36) NOT NULL, 
	idem VARCHAR(100) NOT NULL, 
	payload JSON NOT NULL, 
	created BIGINT NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (shift_id, idem), 
	FOREIGN KEY(shift_id) REFERENCES shifts (id)
);
COMMIT;
