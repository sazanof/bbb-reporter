from __future__ import annotations

from app.bbb.client import RecordingInfo
from app.config import Settings
from app.database import Database
from app.models import (
    Protocol,
    ProtocolAnnotation,
    Recording,
    RecordingInterval,
    TimelineEvent,
    TranscriptSegment,
)
from app.pipeline import processor
from app.pipeline import protocol as protocol_module
from app.pipeline.archive import discover_archive
from app.pipeline.asr import AsrSegment, MockAsr
from app.pipeline.protocol import build_protocol


def test_discover_archive(tmp_path):
    raw = tmp_path / "raw"
    record_dir = raw / "internal-123"
    record_dir.mkdir(parents=True)
    (record_dir / "events.xml").write_text("<recording/>", encoding="utf-8")
    (record_dir / "audio").mkdir()
    (record_dir / "audio" / "a.wav").write_bytes(b"small")
    (record_dir / "audio" / "b.wav").write_bytes(b"larger-audio")
    (record_dir / "video.flv").write_bytes(b"ignore")

    archive = discover_archive(raw, "internal-123")
    assert archive.events_xml == record_dir / "events.xml"
    assert archive.primary_audio == record_dir / "audio" / "b.wav"
    assert len(archive.audio_files) == 2

    try:
        discover_archive(raw, "../escape")
    except Exception as exc:
        assert "Invalid internal meeting id" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("path traversal should fail")


def test_discover_archive_prefers_audio_dir_and_supports_webm(tmp_path):
    raw = tmp_path / "raw"
    record_dir = raw / "internal-webm"
    (record_dir / "audio").mkdir(parents=True)
    (record_dir / "video").mkdir(parents=True)
    (record_dir / "events.xml").write_text("<recording/>", encoding="utf-8")
    webm = record_dir / "audio" / "microphone-abc.webm"
    webm.write_bytes(b"webm-bytes")
    # Must not be selected: webm outside audio/ (e.g. webcam/screenshare) and a non-audio root file.
    (record_dir / "video" / "webcams.webm").write_bytes(b"video-bytes")
    (record_dir / "audio" / "notes.txt").write_text("ignore", encoding="utf-8")

    archive = discover_archive(raw, "internal-webm", ["**/*.webm", "**/*.wav"])
    assert archive.audio_files == [webm]
    assert archive.primary_audio == webm


def test_build_fallback_protocol():
    settings = Settings(llm_enabled=False, default_language="ru", supported_languages="ru,en")
    segments = [
        MockAsr().transcribe(__import__("pathlib").Path("nonexistent"))[0],
    ]
    protocol = build_protocol(settings, "ru", segments, [], meeting_title="Weekly sync")
    assert protocol.method == "fallback"
    assert protocol.summary
    assert protocol.purpose == "Weekly sync"
    assert protocol.participants == []


def test_build_llm_protocol_annotation_and_toggle(monkeypatch):
    def fake_llm_chat(settings, system_prompt, user_prompt):
        assert "Sync" in user_prompt
        return {
            "summary": "Обсудили релиз.",
            "annotation": {
                "purpose": "Согласовать дату релиза.",
                "agenda": ["Сроки релиза", "Риски"],
            },
            "decisions": [],
            "tasks": [],
            "questions": [],
            "chapters": [],
            "quotes": [],
        }

    monkeypatch.setattr(protocol_module, "_llm_chat", fake_llm_chat)
    segments = [AsrSegment(0, 1000, "Обсудили релиз")]
    settings = Settings(
        llm_enabled=True,
        annotation_enabled=True,
        llm_model="test-model",
        default_language="ru",
        supported_languages="ru,en",
    )
    protocol = build_protocol(settings, "ru", segments, [], meeting_title="Sync")
    assert protocol.method == "llm"
    assert protocol.purpose == "Согласовать дату релиза."
    assert protocol.agenda == ["Сроки релиза", "Риски"]

    disabled = Settings(
        llm_enabled=True,
        annotation_enabled=False,
        llm_model="test-model",
        default_language="ru",
        supported_languages="ru,en",
    )
    protocol_disabled = build_protocol(disabled, "ru", segments, [], meeting_title="Sync")
    assert protocol_disabled.purpose == ""
    assert protocol_disabled.agenda == []


def test_process_recording_mocked(settings, tmp_path, monkeypatch):
    settings.max_attempts = 1
    settings.asr_backend = "mock"
    settings.filter_by_record_intervals = True
    raw = settings.bbb_raw_dir
    record_dir = raw / "internal-abc"
    record_dir.mkdir(parents=True)
    (record_dir / "events.xml").write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<recording>
  <meeting id="internal-abc" name="Weekly sync"/>
  <event timestamp="1000" module="PARTICIPANT" eventname="ParticipantJoinEvent">
    <timestampUTC>1700000011000</timestampUTC><name>Alice</name><role>MODERATOR</role>
    <externalUserId>42</externalUserId><userId>u1</userId>
  </event>
  <event timestamp="2000" module="PARTICIPANT" eventname="RecordStatusEvent">
    <timestampUTC>1700000012000</timestampUTC><status>true</status>
  </event>
  <event timestamp="4000" module="PARTICIPANT" eventname="RecordStatusEvent">
    <timestampUTC>1700000014000</timestampUTC><status>false</status>
  </event>
</recording>""",
        encoding="utf-8",
    )
    audio_dir = record_dir / "audio"
    audio_dir.mkdir()
    (audio_dir / "meeting.wav").write_bytes(b"wav")

    monkeypatch.setattr(
        processor,
        "_load_meta",
        lambda settings, record_id: RecordingInfo(
            record_id=record_id,
            meeting_id="meet-1",
            internal_meeting_id="internal-abc",
            start_time_ms=1700000000000,
            end_time_ms=1700000020000,
            playback_url="https://bbb.test/playback",
        ),
    )
    def fake_convert(input_path, output_path, timeout=3600.0):
        from pathlib import Path
        Path(output_path).write_bytes(b"wav-converted")
        return Path(output_path)
    monkeypatch.setattr(processor, "convert_to_wav", fake_convert)
    monkeypatch.setattr(processor, "ffprobe_duration_ms", lambda path: 10000)

    db = Database(settings.database_url)
    db.create_all()
    with db.session() as session:
        recording = Recording(record_id="rec-mock", meeting_id="meet-1", status="queued")
        session.add(recording)
        session.flush()
        recording_id = recording.id

    processor.process_recording(db, settings, recording_id)

    with db.session() as session:
        rec = session.get(Recording, recording_id)
        assert rec.status == "ready"
        assert rec.progress == 100
        assert rec.internal_meeting_id == "internal-abc"
        assert rec.duration_ms == 10000
        intervals = session.query(RecordingInterval).filter_by(recording_id=recording_id).all()
        assert [(item.start_ms, item.end_ms) for item in intervals] == [(1000, 3000)]
        segments = session.query(TranscriptSegment).filter_by(recording_id=recording_id).all()
        assert len(segments) == 2
        assert all(seg.start_ms >= 1000 and seg.end_ms <= 3000 for seg in segments)
        assert session.query(Protocol).filter_by(recording_id=recording_id).first() is not None
        annotation = session.query(ProtocolAnnotation).filter_by(recording_id=recording_id).first()
        assert annotation is not None
        assert annotation.purpose == "Weekly sync"
        events = session.query(TimelineEvent).filter_by(recording_id=recording_id).all()
        assert len(events) == 3
