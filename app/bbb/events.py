from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from defusedxml import ElementTree as DefusedET


@dataclass
class BbbEvent:
    sequence: int
    module: str
    event_name: str
    timestamp_ms: int | None
    ts_utc_ms: int | None
    rel_ms: int
    date: str | None
    payload: dict[str, Any]


@dataclass
class EventParseResult:
    events: list[BbbEvent] = field(default_factory=list)
    intervals: list[tuple[int, int | None]] = field(default_factory=list)
    participants: list[dict[str, Any]] = field(default_factory=list)
    audio_tracks: list[dict[str, Any]] = field(default_factory=list)
    anchor_epoch_ms: int | None = None
    has_record_marks: bool = False
    meeting_name: str | None = None
    warnings: list[str] = field(default_factory=list)


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _text(value: Any) -> str | None:
    if value is None:
        return None
    value = str(value).strip()
    return value or None


def _element_to_value(element) -> Any:
    children = list(element)
    if not children:
        return _text(element.text)
    result: dict[str, Any] = {}
    for child in children:
        name = _local_name(child.tag)
        value = _element_to_value(child)
        if name in result:
            if not isinstance(result[name], list):
                result[name] = [result[name]]
            result[name].append(value)
        else:
            result[name] = value
    if element.attrib:
        for key, value in element.attrib.items():
            result.setdefault(f"@{key}", value)
    return result


def _field(payload: dict[str, Any], *names: str) -> Any:
    for name in names:
        if name in payload:
            return payload[name]
        for key, value in payload.items():
            if key.lower() == name.lower():
                return value
    return None


def _to_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, list):
        value = value[0] if value else None
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return None


def _truthy(value: Any) -> bool:
    if isinstance(value, list):
        value = value[0] if value else None
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"true", "1", "yes", "on"}


def _event_from_element(element, sequence: int) -> BbbEvent | None:
    event_name = element.attrib.get("eventname") or element.attrib.get("eventName")
    if not event_name:
        return None
    module = element.attrib.get("module", "")
    timestamp_raw = element.attrib.get("timestamp")
    timestamp_ms = _to_int(timestamp_raw)
    payload: dict[str, Any] = {}
    for child in element:
        payload[_local_name(child.tag)] = _element_to_value(child)
    ts_utc_ms = _to_int(_field(payload, "timestampUTC", "timestampUtc"))
    date_value = _text(_field(payload, "date"))
    return BbbEvent(
        sequence=sequence,
        module=module,
        event_name=str(event_name),
        timestamp_ms=timestamp_ms,
        ts_utc_ms=ts_utc_ms,
        rel_ms=0,
        date=date_value,
        payload=payload,
    )


def _extract_audio_tracks(events: list[BbbEvent]) -> list[dict[str, Any]]:
    tracks: dict[str, dict[str, Any]] = {}
    for event in events:
        if event.event_name != "AudioTrackPublishedEvent":
            continue
        filename = _text(_field(event.payload, "filename", "file", "path"))
        if not filename:
            continue
        basename = Path(filename.replace("\\", "/")).name
        tracks[basename] = {
            "filename": filename,
            "basename": basename,
            "bbb_internal_user_id": _text(_field(event.payload, "userId", "userID")),
            "start_ms": event.rel_ms,
            "ts_utc_ms": event.ts_utc_ms,
        }
    return list(tracks.values())


def _extract_participants(events: list[BbbEvent]) -> list[dict[str, Any]]:
    participants: dict[str, dict[str, Any]] = {}
    for event in events:
        if event.event_name not in {
            "ParticipantJoinEvent",
            "ParticipantStatusChangeEvent",
            "ParticipantLeftEvent",
            "RecordStatusEvent",
        }:
            continue
        payload = event.payload
        external_id = _text(
            _field(payload, "externalUserId", "externalUserID", "external_user_id")
        )
        internal_id = _text(_field(payload, "userId", "userID"))
        name = _text(_field(payload, "name", "fullName"))
        role = _text(_field(payload, "role"))
        key = internal_id or external_id or name or f"participant-{event.sequence}"
        existing = participants.setdefault(
            key,
            {
                "bbb_user_id": external_id,
                "bbb_internal_user_id": internal_id,
                "name": name,
                "role": role,
                "first_seen_ms": event.rel_ms,
                "last_seen_ms": event.rel_ms,
            },
        )
        if external_id:
            existing["bbb_user_id"] = external_id
        if internal_id:
            existing["bbb_internal_user_id"] = internal_id
        if internal_id and not existing.get("bbb_internal_user_id"):
            existing["bbb_internal_user_id"] = internal_id
        if name and not existing.get("name"):
            existing["name"] = name
        if role and not existing.get("role"):
            existing["role"] = role
        existing["last_seen_ms"] = max(existing.get("last_seen_ms") or event.rel_ms, event.rel_ms)
    return list(participants.values())


def parse_events_xml(path: str | Path, close_open_interval_at_ms: int | None = None) -> EventParseResult:
    path = Path(path)
    result = EventParseResult()
    try:
        root = DefusedET.parse(str(path)).getroot()
    except Exception as exc:
        result.warnings.append(f"events_xml_parse_error: {exc}")
        return result

    for child in root:
        if _local_name(child.tag) == "meeting":
            result.meeting_name = _text(child.attrib.get("name"))
            if result.meeting_name:
                break

    events: list[BbbEvent] = []
    sequence = 0
    for element in root.iter():
        if _local_name(element.tag) != "event":
            continue
        event = _event_from_element(element, sequence)
        if event is not None:
            events.append(event)
            sequence += 1

    # BBB 4 `events.xml` timestampUTC is reliable; the legacy `timestamp` attribute is not
    # consistently relative to meeting start (observed ~19M value on BBB 4.0.8).
    utc_values = [event.ts_utc_ms for event in events if event.ts_utc_ms is not None]
    if utc_values:
        anchor = min(utc_values)
    else:
        timestamps = [event.timestamp_ms for event in events if event.timestamp_ms is not None]
        anchor = min(timestamps) if timestamps else 0
    result.anchor_epoch_ms = anchor

    for event in events:
        if event.ts_utc_ms is not None:
            event.rel_ms = event.ts_utc_ms - anchor
        elif event.timestamp_ms is not None:
            event.ts_utc_ms = anchor + event.timestamp_ms
            event.rel_ms = event.timestamp_ms

    events.sort(key=lambda item: (item.ts_utc_ms or 0, item.rel_ms, item.sequence))
    result.events = events

    active_start: int | None = None
    intervals: list[tuple[int, int | None]] = []
    for event in events:
        if event.event_name != "RecordStatusEvent":
            continue
        status = _field(event.payload, "status")
        is_active = _truthy(status)
        result.has_record_marks = True
        if is_active and active_start is None:
            active_start = event.rel_ms
        elif not is_active and active_start is not None:
            if event.rel_ms >= active_start:
                intervals.append((active_start, event.rel_ms))
            active_start = None
    if active_start is not None:
        intervals.append((active_start, close_open_interval_at_ms))

    result.intervals = _merge_intervals(intervals)
    result.participants = _extract_participants(events)
    result.audio_tracks = _extract_audio_tracks(events)
    return result


def _merge_intervals(intervals: list[tuple[int, int | None]]) -> list[tuple[int, int | None]]:
    cleaned = sorted((max(0, start), end) for start, end in intervals if end is None or end > start)
    if not cleaned:
        return []
    merged: list[tuple[int, int | None]] = [cleaned[0]]
    for start, end in cleaned[1:]:
        prev_start, prev_end = merged[-1]
        if prev_end is None:
            continue
        if start <= prev_end:
            merged[-1] = (prev_start, end if end is None else max(prev_end, end))
        else:
            merged.append((start, end))
    return merged


def record_intervals_for_processing(
    parse_result: EventParseResult,
    meeting_end_ms: int,
    filter_by_record_intervals: bool = True,
) -> list[tuple[int, int]]:
    if not filter_by_record_intervals:
        return [(0, max(meeting_end_ms, 0))] if meeting_end_ms >= 0 else []
    intervals: list[tuple[int, int]] = []
    for start, end in parse_result.intervals:
        resolved_end = meeting_end_ms if end is None else end
        resolved_start = max(0, start)
        resolved_end = max(resolved_end, resolved_start)
        if resolved_end > resolved_start:
            intervals.append((resolved_start, resolved_end))
    if not intervals and not parse_result.has_record_marks and meeting_end_ms > 0:
        return [(0, meeting_end_ms)]
    return intervals
