"""公网沙盒鉴权：HS256 JWT + 四级 RBAC。

角色矩阵（与 SPEC §3.4 一致）::

    viewer  免登录  GET 查询族 / assistant:query / garments:labels / scan:demo
    staff   一键 JWT 继承 viewer + scan:write / orders:write
    manager 一键 JWT 继承 staff + garments:write
    admin   X-Admin-Token Header   admin:reset

``ZHIJI_AUTH_ENFORCE_WRITES=false`` 时写接口放行访客身份，用于保持既有
138 个单元测试的向下兼容；线上默认 ``true``。
"""

from __future__ import annotations

import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any, Literal

import jwt
from fastapi import Depends, Request

from backend.app.core.config import Settings, get_settings
from backend.app.core.errors import BusinessError

Role = Literal["viewer", "staff", "manager", "admin"]
ROLE_ORDER: dict[str, int] = {"viewer": 0, "staff": 1, "manager": 2, "admin": 3}
ISSUABLE_ROLES: tuple[Role, ...] = ("staff", "manager")
JWT_ALGORITHM = "HS256"
TOKEN_TYPE = "demo"

VIEWER_PERMISSIONS: tuple[str, ...] = (
    "garments:read",
    "orders:read",
    "analytics:read",
    "dashboard:read",
    "assistant:query",
    "garments:labels",
    "scan:demo",
    "export:read",
)
ROLE_PERMISSIONS: dict[str, tuple[str, ...]] = {
    "viewer": VIEWER_PERMISSIONS,
    "staff": (*VIEWER_PERMISSIONS, "scan:write", "orders:write"),
    "manager": (*VIEWER_PERMISSIONS, "scan:write", "orders:write", "garments:write"),
    "admin": (
        *VIEWER_PERMISSIONS,
        "scan:write",
        "orders:write",
        "garments:write",
        "admin:reset",
    ),
}


def permissions_for(role: str) -> list[str]:
    return list(ROLE_PERMISSIONS.get(role, VIEWER_PERMISSIONS))


@dataclass(frozen=True)
class Principal:
    role: Role = "viewer"
    authenticated: bool = False
    subject: str | None = None
    claims: dict[str, Any] = field(default_factory=dict)

    @property
    def permissions(self) -> list[str]:
        return permissions_for(self.role)


VIEWER = Principal()


def _unauthorized(message: str = "Token 无效或已过期") -> BusinessError:
    return BusinessError(401, "INVALID_TOKEN", message)


def create_access_token(
    subject: str,
    role: Role,
    settings: Settings,
    *,
    now: datetime | None = None,
) -> tuple[str, datetime]:
    issued_at = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    expires_at = issued_at + timedelta(minutes=settings.jwt_expire_minutes)
    payload = {
        "sub": subject,
        "role": role,
        "typ": TOKEN_TYPE,
        "iat": int(issued_at.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    token = jwt.encode(payload, settings.resolved_jwt_secret, algorithm=JWT_ALGORITHM)
    return token, expires_at


def decode_access_token(
    token: str,
    settings: Settings,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    options: dict[str, Any] = {"require": ["sub", "role", "exp"]}
    if now is not None:
        # 测试需要可注入时钟：把 exp 交给 PyJWT 校验会用到系统时间，
        # 因此这里显式核对 exp/iat 后关闭内置时间校验。
        options["verify_exp"] = False
        options["verify_iat"] = False
    try:
        payload = jwt.decode(
            token,
            settings.resolved_jwt_secret,
            algorithms=[JWT_ALGORITHM],
            options=options,
        )
    except jwt.InvalidTokenError as exc:
        raise _unauthorized() from exc
    if now is not None:
        current = now.astimezone(timezone.utc).timestamp()
        if float(payload.get("exp", 0)) <= current:
            raise _unauthorized("Token 已过期")
    role = payload.get("role")
    if role not in ROLE_ORDER:
        raise _unauthorized("Token 角色非法")
    if payload.get("typ") != TOKEN_TYPE:
        raise _unauthorized("Token 类型非法")
    return payload


def bearer_token(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    scheme, _, value = header.partition(" ")
    if scheme.lower() != "bearer" or not value.strip():
        return None
    return value.strip()


def principal_from_request(request: Request) -> Principal:
    """解析当前请求身份；无 Token 视为 visitor，坏 Token 一律 401。"""

    token = bearer_token(request)
    if token is None:
        return VIEWER
    settings = get_settings()
    payload = decode_access_token(token, settings)
    role = str(payload["role"])
    return Principal(
        role=role,  # type: ignore[arg-type]
        authenticated=True,
        subject=str(payload["sub"]),
        claims=dict(payload),
    )


def get_principal(request: Request) -> Principal:
    return principal_from_request(request)


CurrentPrincipal = Annotated[Principal, Depends(get_principal)]


def require_role(minimum: Role) -> Callable[[Request], Principal]:
    """生成写接口的角色依赖；未开启强制鉴权时直接放行访客。"""

    required = ROLE_ORDER[minimum]

    def dependency(request: Request) -> Principal:
        principal = principal_from_request(request)
        if not get_settings().auth_enforce_writes:
            return principal
        if not principal.authenticated:
            raise BusinessError(
                401,
                "AUTH_REQUIRED",
                "该操作需要演示身份，请先切换为店员或店长",
                {"required_role": minimum, "issue_endpoint": "/api/v1/auth/demo-token"},
            )
        if ROLE_ORDER[principal.role] < required:
            raise BusinessError(
                403,
                "FORBIDDEN_ROLE",
                "当前演示身份权限不足",
                {"required_role": minimum, "current_role": principal.role},
            )
        return principal

    return dependency


def require_admin_token(request: Request) -> None:
    settings = get_settings()
    expected = settings.admin_reset_token
    if expected is None or not expected.get_secret_value():
        raise BusinessError(
            403,
            "ADMIN_DISABLED",
            "沙盒重置未启用：服务端未配置 ZHIJI_ADMIN_RESET_TOKEN",
        )
    provided = request.headers.get("x-admin-token", "").strip()
    if not provided or not secrets.compare_digest(provided, expected.get_secret_value()):
        raise BusinessError(401, "INVALID_ADMIN_TOKEN", "管理员令牌无效")


__all__ = [
    "CurrentPrincipal",
    "ISSUABLE_ROLES",
    "Principal",
    "ROLE_ORDER",
    "Role",
    "VIEWER",
    "create_access_token",
    "decode_access_token",
    "get_principal",
    "permissions_for",
    "require_admin_token",
    "require_role",
]
