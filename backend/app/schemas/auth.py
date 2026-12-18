"""Pydantic v2 schemas for authentication, user profiles, and admin user management."""

import re
import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.rbac import get_authorized_machine_ids
from app.models.enums import UserRole
from app.models.user import User

EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _normalize_non_empty(value: str, field_label: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_label} must not be blank.")
    return cleaned


def _validate_email(value: str) -> str:
    cleaned = value.strip().lower()
    if not EMAIL_PATTERN.match(cleaned) or len(cleaned) > 255:
        raise ValueError("Invalid email address format.")
    return cleaned


class UserRegisterRequest(BaseModel):
    """Public self-registration payload (never accepts role or active flags)."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=120)
    email: str = Field(..., min_length=3, max_length=255)
    department: str = Field(..., min_length=1, max_length=100)
    password: str = Field(..., min_length=8, max_length=128)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        """Strip whitespace and enforce non-empty name."""
        return _normalize_non_empty(value, "name")

    @field_validator("department")
    @classmethod
    def validate_department(cls, value: str) -> str:
        """Strip whitespace and enforce non-empty department."""
        return _normalize_non_empty(value, "department")

    @field_validator("email")
    @classmethod
    def validate_email_field(cls, value: str) -> str:
        """Normalize and validate email format."""
        return _validate_email(value)

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: str) -> str:
        """Reject whitespace-only passwords."""
        if not value.strip():
            raise ValueError("password must not be blank.")
        return value


class UserLoginRequest(BaseModel):
    """Email and password login payload."""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(..., min_length=3, max_length=255)
    password: str = Field(..., min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def validate_email_field(cls, value: str) -> str:
        """Normalize and validate email format."""
        return _validate_email(value)


class TokenResponse(BaseModel):
    """Signed JWT bearer access token response."""

    access_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105
    expires_in: int


class UserResponse(BaseModel):
    """Safe user profile response (never includes hashed_password)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    email: str
    department: str
    role: UserRole
    is_active: bool
    assigned_machines: list[str]
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_orm_user(cls, user: User) -> "UserResponse":
        """Convert an ORM User entity into a safe UserResponse."""
        return cls(
            id=user.id,
            name=user.name,
            email=user.email,
            department=user.department,
            role=UserRole(user.role),
            is_active=user.is_active,
            assigned_machines=get_authorized_machine_ids(user),
            created_at=user.created_at,
            updated_at=user.updated_at,
        )


class AdminCreateUserRequest(BaseModel):
    """Administrator-only user creation payload with role and machine scopes."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=120)
    email: str = Field(..., min_length=3, max_length=255)
    department: str = Field(..., min_length=1, max_length=100)
    password: str = Field(..., min_length=8, max_length=128)
    role: UserRole = UserRole.VIEWER
    is_active: bool = True
    machine_ids: list[str] = Field(default_factory=list)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        """Strip whitespace and enforce non-empty name."""
        return _normalize_non_empty(value, "name")

    @field_validator("department")
    @classmethod
    def validate_department(cls, value: str) -> str:
        """Strip whitespace and enforce non-empty department."""
        return _normalize_non_empty(value, "department")

    @field_validator("email")
    @classmethod
    def validate_email_field(cls, value: str) -> str:
        """Normalize and validate email format."""
        return _validate_email(value)

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: str) -> str:
        """Reject whitespace-only passwords."""
        if not value.strip():
            raise ValueError("password must not be blank.")
        return value


class AssignMachineScopesRequest(BaseModel):
    """Administrator-only machine scope assignment payload."""

    model_config = ConfigDict(extra="forbid")

    machine_ids: list[str] = Field(default_factory=list)
