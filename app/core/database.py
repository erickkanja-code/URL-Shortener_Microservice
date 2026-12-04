"""Database connection setup.

Creates the single SQLAlchemy engine (and its connection pool) for the app,
`SessionLocal` for code that opens its own sessions (such as background
tasks), and `get_db`, the dependency that gives each request its own session.
"""

from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import DATABASE_URL

# pool_pre_ping replaces connections that died while sitting in the pool.
# connect_timeout stops a request (or the health check) from hanging for
# minutes when the database can't be reached: it fails after 5 seconds.
engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True,
    connect_args={"connect_timeout": 5},
)

SessionLocal = sessionmaker(engine)
"""Creates a new session. Use as `with SessionLocal() as db: ...`."""


def get_db() -> Iterator[Session]:
    """Yield a database session for one request, and close it afterwards.

    The session borrows a connection from the engine's pool when it first
    needs one, and returns it when the `with` block ends, even if the
    request raised an error.
    """
    with SessionLocal() as session:
        yield session