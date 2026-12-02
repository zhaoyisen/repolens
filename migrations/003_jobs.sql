CREATE TABLE IF NOT EXISTS analysis_jobs (
    id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    uid CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    slug VARCHAR(180) CHARACTER SET ascii NOT NULL,
    modelId VARCHAR(128) NOT NULL,
    modelName VARCHAR(80) NOT NULL,
    modelCode VARCHAR(256) NOT NULL,
    snapshot MEDIUMBLOB,
    status VARCHAR(16) CHARACTER SET ascii NOT NULL,
    activeSlot TINYINT,
    createdAt VARCHAR(32) NOT NULL,
    startedAt VARCHAR(32),
    finishedAt VARCHAR(32),
    runId CHAR(32) CHARACTER SET ascii COLLATE ascii_bin,
    error VARCHAR(500),
    leaseToken CHAR(32) CHARACTER SET ascii,
    leaseUntil BIGINT,
    dispatched TINYINT NOT NULL DEFAULT 0,
    UNIQUE (uid, slug, activeSlot),
    INDEX jobs_queue (status, createdAt, id),
    INDEX jobs_user_status (uid, status),
    INDEX jobs_user_time (uid, createdAt, id),
    FOREIGN KEY (uid) REFERENCES users(id),
    FOREIGN KEY (runId) REFERENCES runs(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS worker_capacity (
    id INT PRIMARY KEY
) ENGINE=InnoDB;

INSERT INTO worker_capacity (id) VALUES (1) ON DUPLICATE KEY UPDATE id=1;

CREATE TABLE IF NOT EXISTS notifications (
    id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    uid CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    kind VARCHAR(32) CHARACTER SET ascii NOT NULL,
    slug VARCHAR(180) CHARACTER SET ascii NOT NULL,
    jobId CHAR(32) CHARACTER SET ascii COLLATE ascii_bin,
    runId CHAR(32) CHARACTER SET ascii COLLATE ascii_bin,
    version CHAR(40) CHARACTER SET ascii,
    fromVersion CHAR(40) CHARACTER SET ascii,
    message VARCHAR(600) NOT NULL,
    createdAt VARCHAR(32) NOT NULL,
    isRead TINYINT NOT NULL DEFAULT 0,
    eventKey CHAR(64) CHARACTER SET ascii NOT NULL,
    UNIQUE (uid, eventKey),
    INDEX notice_user_time (uid, createdAt, id),
    INDEX notice_unread (uid, isRead),
    FOREIGN KEY (uid) REFERENCES users(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS notification_revisions (
    slug VARCHAR(180) CHARACTER SET ascii PRIMARY KEY,
    version CHAR(40) CHARACTER SET ascii,
    observed DOUBLE NOT NULL
) ENGINE=InnoDB;
