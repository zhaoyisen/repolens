CREATE TABLE IF NOT EXISTS totals (
    hour BIGINT NOT NULL,
    slug VARCHAR(140) CHARACTER SET ascii COLLATE ascii_general_ci NOT NULL,
    stars BIGINT NOT NULL,
    observed BIGINT NOT NULL,
    github_id BIGINT UNSIGNED,
    PRIMARY KEY (hour, slug)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS rank_state (
    singleton TINYINT NOT NULL PRIMARY KEY,
    payload LONGTEXT,
    attempt BIGINT NOT NULL
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS revisions (
    slug VARCHAR(140) CHARACTER SET ascii COLLATE ascii_general_ci NOT NULL PRIMARY KEY,
    sha CHAR(40) CHARACTER SET ascii,
    checked DOUBLE NOT NULL,
    observed DOUBLE,
    scheduled BIGINT NOT NULL DEFAULT 0,
    first_seen DOUBLE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS scheduler_state (
    singleton TINYINT NOT NULL PRIMARY KEY,
    completed_hour BIGINT NOT NULL,
    completed_at BIGINT NOT NULL
) ENGINE=InnoDB;
