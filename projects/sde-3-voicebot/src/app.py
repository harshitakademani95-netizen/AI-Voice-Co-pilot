"""FastAPI Application factory, lifecycle validation, and route configuration."""
import os
from pathlib import Path
import sys

# Ensure src root is in sys.path for submodule resolution
_current_dir = Path(__file__).resolve().parent
_project_root = _current_dir.parent
if str(_current_dir) not in sys.path:
    sys.path.insert(0, str(_current_dir))
if str(_project_root) not in sys.path:
    sys.path.insert(0, str(_project_root))

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from src.config import settings, validate_configuration
from src.core.errors import AppError
from src.core.logging_config import configure_logging
from src.core.middleware import (
    LocalAuthorizationMiddleware,
    PayloadSizeLimitMiddleware,
    RateLimitMiddleware,
    RequestCorrelationMiddleware,
    app_error_handler,
    handle_unhandled_exception,
    http_exception_handler,
    validation_exception_handler,
)
from src.core.security import install_redacting_log_filter
from src.routes.approvals import router as approvals_router
from src.routes.gateways import router as gateways_router
from src.routes.health import router as health_router
from src.routes.reasoning import router as reasoning_router
from src.routes.sessions import router as sessions_router


def create_app() -> FastAPI:
    """Builds and configures the FastAPI application instance."""
    # Configure structured logging
    configure_logging()
    install_redacting_log_filter()

    # Validate startup configuration (fail fast)
    validate_configuration(settings)

    app = FastAPI(
        title=settings.app_name,
        version=settings.version,
        description="AI Voice Co-Pilot Backend — Week 4 Hardened Sessions, Gateways, Security & SSE Streaming",
        docs_url="/docs",
        redoc_url="/redoc",
    )

    # 1. Register Middlewares (LIFO order: CORSMiddleware / RequestCorrelationMiddleware outermost)
    app.add_middleware(PayloadSizeLimitMiddleware)
    app.add_middleware(RateLimitMiddleware)
    app.add_middleware(LocalAuthorizationMiddleware)
    app.add_middleware(RequestCorrelationMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://127.0.0.1:8000", "http://localhost:8000", "null"],
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"],
        allow_headers=["*"],
    )

    # 2. Register exception handlers for typed error envelopes
    app.add_exception_handler(AppError, app_error_handler)
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
    app.add_exception_handler(Exception, handle_unhandled_exception)

    # 3. Mount routes under both root and /api/v1
    # Health and readiness routes
    app.include_router(health_router)
    app.include_router(health_router, prefix=settings.api_prefix)

    # Session routes
    app.include_router(sessions_router)
    app.include_router(sessions_router, prefix=settings.api_prefix)

    # Reasoning and Interactive Dashboard routes
    app.include_router(reasoning_router)

    # Approvals & Tool Safety Gate routes
    app.include_router(approvals_router)
    app.include_router(approvals_router, prefix=settings.api_prefix)

    # Audio, Transcription, Reasoning & Workflow Gateways and Full Pipeline
    app.include_router(gateways_router)
    app.include_router(gateways_router, prefix=settings.api_prefix)

    # 4. Mount frontend web dashboard if available
    web_dir = _project_root / "web"
    if web_dir.exists():
        app.mount("/ui", StaticFiles(directory=str(web_dir), html=True), name="ui")

    from fastapi.responses import RedirectResponse

    @app.get("/", include_in_schema=False)
    async def root_redirect():
        return RedirectResponse(url="/ui/")

    from fastapi.openapi.utils import get_openapi

    def custom_openapi():
        if app.openapi_schema:
            return app.openapi_schema
        schema = get_openapi(
            title=app.title,
            version=app.version,
            description=app.description,
            routes=app.routes,
        )
        components = schema.setdefault("components", {})
        security_schemes = components.setdefault("securitySchemes", {})
        security_schemes["ApiKeyHeader"] = {
            "type": "apiKey",
            "in": "header",
            "name": "X-API-Key",
            "description": "Local authorization key header (optional in local mock_mode; required outside localhost or when strict auth is enabled).",
        }
        security_schemes["BearerAuth"] = {
            "type": "http",
            "scheme": "bearer",
            "description": "Bearer token authorization header matching BACKEND_API_KEY.",
        }

        exempt_prefixes = ("/health", "/ready", "/api/v1/health", "/api/v1/ready", "/docs", "/redoc", "/openapi.json")
        for path, methods in schema.get("paths", {}).items():
            if path in exempt_prefixes or path == "/":
                continue
            for method_name, op in methods.items():
                if method_name.lower() in ("get", "post", "put", "delete", "patch") and isinstance(op, dict):
                    op.setdefault("security", [{"ApiKeyHeader": []}, {"BearerAuth": []}, {}])

        app.openapi_schema = schema
        return app.openapi_schema

    app.openapi = custom_openapi

    return app


app = create_app()
