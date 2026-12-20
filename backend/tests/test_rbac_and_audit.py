"""Unit and isolated ASGI tests for RBAC matrix, AuditLog service, redaction, and endpoints."""

import json
import uuid
from datetime import UTC, datetime
from typing import Any
from unittest.mock import MagicMock

from fastapi import FastAPI, Request

from app.core.config import Settings
from app.core.rbac import (
    ROLE_PERMISSIONS,
    Capability,
    DocumentClassification,
    can_access_document_metadata,
    has_capability,
)
from app.core.security import create_access_token, hash_password
from app.db.session import get_db_dep
from app.main import create_app
from app.models.asset import Asset
from app.models.enums import UserRole
from app.models.operations import AuditLog
from app.models.user import User, UserMachineScope
from app.services.audit_service import (
    REDACTED_VALUE,
    record_audit_event,
    sanitize_audit_metadata,
)
from tests.test_auth_api import _asgi_request


class _AuditTestStore:
    def __init__(self) -> None:
        now = datetime.now(tz=UTC)
        self.users: dict[uuid.UUID, User] = {}
        self.assets: dict[str, Asset] = {
            code: Asset(
                id=uuid.uuid4(),
                asset_id=code,
                is_simulated=True,
                created_at=now,
                updated_at=now,
            )
            for code in ("CNC-001", "CNC-002", "PRESS-001", "PUMP-001", "MOTOR-001")
        }
        self.scopes: list[UserMachineScope] = []
        self.audit_logs: list[AuditLog] = []


class _AuditFakeSession:
    def __init__(self, store: _AuditTestStore) -> None:
        self.store = store
        self._pending: list[Any] = []

    def add(self, obj: Any) -> None:
        now = datetime.now(tz=UTC)
        if getattr(obj, "id", None) is None:
            obj.id = uuid.uuid4()
        if hasattr(obj, "created_at") and getattr(obj, "created_at", None) is None:
            obj.created_at = now
        if hasattr(obj, "updated_at") and getattr(obj, "updated_at", None) is None:
            obj.updated_at = now
        self._pending.append(obj)

    def delete(self, obj: Any) -> None:
        if isinstance(obj, UserMachineScope) and obj in self.store.scopes:
            self.store.scopes.remove(obj)

    def flush(self) -> None:
        for obj in self._pending:
            if isinstance(obj, User):
                obj.machine_scopes = [s for s in self.store.scopes if s.user_id == obj.id]
                self.store.users[obj.id] = obj
            elif isinstance(obj, UserMachineScope):
                asset = next((a for a in self.store.assets.values() if a.id == obj.asset_id), None)
                obj.asset = asset
                if obj not in self.store.scopes:
                    self.store.scopes.append(obj)
            elif isinstance(obj, AuditLog):
                if obj not in self.store.audit_logs:
                    self.store.audit_logs.append(obj)
        self._pending.clear()
        for user in self.store.users.values():
            user.machine_scopes = [s for s in self.store.scopes if s.user_id == user.id]

    def commit(self) -> None:
        self.flush()

    def rollback(self) -> None:
        self._pending.clear()

    def _sync_scopes(self, user: User) -> User:
        user.machine_scopes = [s for s in self.store.scopes if s.user_id == user.id]
        return user

    def _filtered_audit_logs(self, sql: str, params: dict[str, Any]) -> list[AuditLog]:
        items = list(self.store.audit_logs)
        param_items = list(params.items())
        for key, val in param_items:
            if key.startswith("action"):
                items = [entry for entry in items if entry.action == val]
            elif key.startswith("resource_type"):
                items = [entry for entry in items if entry.resource_type == val]
            elif key.startswith("outcome"):
                items = [entry for entry in items if entry.outcome == val]
            elif key.startswith("user_id"):
                target = val if isinstance(val, uuid.UUID) else uuid.UUID(str(val))
                items = [entry for entry in items if entry.user_id == target]
        items.sort(key=lambda entry: (entry.created_at, str(entry.id)), reverse=True)
        return items

    def scalar(self, stmt: Any) -> Any:
        compiled = stmt.compile()
        sql = str(compiled)
        params = compiled.params

        if "count(*)" in sql.lower() and "FROM audit_logs" in sql:
            return len(self._filtered_audit_logs(sql, params))

        if "FROM users" in sql:
            if "WHERE users.email =" in sql:
                target_email = next(iter(params.values()))
                is_id_only = (
                    "SELECT users.id \nFROM users" in sql or "SELECT users.id FROM users" in sql
                )
                for user in self.store.users.values():
                    if user.email == target_email:
                        return user.id if is_id_only else self._sync_scopes(user)
                return None
            if "WHERE users.id =" in sql:
                raw_id = next(iter(params.values()))
                target_id = raw_id if isinstance(raw_id, uuid.UUID) else uuid.UUID(str(raw_id))
                user = self.store.users.get(target_id)
                return self._sync_scopes(user) if user is not None else None

        if "FROM assets" in sql and "WHERE assets.asset_id =" in sql:
            target_code = next(iter(params.values()))
            return self.store.assets.get(target_code)

        return None

    def scalars(self, stmt: Any) -> list[Any]:
        compiled = stmt.compile()
        sql = str(compiled)
        params = compiled.params

        if "FROM audit_logs" in sql:
            return self._filtered_audit_logs(sql, params)
        if "FROM assets" in sql:
            if "IN" in sql and params:
                allowed = set(next(iter(params.values())))
                return [a for code, a in sorted(self.store.assets.items()) if code in allowed]
            return [a for _, a in sorted(self.store.assets.items())]
        if "FROM users" in sql:
            return [
                self._sync_scopes(u)
                for u in sorted(self.store.users.values(), key=lambda x: x.created_at)
            ]
        return []

    def close(self) -> None:
        pass


def _build_audit_app(settings: Settings) -> tuple[FastAPI, _AuditTestStore]:
    store = _AuditTestStore()
    app = create_app(settings_override=settings)

    async def _override_db(request: Request) -> _AuditFakeSession:
        existing: _AuditFakeSession | None = getattr(request.state, "_db_session", None)
        if existing is not None:
            return existing
        session = _AuditFakeSession(store)
        request.state._db_session = session
        return session

    app.dependency_overrides[get_db_dep] = _override_db
    return app, store


def _seed_user(
    store: _AuditTestStore,
    *,
    email: str,
    password: str,
    role: UserRole,
    department: str = "Machining",
    machine_ids: list[str] | None = None,
    is_active: bool = True,
) -> User:
    now = datetime.now(tz=UTC)
    user = User(
        id=uuid.uuid4(),
        name="Seeded User",
        email=email,
        department=department,
        role=role.value,
        hashed_password=hash_password(password),
        is_active=is_active,
        created_at=now,
        updated_at=now,
    )
    store.users[user.id] = user
    for mid in machine_ids or []:
        asset = store.assets[mid]
        scope = UserMachineScope(
            id=uuid.uuid4(),
            user_id=user.id,
            asset_id=asset.id,
            created_at=now,
        )
        scope.asset = asset
        store.scopes.append(scope)
    user.machine_scopes = [s for s in store.scopes if s.user_id == user.id]
    return user


def test_rbac_permission_matrix_and_document_policy() -> None:
    """Role capabilities and ADR-008 document rules enforce strict least privilege."""
    assert has_capability(UserRole.VIEWER, Capability.VIEW_ASSETS_TELEMETRY) is True
    assert has_capability(UserRole.VIEWER, Capability.INJECT_SIMULATED_FAULTS) is False
    assert has_capability(UserRole.VIEWER, Capability.VIEW_AUDIT_TRAIL) is False
    assert has_capability(UserRole.ENGINEER, Capability.INJECT_SIMULATED_FAULTS) is True
    assert has_capability(UserRole.ENGINEER, Capability.MANAGE_USERS_AND_SCOPES) is False
    assert has_capability(UserRole.ENGINEER, Capability.VIEW_AUDIT_TRAIL) is False
    assert ROLE_PERMISSIONS[UserRole.ADMIN] == frozenset(Capability)

    store = _AuditTestStore()
    viewer_machining = _seed_user(
        store,
        email="v1@plant.local",
        password="Password123",
        role=UserRole.VIEWER,
        department="Machining",
        machine_ids=["CNC-001"],
    )
    eng_machining = _seed_user(
        store,
        email="e1@plant.local",
        password="Password123",
        role=UserRole.ENGINEER,
        department="Machining",
        machine_ids=["CNC-001"],
    )
    eng_hydraulics = _seed_user(
        store,
        email="e2@plant.local",
        password="Password123",
        role=UserRole.ENGINEER,
        department="Hydraulics",
        machine_ids=["PRESS-001"],
    )

    assert (
        can_access_document_metadata(
            viewer_machining,
            classification=DocumentClassification.INTERNAL,
            department="Machining",
            machine_id="CNC-001",
        )
        is True
    )
    assert (
        can_access_document_metadata(
            viewer_machining,
            classification=DocumentClassification.CONFIDENTIAL,
            department="Machining",
            machine_id="CNC-001",
        )
        is False
    )
    assert (
        can_access_document_metadata(
            eng_machining,
            classification=DocumentClassification.CONFIDENTIAL,
            department="Machining",
            machine_id="CNC-001",
        )
        is True
    )
    # Same role (ENGINEER) but different department / machine scope -> denied
    assert (
        can_access_document_metadata(
            eng_hydraulics,
            classification=DocumentClassification.CONFIDENTIAL,
            department="Machining",
            machine_id="CNC-001",
        )
        is False
    )
    assert (
        can_access_document_metadata(
            eng_machining,
            classification=DocumentClassification.RESTRICTED,
            department="Machining",
            machine_id="CNC-001",
        )
        is False
    )


def test_audit_metadata_redacts_secrets_tokens_and_dsns() -> None:
    """Sensitive keys, Bearer tokens, JWTs, Argon2 hashes, and DSNs are always redacted."""
    sample_jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTYifQ.signaturepartvalue123"
    raw = {
        "password": "PlainPassword123!",
        "nested": {
            "jwt_secret": "super-secret-key",
            "header": f"Bearer {sample_jwt}",
            "dsn": "postgresql+psycopg://app:RealDbPassword@127.0.0.1:5432/db",
            "digest": "$argon2id$v=19$m=65536,t=3,p=4$salt$hashvalue",
        },
        "safe_department": "Machining",
        "identifier_sha256_prefix": "a1b2c3d4e5f60708",
    }

    cleaned = sanitize_audit_metadata(raw)
    assert cleaned is not None
    serialized = json.dumps(cleaned)

    assert cleaned["password"] == REDACTED_VALUE
    assert cleaned["nested"]["jwt_secret"] == REDACTED_VALUE
    assert cleaned["safe_department"] == "Machining"
    assert cleaned["identifier_sha256_prefix"] == "a1b2c3d4e5f60708"
    for forbidden in (
        "PlainPassword123!",
        "super-secret-key",
        sample_jwt,
        "RealDbPassword",
        "$argon2id$",
    ):
        assert forbidden not in serialized


def test_audit_logging_for_login_denials_and_admin_actions(
    valid_test_settings: Settings,
) -> None:
    """Logins, failures, unknown/inactive logins, denials, and admin ops create safe AuditLogs."""
    app, store = _build_audit_app(valid_test_settings)
    viewer = _seed_user(
        store,
        email="viewer@plant.local",
        password="ViewerPassword123",
        role=UserRole.VIEWER,
        machine_ids=["CNC-001"],
    )
    _seed_user(
        store,
        email="inactive@plant.local",
        password="InactivePassword123",
        role=UserRole.VIEWER,
        is_active=False,
    )
    admin = _seed_user(
        store,
        email="admin@plant.local",
        password="AdminPassword123",
        role=UserRole.ADMIN,
    )

    # 1. Login events: success, wrong password, unknown account, inactive account
    s_ok, tok_body = _asgi_request(
        app,
        "POST",
        "/api/v1/auth/login",
        json_body={"email": "viewer@plant.local", "password": "ViewerPassword123"},
    )
    assert s_ok == 200
    viewer_tok = tok_body["access_token"]

    s_bad_pw, _ = _asgi_request(
        app,
        "POST",
        "/api/v1/auth/login",
        json_body={"email": "viewer@plant.local", "password": "WrongPassword!"},
    )
    s_unknown, _ = _asgi_request(
        app,
        "POST",
        "/api/v1/auth/login",
        json_body={"email": "unknown@plant.local", "password": "ViewerPassword123"},
    )
    s_inactive, _ = _asgi_request(
        app,
        "POST",
        "/api/v1/auth/login",
        json_body={"email": "inactive@plant.local", "password": "InactivePassword123"},
    )
    assert s_bad_pw == s_unknown == s_inactive == 401

    # 2. Denials: viewer hits /api/v1/audit-logs (403) and unassigned machine PRESS-001 (403)
    s_audit_denied, _ = _asgi_request(
        app,
        "GET",
        "/api/v1/audit-logs",
        headers={"Authorization": f"Bearer {viewer_tok}"},
    )
    s_machine_denied, _ = _asgi_request(
        app,
        "GET",
        "/api/v1/assets/PRESS-001",
        headers={"Authorization": f"Bearer {viewer_tok}"},
    )
    assert s_audit_denied == 403
    assert s_machine_denied == 403

    # 3. Admin creates user + assigns machines + hits unknown-asset error
    admin_tok, _ = create_access_token(
        subject=str(admin.id), role=admin.role, settings=valid_test_settings
    )
    s_admin_create, created = _asgi_request(
        app,
        "POST",
        "/api/v1/admin/users",
        json_body={
            "name": "Ops Engineer",
            "email": "ops.eng@plant.local",
            "department": "Hydraulics",
            "password": "OpsPassword123",
            "role": "ENGINEER",
            "machine_ids": ["PRESS-001"],
        },
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert s_admin_create == 201

    s_assign_ok, _ = _asgi_request(
        app,
        "PUT",
        f"/api/v1/admin/users/{viewer.id}/machines",
        json_body={"machine_ids": ["CNC-001", "CNC-002"]},
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    s_assign_bad, _ = _asgi_request(
        app,
        "PUT",
        f"/api/v1/admin/users/{viewer.id}/machines",
        json_body={"machine_ids": ["NONEXISTENT-999"]},
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert s_assign_ok == 200
    assert s_assign_bad == 400

    # 4. Admin queries /api/v1/audit-logs and inspects recorded events
    s_audit_ok, audit_body = _asgi_request(
        app,
        "GET",
        "/api/v1/audit-logs",
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert s_audit_ok == 200
    assert audit_body["total"] == len(store.audit_logs)

    actions_outcomes = {(item["action"], item["outcome"]) for item in audit_body["items"]}
    assert ("AUTH_LOGIN", "SUCCESS") in actions_outcomes
    assert ("AUTH_LOGIN", "FAILURE") in actions_outcomes
    assert ("RBAC_AUTHORIZATION_DENIED", "DENIED") in actions_outcomes
    assert ("MACHINE_ACCESS_DENIED", "DENIED") in actions_outcomes
    assert ("ADMIN_CREATE_USER", "SUCCESS") in actions_outcomes
    assert ("ADMIN_ASSIGN_MACHINES", "SUCCESS") in actions_outcomes
    assert ("ADMIN_ASSIGN_MACHINES", "FAILURE") in actions_outcomes

    # Verify unknown-account failure does not expose raw email or passwords
    serialized_all = json.dumps(audit_body)
    for sensitive in (
        "ViewerPassword123",
        "WrongPassword!",
        "InactivePassword123",
        "AdminPassword123",
        "OpsPassword123",
        "unknown@plant.local",
        viewer_tok,
        admin_tok,
    ):
        assert sensitive not in serialized_all

    # Verify audit-logs endpoint has no mutating methods (PUT/DELETE -> 405)
    s_del, _ = _asgi_request(
        app,
        "DELETE",
        "/api/v1/audit-logs",
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert s_del == 405


def test_audit_writer_absorbs_commit_failure_without_breaking_auth() -> None:
    """Unexpected audit DB failure rolls back cleanly and returns None without raising."""
    failing_db = MagicMock()
    failing_db.commit.side_effect = RuntimeError("simulated audit write error")

    result = record_audit_event(
        failing_db,
        action="AUTH_LOGIN",
        resource_type="auth",
        outcome="FAILURE",
        metadata={"reason": "invalid_password"},
        commit=True,
    )
    assert result is None
    failing_db.rollback.assert_called_once()
