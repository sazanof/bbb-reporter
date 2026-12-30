from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    pass


class Database:
    """Small SQLAlchemy wrapper; works with SQLite out of the box, PostgreSQL/MySQL via DATABASE_URL."""

    def __init__(self, url: str, echo: bool = False) -> None:
        self.url = url
        connect_args: dict = {}
        if url.startswith("sqlite"):
            connect_args = {"check_same_thread": False}
            if ":memory:" not in url:
                # Make sure parent directory exists for file-backed SQLite.
                raw_path = url.removeprefix("sqlite:///").removeprefix("sqlite://")
                if raw_path and not raw_path.startswith(":"):
                    Path(raw_path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
        self.engine = create_engine(url, echo=echo, future=True, connect_args=connect_args, pool_pre_ping=True)
        if url.startswith("sqlite"):
            @event.listens_for(self.engine, "connect")
            def _sqlite_pragmas(dbapi_connection, _connection_record):
                cursor = dbapi_connection.cursor()
                try:
                    cursor.execute("PRAGMA foreign_keys=ON")
                    if ":memory:" not in url:
                        cursor.execute("PRAGMA journal_mode=WAL")
                finally:
                    cursor.close()

        self.SessionLocal = sessionmaker(bind=self.engine, expire_on_commit=False, autoflush=False, class_=Session)

    def create_all(self) -> None:
        import app.models  # noqa: F401  (register metadata)

        Base.metadata.create_all(self.engine)

    @contextmanager
    def session(self):
        session = self.SessionLocal()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()
