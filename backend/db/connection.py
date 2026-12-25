"""Database engine, session factory and table creation."""

import os
from contextlib import contextmanager
from pathlib import Path

import dotenv
from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

dotenv.load_dotenv(Path(__file__).resolve().parents[1] / ".env")

def _database_url(url: str) -> str:
    """Hosts like Render and Neon give "postgres://..." or "postgresql://...". SQLAlchemy reads
    those as psycopg2, which is not installed; the driver here is psycopg 3."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


DATABASE_URL = _database_url(os.getenv("sql_connection", "sqlite:///./voice_agent.db"))
IS_SQLITE = DATABASE_URL.startswith("sqlite")

engine = create_engine(
    DATABASE_URL,
    # SQLite needs this flag because the app uses it from more than one thread.
    connect_args={"check_same_thread": False} if IS_SQLITE else {},
    # A hosted database closes idle connections; check each one before use.
    pool_pre_ping=not IS_SQLITE,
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
