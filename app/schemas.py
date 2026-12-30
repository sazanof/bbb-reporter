from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class EventOut(BaseModel):
    model_config = ConfigDict(extra="ignore")

    sequence: int
    module: str
    event_name: str
    ts_utc_ms: int | None = None
    rel_ms: int
    payload: dict[str, Any] = {}


class IntervalOut(BaseModel):
    start_ms: int
    end_ms: int


class SegmentOut(BaseModel):
    start_ms: int
    end_ms: int
    speaker: str | None = None
    user_id: str | None = None
    text: str
    confidence: float | None = None
    words: list[dict[str, Any]] = []


class AnnotationOut(BaseModel):
    purpose: str = ""
    agenda: list[str] = Field(default_factory=list)


class ProtocolOut(BaseModel):
    summary: str
    annotation: AnnotationOut = Field(default_factory=AnnotationOut)
    decisions: list[dict[str, Any]] = []
    tasks: list[dict[str, Any]] = []
    questions: list[dict[str, Any]] = []
    chapters: list[dict[str, Any]] = []
    quotes: list[dict[str, Any]] = []
    participants: list[dict[str, Any]] = []
    method: str
    model: str | None = None
    generated_at: str | None = None


class RecordingSummaryOut(BaseModel):
    record_id: str
    meeting_id: str
    internal_meeting_id: str | None = None
    status: str
    status_label: str
    progress: int
    error: str | None = None
    attempts: int
    language: str
    duration_ms: int | None = None
    created_at: str | None = None
    updated_at: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    webhook_sent_at: str | None = None
    webhook_error: str | None = None


class RecordingOut(RecordingSummaryOut):
    recording_start_ms: int | None = None
    recording_end_ms: int | None = None
    playback_url: str | None = None
    participants: list[dict[str, Any]] = []
    annotation: AnnotationOut = Field(default_factory=AnnotationOut)
    warnings: list[str] = []
    intervals: list[IntervalOut] = []
    events: list[EventOut] = []
    transcript: list[SegmentOut] = []
    protocol: ProtocolOut | None = None


class RecordingListOut(BaseModel):
    meeting_id: str
    recordings: list[RecordingSummaryOut]


class AcceptedOut(BaseModel):
    status: str
    record_id: str
    meeting_id: str
    message: str
    recording_status: str | None = None


class HealthOut(BaseModel):
    status: str
    service: str
    version: str
    database: str
    queue: dict[str, int] = {}
