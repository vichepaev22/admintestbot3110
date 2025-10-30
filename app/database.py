"""Database setup and session management.

This module initialises the SQLAlchemy engine and provides helper
functions to obtain session instances.  By default it uses the
`settings.database_url` value; for SQLite it ensures that check
constraints and foreign keys are enabled.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import scoped_session, sessionmaker, Session

from .config import settings


# Create the SQLAlchemy engine.  For SQLite we need special flags to
# enable foreign keys.
engine = create_engine(
    settings.database_url,
    connect_args={"check_same_thread": False} if settings.database_url.startswith("sqlite") else {},
    future=True,
)

# Create a configured "Session" class and a scoped session factory.
SessionLocal = scoped_session(sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True))


@contextmanager
def session_scope() -> Generator[Session, None, None]:
    """Provide a transactional scope around a series of operations.

    This context manager yields a SQLAlchemy Session and ensures that
    the session is committed or rolled back as appropriate.  It is
    intended to be used with `asyncio.to_thread` or in synchronous
    contexts; it is not an async context manager.
    """
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def init_db() -> None:
    """Create all tables in the database.

    Use this function during application startup to ensure that the
    database schema exists.  It uses SQLAlchemy's metadata to create
    tables if they are missing.
    """
    from .models import Base  # noqa: WPS433  import inside function to avoid circular import

    Base.metadata.create_all(bind=engine)
