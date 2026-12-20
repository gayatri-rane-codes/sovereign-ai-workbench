"""Isolated ASGI integration tests for auth, RBAC, and machine-scope endpoints."""

import json
import uuid
from collections.abc import Coroutine
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import FastAPI, Request

from app.core.config import Settings
from app.core.security import create_access_token, hash_password
from app.db.session import get_db_dep
from app.main import create_app
from app.models.asset import Asset
from app.models.enums import UserRole
from app.models.operations import AuditLog
from app.models.user import User, UserMachineScope


def _drive_coro(coro: Coroutine[Any, Any, Any]) -> Any:
    try:
        while True:
            coro.send(None)
    except StopIteration as stop:
        return stop.value


def _asgi_request(
    application: FastAPI,
    method: str,
    path: str,
    *,
    json_body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, Any]:
    raw_body = json.dumps(json_body).encode("utf-8") if json_body is not None else b""
    req_headers: list[tuple[bytes, bytes]] = []
    if json_body is not None:
        req_headers.append((b"content-type", b"application/json"))
    for key, val in (headers or {}).items():
        req_headers.append((key.lower().encode("ascii"), val.encode("ascii")))

    messages: list[dict[str, Any]] = []
    sent_body = False

    async def receive() -> dict[str, Any]:
        nonlocal sent_body
        if not sent_body:
            sent_body = True
            return {"type": "http.request", "body": raw_body, "more_body": False}
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        messages.append(message)

    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method.upper(),
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "headers": req_headers,
        "scheme": "http",
        "server": ("testserver", 80),
    }

    _drive_coro(application(scope, receive, send))
    start_msg = next(msg for msg in messages if msg["type"] == "http.response.start")
    body_bytes = b"".join(
        msg.get("body", b"") for msg in messages if msg["type"] == "http.response.body"
    )
    return int(start_msg["status"]), json.loads(body_bytes.decode("utf-8"))


class _InMemoryAuthStore:
    """Minimal isolated in-memory store backing a fake SQLAlchemy Session for ASGI tests."""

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


class _FakeSession:
    """Minimal Session adapter supporting auth_service, rbac, and assets queries."""

    def __init__(self, store: _InMemoryAuthStore) -> None:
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

    def _sync_scopes(self, user: User) -> User:
        user.machine_scopes = [s for s in self.store.scopes if s.user_id == user.id]
        return user

    def scalar(self, stmt: Any) -> Any:
        compiled = stmt.compile()
        sql = str(compiled)
        params = compiled.params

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

    def rollback(self) -> None:
        self._pending.clear()

    def close(self) -> None:
        pass


def _build_isolated_app(
    settings: Settings,
) -> tuple[FastAPI, _InMemoryAuthStore]:
    store = _InMemoryAuthStore()
    app = create_app(settings_override=settings)

    async def _override_db(request: Request) -> _FakeSession:
        existing: _FakeSession | None = getattr(request.state, "_db_session", None)
        if existing is not None:
            return existing
        session = _FakeSession(store)
        request.state._db_session = session
        return session

    app.dependency_overrides[get_db_dep] = _override_db
    return app, store


def _seed_user(
    store: _InMemoryAuthStore,
    *,
    email: str,
    password: str,
    role: UserRole,
    department: str = "Operations",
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


def test_register_success_hashes_password_and_assigns_viewer(
    valid_test_settings: Settings,
) -> None:
    """Public registration hashes password, assigns VIEWER role, and hides hashed_password."""
    app, store = _build_isolated_app(valid_test_settings)
    status_code, body = _asgi_request(
        app,
        "POST",
        "/api/v1/auth/register",
        json_body={
            "name": "Alice Engineer",
            "email": "Alice@Plant.Local",
            "department": "Machining",
            "password": "SafePassword123",
        },
    )

    assert status_code == 201
    assert body["email"] == "alice@plant.local"
    assert body["department"] == "Machining"
    assert body["role"] == "VIEWER"
    assert body["is_active"] is True
    assert body["assigned_machines"] == []
    assert "hashed_password" not in body
    assert "password" not in body

    persisted = next(iter(store.users.values()))
    assert persisted.hashed_password.startswith("$argon2id$")
    assert persisted.hashed_password != "SafePassword123"


def test_register_rejects_duplicate_email_and_role_escalation(
    valid_test_settings: Settings,
) -> None:
    """Duplicate emails return 409 and privileged role fields on register are rejected (422)."""
    app, _ = _build_isolated_app(valid_test_settings)

    esc_status, _ = _asgi_request(
        app,
        "POST",
        "/api/v1/auth/register",
        json_body={
            "name": "Attacker",
            "email": "attacker@plant.local",
            "department": "IT",
            "password": "SafePassword123",
            "role": "ADMIN",
        },
    )
    assert esc_status == 422

    ok_status, _ = _asgi_request(
        app,
        "POST",
        "/api/v1/auth/register",
        json_body={
            "name": "Bob",
            "email": "bob@plant.local",
            "department": "Hydraulics",
            "password": "SafePassword123",
        },
    )
    assert ok_status == 201

    dup_status, _ = _asgi_request(
        app,
        "POST",
        "/api/v1/auth/register",
        json_body={
            "name": "Bob Clone",
            "email": "BOB@plant.local",
            "department": "Hydraulics",
            "password": "AnotherPassword123",
        },
    )
    assert dup_status == 409


def test_login_and_me_lifecycle_and_invalid_credentials(
    valid_test_settings: Settings,
) -> None:
    """Login issues bearer JWT for /me; wrong password/unknown/inactive return uniform 401."""
    app, store = _build_isolated_app(valid_test_settings)
    _seed_user(
        store,
        email="viewer@plant.local",
        password="ViewerPassword123",
        role=UserRole.VIEWER,
        department="Maintenance",
        machine_ids=["CNC-001"],
    )
    _seed_user(
        store,
        email="disabled@plant.local",
        password="DisabledPassword123",
        role=UserRole.VIEWER,
        is_active=False,
    )

    bad_pw_status, bad_pw_body = _asgi_request(
        app,
        "POST",
        "/api/v1/auth/login",
        json_body={"email": "viewer@plant.local", "password": "WrongPassword"},
    )
    unknown_status, unknown_body = _asgi_request(
        app,
        "POST",
        "/api/v1/auth/login",
        json_body={"email": "nobody@plant.local", "password": "ViewerPassword123"},
    )
    inactive_status, inactive_body = _asgi_request(
        app,
        "POST",
        "/api/v1/auth/login",
        json_body={"email": "disabled@plant.local", "password": "DisabledPassword123"},
    )

    assert bad_pw_status == 401
    assert unknown_status == 401
    assert inactive_status == 401
    assert bad_pw_body["detail"] == unknown_body["detail"] == inactive_body["detail"]

    login_status, token_body = _asgi_request(
        app,
        "POST",
        "/api/v1/auth/login",
        json_body={"email": "viewer@plant.local", "password": "ViewerPassword123"},
    )
    assert login_status == 200
    assert token_body["token_type"] == "bearer"
    token = token_body["access_token"]

    me_status, me_body = _asgi_request(
        app,
        "GET",
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert me_status == 200
    assert me_body["email"] == "viewer@plant.local"
    assert me_body["role"] == "VIEWER"
    assert me_body["assigned_machines"] == ["CNC-001"]
    assert "hashed_password" not in me_body


def test_me_rejects_unauthenticated_expired_and_tampered_tokens(
    valid_test_settings: Settings,
) -> None:
    """Protected /me endpoint rejects missing, malformed, and expired JWTs with 401."""
    app, store = _build_isolated_app(valid_test_settings)
    user = _seed_user(
        store,
        email="eng@plant.local",
        password="EngPassword123",
        role=UserRole.ENGINEER,
    )

    unauth_status, _ = _asgi_request(app, "GET", "/api/v1/auth/me")
    assert unauth_status == 401

    bad_status, _ = _asgi_request(
        app,
        "GET",
        "/api/v1/auth/me",
        headers={"Authorization": "Bearer invalid.token.value"},
    )
    assert bad_status == 401

    expired_token, _ = create_access_token(
        subject=str(user.id),
        role=user.role,
        settings=valid_test_settings,
        expires_delta=timedelta(seconds=-5),
    )
    exp_status, _ = _asgi_request(
        app,
        "GET",
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {expired_token}"},
    )
    assert exp_status == 401


def test_rbac_admin_endpoints_and_machine_scope_isolation(
    valid_test_settings: Settings,
) -> None:
    """Admin routes deny VIEWER/ENGINEER (403); machine routes isolate non-admin scopes."""
    app, store = _build_isolated_app(valid_test_settings)
    viewer = _seed_user(
        store,
        email="viewer@plant.local",
        password="ViewerPassword123",
        role=UserRole.VIEWER,
        machine_ids=["CNC-001"],
    )
    engineer = _seed_user(
        store,
        email="engineer@plant.local",
        password="EngPassword123",
        role=UserRole.ENGINEER,
        machine_ids=["PRESS-001"],
    )
    admin = _seed_user(
        store,
        email="admin@plant.local",
        password="AdminPassword123",
        role=UserRole.ADMIN,
    )

    viewer_tok, _ = create_access_token(
        subject=str(viewer.id), role=viewer.role, settings=valid_test_settings
    )
    eng_tok, _ = create_access_token(
        subject=str(engineer.id), role=engineer.role, settings=valid_test_settings
    )
    admin_tok, _ = create_access_token(
        subject=str(admin.id), role=admin.role, settings=valid_test_settings
    )

    # Non-admins cannot access admin user-management endpoints
    for tok in (viewer_tok, eng_tok):
        s_list, _ = _asgi_request(
            app, "GET", "/api/v1/admin/users", headers={"Authorization": f"Bearer {tok}"}
        )
        s_create, _ = _asgi_request(
            app,
            "POST",
            "/api/v1/admin/users",
            json_body={
                "name": "Unauthorized",
                "email": "unauth@plant.local",
                "department": "Ops",
                "password": "SomePassword123",
                "role": "ADMIN",
            },
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert s_list == 403
        assert s_create == 403

    # Admin can create an engineer with machine scope and update viewer scopes
    c_status, created_body = _asgi_request(
        app,
        "POST",
        "/api/v1/admin/users",
        json_body={
            "name": "New Engineer",
            "email": "new.eng@plant.local",
            "department": "Pumps",
            "password": "StrongPassword123",
            "role": "ENGINEER",
            "machine_ids": ["PUMP-001"],
        },
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert c_status == 201
    assert created_body["role"] == "ENGINEER"
    assert created_body["assigned_machines"] == ["PUMP-001"]

    # Machine-level isolation checks on /api/v1/assets/{asset_id}
    ok_viewer, viewer_asset = _asgi_request(
        app,
        "GET",
        "/api/v1/assets/CNC-001",
        headers={"Authorization": f"Bearer {viewer_tok}"},
    )
    denied_viewer, _ = _asgi_request(
        app,
        "GET",
        "/api/v1/assets/PRESS-001",
        headers={"Authorization": f"Bearer {viewer_tok}"},
    )
    denied_nonexistent, _ = _asgi_request(
        app,
        "GET",
        "/api/v1/assets/UNKNOWN-999",
        headers={"Authorization": f"Bearer {viewer_tok}"},
    )
    assert ok_viewer == 200
    assert viewer_asset["asset_id"] == "CNC-001"
    assert denied_viewer == 403
    assert denied_nonexistent == 403

    # List endpoint only returns scoped machines for non-admins, all 5 for admin
    _, viewer_list = _asgi_request(
        app, "GET", "/api/v1/assets", headers={"Authorization": f"Bearer {viewer_tok}"}
    )
    _, admin_list = _asgi_request(
        app, "GET", "/api/v1/assets", headers={"Authorization": f"Bearer {admin_tok}"}
    )
    assert [a["asset_id"] for a in viewer_list] == ["CNC-001"]
    assert len(admin_list) == 5

    # Admin updates viewer machine assignment to CNC-002
    upd_status, upd_body = _asgi_request(
        app,
        "PUT",
        f"/api/v1/admin/users/{viewer.id}/machines",
        json_body={"machine_ids": ["CNC-002"]},
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert upd_status == 200
    assert upd_body["assigned_machines"] == ["CNC-002"]

    now_denied, _ = _asgi_request(
        app,
        "GET",
        "/api/v1/assets/CNC-001",
        headers={"Authorization": f"Bearer {viewer_tok}"},
    )
    now_allowed, _ = _asgi_request(
        app,
        "GET",
        "/api/v1/assets/CNC-002",
        headers={"Authorization": f"Bearer {viewer_tok}"},
    )
    assert now_denied == 403
    assert now_allowed == 200
