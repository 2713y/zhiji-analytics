import base64
import hashlib
import hmac

import pytest

from backend.app.core.errors import BusinessError
from backend.app.core.qr import build_qr_payload, qr_png_data_url, verify_qr_payload


def test_payload_uses_hmac_sha256_short_urlsafe_signature() -> None:
    payload = build_qr_payload("g00000001", "test-secret")
    expected_digest = hmac.new(b"test-secret", b"ZJ1.g00000001", hashlib.sha256).digest()[:16]
    expected_signature = base64.urlsafe_b64encode(expected_digest).decode("ascii").rstrip("=")

    assert payload == f"ZJ1.g00000001.{expected_signature}"
    assert verify_qr_payload(payload, "test-secret") == "g00000001"


@pytest.mark.parametrize(
    "payload",
    [
        "",
        "ZJ1.g00000001",
        "BAD.g00000001.signature",
        "ZJ1..signature",
        "ZJ1.g00000001.invalid-signature",
    ],
)
def test_verify_rejects_invalid_payload_or_signature(payload: str) -> None:
    with pytest.raises(BusinessError) as caught:
        verify_qr_payload(payload, "test-secret")

    assert caught.value.status_code == 400
    assert caught.value.code in {"INVALID_QR", "INVALID_QR_SIGNATURE"}


def test_qr_data_url_contains_png_bytes() -> None:
    data_url = qr_png_data_url("ZJ1.g00000001.test")
    prefix = "data:image/png;base64,"

    assert data_url.startswith(prefix)
    png = base64.b64decode(data_url[len(prefix) :])
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    assert len(png) > 500
