"""Authentication, user provisioning, and machine-scope management service."""

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.security import hash_password, verify_dummy_password, verify_password
from app.models.asset import Asset
from app.models.enums import UserRole
from app.models.user import User, UserMachineScope
from app.schemas.auth import AdminCreateUserRequest, UserRegisterRequest
from app.services.audit_service import hash_identifier, record_audit_event


class EmailAlreadyExistsError(Exception):
    """Raised when registering or creating a user with an already-used email."""


class InvalidCredentialsError(Exception):
    """Raised when login credentials are invalid or the account is inactive."""


class UserNotFoundError(Exception):
    """Raised when a requested user ID does not exist."""


class UnknownAssetError(Exception):
    """Raised when one or more requested asset_ids do not exist."""

    def __init__(self, missing_ids: list[str]) -> None:
        self.missing_ids = missing_ids
        super().__init__(f"Unknown asset identifiers: {', '.join(missing_ids)}")


def _load_user_with_scopes(db: Session, user_id: uuid.UUID) -> User:
    stmt = (
        select(User)
        .options(selectinload(User.machine_scopes).joinedload(UserMachineScope.asset))
        .where(User.id == user_id)
    )
    user = db.scalar(stmt)
    if user is None:
        raise UserNotFoundError("User not found.")
    return user


def _resolve_assets(db: Session, machine_ids: list[str]) -> list[Asset]:
    normalized = sorted({mid.strip() for mid in machine_ids if mid.strip()})
    if not normalized:
        return []
    assets = list(db.scalars(select(Asset).where(Asset.asset_id.in_(normalized))))
    found_ids = {asset.asset_id for asset in assets}
    missing = [mid for mid in normalized if mid not in found_ids]
    if missing:
        raise UnknownAssetError(missing)
    return assets


def register_user(db: Session, payload: UserRegisterRequest) -> User:
    """Register a new user with least-privilege VIEWER role and Argon2id password hash."""
    existing = db.scalar(select(User.id).where(User.email == payload.email))
    if existing is not None:
        record_audit_event(
            db,
            action="AUTH_REGISTER",
            resource_type="user",
            outcome="FAILURE",
            metadata={
                "reason": "duplicate_email",
                "identifier_sha256_prefix": hash_identifier(payload.email),
            },
            commit=True,
        )
        raise EmailAlreadyExistsError("An account with this email already exists.")

    user = User(
        id=uuid.uuid4(),
        name=payload.name,
        email=payload.email,
        department=payload.department,
        role=UserRole.VIEWER.value,
        hashed_password=hash_password(payload.password),
        is_active=True,
    )
    db.add(user)
    db.flush()
    record_audit_event(
        db,
        action="AUTH_REGISTER",
        resource_type="user",
        resource_id=str(user.id),
        user_id=user.id,
        outcome="SUCCESS",
        metadata={"role": user.role, "department": user.department},
        commit=False,
    )
    db.commit()
    return _load_user_with_scopes(db, user.id)


def authenticate_user(db: Session, email: str, password: str) -> User:
    """Verify user credentials and record safe login audit events."""
    normalized_email = email.strip().lower()
    stmt = (
        select(User)
        .options(selectinload(User.machine_scopes).joinedload(UserMachineScope.asset))
        .where(User.email == normalized_email)
    )
    user = db.scalar(stmt)
    if user is None:
        verify_dummy_password(password)
        record_audit_event(
            db,
            action="AUTH_LOGIN",
            resource_type="auth",
            outcome="FAILURE",
            metadata={
                "reason": "unknown_account",
                "identifier_sha256_prefix": hash_identifier(normalized_email),
            },
            commit=True,
        )
        raise InvalidCredentialsError("Invalid email or password.")

    if not verify_password(password, user.hashed_password):
        record_audit_event(
            db,
            action="AUTH_LOGIN",
            resource_type="auth",
            resource_id=str(user.id),
            user_id=user.id,
            outcome="FAILURE",
            metadata={"reason": "invalid_password"},
            commit=True,
        )
        raise InvalidCredentialsError("Invalid email or password.")

    if not user.is_active:
        record_audit_event(
            db,
            action="AUTH_LOGIN",
            resource_type="auth",
            resource_id=str(user.id),
            user_id=user.id,
            outcome="FAILURE",
            metadata={"reason": "inactive_account"},
            commit=True,
        )
        raise InvalidCredentialsError("Invalid email or password.")

    record_audit_event(
        db,
        action="AUTH_LOGIN",
        resource_type="auth",
        resource_id=str(user.id),
        user_id=user.id,
        outcome="SUCCESS",
        metadata={"role": user.role},
        commit=True,
    )
    return user


def create_user_by_admin(
    db: Session,
    payload: AdminCreateUserRequest,
    *,
    actor_user_id: uuid.UUID | None = None,
) -> User:
    """Create a user with explicit role and validated machine scopes (admin only)."""
    existing = db.scalar(select(User.id).where(User.email == payload.email))
    if existing is not None:
        record_audit_event(
            db,
            action="ADMIN_CREATE_USER",
            resource_type="user",
            user_id=actor_user_id,
            outcome="FAILURE",
            metadata={"reason": "duplicate_email"},
            commit=True,
        )
        raise EmailAlreadyExistsError("An account with this email already exists.")

    try:
        assets = _resolve_assets(db, payload.machine_ids)
    except UnknownAssetError as exc:
        record_audit_event(
            db,
            action="ADMIN_CREATE_USER",
            resource_type="user",
            user_id=actor_user_id,
            outcome="FAILURE",
            metadata={"reason": "unknown_asset", "missing_assets": exc.missing_ids},
            commit=True,
        )
        raise

    user = User(
        id=uuid.uuid4(),
        name=payload.name,
        email=payload.email,
        department=payload.department,
        role=payload.role.value,
        hashed_password=hash_password(payload.password),
        is_active=payload.is_active,
    )
    db.add(user)
    db.flush()

    for asset in assets:
        db.add(UserMachineScope(user_id=user.id, asset_id=asset.id))

    record_audit_event(
        db,
        action="ADMIN_CREATE_USER",
        resource_type="user",
        resource_id=str(user.id),
        user_id=actor_user_id,
        outcome="SUCCESS",
        metadata={
            "target_user_id": str(user.id),
            "assigned_role": user.role,
            "department": user.department,
            "machine_ids": [asset.asset_id for asset in assets],
        },
        commit=False,
    )
    db.commit()
    return _load_user_with_scopes(db, user.id)


def assign_user_machines(
    db: Session,
    user_id: uuid.UUID,
    machine_ids: list[str],
    *,
    actor_user_id: uuid.UUID | None = None,
) -> User:
    """Replace a user's authorized machine scopes idempotently (admin only)."""
    try:
        user = _load_user_with_scopes(db, user_id)
    except UserNotFoundError:
        record_audit_event(
            db,
            action="ADMIN_ASSIGN_MACHINES",
            resource_type="user_machine_scope",
            resource_id=str(user_id),
            user_id=actor_user_id,
            outcome="FAILURE",
            metadata={"reason": "user_not_found"},
            commit=True,
        )
        raise

    try:
        assets = _resolve_assets(db, machine_ids)
    except UnknownAssetError as exc:
        record_audit_event(
            db,
            action="ADMIN_ASSIGN_MACHINES",
            resource_type="user_machine_scope",
            resource_id=str(user.id),
            user_id=actor_user_id,
            outcome="FAILURE",
            metadata={"reason": "unknown_asset", "missing_assets": exc.missing_ids},
            commit=True,
        )
        raise

    previous_ids = sorted(
        scope.asset.asset_id for scope in user.machine_scopes if scope.asset is not None
    )
    target_asset_pks = {asset.id for asset in assets}

    existing_scopes = {scope.asset_id: scope for scope in user.machine_scopes}
    for asset_pk, scope in list(existing_scopes.items()):
        if asset_pk not in target_asset_pks:
            db.delete(scope)

    for asset in assets:
        if asset.id not in existing_scopes:
            db.add(UserMachineScope(user_id=user.id, asset_id=asset.id))

    new_ids = sorted(asset.asset_id for asset in assets)
    record_audit_event(
        db,
        action="ADMIN_ASSIGN_MACHINES",
        resource_type="user_machine_scope",
        resource_id=str(user.id),
        user_id=actor_user_id,
        outcome="SUCCESS",
        metadata={
            "target_user_id": str(user.id),
            "previous_machines": previous_ids,
            "new_machines": new_ids,
        },
        commit=False,
    )
    db.commit()
    return _load_user_with_scopes(db, user.id)


def list_users(db: Session) -> list[User]:
    """Return all users ordered by creation timestamp (admin only)."""
    stmt = (
        select(User)
        .options(selectinload(User.machine_scopes).joinedload(UserMachineScope.asset))
        .order_by(User.created_at.asc())
    )
    return list(db.scalars(stmt))
