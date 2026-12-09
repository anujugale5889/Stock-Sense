"""SQLAlchemy engine and session management with SQLite WAL, FK, and read-only enforcement."""

from collections.abc import Generator
from pathlib import Path
import sqlite3
from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

from app.core.config import settings


def ensure_sqlite_directory(database_url: str) -> bool:
    """Create parent directory for file-based SQLite DBs; return True if file-backed."""
    url = make_url(database_url)
    if not url.drivername.startswith("sqlite"):
        return False
    db_name = url.database
    if not db_name or db_name == ":memory:" or db_name.startswith("file:"):
        return False
    Path(db_name).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
    return True


def create_db_engine(
    database_url: str | None = None,
    *,
    read_only: bool | None = None,
) -> Engine:
    """Build a configured SQLAlchemy Engine with SQLite PRAGMAs or strict mode=ro enforcement."""
    target_url = database_url or settings.database_url
    url = make_url(target_url)
    is_sqlite = url.drivername.startswith("sqlite")
    use_read_only = settings.read_only_mode if read_only is None else read_only

    if is_sqlite and use_read_only:
        db_name = url.database
        if not db_name or db_name == ":memory:" or db_name.startswith("file:"):
            raise ValueError(f"Read-only mode requires a file-backed SQLite URL; got {target_url}")
        db_path = Path(db_name).expanduser().resolve()
        if not db_path.exists():
            raise FileNotFoundError(f"SQLite database does not exist at {db_path}")
        ro_uri = f"file:{db_path.as_posix()}?mode=ro"
        ro_engine = create_engine(
            "sqlite://",
            creator=lambda: sqlite3.connect(ro_uri, uri=True, check_same_thread=False),
            poolclass=NullPool,
            future=True,
        )

        @event.listens_for(ro_engine, "connect")
        def _configure_ro_sqlite(dbapi_connection: Any, _connection_record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA query_only=ON")
            cursor.close()

        return ro_engine

    is_file_sqlite = ensure_sqlite_directory(target_url)
    connect_args: dict[str, Any] = {"check_same_thread": False} if is_sqlite else {}
    engine_kwargs: dict[str, Any] = {"connect_args": connect_args, "future": True}
    if is_file_sqlite:
        engine_kwargs["poolclass"] = NullPool
    db_engine = create_engine(target_url, **engine_kwargs)

    if is_sqlite:

        @event.listens_for(db_engine, "connect")
        def _configure_sqlite_connection(dbapi_connection: Any, _connection_record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=5000")
            if is_file_sqlite:
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.close()

    return db_engine


engine = create_db_engine(settings.database_url)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    """Yield a transactional SQLAlchemy session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
