"""Protected HTTPS staging entry point. Never use this for production data."""
import base64
import binascii
import os
import secrets
from fastapi.responses import PlainTextResponse
from .main import app
from .db import MODE

public_demo = os.environ.get("PUBLIC_DEMO") == "1"
password = os.environ.get("PREVIEW_PASSWORD", "")
if MODE != "demo" or (not public_demo and len(password) < 24):
    raise RuntimeError("Protected preview requires demo mode and a strong PREVIEW_PASSWORD")
expected = ("barior:" + password).encode("utf-8")

@app.middleware("http")
async def require_preview_access(request, call_next):
    if not public_demo and request.url.path != "/health":
        header = request.headers.get("authorization", "")
        scheme, _, encoded = header.partition(" ")
        try:
            supplied = base64.b64decode(encoded, validate=True) if scheme.lower() == "basic" else b""
        except (ValueError, binascii.Error):
            supplied = b""
        if not secrets.compare_digest(supplied, expected):
            return PlainTextResponse(
                "BARIOR Business OS — protected demo. Enter preview credentials.",
                status_code=401,
                headers={"WWW-Authenticate": 'Basic realm="BARIOR Preview", charset="UTF-8"', "Cache-Control": "no-store"},
            )
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    for i, (key, value) in enumerate(response.raw_headers):
        if key.lower() == b"set-cookie" and b"; secure" not in value.lower():
            response.raw_headers[i] = (key, value + b"; Secure")
    return response
