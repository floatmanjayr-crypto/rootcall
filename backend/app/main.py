"""VoIP Platform Main Application"""
import logging
from fastapi import FastAPI, Request, Depends
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from app.config import settings
from app.security_http import SecurityHeadersMiddleware, allowed_origins
from app.database import engine, Base
from app.deployment_checks import log_deployment_readiness, register_error_handlers
from app.activation_worker import embedded_enabled, start_embedded
from app.services.customer_onboarding import automated_onboarding_enabled
from app.schema_upgrade import auto_migrate_enabled, upgrade_schema
from threading import Event
from app.core.deps import require_operator
from sqlalchemy import inspect, text
from app.routers import rootcall_portal
from app.routers import payments, number_management, auth, admin
from app.routers import live_calls, onboarding, trusted_inbound, legal, support, forwarding, push

# Import routers
from app.routers import (
    provision_inbound,
    telnyx_webhooks,
    texml,
    retell,
    auto_retell,
    client_onboarding,
    outbound_calls
)
from app.routers import telnyx as telnyx_router
from app.routers import bulk as bulk_router
from app.routers.retell_inbound import router as retell_inbound_router
from app.api.v1 import provision_finalize
from app.routers import agent_templates
from app.routers.rootcall_screen import router as rootcall_screen_router

# Create database tables

# Initialize FastAPI
app = FastAPI(
    title="VoIP Platform API",
    description="Complete VoIP platform with conversational AI",
    version="1.0.0",
    # The interactive docs list every endpoint. Off unless DEBUG is on.
    docs_url="/docs" if settings.DEBUG else None,
    redoc_url="/redoc" if settings.DEBUG else None,
    openapi_url="/openapi.json" if settings.DEBUG else None,
)
register_error_handlers(app)


@app.on_event("startup")
def apply_pending_schema_upgrades():
    # Runs first so the readiness check and activation runner see the upgraded schema.
    if auto_migrate_enabled() and engine.dialect.name == "postgresql":
        upgrade_schema(engine)


@app.on_event("startup")
def warn_about_unsigned_webhooks():
    from app.services.telnyx_signature import enforced
    if not enforced():
        logging.getLogger(__name__).warning(
            "TELNYX_PUBLIC_KEY is not set, so Telnyx webhooks are NOT being verified. "
            "Set it on Render (Telnyx Mission Control > Keys & Credentials > Public Key).")


@app.on_event("startup")
def warn_about_unfilled_legal_details():
    from app.services.legal_documents import unfilled_business_details
    missing = unfilled_business_details()
    if missing:
        logging.getLogger(__name__).warning(
            "Legal documents still show placeholders. Set on Render: %s", ", ".join(missing))


@app.on_event("startup")
def report_deployment_readiness():
    log_deployment_readiness(engine, settings.APP_BASE_URL, settings)


_activation_stop = Event()


@app.on_event("startup")
def start_embedded_activation():
    if embedded_enabled() and engine.dialect.name in {"postgresql", "sqlite"}:
        _activation_stop.clear()
        start_embedded(_activation_stop)


@app.on_event("shutdown")
def stop_embedded_activation():
    _activation_stop.set()


@app.on_event("startup")
def ensure_rootcall_voice_column():
    """Add the voice preference column to existing customer configurations."""
    try:
        inspector = inspect(engine)
        if inspector.has_table("rootcall_configs"):
            columns = {column["name"] for column in inspector.get_columns("rootcall_configs")}
            if "voice_id" not in columns:
                with engine.begin() as connection:
                    connection.execute(text(
                        "ALTER TABLE rootcall_configs ADD COLUMN voice_id VARCHAR "
                        "NOT NULL DEFAULT '11labs-Adrian'"
                    ))
    except Exception:
        import logging
        logging.getLogger(__name__).exception("RootCall voice preference migration failed")
        raise

# CORS: only our own sites may call the API from a browser. Phone apps and
# webhooks are not browsers, so they are unaffected. Add more with CORS_ORIGINS.
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins(settings.APP_BASE_URL),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept"],
)
app.add_middleware(SecurityHeadersMiddleware)

# Mount static files FIRST - before routers
app.mount("/static", StaticFiles(directory="static"), name="static")

# Include all routers
app.include_router(telnyx_webhooks.router)
app.include_router(texml.router)
app.include_router(retell.router)
app.include_router(retell_inbound_router)
app.include_router(auto_retell.router)
app.include_router(provision_inbound.router, dependencies=[Depends(require_operator)])
app.include_router(client_onboarding.router, dependencies=[Depends(require_operator)])
app.include_router(telnyx_router.router)
app.include_router(bulk_router.router, dependencies=[Depends(require_operator)])
app.include_router(provision_finalize.router, dependencies=[Depends(require_operator)])
app.include_router(outbound_calls.router, dependencies=[Depends(require_operator)])
app.include_router(rootcall_portal.router)
app.include_router(agent_templates.router, dependencies=[Depends(require_operator)])
app.include_router(rootcall_screen_router)  # RootCall Call Screening
app.include_router(payments.router)
app.include_router(number_management.router)
app.include_router(auth.router)
app.include_router(admin.router)
app.include_router(live_calls.router)
app.include_router(onboarding.router)
app.include_router(trusted_inbound.router)
app.include_router(legal.router)
app.include_router(support.router)
app.include_router(forwarding.router)
app.include_router(push.router)

@app.get("/")
async def root():
    return {
        "message": "VoIP Platform API",
        "status": "running",
        "version": "1.0.0"
    }

@app.get("/health")
async def health():
    return {"status": "ok"}

@app.get("/login.html", include_in_schema=False)
def login_redirect():
    return RedirectResponse(url="/static/login.html")

@app.get("/sw.js", include_in_schema=False)
def service_worker():
    # Served from the site root so it can control every page. Never cached, so updates apply at once.
    return FileResponse("static/sw.js", media_type="application/javascript",
                        headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})


@app.get("/manifest.webmanifest", include_in_schema=False)
def web_manifest():
    return FileResponse("static/manifest.webmanifest", media_type="application/manifest+json")


@app.get("/favicon.ico", include_in_schema=False)
def favicon_redirect():
    return RedirectResponse(url="/static/favicon.svg", status_code=301)

@app.get("/onboarding.html", include_in_schema=False)
def onboarding_redirect():
    return RedirectResponse(url="/static/onboarding.html")

@app.get("/client-portal.html", include_in_schema=False)
def portal_redirect():
    return RedirectResponse(url="/static/client-portal.html")

@app.get("/success.html", include_in_schema=False)
def success_redirect(request: Request):
    query = f"?{request.url.query}" if request.url.query else ""
    page = "onboarding" if automated_onboarding_enabled() else "success"
    return RedirectResponse(url=f"/static/{page}.html{query}")

@app.get("/forgot-password.html", include_in_schema=False)
def forgot_password_redirect():
    return RedirectResponse(url="/static/forgot-password.html")

@app.get("/reset-password.html", include_in_schema=False)
def reset_password_redirect(request: Request):
    query = f"?{request.url.query}" if request.url.query else ""
    return RedirectResponse(url=f"/static/reset-password.html{query}")

@app.get("/privacy.html", include_in_schema=False)
def privacy_redirect():
    return RedirectResponse(url="/static/privacy.html")

@app.get("/agreements.html", include_in_schema=False)
def agreements_redirect():
    return RedirectResponse(url="/static/agreements.html")


@app.get("/terms.html", include_in_schema=False)
def terms_redirect():
    return RedirectResponse(url="/static/terms.html")

if __name__ == "__main__":
    import uvicorn
    # FIXED: Host is 0.0.0.0 and Port is 8000
    uvicorn.run(app, host="0.0.0.0", port=8000)