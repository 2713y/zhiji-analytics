import base64
import hashlib
import hmac
from io import BytesIO

import qrcode
from qrcode.constants import ERROR_CORRECT_Q

from backend.app.core.errors import BusinessError

QR_PREFIX = "ZJ1"
SIGNATURE_BYTES = 16


def sign_public_id(public_id: str, secret: str) -> str:
    message = f"{QR_PREFIX}.{public_id}".encode("utf-8")
    digest = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest[:SIGNATURE_BYTES]).decode("ascii").rstrip("=")


def build_qr_payload(public_id: str, secret: str) -> str:
    return f"{QR_PREFIX}.{public_id}.{sign_public_id(public_id, secret)}"


def verify_qr_payload(payload: str, secret: str) -> str:
    parts = payload.split(".")
    if len(parts) != 3 or parts[0] != QR_PREFIX or not parts[1] or not parts[2]:
        raise BusinessError(400, "INVALID_QR", "二维码格式无效")
    public_id, signature = parts[1], parts[2]
    expected = sign_public_id(public_id, secret)
    if not hmac.compare_digest(signature, expected):
        raise BusinessError(400, "INVALID_QR_SIGNATURE", "二维码签名验证失败")
    return public_id


def qr_png_data_url(payload: str) -> str:
    code = qrcode.QRCode(
        error_correction=ERROR_CORRECT_Q,
        box_size=10,
        border=4,
    )
    code.add_data(payload)
    code.make(fit=True)
    image = code.make_image(fill_color="black", back_color="white")
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    return f"data:image/png;base64,{encoded}"
