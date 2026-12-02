CREATE TABLE IF NOT EXISTS users (
  id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
  name VARCHAR(32) NOT NULL,
  name_key VARCHAR(96) NOT NULL UNIQUE,
  email VARCHAR(254) UNIQUE,
  password BINARY(32),
  salt BINARY(16),
  openid VARCHAR(256) UNIQUE,
  default_model VARCHAR(32) CHARACTER SET ascii NOT NULL DEFAULT ''
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE IF NOT EXISTS account_aliases (
  alias VARCHAR(254) PRIMARY KEY,
  uid CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  FOREIGN KEY (uid) REFERENCES users(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE IF NOT EXISTS sessions (
  digest BINARY(32) PRIMARY KEY,
  uid CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  expires BIGINT NOT NULL,
  INDEX ix_sessions_expiry (expires),
  FOREIGN KEY (uid) REFERENCES users(id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS oauth (
  digest BINARY(32) PRIMARY KEY,
  uid CHAR(32) CHARACTER SET ascii COLLATE ascii_bin,
  expires BIGINT NOT NULL,
  INDEX ix_oauth_expiry (expires),
  FOREIGN KEY (uid) REFERENCES users(id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS models (
  id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
  uid CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  name VARCHAR(80) NOT NULL,
  model VARCHAR(256) NOT NULL,
  endpoint VARCHAR(2048) NOT NULL,
  provider VARCHAR(80) NOT NULL,
  credential MEDIUMBLOB,
  seq BIGINT UNSIGNED AUTO_INCREMENT UNIQUE,
  INDEX ix_models_uid_seq (uid, seq),
  FOREIGN KEY (uid) REFERENCES users(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS favorites (
  uid CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  slug VARCHAR(180) CHARACTER SET ascii COLLATE ascii_general_ci NOT NULL,
  version VARCHAR(256) NOT NULL,
  at VARCHAR(40) CHARACTER SET ascii NOT NULL,
  PRIMARY KEY (uid, slug),
  INDEX ix_favorites_uid_at (uid, at),
  FOREIGN KEY (uid) REFERENCES users(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS runs (
  id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
  uid CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  slug VARCHAR(180) CHARACTER SET ascii COLLATE ascii_general_ci NOT NULL,
  modelId VARCHAR(128) NOT NULL,
  modelName VARCHAR(80) NOT NULL,
  modelCode VARCHAR(256) NOT NULL,
  version VARCHAR(256) NOT NULL,
  at VARCHAR(40) CHARACTER SET ascii NOT NULL,
  body LONGTEXT NOT NULL,
  sources LONGTEXT NOT NULL,
  seq BIGINT UNSIGNED AUTO_INCREMENT UNIQUE,
  INDEX ix_runs_uid_seq (uid, seq),
  INDEX ix_runs_uid_slug_seq (uid, slug, seq),
  FOREIGN KEY (uid) REFERENCES users(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
