from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from urllib.parse import quote_plus, urlencode

import httpx
from defusedxml import ElementTree as DefusedET

logger = logging.getLogger(__name__)


class BbbApiError(Exception):
    def __init__(self, message: str, message_key: str | None = None, returncode: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.message_key = message_key
        self.returncode = returncode


@dataclass
class RecordingInfo:
    record_id: str
    meeting_id: str
    internal_meeting_id: str | None
    name: str | None = None
    state: str | None = None
    start_time_ms: int | None = None
    end_time_ms: int | None = None
    participants: int | None = None
    playback_url: str | None = None
    formats: list[dict] = field(default_factory=list)
    raw: dict = field(default_factory=dict)


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child_text(element, name: str) -> str | None:
    for child in element:
        if _local_name(child.tag) == name:
            if child.text is not None and child.text.strip():
                return child.text.strip()
            return ""
    return None


def _to_int(value: str | None) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def parse_recording_xml(xml_text: str) -> RecordingInfo:
    try:
        root = DefusedET.fromstring(xml_text)
    except Exception as exc:  # pragma: no cover - malformed server response
        raise BbbApiError(f"Invalid XML from BBB: {exc}") from exc

    returncode = _child_text(root, "returncode") or ""
    if returncode != "SUCCESS":
        raise BbbApiError(
            _child_text(root, "message") or "BigBlueButton API call failed",
            message_key=_child_text(root, "messageKey"),
            returncode=returncode,
        )

    recordings_el = None
    for child in root:
        if _local_name(child.tag) == "recordings":
            recordings_el = child
            break
    if recordings_el is None:
        raise BbbApiError("No recordings element in BBB response", message_key="noRecordings")
    recording_el = None
    for child in recordings_el:
        if _local_name(child.tag) == "recording":
            recording_el = child
            break
    if recording_el is None:
        raise BbbApiError("No recording found", message_key="noRecordings")

    formats: list[dict] = []
    playback_url = None
    for playback in recordings_el.iter():
        if _local_name(playback.tag) != "playback":
            continue
        for fmt in playback:
            if _local_name(fmt.tag) != "format":
                continue
            url = _child_text(fmt, "url")
            item = {
                "type": _child_text(fmt, "type"),
                "url": url,
                "processing_time": _to_int(_child_text(fmt, "processingTime")),
                "length": _to_int(_child_text(fmt, "length")),
            }
            formats.append(item)
            if playback_url is None and url:
                playback_url = url

    raw_payload = {
        "recordID": _child_text(recording_el, "recordID"),
        "meetingID": _child_text(recording_el, "meetingID"),
        "internalMeetingID": _child_text(recording_el, "internalMeetingID"),
        "name": _child_text(recording_el, "name"),
        "state": _child_text(recording_el, "state"),
        "startTime": _to_int(_child_text(recording_el, "startTime")),
        "endTime": _to_int(_child_text(recording_el, "endTime")),
        "participants": _to_int(_child_text(recording_el, "participants")),
    }

    return RecordingInfo(
        record_id=raw_payload["recordID"] or "",
        meeting_id=raw_payload["meetingID"] or "",
        internal_meeting_id=raw_payload["internalMeetingID"],
        name=raw_payload["name"],
        state=raw_payload["state"],
        start_time_ms=raw_payload["startTime"],
        end_time_ms=raw_payload["endTime"],
        participants=raw_payload["participants"],
        playback_url=playback_url,
        formats=formats,
        raw=raw_payload,
    )


class BigBlueButtonClient:
    """Minimal BBB 4 API client for read-only recording metadata calls."""

    def __init__(self, api_url: str, secret: str, verify_ssl: bool = True, timeout: float = 20.0) -> None:
        self.api_url = api_url.rstrip("/") + "/"
        self.secret = secret
        self.verify_ssl = verify_ssl
        self.timeout = timeout

    def _build_url(self, method: str, params: dict | None = None) -> str:
        params = params or {}
        query = urlencode([(k, str(v)) for k, v in params.items() if v is not None], quote_via=quote_plus)
        checksum = hashlib.sha1((method + query + self.secret).encode("utf-8")).hexdigest()
        full_query = f"{query}&checksum={checksum}" if query else f"checksum={checksum}"
        return f"{self.api_url}api/{method}?{full_query}"

    def _get_xml(self, method: str, params: dict | None = None) -> str:
        url = self._build_url(method, params)
        try:
            with httpx.Client(verify=self.verify_ssl, timeout=self.timeout) as client:
                response = client.get(url)
                response.raise_for_status()
                return response.text
        except httpx.HTTPError as exc:
            raise BbbApiError(f"BBB API request failed: {exc}") from exc

    def get_recording(self, record_id: str) -> RecordingInfo:
        xml_text = self._get_xml("getRecordings", {"recordID": record_id})
        info = parse_recording_xml(xml_text)
        if not info.record_id:
            info.record_id = record_id
        return info

    def get_recording_processing_info(self) -> dict:
        xml_text = self._get_xml("getRecordingProcessingInfo")
        root = DefusedET.fromstring(xml_text)
        if (_child_text(root, "returncode") or "") != "SUCCESS":
            raise BbbApiError(_child_text(root, "message") or "getRecordingProcessingInfo failed")
        result = {}
        for child in root:
            key = _local_name(child.tag)
            if child.text is not None:
                result[key] = child.text.strip()
        return result
