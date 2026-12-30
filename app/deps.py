from __future__ import annotations

import secrets

from fastapi import Header, HTTPException, Request, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.config import Settings
from app.database import Database
from app.i18n import normalize_locale, tr

bearer_scheme = HTTPBearer(
    auto_error=False,
    scheme_name="BearerAuth",
    description="API_KEY from bbb-reporter env: paste the key as the bearer token.",
)


def request_settings(request: Request) -> Settings:
    return request.app.state.settings


def request_database(request: Request) -> Database:
    return request.app.state.db


def request_locale(request: Request) -> str:
    settings = request_settings(request)
    value = request.query_params.get("lang") or request.headers.get("accept-language")
    return normalize_locale(value, settings)


def localize_error(locale: str, message_key: str, status_code: int = status.HTTP_400_BAD_REQUEST, **kwargs):
    return HTTPException(status_code=status_code, detail=tr(locale, message_key, **kwargs))


def get_session(request: Request):
    db = request_database(request)
    session: Session = db.SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def require_api_key(
    request: Request,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    credentials: HTTPAuthorizationCredentials | None = Security(bearer_scheme),
) -> None:
    settings = request_settings(request)
    locale = request_locale(request)
    if not settings.api_key:
        raise localize_error(locale, "error.api_key_not_configured", status.HTTP_503_SERVICE_UNAVAILABLE)
    supplied = x_api_key
    if credentials is not None and credentials.scheme.lower() == "bearer":
        supplied = credentials.credentials.strip()
    if not supplied or not secrets.compare_digest(supplied, settings.api_key):
        raise localize_error(locale, "error.invalid_api_key", status.HTTP_401_UNAUTHORIZED)
