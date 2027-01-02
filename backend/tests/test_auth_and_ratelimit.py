"""公网沙盒鉴权、限流与 LLM 额度熔断的回归测试。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from backend.app.core.auth import (
    create_access_token,
    decode_access_token,
    permissions_for,
)
from backend.app.core.config import Settings, get_settings
from backend.app.core.errors import BusinessError
from backend.app.core.llm import DailyLLMQuota
from backend.app.core.ratelimit import client_identity, reset_limiters, write_rate_limit


def _settings(**overrides: object) -> Settings:
    base = {
        "database_url": "sqlite+pysqlite:///:memory:",
        "qr_secret": "pytest-only-secret",
    }
    return Settings(_env_file=None, **{**base, **overrides})  # type: ignore[arg-type]


def _request(
    ip: str = "10.0.0.8",
    token: str | None = None,
    extra_headers: dict[str, str] | None = None,
) -> Request:
    headers: list[tuple[bytes, bytes]] = []
    if token is not None:
        headers.append((b"authorization", f"Bearer {token}".encode()))
    if extra_headers is not None:
        for key, value in extra_headers.items():
            headers.append((key.lower().encode("ascii"), value.encode("ascii")))
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/scan-events",
            "headers": headers,
            "client": (ip, 49876),
        }
    )


@pytest.fixture
def strict_auth(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("ZHIJI_AUTH_ENFORCE_WRITES", "true")
    monkeypatch.setenv("ZHIJI_RATE_LIMIT_ENABLED", "false")
    get_settings.cache_clear()
    reset_limiters()
    try:
        yield
    finally:
        get_settings.cache_clear()
        reset_limiters()


def test_demo_token_issues_staff_and_manager_roles(client: TestClient) -> None:
    staff = client.post("/api/v1/auth/demo-token", json={"role": "staff"})
    assert staff.status_code == 200
    payload = staff.json()
    assert payload["token_type"] == "bearer"
    assert payload["role"] == "staff"
    assert "scan:write" in payload["permissions"]
    assert "garments:write" not in payload["permissions"]

    manager = client.post("/api/v1/auth/demo-token", json={"role": "manager"})
    assert manager.status_code == 200
    assert "garments:write" in manager.json()["permissions"]

    admin = client.post("/api/v1/auth/demo-token", json={"role": "admin"})
    assert admin.status_code == 422


def test_me_returns_viewer_without_token_and_role_with_token(client: TestClient) -> None:
    anonymous = client.get("/api/v1/auth/me")
    assert anonymous.status_code == 200
    assert anonymous.json()["role"] == "viewer"
    assert anonymous.json()["authenticated"] is False

    token = client.post("/api/v1/auth/demo-token", json={"role": "manager"}).json()[
        "access_token"
    ]
    identified = client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}
    )
    assert identified.status_code == 200
    body = identified.json()
    assert body["role"] == "manager"
    assert body["authenticated"] is True
    assert body["subject"].startswith("demo-manager-")


def test_tampered_and_expired_tokens_are_rejected(client: TestClient) -> None:
    token = client.post("/api/v1/auth/demo-token", json={"role": "staff"}).json()[
        "access_token"
    ]
    tampered = client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {token}x"}
    )
    assert tampered.status_code == 401
    assert tampered.json()["code"] == "INVALID_TOKEN"
    assert set(tampered.json()) == {"code", "message", "details"}

    settings = _settings()
    fresh, expires_at = create_access_token("demo-staff-x", "staff", settings)
    decode_access_token(fresh, settings)  # 未过期时可用
    with pytest.raises(BusinessError) as excinfo:
        decode_access_token(fresh, settings, now=expires_at + timedelta(seconds=1))
    assert excinfo.value.code == "INVALID_TOKEN"


def test_permissions_matrix_matches_spec() -> None:
    assert set(permissions_for("viewer")) >= {"garments:read", "assistant:query", "scan:demo"}
    assert "scan:write" not in permissions_for("viewer")
    assert {"scan:write", "orders:write"} <= set(permissions_for("staff"))
    assert "garments:write" not in permissions_for("staff")
    assert "garments:write" in permissions_for("manager")
    assert "admin:reset" in permissions_for("admin")


def test_write_endpoints_enforce_roles_when_enabled(
    client: TestClient, strict_auth: None
) -> None:
    payload = {
        "event_id": "8f14e45f-ceea-467a-9f6b-1b1d1e2d3c4b",
        "code": "ZJ1.fake.signature",
        "action": "STOCK_IN",
        "occurred_at": datetime(2026, 3, 1, tzinfo=timezone.utc).isoformat(),
    }
    anonymous = client.post("/api/v1/scan-events", json=payload)
    assert anonymous.status_code == 401
    assert anonymous.json()["code"] == "AUTH_REQUIRED"

    viewer_token, _ = create_access_token("demo-viewer", "viewer", get_settings())
    forbidden = client.post(
        "/api/v1/scan-events",
        json={**payload, "event_id": "8f14e45f-ceea-467a-9f6b-1b1d1e2d3c4c"},
        headers={"Authorization": f"Bearer {viewer_token}"},
    )
    assert forbidden.status_code == 403
    assert forbidden.json()["code"] == "FORBIDDEN_ROLE"

    staff_token, _ = create_access_token("demo-staff", "staff", get_settings())
    allowed = client.post(
        "/api/v1/scan-events",
        json={**payload, "event_id": "8f14e45f-ceea-467a-9f6b-1b1d1e2d3c4d"},
        headers={"Authorization": f"Bearer {staff_token}"},
    )
    # 仅验证鉴权放行：二维码是伪造的，因此业务层返回 400 INVALID_QR_SIGNATURE。
    assert allowed.status_code == 400
    assert allowed.json()["code"] == "INVALID_QR_SIGNATURE"

    manager_token, _ = create_access_token("demo-manager", "manager", get_settings())
    garment = client.post(
        "/api/v1/garments",
        json={
            "type_id": 1,
            "size": "M",
            "color": "月白",
            "purchase_date": "2026-01-01",
        },
        headers={"Authorization": f"Bearer {manager_token}"},
    )
    assert garment.status_code == 201


def test_staff_cannot_create_garments(client: TestClient, strict_auth: None) -> None:
    token, _ = create_access_token("demo-staff-2", "staff", get_settings())
    response = client.post(
        "/api/v1/garments",
        json={
            "type_id": 1,
            "size": "L",
            "color": "黛蓝",
            "purchase_date": "2026-01-02",
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN_ROLE"


def test_sliding_window_raises_rate_limited(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ZHIJI_RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("ZHIJI_RATE_LIMIT_WRITE_PER_MIN", "2")
    get_settings.cache_clear()
    reset_limiters()
    try:
        request = _request("203.0.113.7")
        write_rate_limit(request)
        write_rate_limit(request)
        with pytest.raises(BusinessError) as excinfo:
            write_rate_limit(request)
        error = excinfo.value
        assert error.status_code == 429
        assert error.code == "RATE_LIMITED"
        assert error.details is not None
        assert error.details["limit"] == 2
        # 不同来源 IP 独立计数
        write_rate_limit(_request("203.0.113.8"))
    finally:
        get_settings.cache_clear()
        reset_limiters()


def test_spoofed_x_forwarded_for_cannot_bypass_rate_limit_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ZHIJI_RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("ZHIJI_RATE_LIMIT_WRITE_PER_MIN", "2")
    monkeypatch.delenv("ZHIJI_TRUST_PROXY_HEADERS", raising=False)
    get_settings.cache_clear()
    reset_limiters()
    try:
        write_rate_limit(
            _request("203.0.113.7", extra_headers={"X-Forwarded-For": "198.51.100.1"})
        )
        write_rate_limit(
            _request("203.0.113.7", extra_headers={"X-Forwarded-For": "198.51.100.2"})
        )
        with pytest.raises(BusinessError) as excinfo:
            write_rate_limit(
                _request("203.0.113.7", extra_headers={"X-Forwarded-For": "198.51.100.3"})
            )
        assert excinfo.value.status_code == 429
        assert excinfo.value.code == "RATE_LIMITED"
    finally:
        get_settings.cache_clear()
        reset_limiters()


def test_trusted_proxy_headers_only_honored_from_trusted_peer_cidrs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ZHIJI_TRUST_PROXY_HEADERS", "true")
    get_settings.cache_clear()
    try:
        # 公网直连来源伪造 X-Forwarded-For 时必须忽略转发头，仍按直连来源计数
        assert (
            client_identity(
                _request(
                    "203.0.113.9",
                    extra_headers={"X-Forwarded-For": "198.51.100.50"},
                )
            )
            == "203.0.113.9"
        )
        # 本机反代（127.0.0.1）转发的客户端 IP 予以采信
        assert (
            client_identity(
                _request(
                    "127.0.0.1",
                    extra_headers={"X-Forwarded-For": "198.51.100.50, 127.0.0.1"},
                )
            )
            == "198.51.100.50"
        )
        # Docker 网桥反代（172.18.0.1）转发的 IPv6 地址会规范化
        assert (
            client_identity(
                _request(
                    "172.18.0.1",
                    extra_headers={
                        "X-Forwarded-For": "2001:0db8:0000:0000:0000:0000:0000:0001"
                    },
                )
            )
            == "2001:db8::1"
        )
        # 非法格式转发头回落到可信代理直连地址，避免脏字符污染限流键
        assert (
            client_identity(
                _request(
                    "127.0.0.1",
                    extra_headers={"X-Forwarded-For": "not-an-ip"},
                )
            )
            == "127.0.0.1"
        )
    finally:
        get_settings.cache_clear()


def test_rate_limited_response_uses_standard_envelope(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ZHIJI_RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("ZHIJI_RATE_LIMIT_WRITE_PER_MIN", "1")
    get_settings.cache_clear()
    reset_limiters()
    try:
        first = client.post(
            "/api/v1/scan-events",
            json={
                "event_id": "0f8fad5b-d9cb-469f-a165-70867728950e",
                "code": "ZJ1.unknown.signature",
                "action": "STOCK_IN",
                "occurred_at": datetime(2026, 3, 1, tzinfo=timezone.utc).isoformat(),
            },
        )
        assert first.status_code == 400
        second = client.post(
            "/api/v1/scan-events",
            json={
                "event_id": "7c9e6679-7425-40de-944b-e07fc1f90ae7",
                "code": "ZJ1.unknown.signature",
                "action": "STOCK_IN",
                "occurred_at": datetime(2026, 3, 1, tzinfo=timezone.utc).isoformat(),
            },
        )
        assert second.status_code == 429
        body = second.json()
        assert body["code"] == "RATE_LIMITED"
        assert set(body) == {"code", "message", "details"}
    finally:
        get_settings.cache_clear()
        reset_limiters()


def test_daily_llm_quota_trips_into_rule_engine() -> None:
    quota = DailyLLMQuota(limit=2)
    assert quota.try_acquire() is True
    assert quota.try_acquire() is True
    assert quota.try_acquire() is False

    unlimited = DailyLLMQuota(limit=0)
    for _ in range(50):
        assert unlimited.try_acquire() is True
    assert unlimited.snapshot()["unlimited"] is True


def test_assistant_falls_back_to_rules_when_quota_exhausted(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.app.core import llm as llm_module

    monkeypatch.setattr(llm_module.llm_budget, "limit", 0, raising=False)
    monkeypatch.setattr(llm_module.llm_budget, "try_acquire", lambda: False)
    response = client.post(
        "/api/v1/assistant/query", json={"question": "今年经营概况如何？"}
    )
    assert response.status_code == 200
    assert response.json()["intent"] in {"overview", None}


def test_admin_reset_requires_token(client: TestClient) -> None:
    missing = client.post("/api/v1/admin/sandbox-reset")
    assert missing.status_code == 401
    assert missing.json()["code"] == "INVALID_ADMIN_TOKEN"

    wrong = client.post(
        "/api/v1/admin/sandbox-reset", headers={"X-Admin-Token": "nope"}
    )
    assert wrong.status_code == 401

    status = client.get(
        "/api/v1/admin/sandbox-status", headers={"X-Admin-Token": "pytest-admin-token"}
    )
    assert status.status_code == 200
    snapshot = status.json()
    # 内存测试库只种了服装与事件，没有订单，因此业务数据标记为 False。
    assert snapshot["has_business_data"] is False
    assert snapshot["revision"] == 1


def test_admin_reset_disabled_without_configured_token(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ZHIJI_ADMIN_RESET_TOKEN", "")
    get_settings.cache_clear()
    try:
        response = client.post(
            "/api/v1/admin/sandbox-reset", headers={"X-Admin-Token": "anything"}
        )
        assert response.status_code == 403
        assert response.json()["code"] == "ADMIN_DISABLED"
    finally:
        get_settings.cache_clear()
