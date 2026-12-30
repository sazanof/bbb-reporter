from __future__ import annotations

import hashlib
import hmac
import json
import logging
import shutil
import time
from datetime import UTC, datetime

import httpx

from app.bbb.client import BigBlueButtonClient, RecordingInfo
from app.bbb.events import parse_events_xml, record_intervals_for_processing
from app.config import Settings
from app.database import Database
from app.i18n import normalize_locale
from app.models import (
    Protocol,
    ProtocolAnnotation,
    Recording,
    RecordingInterval,
    TimelineEvent,
    TranscriptSegment,
)
from app.pipeline.archive import (
    ArchiveNotFoundError,
    convert_to_wav,
    discover_archive,
    ffprobe_duration_ms,
)
from app.pipeline.asr import AsrSegment, get_asr
from app.pipeline.diarization import run_diarization
from app.pipeline.protocol import ProtocolResult, build_protocol, filter_segments_by_intervals

logger = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(UTC)


def _safe_temp_name(record_id: str) -> str:
    return hashlib.sha256(record_id.encode("utf-8")).hexdigest()[:24]


def _event_dedup_hash(module: str, event_name: str, ts_utc_ms: int | None, rel_ms: int, payload: dict) -> str:
    canonical = json.dumps(
        {"module": module, "event_name": event_name, "ts_utc_ms": ts_utc_ms, "rel_ms": rel_ms, "payload": payload},
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _update_recording(db: Database, recording_id: int, **values) -> None:
    with db.session() as session:
        recording = session.get(Recording, recording_id)
        if recording is None:
            return
        for key, value in values.items():
            setattr(recording, key, value)
        session.add(recording)


def _set_progress(db: Database, recording_id: int, progress: int) -> None:
    try:
        _update_recording(db, recording_id, progress=max(0, min(99, int(progress))))
    except Exception as exc:  # pragma: no cover - progress is best-effort
        logger.debug("Could not update progress: %s", exc)


def _persist_events_and_intervals(
    db: Database,
    recording_id: int,
    parsed,
    intervals: list[tuple[int, int]],
) -> None:
    with db.session() as session:
        recording = session.get(Recording, recording_id)
        if recording is None:
            raise RuntimeError("Recording disappeared while processing")
        session.query(TimelineEvent).filter(TimelineEvent.recording_id == recording_id).delete()
        session.query(RecordingInterval).filter(RecordingInterval.recording_id == recording_id).delete()

        seen_hashes: set[str] = set()
        for event in parsed.events:
            dedup = _event_dedup_hash(event.module, event.event_name, event.ts_utc_ms, event.rel_ms, event.payload)
            if dedup in seen_hashes:
                continue
            seen_hashes.add(dedup)
            session.add(
                TimelineEvent(
                    recording_id=recording_id,
                    sequence=event.sequence,
                    module=event.module,
                    event_name=event.event_name,
                    ts_utc_ms=event.ts_utc_ms,
                    rel_ms=event.rel_ms,
                    payload=event.payload,
                    dedup_hash=dedup,
                )
            )
        for idx, (start_ms, end_ms) in enumerate(intervals):
            session.add(RecordingInterval(recording_id=recording_id, idx=idx, start_ms=start_ms, end_ms=end_ms))
        recording.participants = parsed.participants
        session.add(recording)


def _persist_result(
    db: Database,
    recording_id: int,
    segments,
    protocol: ProtocolResult,
    warnings: list[str],
) -> None:
    with db.session() as session:
        recording = session.get(Recording, recording_id)
        if recording is None:
            raise RuntimeError("Recording disappeared while processing")
        session.query(TranscriptSegment).filter(TranscriptSegment.recording_id == recording_id).delete()
        session.query(Protocol).filter(Protocol.recording_id == recording_id).delete()
        session.query(ProtocolAnnotation).filter(ProtocolAnnotation.recording_id == recording_id).delete()
        for idx, segment in enumerate(segments):
            session.add(
                TranscriptSegment(
                    recording_id=recording_id,
                    idx=idx,
                    start_ms=int(segment.start_ms),
                    end_ms=int(segment.end_ms),
                    speaker=segment.speaker,
                    user_id=segment.user_id,
                    text=segment.text,
                    confidence=segment.confidence,
                    words=segment.words or [],
                )
            )
        session.add(
            Protocol(
                recording_id=recording_id,
                summary=protocol.summary,
                decisions=protocol.decisions,
                tasks=protocol.tasks,
                questions=protocol.questions,
                chapters=protocol.chapters,
                quotes=protocol.quotes,
                participants=protocol.participants,
                method=protocol.method,
                model=protocol.model,
                raw=protocol.raw,
                generated_at=_now(),
            )
        )
        session.add(
            ProtocolAnnotation(
                recording_id=recording_id,
                purpose=protocol.purpose,
                agenda=protocol.agenda,
            )
        )
        recording.status = "ready"
        recording.progress = 100
        recording.error = None
        recording.warnings = warnings
        recording.finished_at = _now()
        session.add(recording)


def sign_webhook_payload(secret: str, timestamp: str, body: bytes) -> str:
    message = f"{timestamp}.".encode() + body
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def send_webhook(
    settings: Settings,
    event: str,
    recording: Recording,
    *,
    max_attempts: int = 3,
) -> tuple[bool, str | None]:
    if not settings.webhook_url:
        return True, None
    payload = {
        "event": event,
        "record_id": recording.record_id,
        "meeting_id": recording.meeting_id,
        "internal_meeting_id": recording.internal_meeting_id,
        "status": recording.status,
        "progress": recording.progress,
        "error": recording.error,
        "attempts": recording.attempts,
    }
    body = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    last_error: str | None = None
    for attempt in range(1, max_attempts + 1):
        timestamp = str(int(time.time()))
        headers = {
            "Content-Type": "application/json",
            "X-BBB-Reporter-Event": event,
            "X-BBB-Reporter-Timestamp": timestamp,
        }
        if settings.webhook_secret:
            headers["X-BBB-Reporter-Signature"] = sign_webhook_payload(
                settings.webhook_secret, timestamp, body
            )
        try:
            with httpx.Client(timeout=settings.webhook_timeout, verify=settings.bbb_verify_ssl) as client:
                response = client.post(settings.webhook_url, content=body, headers=headers)
                response.raise_for_status()
            return True, None
        except Exception as exc:
            last_error = str(exc)
            logger.warning("Webhook attempt %s/%s failed: %s", attempt, max_attempts, exc)
            if attempt < max_attempts:
                time.sleep(min(attempt, 3))
    return False, last_error


def _load_meta(settings: Settings, record_id: str) -> RecordingInfo:
    client = BigBlueButtonClient(
        settings.bbb_api_url,
        settings.bbb_secret,
        verify_ssl=settings.bbb_verify_ssl,
        timeout=settings.bbb_timeout,
    )
    return client.get_recording(record_id)


def process_recording(db: Database, settings: Settings, recording_id: int) -> None:
    """Process one queued recording. Updates DB status; never raises for expected pipeline failures."""
    with db.session() as session:
        recording = session.get(Recording, recording_id)
        if recording is None:
            return
        recording.attempts = (recording.attempts or 0) + 1
        recording.status = "processing"
        recording.progress = 5
        recording.error = None
        recording.started_at = recording.started_at or _now()
        recording.finished_at = None
        record_id = recording.record_id
        meeting_id = recording.meeting_id
        language = recording.language or settings.whisper_language or "ru"
        attempts = recording.attempts
        session.add(recording)
    logger.info(
        "processing_start record_id=%s meeting_id=%s attempt=%s",
        record_id,
        meeting_id,
        attempts,
    )

    temp_dir = settings.tmp_dir / _safe_temp_name(record_id)
    warnings: list[str] = []
    try:
        shutil.rmtree(temp_dir, ignore_errors=True)
        temp_dir.mkdir(parents=True, exist_ok=True)

        meta = _load_meta(settings, record_id)
        internal_meeting_id = meta.internal_meeting_id
        if not internal_meeting_id:
            raise RuntimeError("BBB recording metadata has no internalMeetingID")
        meeting_id = meta.meeting_id or meeting_id
        logger.info(
            "bbb_metadata record_id=%s meeting_id=%s internal_meeting_id=%s start_ms=%s end_ms=%s",
            record_id,
            meeting_id,
            internal_meeting_id,
            meta.start_time_ms,
            meta.end_time_ms,
        )
        _update_recording(
            db,
            recording_id,
            meeting_id=meeting_id,
            internal_meeting_id=internal_meeting_id,
            recording_start_ms=meta.start_time_ms,
            recording_end_ms=meta.end_time_ms,
            playback_url=meta.playback_url,
            progress=10,
        )

        archive = discover_archive(settings.bbb_raw_dir, internal_meeting_id, settings.audio_globs)
        logger.info(
            "raw_archive_found root=%s events_xml=%s audio_files=%s",
            archive.root,
            archive.events_xml,
            len(archive.audio_files),
        )
        parsed = None
        if archive.events_xml:
            parsed = parse_events_xml(archive.events_xml)
            warnings.extend(parsed.warnings)
        else:
            from app.bbb.events import EventParseResult

            parsed = EventParseResult(warnings=["events_xml_not_found"])
            warnings.extend(parsed.warnings)

        if not archive.audio_files:
            raise ArchiveNotFoundError(
                f"Audio file not found in raw archive {archive.root}; looked for {', '.join(settings.audio_globs)}"
            )

        tracks_by_basename = {
            str(track.get("basename")): track
            for track in parsed.audio_tracks
            if track.get("basename")
        }
        participants_by_internal: dict[str, dict] = {}
        for participant in parsed.participants:
            internal_id = participant.get("bbb_internal_user_id")
            if internal_id:
                participants_by_internal[str(internal_id)] = participant

        _set_progress(db, recording_id, 15)
        media_infos: list[dict] = []
        for audio_index, audio_input in enumerate(archive.audio_files):
            wav_path = convert_to_wav(audio_input, temp_dir / f"audio-{audio_index}.wav")
            media_infos.append(
                {
                    "input": audio_input,
                    "wav": wav_path,
                    "duration_ms": ffprobe_duration_ms(wav_path),
                }
            )

        duration_ms = max((item["duration_ms"] for item in media_infos), default=0)
        _update_recording(db, recording_id, duration_ms=duration_ms, progress=20)

        for media in media_infos:
            track = tracks_by_basename.get(media["input"].name)
            if track is not None:
                media["start_rel_ms"] = int(track.get("start_ms") or 0)
                media["track_user_id"] = track.get("bbb_internal_user_id")
            else:
                # Legacy/single-file archives contain meeting-relative audio.
                media["start_rel_ms"] = 0
                media["track_user_id"] = None

        event_end_rel = max((int(event.rel_ms) for event in parsed.events), default=0)
        audio_end_rel = max(
            (media["start_rel_ms"] + media["duration_ms"] for media in media_infos),
            default=0,
        )
        meeting_end_ms = max(event_end_rel, audio_end_rel)
        intervals = record_intervals_for_processing(
            parsed,
            meeting_end_ms,
            filter_by_record_intervals=settings.filter_by_record_intervals,
        )
        logger.info(
            "events_parsed events=%s participants=%s audio_tracks=%s record_marks=%s intervals=%s duration_ms=%s "
            "meeting_end_ms=%s",
            len(parsed.events),
            len(parsed.participants),
            len(parsed.audio_tracks),
            parsed.has_record_marks,
            intervals,
            duration_ms,
            meeting_end_ms,
        )
        _persist_events_and_intervals(db, recording_id, parsed, intervals)
        _set_progress(db, recording_id, 25)

        asr = get_asr(settings)
        asr_language = language or None
        logger.info(
            "asr_start backend=%s language=%s audio_files=%s",
            settings.asr_backend,
            asr_language,
            len(media_infos),
        )

        progress_state = {"done": 0, "total": max(len(media_infos), 1)}

        def on_progress(value: int) -> None:
            overall = (progress_state["done"] + (max(0, min(100, value)) / 100.0)) / progress_state["total"]
            _set_progress(db, recording_id, 25 + int(overall * 55))

        segments: list[AsrSegment] = []
        for media in media_infos:
            track_user = media.get("track_user_id")
            participant = participants_by_internal.get(str(track_user)) if track_user else None
            speaker_label = None
            user_id = None
            if participant:
                speaker_label = participant.get("name") or participant.get("bbb_user_id") or str(track_user)
                user_id = participant.get("bbb_user_id") or str(track_user)
            elif track_user:
                speaker_label = str(track_user)
                user_id = str(track_user)

            raw_segments = asr.transcribe(
                media["wav"],
                language=asr_language,
                progress_callback=on_progress,
            )
            for raw_segment in raw_segments:
                absolute_start = int(media["start_rel_ms"]) + int(raw_segment.start_ms)
                absolute_end = int(media["start_rel_ms"]) + int(raw_segment.end_ms)
                segments.append(
                    AsrSegment(
                        start_ms=absolute_start,
                        end_ms=absolute_end,
                        text=raw_segment.text,
                        confidence=raw_segment.confidence,
                        words=raw_segment.words,
                        speaker=raw_segment.speaker or speaker_label,
                        user_id=raw_segment.user_id or user_id,
                    )
                )
            progress_state["done"] += 1
            on_progress(0)

        logger.info("asr_finished segments_raw=%s", len(segments))
        segments = filter_segments_by_intervals(segments, intervals)
        segments.sort(key=lambda item: (item.start_ms, item.end_ms))
        logger.info("asr_filtered segments=%s", len(segments))
        if settings.diarization_enabled:
            if len(media_infos) == 1 and not media_infos[0].get("track_user_id"):
                _, diar_warnings = run_diarization(settings, media_infos[0]["wav"], segments)
                warnings.extend(diar_warnings)
            else:
                warnings.append("diarization_skipped_per_track_audio")
        _set_progress(db, recording_id, 85)

        locale = normalize_locale(settings.protocol_language or settings.default_language, settings)
        protocol = build_protocol(
            settings,
            locale,
            segments,
            parsed.events,
            parsed.participants,
            meeting_title=parsed.meeting_name,
        )
        logger.info(
            "protocol_built method=%s annotation=%s warnings=%s",
            protocol.method,
            bool(protocol.purpose or protocol.agenda),
            protocol.warnings,
        )
        warnings.extend(protocol.warnings)
        warnings = list(dict.fromkeys(item for item in warnings if item))
        _persist_result(db, recording_id, segments, protocol, warnings)
        logger.info("processing_ready record_id=%s segments=%s", record_id, len(segments))

        with db.session() as session:
            recording = session.get(Recording, recording_id)
            if recording is not None:
                recording.progress = 100
                session.add(recording)
                webhook_ok, webhook_error = send_webhook(settings, "recording.ready", recording)
                if webhook_ok:
                    recording.webhook_sent_at = _now()
                    recording.webhook_error = None
                else:
                    recording.webhook_error = webhook_error
                logger.info(
                    "webhook_ready record_id=%s configured=%s success=%s error=%s",
                    record_id,
                    bool(settings.webhook_url),
                    webhook_ok,
                    webhook_error,
                )
                session.add(recording)
    except Exception as exc:
        logger.exception("Protocol processing failed for record_id=%s", record_id)
        error_message = f"{type(exc).__name__}: {exc}"
        logger.error("processing_failed record_id=%s error=%s", record_id, error_message)
        with db.session() as session:
            recording = session.get(Recording, recording_id)
            if recording is not None:
                recording.error = error_message[:4000]
                recording.warnings = list(dict.fromkeys(warnings + [error_message]))[:100]
                if attempts >= settings.max_attempts:
                    recording.status = "failed"
                    recording.finished_at = _now()
                    session.add(recording)
                    webhook_ok, webhook_error = send_webhook(settings, "recording.failed", recording)
                    if webhook_ok:
                        recording.webhook_sent_at = _now()
                        recording.webhook_error = None
                    else:
                        recording.webhook_error = webhook_error
                else:
                    recording.status = "queued"
                    recording.progress = 0
                session.add(recording)
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)
