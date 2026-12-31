from uuid import uuid4

from fastapi import APIRouter, Request

from backend.app.core.auth import (
    ISSUABLE_ROLES,
    Principal,
    create_access_token,
    get_principal,
    permissions_for,
)
from backend.app.core.config import get_settings
from backend.app.schemas.auth import DemoTokenRequest, DemoTokenResponse, IdentityResponse

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def _identity(principal: Principal) -> IdentityResponse:
    return IdentityResponse(
        role=principal.role,
        authenticated=principal.authenticated,
        subject=principal.subject,
        permissions=permissions_for(principal.role),
        auth_enforced=get_settings().auth_enforce_writes,
    )


@router.post("/demo-token", response_model=DemoTokenResponse)
def issue_demo_token(payload: DemoTokenRequest | None = None) -> DemoTokenResponse:
    """公网访客一键签发演示 JWT（无需任何账号密码）。"""

    settings = get_settings()
    role = payload.role if payload is not None else "staff"
    if role not in ISSUABLE_ROLES:  # pragma: no cover - Literal 已限制
        role = "staff"
    subject = f"demo-{role}-{uuid4().hex[:8]}"
    token, expires_at = create_access_token(subject, role, settings)
    return DemoTokenResponse(
        access_token=token,
        role=role,
        expires_at=expires_at,
        permissions=permissions_for(role),
    )


@router.get("/me", response_model=IdentityResponse)
def read_identity(request: Request) -> IdentityResponse:
    """解析 Bearer JWT；无 Token 返回 viewer，篡改或过期返回 401 INVALID_TOKEN。"""

    return _identity(get_principal(request))
