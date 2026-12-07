"""Browser-facing HTTP hardening: CORS origins and security headers."""
import os
from urllib.parse import urlparse

from starlette.middleware.base import BaseHTTPMiddleware

DEFAULT_ORIGINS = (
    "https://rootcaller.com",
    "https://www.rootcaller.com",
    "https://rootcall.onrender.com",
)


def allowed_origins(app_base_url: str = "") -> list[str]:
    origins = list(DEFAULT_ORIGINS)
    parsed = urlparse(app_base_url or "")
    if parsed.scheme in ("http", "https") and parsed.netloc:
        origins.append(f"{parsed.scheme}://{parsed.netloc}")
    for extra in os.getenv("CORS_ORIGINS", "").split(","):
        extra = extra.strip().rstrip("/")
        if extra and extra != "*":
            origins.append(extra)
    return list(dict.fromkeys(origins))


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Adds standard protective headers to every response."""

    HEADERS = {
        "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "strict-origin-when-cross-origin",
        "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(self)",
    }

    async def dispatch(self, request, call_next):
        response = await call_next(request)
        for name, value in self.HEADERS.items():
            response.headers.setdefault(name, value)
        return response
