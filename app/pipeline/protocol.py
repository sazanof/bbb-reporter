from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field

import httpx

from app.bbb.events import BbbEvent
from app.config import Settings
from app.i18n import tr
from app.pipeline.asr import AsrSegment

logger = logging.getLogger(__name__)


@dataclass
class ProtocolResult:
    summary: str = ""
    decisions: list = field(default_factory=list)
    tasks: list = field(default_factory=list)
    questions: list = field(default_factory=list)
    chapters: list = field(default_factory=list)
    quotes: list = field(default_factory=list)
    participants: list = field(default_factory=list)
    method: str = "fallback"
    model: str | None = None
    raw: dict | None = None
    warnings: list[str] = field(default_factory=list)


def format_timestamp(ms: int | None) -> str:
    if ms is None:
        return "00:00"
    total_seconds = max(0, int(ms // 1000))
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}"
    return f"{minutes:02d}:{seconds:02d}"


def filter_segments_by_intervals(
    segments: list[AsrSegment], intervals: list[tuple[int, int]]
) -> list[AsrSegment]:
    if not intervals:
        return list(segments)
    result: list[AsrSegment] = []
    for segment in segments:
        best_overlap = 0
        best_start = None
        best_end = None
        for interval_start, interval_end in intervals:
            overlap = min(segment.end_ms, interval_end) - max(segment.start_ms, interval_start)
            if overlap > best_overlap:
                best_overlap = overlap
                best_start = max(segment.start_ms, interval_start)
                best_end = min(segment.end_ms, interval_end)
        if best_overlap > 0 and best_start is not None and best_end is not None and best_end > best_start:
            cloned = AsrSegment(
                start_ms=best_start,
                end_ms=best_end,
                text=segment.text,
                confidence=segment.confidence,
                words=segment.words,
                speaker=segment.speaker,
                user_id=segment.user_id,
            )
            result.append(cloned)
    return result


def _format_transcript(segments: list[AsrSegment], locale: str) -> str:
    lines = []
    unknown = tr(locale, "protocol.speaker_unknown")
    for segment in segments:
        speaker = segment.speaker or unknown
        lines.append(f"[{format_timestamp(segment.start_ms)}] {speaker}: {segment.text}")
    return "\n".join(lines)


def _events_context(events: list[BbbEvent], max_items: int = 200) -> str:
    lines = []
    for event in events:
        if event.event_name in {
            "PublicChatEvent",
            "GotoSlideEvent",
            "SharePresentationEvent",
            "PollPublishedRecordEvent",
            "PollStartedRecordEvent",
            "ParticipantJoinEvent",
        }:
            payload = json.dumps(event.payload, ensure_ascii=False)
            lines.append(f"[{format_timestamp(event.rel_ms)}] {event.event_name}: {payload[:500]}")
        if len(lines) >= max_items:
            break
    return "\n".join(lines)


def _split_transcript_chunks(transcript_text: str, max_chars: int) -> list[str]:
    if len(transcript_text) <= max_chars:
        return [transcript_text] if transcript_text else []
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0
    for line in transcript_text.splitlines():
        if current and current_len + len(line) + 1 > max_chars:
            chunks.append("\n".join(current))
            current = []
            current_len = 0
        current.append(line)
        current_len += len(line) + 1
    if current:
        chunks.append("\n".join(current))
    return chunks


def _parse_json_response(content: str) -> dict:
    content = content.strip()
    content = re.sub(r"^```(?:json)?\s*", "", content, flags=re.IGNORECASE)
    content = re.sub(r"\s*```$", "", content)
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        start = content.find("{")
        end = content.rfind("}")
        if start != -1 and end != -1 and end > start:
            return json.loads(content[start : end + 1])
        raise


def _llm_chat(settings: Settings, system_prompt: str, user_prompt: str) -> dict:
    url = settings.llm_base_url.rstrip("/") + "/chat/completions"
    headers = {"Content-Type": "application/json"}
    if settings.llm_api_key:
        headers["Authorization"] = f"Bearer {settings.llm_api_key}"
    payload = {
        "model": settings.llm_model,
        "temperature": settings.llm_temperature,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    with httpx.Client(timeout=settings.llm_timeout) as client:
        response = client.post(url, headers=headers, json=payload)
        response.raise_for_status()
        data = response.json()
    content = data["choices"][0]["message"]["content"]
    return _parse_json_response(content)


def _llm_prompt(locale: str, transcript: str, events_context: str, language: str) -> tuple[str, str]:
    system_prompt = tr(locale, "protocol.llm_system_prompt")
    user_template = tr(locale, "protocol.llm_user_prompt")
    user_prompt = user_template.format(
        language=language,
        transcript=transcript,
        events=events_context or "-",
    )
    return system_prompt, user_prompt


def _normalize_list(value, keys_map: dict[str, str] | None = None) -> list:
    if not isinstance(value, list):
        return []
    result = []
    for item in value:
        if isinstance(item, dict):
            result.append(item)
        elif item is not None:
            result.append({"text": str(item)})
    return result


def _generate_llm_protocol(
    settings: Settings,
    locale: str,
    segments: list[AsrSegment],
    events: list[BbbEvent],
) -> ProtocolResult:
    transcript_text = _format_transcript(segments, locale)
    if not transcript_text.strip():
        return _fallback_protocol(settings, locale, segments, events, warnings=["empty_transcript"])
    chunks = _split_transcript_chunks(transcript_text, settings.llm_max_chars)
    events_context = _events_context(events)
    combined = ProtocolResult(method="llm", model=settings.llm_model)
    for index, chunk in enumerate(chunks):
        system_prompt, user_prompt = _llm_prompt(locale, chunk, events_context if index == 0 else "", settings.protocol_language)
        data = _llm_chat(settings, system_prompt, user_prompt)
        if not combined.summary:
            combined.summary = str(data.get("summary") or "").strip()
        else:
            part_summary = str(data.get("summary") or "").strip()
            if part_summary:
                combined.summary = f"{combined.summary}\n\n{part_summary}"
        combined.decisions.extend(_normalize_list(data.get("decisions")))
        combined.tasks.extend(_normalize_list(data.get("tasks")))
        combined.questions.extend(_normalize_list(data.get("questions")))
        combined.chapters.extend(_normalize_list(data.get("chapters")))
        combined.quotes.extend(_normalize_list(data.get("quotes")))
        raw_parts = combined.raw or {"chunks": []}
        raw_parts["chunks"].append(data)
        combined.raw = raw_parts
    if not combined.raw:
        combined.raw = {"chunks": []}
    if not combined.raw.get("chunks"):
        combined.raw["chunks"] = []
    return combined


def _fallback_protocol(
    settings: Settings,
    locale: str,
    segments: list[AsrSegment],
    events: list[BbbEvent],
    warnings: list[str] | None = None,
) -> ProtocolResult:
    warnings = list(warnings or [])
    summary = ""
    if segments:
        summary = " ".join(segment.text.strip() for segment in segments[:5]).strip()
        if len(summary) > 1600:
            summary = summary[:1600].rstrip() + "…"
    else:
        summary = tr(locale, "protocol.no_transcript")
    chapters: list[dict] = []
    for event in events:
        if event.event_name in {"GotoSlideEvent", "SharePresentationEvent"}:
            title = event.payload.get("presentationName") or event.payload.get("slide") or tr(locale, "protocol.slide_chapter")
            chapters.append({"title": str(title), "start_ms": int(event.rel_ms)})
        if len(chapters) >= 30:
            break
    if not chapters and segments:
        chapters = [{"title": tr(locale, "protocol.chapter_beginning"), "start_ms": int(segments[0].start_ms)}]
    quotes = []
    unknown = tr(locale, "protocol.speaker_unknown")
    for segment in sorted(segments, key=lambda item: len(item.text), reverse=True)[:5]:
        if segment.text.strip():
            quotes.append(
                {
                    "text": segment.text.strip(),
                    "start_ms": int(segment.start_ms),
                    "speaker": segment.speaker or unknown,
                }
            )
    quotes = sorted(quotes, key=lambda item: item["start_ms"])
    return ProtocolResult(
        summary=summary,
        chapters=chapters,
        quotes=quotes,
        method="fallback",
        model=None,
        warnings=warnings,
    )


def build_protocol(
    settings: Settings,
    locale: str,
    segments: list[AsrSegment],
    events: list[BbbEvent],
    participants: list[dict] | None = None,
) -> ProtocolResult:
    warnings: list[str] = []
    if settings.llm_enabled:
        try:
            result = _generate_llm_protocol(settings, locale, segments, events)
        except Exception as exc:
            logger.warning("LLM protocol generation failed, falling back: %s", exc)
            warnings.append(f"llm_failed: {exc}")
            result = _fallback_protocol(settings, locale, segments, events, warnings=warnings)
    else:
        result = _fallback_protocol(settings, locale, segments, events, warnings=warnings)
    result.participants = list(participants or [])
    # Ensure a stable schema for downstream consumers.
    for collection_name in ("decisions", "tasks", "questions", "chapters", "quotes"):
        value = getattr(result, collection_name)
        if not isinstance(value, list):
            setattr(result, collection_name, [])
    return result
