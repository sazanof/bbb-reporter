from __future__ import annotations

from pathlib import Path

from app.bbb.events import parse_events_xml, record_intervals_for_processing
from app.pipeline.asr import AsrSegment
from app.pipeline.protocol import filter_segments_by_intervals, format_timestamp


def _write_events(path: Path) -> Path:
    path.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<recording>
  <event timestamp="1000" module="PARTICIPANT" eventname="ParticipantJoinEvent">
    <timestampUTC>1700000001000</timestampUTC>
    <name>Alice</name>
    <role>MODERATOR</role>
    <externalUserId>42</externalUserId>
    <userId>internal-a</userId>
  </event>
  <event timestamp="2000" module="PARTICIPANT" eventname="RecordStatusEvent">
    <timestampUTC>1700000002000</timestampUTC>
    <status>true</status>
    <userId>internal-a</userId>
  </event>
  <event timestamp="6000" module="PARTICIPANT" eventname="RecordStatusEvent">
    <timestampUTC>1700000006000</timestampUTC>
    <status>false</status>
    <userId>internal-a</userId>
  </event>
  <event timestamp="9000" module="PARTICIPANT" eventname="RecordStatusEvent">
    <timestampUTC>1700000009000</timestampUTC>
    <status>true</status>
    <userId>internal-a</userId>
  </event>
  <event timestamp="12000" module="PARTICIPANT" eventname="RecordStatusEvent">
    <timestampUTC>1700000012000</timestampUTC>
    <status>false</status>
    <userId>internal-a</userId>
  </event>
  <event timestamp="13000" module="CHAT" eventname="PublicChatEvent">
    <timestampUTC>1700000013000</timestampUTC>
    <senderId>internal-a</senderId>
    <message>Hello</message>
  </event>
</recording>
""",
        encoding="utf-8",
    )
    return path


def test_parse_record_intervals_and_anchor(tmp_path):
    parsed = parse_events_xml(_write_events(tmp_path / "events.xml"))
    assert parsed.anchor_epoch_ms == 1700000001000
    assert parsed.has_record_marks is True
    assert parsed.intervals == [(1000, 5000), (8000, 11000)]
    assert len(parsed.events) == 6
    assert parsed.events[0].rel_ms == 0
    assert parsed.events[0].payload["name"] == "Alice"
    assert len(parsed.participants) == 1
    assert parsed.participants[0]["bbb_user_id"] == "42"
    assert parsed.participants[0]["bbb_internal_user_id"] == "internal-a"


def test_parse_meeting_title(tmp_path):
    xml = """<?xml version="1.0"?><recording>
      <meeting id="rec-1" externalId="ext-1" name="Weekly sync"/>
      <event timestamp="1000" module="CHAT" eventname="PublicChatEvent"><timestampUTC>1700000000000</timestampUTC></event>
    </recording>"""
    path = tmp_path / "events.xml"
    path.write_text(xml, encoding="utf-8")
    parsed = parse_events_xml(path)
    assert parsed.meeting_name == "Weekly sync"


def test_parse_audio_track_and_record_intervals_from_timestamp_utc(tmp_path):
    xml = """<?xml version="1.0"?><recording>
      <event timestamp="999999" module="PARTICIPANT" eventname="ParticipantJoinEvent">
        <timestampUTC>1700000000000</timestampUTC><name>Alice</name><role>MODERATOR</role>
        <userId>u-internal</userId><externalUserId>42</externalUserId>
      </event>
      <event timestamp="999999" module="PARTICIPANT" eventname="RecordStatusEvent">
        <timestampUTC>1700000500000</timestampUTC><status>true</status>
      </event>
      <event timestamp="999999" module="bbb-webrtc-sfu" eventname="AudioTrackPublishedEvent">
        <timestampUTC>1700000500200</timestampUTC><userId>u-internal</userId>
        <filename>/var/lib/bbb-webrtc-recorder/audio/meeting/microphone-u-internal-1700000500001.webm</filename>
      </event>
      <event timestamp="999999" module="PARTICIPANT" eventname="RecordStatusEvent">
        <timestampUTC>1700000510000</timestampUTC><status>false</status>
      </event>
    </recording>"""
    path = tmp_path / "events.xml"
    path.write_text(xml, encoding="utf-8")
    parsed = parse_events_xml(path)
    assert parsed.anchor_epoch_ms == 1700000000000
    assert parsed.intervals == [(500000, 510000)]
    assert len(parsed.audio_tracks) == 1
    assert parsed.audio_tracks[0]["basename"] == "microphone-u-internal-1700000500001.webm"
    assert parsed.audio_tracks[0]["bbb_internal_user_id"] == "u-internal"
    assert parsed.audio_tracks[0]["start_ms"] == 500200


def test_open_interval_closed_by_duration(tmp_path):
    xml = """<?xml version="1.0"?><recording>
      <event timestamp="1000" module="PARTICIPANT" eventname="RecordStatusEvent">
        <timestampUTC>1700000001000</timestampUTC><status>true</status>
      </event>
    </recording>"""
    path = tmp_path / "events.xml"
    path.write_text(xml, encoding="utf-8")
    parsed = parse_events_xml(path)
    assert parsed.intervals == [(0, None)]
    assert record_intervals_for_processing(parsed, 10000) == [(0, 10000)]


def test_no_marks_falls_back_to_full_duration(tmp_path):
    xml = """<?xml version="1.0"?><recording>
      <event timestamp="0" module="CHAT" eventname="PublicChatEvent"><timestampUTC>1700000000000</timestampUTC></event>
    </recording>"""
    path = tmp_path / "events.xml"
    path.write_text(xml, encoding="utf-8")
    parsed = parse_events_xml(path)
    assert parsed.has_record_marks is False
    assert record_intervals_for_processing(parsed, 15000) == [(0, 15000)]
    assert record_intervals_for_processing(parsed, 15000, filter_by_record_intervals=False) == [(0, 15000)]


def test_filter_segments_by_intervals():
    segments = [
        AsrSegment(0, 1000, "outside start"),
        AsrSegment(1500, 2500, "inside"),
        AsrSegment(2500, 4000, "crossing"),
        AsrSegment(7000, 8000, "inside second"),
    ]
    filtered = filter_segments_by_intervals(segments, [(2000, 3000), (6500, 9000)])
    assert [(item.start_ms, item.end_ms, item.text) for item in filtered] == [
        (2000, 2500, "inside"),
        (2500, 3000, "crossing"),
        (7000, 8000, "inside second"),
    ]


def test_format_timestamp():
    assert format_timestamp(0) == "00:00"
    assert format_timestamp(65000) == "01:05"
    assert format_timestamp(3661000) == "01:01:01"
