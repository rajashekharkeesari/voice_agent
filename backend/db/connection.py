"""Database engine, session factory and table creation."""

import os
import re
from contextlib import contextmanager
from pathlib import Path

import dotenv
from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

dotenv.load_dotenv(Path(__file__).resolve().parents[1] / ".env")

DEFAULT_DATABASE_URL = "sqlite:///./data/voice_agent.db"


def _database_url(url: str) -> str:
    """The URL SQLAlchemy needs, from what was typed or pasted into sql_connection.

    - Hosted Postgres providers like Neon give "postgres://..." or "postgresql://...". SQLAlchemy reads
      those as psycopg2, which is not installed; the driver here is psycopg 3.
    - Neon's Connect panel shows the URL inside a command: psql 'postgresql://...'. Pasting that
      whole line, or the URL with quotes or spaces around it, gave "Could not parse SQLAlchemy
      URL" and the bot never started. The URL is taken out of whatever was pasted.
    - A blank value is the same as no value: the local SQLite file.
    """
    text = (url or "").strip()
    if not text:
        return DEFAULT_DATABASE_URL
    found = re.search(r"postgres(?:ql)?://[^\s'\"]+", text)
    if found:
        text = found.group(0)
        return "postgresql+psycopg://" + text.split("://", 1)[1]
    text = text.strip("'\"")
    if "://" not in text:
        raise ValueError(
            "sql_connection is not a database URL. It must look like "
            "postgresql://user:password@host/dbname (or sqlite:///./file.db)."
        )
    return text


DATABASE_URL = _database_url(os.getenv("sql_connection", DEFAULT_DATABASE_URL))
IS_SQLITE = DATABASE_URL.startswith("sqlite")

engine = create_engine(
    DATABASE_URL,
    # SQLite needs this flag because the app uses it from more than one thread.
    connect_args={"check_same_thread": False} if IS_SQLITE else {},
    # A hosted database (e.g. Neon) closes idle connections; tune pool and check before use.
    **(
        {}
        if IS_SQLITE
        else {
            "pool_pre_ping": True,
            "pool_size": int(os.getenv("DB_POOL_SIZE", "5")),
            "max_overflow": int(os.getenv("DB_MAX_OVERFLOW", "10")),
        }
    ),
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


@contextmanager
def get_session():
    """Open a database session and always close it.

        with get_session() as db:
            doctors = DoctorService(db).get_all_doctors()
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db():
    """Create all tables. Importing backend.models registers every model on Base."""
    import backend.models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    add_missing_columns()
    backfill_legacy_owner()


def backfill_legacy_owner() -> int | None:
    """Assign existing NULL owner_id rows to LEGACY_OWNER_EMAIL or the first created user.

    Safe and idempotent: never overwrites non-NULL owner_id values, never deletes rows.
    """
    from sqlalchemy import inspect, text

    legacy_email = os.getenv("LEGACY_OWNER_EMAIL", "").strip().lower()
    inspector = inspect(engine)
    if not inspector.has_table("users"):
        return None
    with engine.begin() as connection:
        owner_id = None
        if legacy_email:
            row = connection.execute(
                text("SELECT id FROM users WHERE lower(email) = :email ORDER BY id ASC LIMIT 1"),
                {"email": legacy_email},
            ).first()
            if row:
                owner_id = row[0]
        if owner_id is None:
            row = connection.execute(text("SELECT id FROM users ORDER BY id ASC LIMIT 1")).first()
            if row:
                owner_id = row[0]
        if owner_id is None:
            return None

        default_agent_row = None
        if inspector.has_table("agent_profiles"):
            cols = {c["name"] for c in inspector.get_columns("agent_profiles")}
            if "owner_id" in cols:
                connection.execute(
                    text('UPDATE "agent_profiles" SET "owner_id" = :oid WHERE "owner_id" IS NULL'),
                    {"oid": owner_id},
                )
            if "is_default" in cols and "is_active" in cols:
                connection.execute(
                    text('UPDATE "agent_profiles" SET "is_default" = "is_active" WHERE "is_default" IS NULL')
                )
            default_agent_row = connection.execute(
                text(
                    'SELECT id FROM "agent_profiles" WHERE "owner_id" = :oid '
                    'ORDER BY COALESCE("is_default", false) DESC, COALESCE("is_active", false) DESC, id DESC LIMIT 1'
                ),
                {"oid": owner_id},
            ).first()
        default_agent_id = default_agent_row[0] if default_agent_row else None

        for table in Base.metadata.sorted_tables:
            if table.name in ("users", "agent_profiles", "channel_numbers"):
                continue
            if not inspector.has_table(table.name):
                continue
            cols = {c["name"] for c in inspector.get_columns(table.name)}
            if "owner_id" in cols:
                connection.execute(
                    text(f'UPDATE "{table.name}" SET "owner_id" = :oid WHERE "owner_id" IS NULL'),
                    {"oid": owner_id},
                )
            if default_agent_id is not None and "agent_id" in cols:
                connection.execute(
                    text(f'UPDATE "{table.name}" SET "agent_id" = :aid WHERE "agent_id" IS NULL'),
                    {"aid": default_agent_id},
                )
    return owner_id


def add_missing_columns():
    """Add columns that were added to a model after its table was created.

    create_all() only creates missing tables; it never changes an existing one.
    New columns are added empty (NULL), so old rows keep working.
    """
    from sqlalchemy import inspect, text

    inspector = inspect(engine)
    with engine.begin() as connection:
        for table in Base.metadata.sorted_tables:
            if not inspector.has_table(table.name):
                continue
            existing = {column["name"] for column in inspector.get_columns(table.name)}
            for column in table.columns:
                if column.name not in existing:
                    column_type = column.type.compile(engine.dialect)
                    connection.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{column.name}" {column_type}'))
