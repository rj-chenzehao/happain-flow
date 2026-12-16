from __future__ import annotations

import hashlib
import os
import re
import secrets
from pathlib import Path
from urllib.parse import quote, urlencode

import psycopg
from filelock import FileLock
from pglast import parse_sql
from pglast.parser import ParseError
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from .contracts import ThesisError

DATABASE_NAME = re.compile(r"thesis_[0-9a-f]{32}\Z")
LEDGER = "happain_thesis_meta.migrations"


class Postgres:
    def __init__(self, credential_dir: Path) -> None:
        self.credential_dir = credential_dir

    def _parameters(self) -> dict[str, str]:
        configured = os.environ.get("HAPPAIN_THESIS_POSTGRES_DSN", "").strip()
        if not configured:
            raise ThesisError("thesis_postgres_unconfigured", 503)
        try:
            parameters = conninfo_to_dict(configured)
        except psycopg.Error as exc:
            raise ThesisError("thesis_postgres_configuration_invalid", 503) from exc
        # Keep provisioner connections explicit and local.
        if parameters.get("host") not in {"localhost", "127.0.0.1", "::1"} or "hostaddr" in parameters or "service" in parameters or not parameters.get("user"):
            raise ThesisError("thesis_postgres_configuration_invalid", 503)
        return {**parameters, "connect_timeout": "5"}

    @staticmethod
    def _version(server_version: int, expected: str) -> None:
        major, _, minor = expected.partition(".")
        if int(major) != server_version // 10000 or minor and server_version % 10000 < int(minor):
            raise ThesisError("thesis_postgres_version_mismatch")

    def preflight(self, postgres_version: str) -> None:
        try:
            with psycopg.connect(make_conninfo(**self._parameters()), autocommit=True) as connection:
                self._version(connection.info.server_version, postgres_version)
                if not connection.execute("SELECT rolsuper OR (rolcreatedb AND rolcreaterole) FROM pg_roles WHERE rolname = current_user").fetchone()[0]:
                    raise ThesisError("thesis_postgres_provisioning_denied")
        except psycopg.Error as exc:
            raise ThesisError("thesis_postgres_unavailable", 503) from exc

    def _password(self, database: str, *, create: bool = False) -> str:
        file = self.credential_dir / f"{database}.credential"
        if create and not file.exists():
            temporary = file.with_suffix(".pending")
            try:
                with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="ascii") as stream:
                    stream.write(secrets.token_urlsafe(36))
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, file)
            finally:
                temporary.unlink(missing_ok=True)
        try:
            password = file.read_text(encoding="ascii")
        except (OSError, UnicodeError) as exc:
            raise ThesisError("thesis_postgres_project_credentials_missing") from exc
        if not re.fullmatch(r"[A-Za-z0-9_-]{48}", password):
            raise ThesisError("thesis_postgres_project_credentials_invalid")
        return password

    @staticmethod
    def _validate_database(database: str) -> None:
        if not DATABASE_NAME.fullmatch(database):
            raise ThesisError("thesis_postgres_database_invalid", 422)

    def project_environment(self, database: str) -> dict[str, str]:
        self._validate_database(database)
        parameters = self._parameters()
        password = self._password(database)
        host = parameters["host"]
        if ":" in host:
            host = f"[{host}]"
        options = {key: parameters[key] for key in ("sslmode", "sslrootcert", "connect_timeout") if key in parameters}
        url = f"postgresql://{database}:{quote(password, safe='')}@{host}:{parameters.get('port', '5432')}/{database}?{urlencode(options)}"
        return {"THESIS_DATABASE_URL": url}

    def initialize(self, database: str, postgres_version: str, scripts: list[tuple[str, str]]) -> None:
        self._validate_database(database)
        validate_scripts(scripts)
        self.credential_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        with FileLock(self.credential_dir / f"{database}.lock", timeout=15):
            try:
                self._provision(database, postgres_version)
                self._migrate(database, scripts)
            except psycopg.Error as exc:
                # PostgreSQL exceptions may include SQL and seed data.
                raise ThesisError("thesis_postgres_initialization_failed") from exc

    def _provision(self, database: str, postgres_version: str) -> None:
        identifier = sql.Identifier(database)
        with psycopg.connect(make_conninfo(**self._parameters()), autocommit=True) as admin:
            self._version(admin.info.server_version, postgres_version)
            database_row = admin.execute("SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = %s", (database,)).fetchone()
            role = admin.execute(
                "SELECT rolcanlogin, rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls FROM pg_roles WHERE rolname = %s", (database,)
            ).fetchone()
            if database_row and database_row[0] != database or role and role != (True, False, False, False, False, False):
                raise ThesisError("thesis_postgres_database_conflict")
            password = self._password(database, create=not role and not database_row)
            if not role:
                admin.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} NOINHERIT NOCREATEDB NOCREATEROLE").format(identifier, sql.Literal(password)))
            else:
                # The password was durably written before CREATE ROLE. Confirm
                # an existing role belongs to this project before adopting it.
                options = {**self._parameters(), "user": database, "password": password}
                dbname = database if database_row else admin.info.dbname
                with psycopg.connect(make_conninfo(**{**options, "dbname": dbname}), autocommit=True):
                    pass
            if not database_row:
                provisioner = sql.Identifier(admin.info.user)
                if admin.info.server_version >= 160000:
                    admin.execute(sql.SQL("GRANT {} TO {} WITH SET TRUE").format(identifier, provisioner))
                else:
                    admin.execute(sql.SQL("GRANT {} TO {}").format(identifier, provisioner))
                admin.execute(sql.SQL("CREATE DATABASE {} OWNER {}").format(identifier, identifier))

    def _migrate(self, database: str, scripts: list[tuple[str, str]]) -> None:
        options = {**self._parameters(), "user": database, "password": self._password(database), "dbname": database}
        with psycopg.connect(make_conninfo(**options), autocommit=True) as connection:
            connection.execute("SET statement_timeout = '120s'")
            connection.execute("SET lock_timeout = '15s'")
            connection.execute(sql.SQL("REVOKE CONNECT, TEMPORARY ON DATABASE {} FROM PUBLIC").format(sql.Identifier(database)))
            connection.execute("CREATE SCHEMA IF NOT EXISTS happain_thesis_meta")
            connection.execute(f"CREATE TABLE IF NOT EXISTS {LEDGER} (position integer PRIMARY KEY, name text UNIQUE NOT NULL, digest text NOT NULL)")
            expected = [(index, name, hashlib.sha256(body.encode()).hexdigest()) for index, (name, body) in enumerate(scripts)]
            applied = connection.execute(f"SELECT position, name, digest FROM {LEDGER} ORDER BY position").fetchall()
            if applied != expected[: len(applied)]:
                raise ThesisError("thesis_postgres_migration_conflict")
            for index, name, digest in expected[len(applied) :]:
                with connection.transaction():
                    connection.execute(scripts[index][1], prepare=False)
                    connection.execute(f"INSERT INTO {LEDGER} VALUES (%s, %s, %s)", (index, name, digest))


def validate_scripts(scripts: list[tuple[str, str]]) -> None:
    if not scripts or len({name for name, _ in scripts}) != len(scripts):
        raise ThesisError("thesis_postgres_migration_invalid")
    for _, body in scripts:
        try:
            statements = parse_sql(body)
        except ParseError as exc:
            raise ThesisError("thesis_postgres_migration_invalid") from exc
        if not statements or any(
            type(item.stmt).__name__
            in {
                "TransactionStmt",
                "CreatedbStmt",
                "DropdbStmt",
                "AlterDatabaseStmt",
                "CreateRoleStmt",
                "AlterRoleStmt",
                "DropRoleStmt",
                "AlterSystemStmt",
            }
            for item in statements
        ):
            raise ThesisError("thesis_postgres_migration_invalid")
