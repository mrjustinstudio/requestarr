PRAGMA user_version = 0;
BEGIN TRANSACTION;
CREATE TABLE alerts (
	id INTEGER NOT NULL, 
	user_id INTEGER NOT NULL, 
	event VARCHAR(32) NOT NULL, 
	title VARCHAR(300) NOT NULL, 
	body VARCHAR(1000), 
	link VARCHAR(200), 
	poster VARCHAR(512), 
	created_at DATETIME NOT NULL, 
	read_at DATETIME, 
	PRIMARY KEY (id), 
	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);
INSERT INTO "alerts" VALUES(1,2,'request_decided','Made-up Show was approved',NULL,NULL,NULL,'2026-12-20 18:30:00.000000',NULL);
CREATE TABLE problems (
	id INTEGER NOT NULL, 
	user_id INTEGER, 
	request_id INTEGER, 
	type VARCHAR(16) NOT NULL, 
	note VARCHAR(1000), 
	status VARCHAR(16) NOT NULL, 
	answer VARCHAR(1000), 
	history TEXT, 
	kind VARCHAR(16) NOT NULL, 
	title VARCHAR(512) NOT NULL, 
	year INTEGER, 
	poster VARCHAR(512), 
	tmdb_id INTEGER, 
	tvdb_id INTEGER, 
	provider VARCHAR(32), 
	foreign_id VARCHAR(128), 
	platform VARCHAR(64), 
	platform_name VARCHAR(128), 
	at_time VARCHAR(200), 
	season INTEGER, 
	episode INTEGER, 
	fix VARCHAR(16), 
	fix_at DATETIME, 
	fix_by_id INTEGER, 
	fix_detail VARCHAR(1000), 
	fix_arr_id INTEGER, 
	fix_episodes VARCHAR(2000), 
	fix_part VARCHAR(16), 
	created_at DATETIME NOT NULL, 
	resolved_by_id INTEGER, 
	resolved_at DATETIME, 
	PRIMARY KEY (id), 
	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE SET NULL, 
	FOREIGN KEY(request_id) REFERENCES requests (id) ON DELETE SET NULL, 
	FOREIGN KEY(fix_by_id) REFERENCES users (id) ON DELETE SET NULL, 
	FOREIGN KEY(resolved_by_id) REFERENCES users (id) ON DELETE SET NULL
);
INSERT INTO "problems" VALUES(1,2,2,'audio','No sound','open',NULL,NULL,'tv','Made-up Show',NULL,NULL,NULL,202,NULL,NULL,NULL,NULL,NULL,1,3,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'2026-12-20 18:30:00.000000',NULL,NULL);
CREATE TABLE push_devices (
	id INTEGER NOT NULL, 
	user_id INTEGER NOT NULL, 
	token VARCHAR(255) NOT NULL, 
	platform VARCHAR(16), 
	session_epoch INTEGER NOT NULL, 
	created_at DATETIME NOT NULL, 
	seen_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE, 
	UNIQUE (token)
);
INSERT INTO "push_devices" VALUES(1,2,'ExponentPushToken[made-up]','ios',0,'2026-12-20 18:30:00.000000','2026-12-20 18:30:00.000000');
CREATE TABLE recent_searches (
	id INTEGER NOT NULL, 
	user_id INTEGER NOT NULL, 
	kind VARCHAR(16) NOT NULL, 
	words VARCHAR(200) NOT NULL, 
	"key" VARCHAR(400) NOT NULL, 
	platform VARCHAR(64), 
	platform_name VARCHAR(128), 
	found INTEGER NOT NULL, 
	at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_recent_search UNIQUE (user_id, kind, "key"), 
	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);
INSERT INTO "recent_searches" VALUES(1,2,'movie','made up','movie:made up',NULL,NULL,3,'2026-12-20 18:30:00.000000');
CREATE TABLE request_followers (
	id INTEGER NOT NULL, 
	request_id INTEGER NOT NULL, 
	user_id INTEGER NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_request_follower UNIQUE (request_id, user_id), 
	FOREIGN KEY(request_id) REFERENCES requests (id) ON DELETE CASCADE, 
	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);
INSERT INTO "request_followers" VALUES(1,2,1,'2026-12-20 18:30:00.000000');
CREATE TABLE requests (
	id INTEGER NOT NULL, 
	user_id INTEGER, 
	kind VARCHAR(16) NOT NULL, 
	title VARCHAR(512) NOT NULL, 
	units INTEGER NOT NULL, 
	status VARCHAR(16) NOT NULL, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	year INTEGER, 
	tmdb_id INTEGER, 
	tvdb_id INTEGER, 
	imdb_id VARCHAR(16), 
	poster VARCHAR(512), 
	seasons VARCHAR(512), 
	provider VARCHAR(32), 
	foreign_id VARCHAR(128), 
	author VARCHAR(255), 
	formats VARCHAR(64), 
	details TEXT, 
	platform VARCHAR(64), 
	platform_name VARCHAR(128), 
	batch VARCHAR(16), 
	batch_name VARCHAR(255), 
	decided_by_id INTEGER, 
	decided_at DATETIME, 
	decline_reason VARCHAR(500), 
	arr_id INTEGER, 
	sent_at DATETIME, 
	error VARCHAR(500), 
	checked_at DATETIME, 
	available_at DATETIME, 
	searches TEXT, 
	unlisted TEXT, 
	ombi_ref VARCHAR(32), 
	source VARCHAR(64), 
	link VARCHAR(512), 
	PRIMARY KEY (id), 
	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE SET NULL, 
	FOREIGN KEY(decided_by_id) REFERENCES users (id) ON DELETE SET NULL
);
INSERT INTO "requests" VALUES(1,2,'movie','Made-up Movie',1,'pending','2026-12-20 18:30:00.000000','2026-12-28 02:35:24.032459',2024,101,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "requests" VALUES(2,2,'tv','Made-up Show',2,'approved','2026-12-20 18:30:00.000000','2026-12-28 02:35:24.033039',NULL,203,202,NULL,NULL,'1,2',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,1,'2026-12-20 18:30:00.000000',NULL,7,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "requests" VALUES(3,1,'book','Made-up Book',1,'available','2026-12-20 18:30:00.000000','2026-12-28 02:35:24.033674',NULL,NULL,NULL,NULL,NULL,NULL,'hardcover','hc-1','A. Writer','ebook,audiobook',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'2026-12-20 18:30:00.000000',NULL,NULL,NULL,NULL,NULL);
INSERT INTO "requests" VALUES(4,2,'game','Made-up Game',1,'declined','2026-12-20 18:30:00.000000','2026-12-28 02:35:24.033676',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'snes','Super Nintendo',NULL,NULL,NULL,NULL,'Not this one',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
CREATE TABLE saved_lists (
	"key" VARCHAR(160) NOT NULL, 
	saved_at DATETIME NOT NULL, 
	data TEXT NOT NULL, 
	PRIMARY KEY ("key")
);
INSERT INTO "saved_lists" VALUES('tmdb:trending:movie','2026-12-20 18:30:00.000000','[]');
CREATE TABLE service_keys (
	id INTEGER NOT NULL, 
	name VARCHAR(64) NOT NULL, 
	key_hash VARCHAR(64) NOT NULL, 
	prefix VARCHAR(16) NOT NULL, 
	created_at DATETIME NOT NULL, 
	last_used_at DATETIME, 
	PRIMARY KEY (id)
);
INSERT INTO "service_keys" VALUES(1,'The Vault','0000000000000000000000000000000000000000000000000000000000000000','rqa_made','2026-12-20 18:30:00.000000',NULL);
CREATE TABLE settings (
	"key" VARCHAR(64) NOT NULL, 
	value TEXT NOT NULL, 
	PRIMARY KEY ("key")
);
INSERT INTO "settings" VALUES('limit_days','7');
INSERT INTO "settings" VALUES('radarr_url','http://radarr.invalid:7878');
CREATE TABLE users (
	id INTEGER NOT NULL, 
	username_key VARCHAR(64) NOT NULL, 
	username VARCHAR(64) NOT NULL, 
	display_name VARCHAR(128), 
	avatar VARCHAR(32), 
	password_hash VARCHAR(255) NOT NULL, 
	role VARCHAR(16) NOT NULL, 
	is_active BOOLEAN NOT NULL, 
	must_change_password BOOLEAN NOT NULL, 
	auto_approve BOOLEAN NOT NULL, 
	session_epoch INTEGER NOT NULL, 
	created_at DATETIME NOT NULL, 
	last_login_at DATETIME, 
	password_changed_at DATETIME, 
	limit_movie INTEGER, 
	limit_tv INTEGER, 
	limit_book INTEGER, 
	limit_game INTEGER, 
	limit_comic INTEGER, 
	email VARCHAR(255), 
	email_alerts BOOLEAN, 
	email_events VARCHAR(300), 
	push_events VARCHAR(300), 
	ombi_ref VARCHAR(64), 
	PRIMARY KEY (id)
);
INSERT INTO "users" VALUES(1,'boss','Boss',NULL,NULL,'pbkdf2_sha256$1000$made-up$made-up','admin',1,0,0,1827382510785397,'2026-12-20 18:30:00.000000',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,0,NULL,NULL,NULL);
INSERT INTO "users" VALUES(2,'kid','Kid','The kid',NULL,'pbkdf2_sha256$1000$x$y','user',1,0,1,4489729374898857,'2026-12-20 18:30:00.000000',NULL,NULL,5,NULL,NULL,NULL,NULL,'kid@example.invalid',1,'request_decided,request_ready',NULL,NULL);
CREATE UNIQUE INDEX ix_users_username_key ON users (username_key);
CREATE UNIQUE INDEX ix_service_keys_key_hash ON service_keys (key_hash);
CREATE INDEX ix_requests_status ON requests (status);
CREATE INDEX ix_requests_kind ON requests (kind);
CREATE INDEX ix_requests_tvdb_id ON requests (tvdb_id);
CREATE INDEX ix_requests_tmdb_id ON requests (tmdb_id);
CREATE INDEX ix_requests_created_at ON requests (created_at);
CREATE INDEX ix_requests_user_id ON requests (user_id);
CREATE INDEX ix_requests_foreign_id ON requests (foreign_id);
CREATE INDEX ix_alerts_created_at ON alerts (created_at);
CREATE INDEX ix_alerts_user_id ON alerts (user_id);
CREATE INDEX ix_push_devices_user_id ON push_devices (user_id);
CREATE INDEX ix_recent_searches_user_id ON recent_searches (user_id);
CREATE INDEX ix_request_followers_request_id ON request_followers (request_id);
CREATE INDEX ix_request_followers_user_id ON request_followers (user_id);
CREATE INDEX ix_problems_created_at ON problems (created_at);
CREATE INDEX ix_problems_status ON problems (status);
CREATE INDEX ix_problems_request_id ON problems (request_id);
CREATE INDEX ix_problems_user_id ON problems (user_id);
COMMIT;
