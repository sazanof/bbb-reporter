from __future__ import annotations

import logging
import threading
import time

from sqlalchemy import func

from app.config import Settings, get_settings
from app.database import Database
from app.models import Recording
from app.pipeline.processor import process_recording

logger = logging.getLogger(__name__)


def _claim_next(db: Database) -> int | None:
    with db.session() as session:
        recording = (
            session.query(Recording)
            .filter(Recording.status == "queued")
            .order_by(Recording.id.asc())
            .first()
        )
        if recording is None:
            return None
        recording.status = "processing"
        recording.progress = max(recording.progress or 0, 1)
        session.add(recording)
        return recording.id


def worker_loop(
    db: Database,
    settings: Settings,
    stop_event: threading.Event | None = None,
    *,
    once: bool = False,
) -> None:
    stop_event = stop_event or threading.Event()
    logger.info("BBB protocol worker started (poll=%ss)", settings.worker_poll_interval)
    while not stop_event.is_set():
        recording_id: int | None = None
        try:
            recording_id = _claim_next(db)
        except Exception:
            logger.exception("Worker failed to claim a recording")
        if recording_id is None:
            if once:
                break
            stop_event.wait(settings.worker_poll_interval)
            continue
        try:
            process_recording(db, settings, recording_id)
        except Exception:
            logger.exception("Unexpected worker error for recording_id=%s", recording_id)
        if once:
            break
        time.sleep(0.5)
    logger.info("BBB protocol worker stopped")


def start_worker_thread(db: Database, settings: Settings) -> tuple[threading.Thread, threading.Event]:
    stop_event = threading.Event()
    thread = threading.Thread(
        target=worker_loop,
        args=(db, settings, stop_event),
        name="bbb-reporter-worker",
        daemon=True,
    )
    thread.start()
    return thread, stop_event


def queue_counts(db: Database) -> dict[str, int]:
    with db.session() as session:
        rows = session.query(Recording.status, func.count(Recording.id)).group_by(Recording.status).all()
        counts = {status: int(count) for status, count in rows}
    return {
        "queued": counts.get("queued", 0),
        "processing": counts.get("processing", 0),
        "ready": counts.get("ready", 0),
        "failed": counts.get("failed", 0),
    }


if __name__ == "__main__":
    logging.basicConfig(level=get_settings().log_level)
    settings = get_settings()
    db = Database(settings.database_url)
    db.create_all()
    worker_loop(db, settings)
