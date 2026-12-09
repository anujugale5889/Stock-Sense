"""Security hardening tests (disposable SQLite only): auth, rate limits, CORS, headers, payload caps, XSS/SQLi/CSV."""

from collections.abc import Generator
from pathlib import Path

from fastapi import FastAPI
import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.db.session import get_db
from app.main import create_app
from tests.conftest import asgi_get, asgi_request


def test_settings_rejects_wildcard_cors_and_unauthenticated_production() -> None:
    """Wildcard CORS must fail everywhere and production must require a >=32-char operator key."""
    with pytest.raises(ValueError, match="non-wildcard"):
        Settings(cors_origins=["*"])

    with pytest.raises(ValueError, match="OPERATOR_API_KEY"):
        cfg = Settings(environment="production", operator_api_key="too-short")
        cfg.validate_startup_security()

    valid_prod = Settings(
        environment="production",
        operator_api_key="prod-secret-token-with-at-least-32-chars",
        cors_origins=["https://stock-sense.example.org"],
    )
    valid_prod.validate_startup_security()


def test_production_operator_auth_docs_disabled_and_security_headers(
    seeded_api_env: tuple[FastAPI, str, Path, sessionmaker[Session]],
) -> None:
    """Verify server-side auth on mutations, hidden docs in production, tightened CORS, and headers."""
    _orig_app, _db_url, _db_path, factory = seeded_api_env
    prod_cfg = Settings(
        environment="production",
        operator_api_key="super-secret-operator-key-32-characters-min",
        cors_origins=["https://app.stocksense.example"],
    )
    prod_app = create_app(prod_cfg)

    def _override_db() -> Generator[Session, None, None]:
        sess = factory()
        try:
            yield sess
        finally:
            sess.close()

    prod_app.dependency_overrides[get_db] = _override_db
    try:
        # Docs disabled in production
        st_docs, _, _ = asgi_get(prod_app, "/docs")
        assert st_docs == 404

        # Unauthenticated mutation rejected with 401
        st_unauth, hdr_unauth, body_unauth = asgi_request(
            prod_app,
            "POST",
            "/api/procurement/drafts",
            json_body={"facility_id": "phc-04", "medicine_id": "ins", "draft_units": 50},
            headers={"Origin": "https://app.stocksense.example"},
        )
        assert st_unauth == 401
        assert body_unauth["code"] == "authentication_required"
        assert hdr_unauth.get("access-control-allow-origin") == "https://app.stocksense.example"

        # Wrong key rejected with 401
        st_bad, _, _ = asgi_request(
            prod_app,
            "POST",
            "/api/procurement/drafts",
            json_body={"facility_id": "phc-04", "medicine_id": "ins", "draft_units": 50},
            headers={"Authorization": "Bearer wrong-key"},
        )
        assert st_bad == 401

        # Valid Bearer key succeeds + attaches security headers cleanly
        st_ok, hdr_ok, _ = asgi_request(
            prod_app,
            "POST",
            "/api/procurement/drafts",
            json_body={"facility_id": "phc-04", "medicine_id": "ins", "draft_units": 50},
            headers={"Authorization": "Bearer super-secret-operator-key-32-characters-min"},
        )
        assert st_ok == 201
        assert hdr_ok.get("x-content-type-options") == "nosniff"
        assert hdr_ok.get("x-frame-options") == "DENY"
        assert hdr_ok.get("referrer-policy") == "strict-origin-when-cross-origin"
        assert "default-src 'none'" in hdr_ok.get("content-security-policy", "")
        assert "access-control-allow-credentials" not in hdr_ok
    finally:
        prod_app.dependency_overrides.clear()


def test_payload_limit_rate_limit_validation_sqli_and_csv_tab_injection(
    seeded_api_env: tuple[FastAPI, str, Path, sessionmaker[Session]],
) -> None:
    """Verify 413 payload caps, 429 rate limits, strict schema errors, SQLi resistance, and \\t/\\r CSV protection."""
    app, _db_url, _db_path, factory = seeded_api_env

    # 1. Request payload size cap -> 413
    oversized = b'{"batch_number":"' + (b"A" * 270_000) + b'"}'
    st_big, _, body_big = asgi_request(
        app,
        "POST",
        "/api/inventory/receive",
        raw_body=oversized,
    )
    assert st_big == 413
    assert body_big["code"] == "payload_too_large"

    # Chunked bodies without Content-Length are bounded while being read and rejected.
    st_streamed, _, body_streamed = asgi_request(
        app,
        "POST",
        "/api/inventory/receive",
        request_chunks=[b'{"batch_number":"', b"A" * 200_000, b"A" * 70_000, b'"}'],
        include_content_length=False,
        headers={"Transfer-Encoding": "chunked"},
    )
    assert st_streamed == 413
    assert body_streamed["code"] == "payload_too_large"

    # A small chunked body is replayed intact to the route handler.
    st_chunked, _, _ = asgi_request(
        app,
        "POST",
        "/api/procurement/drafts",
        request_chunks=[
            b'{"facility_id":"phc-04",',
            b'"medicine_id":"ins","draft_units":50}',
        ],
        include_content_length=False,
        headers={"Transfer-Encoding": "chunked"},
    )
    assert st_chunked == 201

    # 2. Extra unexpected keys rejected without traceback -> 422
    st_extra, _, body_extra = asgi_request(
        app,
        "POST",
        "/api/procurement/drafts",
        json_body={
            "facility_id": "phc-04",
            "medicine_id": "ins",
            "draft_units": 50,
            "unexpected_admin_flag": True,
        },
    )
    assert st_extra == 422
    assert body_extra["code"] == "validation_error"

    # 3. SQL injection attempt via query/path parameter treated safely as literal text
    st_sqli, _, body_sqli = asgi_get(
        app,
        "/api/inventory",
        {"search": "amx' OR '1'='1'; DROP TABLE daily_consumption; --"},
    )
    assert st_sqli == 200
    assert body_sqli["total"] == 0

    # 4. CSV formula neutralization covers leading tab & carriage return
    with factory() as sess:
        from app.db.models import ActivityLog

        sess.add(
            ActivityLog(
                event_type="security_test",
                title="\t=HYPERLINK(\"http://bad.example\")",
                detail="\r+1+2",
                facility_id="phc-01",
                medicine_id="amx",
            )
        )
        sess.commit()

    st_csv, _, csv_text = asgi_request(
        app,
        "GET",
        "/api/reports/export",
        query_params={"kind": "activity_log"},
        parse_json=False,
    )
    assert st_csv == 200
    assert "'\t=HYPERLINK" in csv_text
    assert "'\r+1+2" in csv_text

    # 5. Rate limiter triggers 429 cleanly on mutation burst without blocking unrelated tests
    app.state.rate_limiter.reset()
    statuses = []
    for _ in range(32):
        st, hdrs, _ = asgi_request(
            app,
            "POST",
            "/api/procurement/drafts",
            json_body={"facility_id": "phc-01", "medicine_id": "amx", "draft_units": 10},
        )
        statuses.append((st, hdrs.get("retry-after")))
    assert statuses[-1][0] == 429
    assert statuses[-1][1] is not None
    app.state.rate_limiter.reset()
