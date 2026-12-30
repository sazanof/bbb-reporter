from __future__ import annotations

from datetime import datetime

from app.i18n import tr
from app.models import Recording


def iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.isoformat()


def serialize_summary(recording: Recording, locale: str) -> dict:
    return {
        "record_id": recording.record_id,
        "meeting_id": recording.meeting_id,
        "internal_meeting_id": recording.internal_meeting_id,
        "status": recording.status,
        "status_label": tr(locale, f"status.{recording.status}"),
        "progress": recording.progress,
        "error": recording.error,
        "attempts": recording.attempts,
        "language": recording.language,
        "duration_ms": recording.duration_ms,
        "created_at": iso(recording.created_at),
        "updated_at": iso(recording.updated_at),
        "started_at": iso(recording.started_at),
        "finished_at": iso(recording.finished_at),
        "webhook_sent_at": iso(recording.webhook_sent_at),
        "webhook_error": recording.webhook_error,
    }


def _serialize_annotation(recording: Recording) -> dict:
    annotation = recording.annotation
    if annotation is None:
        return {"purpose": "", "agenda": []}
    return {
        "purpose": annotation.purpose or "",
        "agenda": list(annotation.agenda or []),
    }


def serialize_recording(recording: Recording, locale: str) -> dict:
    data = serialize_summary(recording, locale)
    annotation = _serialize_annotation(recording)
    data.update(
        {
            "recording_start_ms": recording.recording_start_ms,
            "recording_end_ms": recording.recording_end_ms,
            "playback_url": recording.playback_url,
            "participants": recording.participants or [],
            "annotation": annotation,
            "warnings": recording.warnings or [],
            "intervals": [
                {"start_ms": interval.start_ms, "end_ms": interval.end_ms}
                for interval in (recording.intervals or [])
            ],
            "events": [
                {
                    "sequence": event.sequence,
                    "module": event.module,
                    "event_name": event.event_name,
                    "ts_utc_ms": event.ts_utc_ms,
                    "rel_ms": event.rel_ms,
                    "payload": event.payload or {},
                }
                for event in (recording.events or [])
            ],
            "transcript": [
                {
                    "start_ms": segment.start_ms,
                    "end_ms": segment.end_ms,
                    "speaker": segment.speaker,
                    "user_id": segment.user_id,
                    "text": segment.text,
                    "confidence": segment.confidence,
                    "words": segment.words or [],
                }
                for segment in (recording.segments or [])
            ],
            "protocol": None,
        }
    )
    if recording.protocol is not None:
        protocol = recording.protocol
        data["protocol"] = {
            "summary": protocol.summary,
            "annotation": annotation,
            "decisions": protocol.decisions or [],
            "tasks": protocol.tasks or [],
            "questions": protocol.questions or [],
            "chapters": protocol.chapters or [],
            "quotes": protocol.quotes or [],
            "participants": protocol.participants or [],
            "method": protocol.method,
            "model": protocol.model,
            "generated_at": iso(protocol.generated_at),
        }
    return data
