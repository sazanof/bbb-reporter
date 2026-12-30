from __future__ import annotations

import logging
import re
import time
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Form, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from app import __version__
from app.config import Settings, get_settings
from app.database import Database
from app.deps import get_session, localize_error, request_database, request_locale, request_settings, require_api_key
from app.i18n import tr
from app.logging_config import configure_logging
from app.models import Recording
from app.schemas import AcceptedOut, HealthOut, RecordingListOut, RecordingOut
from app.security import TokenError, verify_bbb_recording_ready_token
from app.serializers import serialize_recording, serialize_summary
from app.worker import queue_counts, start_worker_thread

logger = logging.getLogger(__name__)
http_logger = logging.getLogger("app.http")
bbb_logger = logging.getLogger("app.bbb")

_RECORD_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,254}$")
_MEETING_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,254}$")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings)
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.tmp_dir.mkdir(parents=True, exist_ok=True)
    db = Database(settings.database_url)
    db.create_all()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        stop_event = None
        thread = None
        if settings.worker_enabled:
            thread, stop_event = start_worker_thread(app.state.db, settings)
        try:
            yield
        finally:
            if stop_event is not None:
                stop_event.set()
            if thread is not None:
                thread.join(timeout=5)

    fastapi_app = FastAPI(
        title="BBB Reporter",
        description="Local BigBlueButton 4 protocolist service: recording-ready callback, archive processing and protocol API.",
        version=__version__,
        root_path=settings.root_path,
        docs_url="/docs" if settings.docs_enabled else None,
        redoc_url="/redoc" if settings.docs_enabled else None,
        openapi_url="/openapi.json" if settings.docs_enabled else None,
        lifespan=lifespan,
    )
    fastapi_app.state.settings = settings
    fastapi_app.state.db = db

    @fastapi_app.middleware("http")
    async def log_http_requests(request: Request, call_next):
        started = time.perf_counter()
        response = None
        try:
            response = await call_next(request)
            return response
        finally:
            duration_ms = round((time.perf_counter() - started) * 1000, 1)
            http_logger.info(
                "http_request method=%s path=%s status=%s duration_ms=%s client=%s",
                request.method,
                request.url.path,
                getattr(response, "status_code", "error"),
                duration_ms,
                request.client.host if request.client else "-",
            )

    @fastapi_app.exception_handler(RequestValidationError)
    async def validation_exception_handler(request: Request, exc: RequestValidationError):
        locale = request_locale(request)
        return JSONResponse(
            status_code=422,
            content={"detail": tr(locale, "error.invalid_request")},
        )

    @fastapi_app.get("/", tags=["service"])
    def root():
        return {
            "service": "bbb-reporter",
            "version": __version__,
            "docs": "/docs" if settings.docs_enabled else None,
            "health": "/healthz",
        }

    @fastapi_app.get("/healthz", response_model=HealthOut, tags=["service"])
    def healthz(request: Request):
        app_db = request_database(request)
        try:
            with app_db.session() as session:
                session.execute(text("SELECT 1"))
            database_status = "ok"
        except Exception as exc:
            logger.exception("Health check database failure")
            database_status = f"error: {exc}"
        return HealthOut(
            status="ok" if database_status == "ok" else "degraded",
            service="bbb-reporter",
            version=__version__,
            database=database_status,
            queue=queue_counts(app_db),
        )

    @fastapi_app.post("/bbb/recording-ready", response_model=AcceptedOut, tags=["bbb"])
    def bbb_recording_ready(
        request: Request,
        signed_parameters: str | None = Form(default=None),
        session: Session = Depends(get_session),
    ):
        app_settings = request_settings(request)
        locale = request_locale(request)
        if not app_settings.bbb_secret:
            raise localize_error(locale, "error.bbb_secret_not_configured", status.HTTP_503_SERVICE_UNAVAILABLE)
        if not signed_parameters:
            raise localize_error(locale, "error.missing_signed_parameters", 422)
        bbb_logger.info("recording_ready_received")
        try:
            meeting_id, record_id = verify_bbb_recording_ready_token(signed_parameters, app_settings.bbb_secret)
        except TokenError:
            bbb_logger.warning("recording_ready_invalid_token")
            raise localize_error(locale, "error.invalid_token", status.HTTP_401_UNAUTHORIZED) from None
        if not _MEETING_ID_RE.fullmatch(meeting_id) or not _RECORD_ID_RE.fullmatch(record_id):
            bbb_logger.warning("recording_ready_invalid_identifier meeting_id=%s record_id=%s", meeting_id, record_id)
            raise localize_error(locale, "error.invalid_identifier", 422)

        recording = session.query(Recording).filter(Recording.record_id == record_id).first()
        if recording is None:
            recording = Recording(
                record_id=record_id,
                meeting_id=meeting_id,
                status="queued",
                progress=0,
                language=app_settings.whisper_language or app_settings.default_language,
            )
            session.add(recording)
            session.flush()
            message = tr(locale, "recording.accepted")
            bbb_logger.info(
                "recording_ready_accepted meeting_id=%s record_id=%s db_id=%s",
                meeting_id,
                record_id,
                recording.id,
            )
        else:
            message = tr(locale, "recording.already_exists")
            bbb_logger.info(
                "recording_ready_duplicate meeting_id=%s record_id=%s status=%s",
                meeting_id,
                record_id,
                recording.status,
            )
        return AcceptedOut(
            status="accepted",
            record_id=record_id,
            meeting_id=meeting_id,
            message=message,
            recording_status=recording.status,
        )

    @fastapi_app.get(
        "/api/v1/recordings/{record_id}",
        response_model=RecordingOut,
        dependencies=[Depends(require_api_key)],
        tags=["api"],
    )
    def get_recording(record_id: str, request: Request, session: Session = Depends(get_session)):
        locale = request_locale(request)
        recording = session.query(Recording).filter(Recording.record_id == record_id).first()
        if recording is None:
            raise localize_error(locale, "error.recording_not_found", status.HTTP_404_NOT_FOUND)
        return serialize_recording(recording, locale)

    @fastapi_app.get(
        "/api/v1/meetings/{meeting_id}/recordings",
        response_model=RecordingListOut,
        dependencies=[Depends(require_api_key)],
        tags=["api"],
    )
    def list_meeting_recordings(meeting_id: str, request: Request, session: Session = Depends(get_session)):
        locale = request_locale(request)
        recordings = (
            session.query(Recording)
            .filter(Recording.meeting_id == meeting_id)
            .order_by(Recording.created_at.asc())
            .all()
        )
        return RecordingListOut(
            meeting_id=meeting_id,
            recordings=[serialize_summary(recording, locale) for recording in recordings],
        )

    @fastapi_app.post(
        "/api/v1/recordings/{record_id}/reprocess",
        response_model=AcceptedOut,
        dependencies=[Depends(require_api_key)],
        tags=["api"],
    )
    def reprocess_recording(record_id: str, request: Request, session: Session = Depends(get_session)):
        locale = request_locale(request)
        recording = session.query(Recording).filter(Recording.record_id == record_id).first()
        if recording is None:
            raise localize_error(locale, "error.recording_not_found", status.HTTP_404_NOT_FOUND)
        recording.status = "queued"
        recording.progress = 0
        recording.error = None
        recording.attempts = 0
        recording.started_at = None
        recording.finished_at = None
        recording.webhook_error = None
        session.add(recording)
        return AcceptedOut(
            status="accepted",
            record_id=recording.record_id,
            meeting_id=recording.meeting_id,
            message=tr(locale, "recording.reprocess_accepted"),
            recording_status=recording.status,
        )

    return fastapi_app


app = create_app()
