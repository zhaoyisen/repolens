"""MySQL 8 connection settings and versioned migrations for RepoLens."""

import argparse
import hashlib
import os
import re
from contextlib import closing
from pathlib import Path
from urllib.parse import unquote, urlsplit


MIGRATIONS = Path(__file__).resolve().parent / "migrations"


def mysql_enabled():
    if os.environ.get("REPOLENS_MYSQL_URL"):
        return True
    if os.environ.get("REPOLENS_ENV", "").strip().lower() == "production":
        raise RuntimeError("Production requires REPOLENS_MYSQL_URL")
    return False


def _mysql_options(url):
    parts = urlsplit(url)
    database_name = unquote(parts.path.lstrip("/"))
    if (parts.scheme not in ("mysql", "mysql+pymysql") or not parts.hostname or
            not parts.username or not database_name or "/" in database_name or parts.query or parts.fragment):
        raise ValueError("Invalid REPOLENS_MYSQL_URL, expected mysql://user:password@host:3306/database")
    return dict(host=parts.hostname, port=parts.port or 3306, user=unquote(parts.username),
                password=unquote(parts.password or ""), database=database_name, charset="utf8mb4")


def mysql_connection():
    import pymysql
    from pymysql.constants import CLIENT

    options = _mysql_options(os.environ.get("REPOLENS_MYSQL_URL", ""))
    return pymysql.connect(**options, cursorclass=pymysql.cursors.DictCursor, autocommit=False,
                           client_flag=CLIENT.FOUND_ROWS, connect_timeout=5,
                           read_timeout=30, write_timeout=30)


class Session:
    """Use positional parameters in service queries on either DB-API driver."""

    def __init__(self, connection, mysql=False):
        self.connection = connection
        self.mysql = mysql

    def execute(self, sql, params=()):
        if self.mysql:
            cursor = self.connection.cursor()
            cursor.execute(sql.replace("?", "%s"), params)
            return cursor
        return self.connection.execute(sql, params)


def _migration_files():
    paths = sorted(MIGRATIONS.glob("*.sql"))
    versions = [p.name.partition("_")[0] for p in paths]
    if not paths or any(not re.fullmatch(r"\d{3}", v) for v in versions) or len(set(versions)) != len(paths):
        raise RuntimeError("Missing or duplicate numbered migration files")
    return paths


def _checksum(path):
    return hashlib.sha256(path.read_text(encoding="utf-8").encode("utf-8")).hexdigest()


def require_migrations():
    with closing(mysql_connection()) as conn, conn.cursor() as cursor:
        cursor.execute("SELECT filename, checksum FROM schema_migrations")
        applied = {r["filename"]: r["checksum"] for r in cursor.fetchall()}
        if any(applied.get(path.name) != _checksum(path) for path in _migration_files()):
            raise RuntimeError("Pending or changed database migration. Run python -m database migrate")


def migrate():
    if not mysql_enabled():
        raise RuntimeError("Set REPOLENS_MYSQL_URL before applying MySQL migrations")
    with closing(mysql_connection()) as conn, conn.cursor() as cursor:
        cursor.execute("SELECT GET_LOCK(CONCAT('repolens:',LEFT(SHA2(DATABASE(),256),48)),20) AS acquired")
        if cursor.fetchone()["acquired"] != 1:
            raise RuntimeError("Timed out waiting for a migration lock")
        # DDL implicitly commits in MySQL. Each migration statement must be restartable.
        cursor.execute("""CREATE TABLE IF NOT EXISTS schema_migrations (
            filename VARCHAR(160) CHARACTER SET ascii PRIMARY KEY,
            checksum CHAR(64) CHARACTER SET ascii NOT NULL,
            applied_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP) ENGINE=InnoDB""")
        cursor.execute("SELECT filename, checksum FROM schema_migrations")
        applied = {r["filename"]: r["checksum"] for r in cursor.fetchall()}
        for path in _migration_files():
            checksum = _checksum(path)
            if path.name in applied:
                if applied[path.name] != checksum:
                    raise RuntimeError(f"Changed applied migration: {path.name}")
                continue
            sql = path.read_text(encoding="utf-8")
            for statement in re.split(r";[ \t]*(?:\n|$)", sql):
                if statement.strip():
                    cursor.execute(statement)
            cursor.execute("INSERT INTO schema_migrations(filename, checksum) VALUES (%s,%s)", (path.name, checksum))
            conn.commit()
            print(f"Applied {path.name}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["migrate"])
    parser.parse_args()
    migrate()
