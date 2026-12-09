"""FastAPI application entrypoint with defensive security middleware and error handling."""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from app.api.router import api_router
from app.core.config import Settings, settings
from app.core.security import InMemoryRateLimiter, classify_rate_bucket, verify_operator_token
from app.schemas.common import ErrorResponse
from app.services.stock_metrics import ApiDomainError


class RequestBodyLimitMiddleware:
    """Reject oversized mutation bodies before buffering them for route handlers."""

    def __init__(self, app: ASGIApp, max_body_bytes: int) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"].upper() not in ("POST", "PUT", "PATCH"):
            await self.app(scope, receive, send)
            return

        async def reject(status_code: int, code: str, message: str) -> None:
            response = JSONResponse(
                status_code=status_code,
                content=ErrorResponse(code=code, message=message, detail=None).model_dump(),
            )
            await response(scope, receive, send)

        raw_length = Headers(scope=scope).get("content-length")
        if raw_length is not None:
            try:
                declared_length = int(raw_length)
            except ValueError:
                await reject(400, "invalid_content_length", "Invalid Content-Length header.")
                return
            if declared_length < 0:
                await reject(400, "invalid_content_length", "Invalid Content-Length header.")
                return
            if declared_length > self.max_body_bytes:
                await reject(
                    413,
                    "payload_too_large",
                    f"Request body exceeds {self.max_body_bytes} byte limit.",
                )
                return

        chunks: list[bytes] = []
        size = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            if message["type"] != "http.request":
                continue
            chunk = message.get("body", b"")
            size += len(chunk)
            if size > self.max_body_bytes:
                await reject(
                    413,
                    "payload_too_large",
                    f"Request body exceeds {self.max_body_bytes} byte limit.",
                )
                return
            chunks.append(chunk)
            if not message.get("more_body", False):
                break

        body = b"".join(chunks)
        body_sent = False

        async def replay_body() -> dict[str, object]:
            nonlocal body_sent
            if body_sent:
                return {"type": "http.disconnect"}
            body_sent = True
            return {"type": "http.request", "body": body, "more_body": False}

        await self.app(scope, replay_body, send)


def create_app(app_settings: Settings | None = None) -> FastAPI:
    """Build and configure the FastAPI application instance."""
    cfg = app_settings or settings
    cfg.validate_startup_security()
    is_prod = cfg.environment.strip().lower() == "production"
    show_docs = cfg.expose_docs if cfg.expose_docs is not None else (not is_prod)

    application = FastAPI(
        title=cfg.app_name,
        version=cfg.app_version,
        description="Medicine supply intelligence API for Stock Sense.",
        docs_url="/docs" if show_docs else None,
        redoc_url="/redoc" if show_docs else None,
        openapi_url="/openapi.json" if show_docs else None,
    )
    limiter = InMemoryRateLimiter()
    application.state.rate_limiter = limiter
    application.state.settings = cfg

    @application.middleware("http")
    async def security_and_abuse_middleware(request: Request, call_next):
        # 1. Server-side operator key enforcement on mutations when configured or in production
        if request.method.upper() in ("POST", "PUT", "PATCH", "DELETE") and cfg.operator_api_key:
            ok_auth = verify_operator_token(
                expected_key=cfg.operator_api_key,
                authorization_header=request.headers.get("authorization"),
                operator_header=request.headers.get("x-operator-key"),
            )
            if not ok_auth:
                return JSONResponse(
                    status_code=401,
                    content=ErrorResponse(
                        code="authentication_required",
                        message="Valid operator credentials are required for state-changing requests.",
                        detail=None,
                    ).model_dump(),
                    headers={"WWW-Authenticate": "Bearer"},
                )

        # 2. Process-local in-memory rate limiting calibrated per endpoint sensitivity
        if cfg.rate_limit_enabled and request.method.upper() != "OPTIONS":
            client_ip = request.client.host if request.client else "unknown"
            bucket, limit = classify_rate_bucket(request.method, request.url.path)
            allowed, retry_after = limiter.check(
                client_ip=client_ip,
                bucket=bucket,
                limit=limit,
                window_seconds=60,
            )
            if not allowed:
                return JSONResponse(
                    status_code=429,
                    content=ErrorResponse(
                        code="rate_limit_exceeded",
                        message="Rate limit exceeded. Retry after cooldown.",
                        detail=None,
                    ).model_dump(),
                    headers={"Retry-After": str(retry_after)},
                )

        response = await call_next(request)

        # 3. Security headers (CSP tailored to avoid breaking local Swagger docs if enabled in dev)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if request.url.path not in ("/docs", "/redoc", "/openapi.json"):
            response.headers.setdefault(
                "Content-Security-Policy",
                "default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
            )
        if is_prod and request.url.scheme == "https":
            response.headers.setdefault(
                "Strict-Transport-Security",
                "max-age=31536000; includeSubDomains",
            )
        return response

    application.add_middleware(
        RequestBodyLimitMiddleware,
        max_body_bytes=cfg.max_request_body_bytes,
    )

    # Outer CORSMiddleware ensures CORS headers appear even on 401/413/429 responses
    application.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "X-Operator-Key"],
    )

    @application.exception_handler(ApiDomainError)
    async def handle_api_domain_error(_request: Request, exc: ApiDomainError) -> JSONResponse:
        payload = ErrorResponse(code=exc.code, message=exc.message, detail=exc.detail)
        return JSONResponse(status_code=exc.status_code, content=payload.model_dump())

    @application.exception_handler(RequestValidationError)
    async def handle_validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
        first_err = exc.errors()[0] if exc.errors() else {}
        loc = ".".join(str(part) for part in first_err.get("loc", ()))
        msg = first_err.get("msg", "Request validation failed.")
        payload = ErrorResponse(
            code="validation_error",
            message=f"Invalid input{f' ({loc})' if loc else ''}: {msg}",
            detail=None,
        )
        return JSONResponse(status_code=422, content=payload.model_dump())

    @application.exception_handler(SQLAlchemyError)
    async def handle_sqlalchemy_error(_request: Request, exc: SQLAlchemyError) -> JSONResponse:
        msg = str(exc).lower()
        if "readonly database" in msg or "attempt to write a readonly" in msg:
            payload = ErrorResponse(
                code="database_read_only",
                message="Database is running in strict read-only verification mode.",
                detail=None,
            )
            return JSONResponse(status_code=403, content=payload.model_dump())
        payload = ErrorResponse(
            code="database_error",
            message="Operational database query failed.",
            detail=None,
        )
        return JSONResponse(status_code=500, content=payload.model_dump())

    @application.get("/", tags=["meta"])
    def read_root() -> dict[str, str]:
        """Return basic service metadata."""
        meta = {
            "service": cfg.app_name,
            "version": cfg.app_version,
            "status": "ok",
            "health_url": "/health",
        }
        if show_docs:
            meta["docs_url"] = "/docs"
        return meta

    @application.get("/health", tags=["health"])
    def health_check() -> dict[str, str]:
        """Return service health status."""
        return {
            "status": "ok",
            "service": cfg.app_name,
            "version": cfg.app_version,
            "environment": cfg.environment,
        }

    @application.get(f"{cfg.api_prefix}/health", tags=["health"])
    def api_health_check() -> dict[str, str]:
        """Return API health status."""
        return {
            "status": "healthy",
            "service": cfg.app_name,
        }

    application.include_router(api_router, prefix=cfg.api_prefix)

    return application


app = create_app()
