from typing import Literal

from pydantic import BaseModel, Field

from backend.app.schemas.garments import ApiDateTime

DemoRole = Literal["viewer", "staff", "manager", "admin"]
IssuableRole = Literal["staff", "manager"]


class DemoTokenRequest(BaseModel):
    role: IssuableRole = Field(
        default="staff",
        description="要签发的演示身份：staff（扫码/开单）或 manager（含新建服装）",
    )


class DemoTokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    role: DemoRole
    expires_at: ApiDateTime
    permissions: list[str]


class IdentityResponse(BaseModel):
    role: DemoRole
    authenticated: bool
    subject: str | None = None
    permissions: list[str]
    auth_enforced: bool
