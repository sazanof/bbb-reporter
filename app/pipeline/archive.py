from __future__ import annotations

import logging
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

_INTERNAL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,255}$")
_AUDIO_EXTENSIONS = {".wav", ".mp3", ".ogg", ".opus", ".flac", ".m4a", ".aac", ".webm"}


class ArchiveError(Exception):
    pass


class ArchiveNotFoundError(ArchiveError):
    pass


@dataclass
class ArchiveFiles:
    root: Path
    events_xml: Path | None
    audio_files: list[Path]

    @property
    def primary_audio(self) -> Path | None:
        if not self.audio_files:
            return None
        # Prefer WAV when available, then largest file (usually the mixed meeting audio).
        wav_files = [file for file in self.audio_files if file.suffix.lower() == ".wav"]
        candidates = wav_files or self.audio_files
        return max(candidates, key=lambda file: file.stat().st_size)


def validate_internal_meeting_id(internal_meeting_id: str) -> str:
    if not internal_meeting_id or not _INTERNAL_ID_RE.fullmatch(internal_meeting_id):
        raise ArchiveError("Invalid internal meeting id")
    return internal_meeting_id


def discover_archive(raw_dir: str | Path, internal_meeting_id: str, audio_patterns: list[str] | None = None) -> ArchiveFiles:
    raw_root = Path(raw_dir).expanduser().resolve()
    internal_meeting_id = validate_internal_meeting_id(internal_meeting_id)
    root = (raw_root / internal_meeting_id).resolve()
    try:
        root.relative_to(raw_root)
    except ValueError as exc:
        raise ArchiveError("Archive path escapes raw directory") from exc
    if not root.exists() or not root.is_dir():
        raise ArchiveNotFoundError(f"Archive directory not found: {root}")

    events_xml = root / "events.xml"
    if not events_xml.exists():
        candidates = sorted(root.rglob("events.xml"))
        events_xml = candidates[0] if candidates else None

    audio_candidates: dict[str, Path] = {}
    # BBB 4 stores per-microphone audio in <raw>/<meeting>/audio/*.webm.
    # Prefer that directory so unrelated .webm files (video/screenshare) are never picked.
    audio_dir = root / "audio"
    if audio_dir.is_dir():
        for candidate in audio_dir.rglob("*"):
            if candidate.is_file() and candidate.suffix.lower() in _AUDIO_EXTENSIONS:
                audio_candidates[str(candidate.resolve())] = candidate

    if not audio_candidates and audio_patterns:
        for pattern in audio_patterns:
            for candidate in root.glob(pattern):
                if candidate.is_file() and candidate.suffix.lower() in _AUDIO_EXTENSIONS:
                    audio_candidates[str(candidate.resolve())] = candidate
    elif not audio_candidates:
        for candidate in root.rglob("*"):
            if candidate.is_file() and candidate.suffix.lower() in _AUDIO_EXTENSIONS:
                audio_candidates[str(candidate.resolve())] = candidate

    audio_files = sorted(audio_candidates.values(), key=lambda file: str(file))
    return ArchiveFiles(root=root, events_xml=events_xml, audio_files=audio_files)


def ffprobe_duration_ms(path: str | Path, timeout: float = 120.0) -> int:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(path),
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except FileNotFoundError as exc:
        raise ArchiveError("ffprobe is not installed") from exc
    except subprocess.TimeoutExpired as exc:
        raise ArchiveError("ffprobe timeout") from exc
    if result.returncode != 0:
        raise ArchiveError(f"ffprobe failed: {result.stderr.strip()}")
    try:
        return int(round(float(result.stdout.strip()) * 1000))
    except ValueError as exc:
        raise ArchiveError(f"ffprobe returned an invalid duration: {result.stdout!r}") from exc


def convert_to_wav(input_path: str | Path, output_path: str | Path, timeout: float = 3600.0) -> Path:
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(input_path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-c:a",
        "pcm_s16le",
        str(output_path),
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except FileNotFoundError as exc:
        raise ArchiveError("ffmpeg is not installed") from exc
    except subprocess.TimeoutExpired as exc:
        raise ArchiveError("ffmpeg timeout") from exc
    if result.returncode != 0:
        raise ArchiveError(f"ffmpeg failed: {result.stderr.strip()}")
    if not output_path.exists() or output_path.stat().st_size == 0:
        raise ArchiveError("ffmpeg produced an empty audio file")
    return output_path
