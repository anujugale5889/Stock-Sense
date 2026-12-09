"""Shared pytest fixtures using isolated temporary file-based SQLite databases."""

import asyncio
from collections.abc import Generator, Sequence
import json
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from alembic import command
from alembic.config import Config
from fastapi import FastAPI
import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import BACKEND_DIR
from app.data_gen.pipeline import seed_operational_database
from app.data_gen.simulator import run_simulation
from app.db.session import create_db_engine, get_db
from app.main import create_app


def make_alembic_config(database_url: str) -> Config:
    """Build an Alembic Config pointing at a specific database URL."""
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", database_url)
    return cfg


def asgi_request(
    application: FastAPI,
    method: str,
    path: str,
    query_params: dict[str, Any] | None = None,
    json_body: Any | None = None,
    *,
    headers: dict[str, str] | None = None,
    raw_body: bytes | None = None,
    request_chunks: Sequence[bytes] | None = None,
    include_content_length: bool = True,
    parse_json: bool = True,
) -> tuple[int, dict[str, str], Any]:
    """Execute an in-process ASGI HTTP request against a FastAPI app without external HTTP clients."""
    encoded_qs = urlencode(
        [(k, str(v)) for k, v in (query_params or {}).items() if v is not None]
    ).encode("ascii")
    if request_chunks is not None:
        body_bytes = b"".join(request_chunks)
    elif raw_body is not None:
        body_bytes = raw_body
    elif json_body is not None:
        body_bytes = json.dumps(json_body).encode("utf-8")
    else:
        body_bytes = b""
    req_headers: list[tuple[bytes, bytes]] = [(b"host", b"testserver")]
    if json_body is not None or raw_body is not None or request_chunks is not None:
        req_headers.append((b"content-type", b"application/json"))
        if include_content_length:
            req_headers.append((b"content-length", str(len(body_bytes)).encode("ascii")))
    for k, v in (headers or {}).items():
        req_headers.append((k.lower().encode("latin-1"), v.encode("latin-1")))

    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": encoded_qs,
        "root_path": "",
        "headers": req_headers,
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
    }

    async def _run() -> tuple[int, dict[str, str], bytes]:
        status_code = 500
        headers: dict[str, str] = {}
        response_chunks: list[bytes] = []
        request_parts = list(request_chunks) if request_chunks is not None else [body_bytes]
        next_chunk = 0

        async def receive() -> dict[str, Any]:
            nonlocal next_chunk
            if next_chunk < len(request_parts):
                body = request_parts[next_chunk]
                next_chunk += 1
                return {
                    "type": "http.request",
                    "body": body,
                    "more_body": next_chunk < len(request_parts),
                }
            return {"type": "http.disconnect"}

        async def send(message: dict[str, Any]) -> None:
            nonlocal status_code, headers
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                headers = {
                    k.decode("latin-1").lower(): v.decode("latin-1")
                    for k, v in message.get("headers", [])
                }
            elif message["type"] == "http.response.body":
                response_chunks.append(message.get("body", b""))

        await application(scope, receive, send)
        return status_code, headers, b"".join(response_chunks)

    status, resp_headers, raw_body = asyncio.run(_run())
    if not raw_body:
        return status, resp_headers, None
    text = raw_body.decode("utf-8")
    if parse_json and "application/json" in resp_headers.get("content-type", ""):
        return status, resp_headers, json.loads(text)
    if parse_json:
        try:
            return status, resp_headers, json.loads(text)
        except json.JSONDecodeError:
            return status, resp_headers, text
    return status, resp_headers, text


def asgi_get(
    application: FastAPI,
    path: str,
    query_params: dict[str, Any] | None = None,
) -> tuple[int, dict[str, str], Any]:
    """Execute an in-process ASGI GET request against a FastAPI app without external HTTP clients."""
    return asgi_request(application, "GET", path, query_params=query_params)


@pytest.fixture()
def temp_db_url(tmp_path: Path) -> str:
    """Return a Windows-safe SQLite URL for a disposable temporary file database."""
    db_file = (tmp_path / "test_stock_sense.db").resolve()
    return f"sqlite:///{db_file.as_posix()}"


@pytest.fixture()
def migrated_engine(temp_db_url: str) -> Generator[Engine, None, None]:
    """Migrate a fresh temporary file-based SQLite DB via Alembic and yield an Engine."""
    cfg = make_alembic_config(temp_db_url)
    command.upgrade(cfg, "head")
    db_engine = create_db_engine(temp_db_url)
    try:
        yield db_engine
    finally:
        db_engine.dispose()


@pytest.fixture()
def db_session(migrated_engine: Engine) -> Generator[Session, None, None]:
    """Yield an isolated SQLAlchemy Session bound to a temporary migrated DB."""
    factory = sessionmaker(
        bind=migrated_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    session = factory()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def api_app_with_db(
    migrated_engine: Engine,
) -> Generator[tuple[FastAPI, sessionmaker[Session]], None, None]:
    """Build a FastAPI app whose get_db dependency binds strictly to a temporary DB."""
    factory = sessionmaker(
        bind=migrated_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    application = create_app()

    def _override_get_db() -> Generator[Session, None, None]:
        session = factory()
        try:
            yield session
        finally:
            session.close()

    application.dependency_overrides[get_db] = _override_get_db
    try:
        yield application, factory
    finally:
        application.dependency_overrides.clear()


@pytest.fixture()
def seeded_api_env(
    tmp_path: Path,
) -> Generator[tuple[FastAPI, str, Path, sessionmaker[Session]], None, None]:
    """Provision a disposable migrated & seeded SQLite DB + isolated FastAPI app."""
    db_file = (tmp_path / "seeded_api.db").resolve()
    db_url = f"sqlite:///{db_file.as_posix()}"
    command.upgrade(make_alembic_config(db_url), "head")

    sim = run_simulation(history_days=45)
    eng = create_db_engine(db_url)
    factory = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
    with factory() as sess:
        seed_operational_database(sess, sim)

    application = create_app()

    def _override_get_db() -> Generator[Session, None, None]:
        session = factory()
        try:
            yield session
        finally:
            session.close()

    application.dependency_overrides[get_db] = _override_get_db
    try:
        yield application, db_url, db_file, factory
    finally:
        application.dependency_overrides.clear()
        eng.dispose()
