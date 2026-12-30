from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import JSON, BigInteger, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utcnow() -> datetime:
    return datetime.now(UTC)


class Recording(Base):
    __tablename__ = "recordings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    record_id: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    meeting_id: Mapped[str] = mapped_column(String(255), index=True, nullable=False)
    internal_meeting_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="queued", index=True, nullable=False)
    progress: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    language: Mapped[str] = mapped_column(String(16), default="ru", nullable=False)
    recording_start_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    recording_end_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    playback_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    participants: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    warnings: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    webhook_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    webhook_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    events: Mapped[list[TimelineEvent]] = relationship(
        back_populates="recording", cascade="all, delete-orphan", order_by="TimelineEvent.sequence"
    )
    intervals: Mapped[list[RecordingInterval]] = relationship(
        back_populates="recording", cascade="all, delete-orphan", order_by="RecordingInterval.idx"
    )
    segments: Mapped[list[TranscriptSegment]] = relationship(
        back_populates="recording", cascade="all, delete-orphan", order_by="TranscriptSegment.idx"
    )
    protocol: Mapped[Protocol | None] = relationship(
        back_populates="recording", cascade="all, delete-orphan", uselist=False
    )
    annotation: Mapped[ProtocolAnnotation | None] = relationship(
        back_populates="recording", cascade="all, delete-orphan", uselist=False
    )


class TimelineEvent(Base):
    __tablename__ = "recording_events"
    __table_args__ = (UniqueConstraint("recording_id", "dedup_hash", name="uq_recording_event_dedup"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    recording_id: Mapped[int] = mapped_column(ForeignKey("recordings.id", ondelete="CASCADE"), index=True)
    sequence: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    module: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    event_name: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    ts_utc_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    rel_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    dedup_hash: Mapped[str] = mapped_column(String(64), nullable=False)

    recording: Mapped[Recording] = relationship(back_populates="events")


class RecordingInterval(Base):
    __tablename__ = "recording_intervals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    recording_id: Mapped[int] = mapped_column(ForeignKey("recordings.id", ondelete="CASCADE"), index=True)
    idx: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    start_ms: Mapped[int] = mapped_column(BigInteger, nullable=False)
    end_ms: Mapped[int] = mapped_column(BigInteger, nullable=False)

    recording: Mapped[Recording] = relationship(back_populates="intervals")


class TranscriptSegment(Base):
    __tablename__ = "transcript_segments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    recording_id: Mapped[int] = mapped_column(ForeignKey("recordings.id", ondelete="CASCADE"), index=True)
    idx: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    start_ms: Mapped[int] = mapped_column(BigInteger, nullable=False)
    end_ms: Mapped[int] = mapped_column(BigInteger, nullable=False)
    speaker: Mapped[str | None] = mapped_column(String(128), nullable=True)
    user_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    words: Mapped[list] = mapped_column(JSON, default=list, nullable=False)

    recording: Mapped[Recording] = relationship(back_populates="segments")


class Protocol(Base):
    __tablename__ = "protocols"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    recording_id: Mapped[int] = mapped_column(
        ForeignKey("recordings.id", ondelete="CASCADE"), unique=True, index=True
    )
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    decisions: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    tasks: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    questions: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    chapters: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    quotes: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    participants: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    method: Mapped[str] = mapped_column(String(32), default="fallback", nullable=False)
    model: Mapped[str | None] = mapped_column(String(255), nullable=True)
    raw: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    recording: Mapped[Recording] = relationship(back_populates="protocol")


class ProtocolAnnotation(Base):
    __tablename__ = "protocol_annotations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    recording_id: Mapped[int] = mapped_column(
        ForeignKey("recordings.id", ondelete="CASCADE"), unique=True, index=True
    )
    purpose: Mapped[str] = mapped_column(Text, default="", nullable=False)
    agenda: Mapped[list] = mapped_column(JSON, default=list, nullable=False)

    recording: Mapped[Recording] = relationship(back_populates="annotation")
