"""SQLAlchemy declarative base for ORM models and Alembic migrations."""

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Shared declarative base class for all relational and pgvector models."""
