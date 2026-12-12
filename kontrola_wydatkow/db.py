"""Polaczenie z SQL Serverem, zakladanie bazy i wersjonowane migracje.

Migracje dzialaja tak samo jak w P123: pliki ``database/migrations`` o nazwie
``YYYYMMDD_NNN_opis.sql`` sa wykonywane raz, w kolejnosci nazw, w jednej
transakcji i pod blokada ``sp_getapplock``. Checksum SHA-256 kazdego pliku jest
zapisywany w ``dbo.schema_migrations``; zmiana zatwierdzonego pliku przerywa
uruchomienie.
"""

from __future__ import annotations

import getpass
import re
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from .settings import DatabaseSettings

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "database" / "migrations"
MIGRATION_FILENAME = re.compile(r"^(?P<id>\d{8}_\d{3})_[a-z0-9][a-z0-9_-]*\.sql$", re.I)
GO_SEPARATOR = re.compile(r"(?im)^[ \t]*GO[ \t]*(?:--[^\r\n]*)?\r?$")


class MigrationError(RuntimeError):
    """Niepoprawny lub niebezpieczny stan migracji."""


@dataclass(frozen=True)
class Migration:
    migration_id: str
    filename: str
    sql: str
    checksum: str


def create_db_engine(settings: DatabaseSettings | None = None) -> Engine:
    settings = settings or DatabaseSettings.from_env()
    return sa.create_engine(
        settings.sqlalchemy_url(),
        fast_executemany=True,
        pool_pre_ping=True,
    )


def ensure_database(settings: DatabaseSettings) -> bool:
    """Zaklada baze, jesli jeszcze nie istnieje. Zwraca True, gdy ja utworzono."""
    if settings.url_override:
        return False
    if not re.fullmatch(r"[A-Za-z0-9_]+", settings.database):
        raise ValueError("Nazwa bazy moze zawierac tylko litery, cyfry i _")
    master = sa.create_engine(
        settings.sqlalchemy_url(database="master"), isolation_level="AUTOCOMMIT"
    )
    try:
        with master.connect() as conn:
            exists = conn.execute(
                sa.text("SELECT DB_ID(:name)"), {"name": settings.database}
            ).scalar()
            if exists is None:
                conn.execute(sa.text(f"CREATE DATABASE [{settings.database}]"))
                return True
            return False
    finally:
        master.dispose()


def discover_migrations(directory: Path = MIGRATIONS_DIR) -> list[Migration]:
    migrations: list[Migration] = []
    seen: set[str] = set()
    for path in sorted(directory.glob("*.sql")):
        match = MIGRATION_FILENAME.match(path.name)
        if not match:
            raise MigrationError(f"Niepoprawna nazwa pliku migracji: {path.name}")
        migration_id = match.group("id")
        if migration_id in seen:
            raise MigrationError(f"Zduplikowany identyfikator migracji: {migration_id}")
        seen.add(migration_id)
        raw = path.read_bytes()
        migrations.append(
            Migration(
                migration_id=migration_id,
                filename=path.name,
                sql=raw.decode("utf-8-sig"),
                checksum=sha256(raw).hexdigest(),
            )
        )
    return migrations


def split_batches(sql: str) -> list[str]:
    return [batch.strip() for batch in GO_SEPARATOR.split(sql) if batch.strip()]


def _ensure_migrations_table(conn: Connection) -> None:
    conn.exec_driver_sql(
        """
        IF OBJECT_ID(N'dbo.schema_migrations', N'U') IS NULL
        CREATE TABLE dbo.schema_migrations (
            migration_id     varchar(12)   NOT NULL PRIMARY KEY,
            filename         nvarchar(260) NOT NULL,
            checksum_sha256  char(64)      NOT NULL,
            applied_at       datetime2(0)  NOT NULL DEFAULT SYSDATETIME(),
            applied_by       nvarchar(128) NOT NULL
        )
        """
    )


def run_migrations(engine: Engine, directory: Path = MIGRATIONS_DIR) -> list[str]:
    """Wykonuje brakujace migracje. Zwraca liste wykonanych identyfikatorow."""
    migrations = discover_migrations(directory)
    applied_now: list[str] = []
    with engine.begin() as conn:
        lock = conn.exec_driver_sql(
            "DECLARE @r int; EXEC @r = sp_getapplock @Resource = N'kw_migrations', "
            "@LockMode = 'Exclusive', @LockOwner = 'Transaction', @LockTimeout = 60000; "
            "SELECT @r"
        ).scalar()
        if lock is None or lock < 0:
            raise MigrationError("Nie udalo sie uzyskac blokady migracji")
        _ensure_migrations_table(conn)
        applied = {
            row.migration_id: row.checksum_sha256
            for row in conn.execute(
                sa.text("SELECT migration_id, checksum_sha256 FROM dbo.schema_migrations")
            )
        }
        for migration in migrations:
            if migration.migration_id in applied:
                if applied[migration.migration_id] != migration.checksum:
                    raise MigrationError(
                        f"Plik migracji {migration.filename} zmienil sie po wykonaniu. "
                        "Zatwierdzonych migracji nie wolno edytowac - dodaj nowa."
                    )
                continue
            for batch in split_batches(migration.sql):
                conn.exec_driver_sql(batch)
            conn.execute(
                sa.text(
                    "INSERT INTO dbo.schema_migrations "
                    "(migration_id, filename, checksum_sha256, applied_by) "
                    "VALUES (:id, :fn, :cs, :by)"
                ),
                {
                    "id": migration.migration_id,
                    "fn": migration.filename,
                    "cs": migration.checksum,
                    "by": _current_user(),
                },
            )
            applied_now.append(migration.migration_id)
    return applied_now


def _current_user() -> str:
    try:
        return getpass.getuser()
    except Exception:  # pragma: no cover - zalezy od systemu
        return "unknown"


def initialize(settings: DatabaseSettings | None = None) -> Engine:
    """Zaklada baze (jesli trzeba), wykonuje migracje i dane startowe."""
    from .defaults import seed_defaults_if_empty

    settings = settings or DatabaseSettings.from_env()
    ensure_database(settings)
    engine = create_db_engine(settings)
    run_migrations(engine)
    with engine.begin() as conn:
        seed_defaults_if_empty(conn)
    return engine
