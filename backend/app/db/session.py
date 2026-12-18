"""SQLAlchemy PostgreSQL engine, session factory, and connectivity health check."""

import logging
from collections.abc import Generator

from fastapi import Request
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

logger = logging.getLogger(__name__)


def create_db_engine(database_url: str) -> Engine:
    """Create a SQLAlchemy engine configured for PostgreSQL via psycopg v3."""
    normalized_url = database_url.strip()
    if normalized_url.startswith("postgresql://"):
        normalized_url = normalized_url.replace("postgresql://", "postgresql+psycopg://", 1)
    if not normalized_url.startswith("postgresql+psycopg://"):
        raise ValueError("Database engine requires a PostgreSQL psycopg connection URL.")

    return create_engine(
        normalized_url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=10,
        connect_args={"connect_timeout": 3},
    )


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Build a SQLAlchemy session factory bound to the given engine."""
    return sessionmaker(autocommit=False, autoflush=False, bind=engine)


def get_db(request: Request) -> Generator[Session, None, None]:
    """Yield a scoped SQLAlchemy session from application state."""
    session_factory: sessionmaker[Session] | None = getattr(
        request.app.state, "db_session_factory", None
    )
    if session_factory is None:
        raise RuntimeError("Database session factory is not initialized.")

    session = session_factory()
    try:
        yield session
    finally:
        session.close()


async def get_db_dep(request: Request) -> Session:
    """Async non-generator dependency returning a request-scoped SQLAlchemy session."""
    existing: Session | None = getattr(request.state, "_db_session", None)
    if existing is not None:
        return existing

    session_factory: sessionmaker[Session] | None = getattr(
        request.app.state, "db_session_factory", None
    )
    if session_factory is None:
        raise RuntimeError("Database session factory is not initialized.")

    session = session_factory()
    request.state._db_session = session
    return session


def check_database_health(engine: Engine | None) -> tuple[bool, str]:
    """Execute a genuine lightweight query (`SELECT 1`) against PostgreSQL."""
    if engine is None:
        logger.warning("Database health check failed: engine is not initialized.")
        return False, "Database connectivity check failed."

    try:
        with engine.connect() as connection:
            value = connection.execute(text("SELECT 1")).scalar()
        if value != 1:
            logger.warning("Database health check returned unexpected scalar value.")
            return False, "Database connectivity check failed."
        return True, "PostgreSQL connectivity verified."
    except (SQLAlchemyError, OSError) as exc:
        logger.error(
            "Database health check failed.",
            extra={"error_type": type(exc).__name__},
        )
        return False, "Database connectivity check failed."
    except Exception as exc:
        logger.error(
            "Unexpected error during database health check.",
            extra={"error_type": type(exc).__name__},
        )
        return False, "Database connectivity check failed."
