"""Dual-engine (SQLite / PostgreSQL) SQLAlchemy 2.0 database layer."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import Engine, MetaData, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from opendatum.config import get_settings

# Explicit naming convention ensures SQLite batch migrations and PostgreSQL stay in sync.
NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """Declarative base shared by all OpenDatum ORM models."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def is_sqlite_url(url: str) -> bool:
    """Return True if the SQLAlchemy URL targets SQLite."""
    return url.lower().startswith("sqlite")


def create_db_engine(
    database_url: str | None = None,
    *,
    echo: bool | None = None,
) -> Engine:
    """Create a SQLAlchemy engine configured for SQLite (default) or PostgreSQL."""
    settings = get_settings()
    url = database_url or settings.database_url
    sql_echo = settings.sql_echo if echo is None else echo

    if is_sqlite_url(url):
        engine = create_engine(
            url,
            echo=sql_echo,
            connect_args={"check_same_thread": False},
        )
        is_memory = ":memory:" in url

        @event.listens_for(engine, "connect")
        def _configure_sqlite_pragma(dbapi_connection: Any, _connection_record: Any) -> None:
            cursor = dbapi_connection.cursor()
            try:
                cursor.execute("PRAGMA foreign_keys=ON")
                if not is_memory:
                    cursor.execute("PRAGMA journal_mode=WAL")
            finally:
                cursor.close()

        return engine

    return create_engine(url, echo=sql_echo, pool_pre_ping=True)


def create_session_factory(
    database_url: str | None = None,
    *,
    echo: bool | None = None,
) -> sessionmaker[Session]:
    """Create a bound session factory."""
    engine = create_db_engine(database_url=database_url, echo=echo)
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@contextmanager
def session_scope(factory: sessionmaker[Session]) -> Iterator[Session]:
    """Provide a transactional scope around a series of database operations."""
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()