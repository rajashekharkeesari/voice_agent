"""sql_connection is pasted into a hosting dashboard by hand, so it must survive how it is pasted."""
import pytest

from backend.db.connection import DEFAULT_DATABASE_URL, _database_url

PLAIN = "postgresql://user:secret@host.example.com/db?sslmode=require"
DRIVER = "postgresql+psycopg://user:secret@host.example.com/db?sslmode=require"


@pytest.mark.parametrize(
    "pasted",
    [
        PLAIN,
        "postgres://user:secret@host.example.com/db?sslmode=require",  # what Render and Heroku give
        f"psql '{PLAIN}'",  # what Neon's Connect panel shows: the whole line was pasted
        f'psql "{PLAIN}"',
        f"'{PLAIN}'",
        f'"{PLAIN}"',
        f"  {PLAIN}\n",  # spaces or a line break around it
        f"sql_connection={PLAIN}",
    ],
)
def test_a_postgres_url_is_found_however_it_was_pasted(pasted):
    assert _database_url(pasted) == DRIVER


def test_a_blank_value_is_the_local_sqlite_file():
    assert _database_url("") == DEFAULT_DATABASE_URL
    assert _database_url("   ") == DEFAULT_DATABASE_URL
    assert _database_url(None) == DEFAULT_DATABASE_URL


def test_sqlite_urls_are_kept():
    assert _database_url("sqlite:///./voice_agent.db") == "sqlite:///./voice_agent.db"
    assert _database_url("'sqlite:///./x.db'") == "sqlite:///./x.db"


def test_something_that_is_not_a_url_says_so():
    with pytest.raises(ValueError, match="not a database URL"):
        _database_url("my-password-123")
