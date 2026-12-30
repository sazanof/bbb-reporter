from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from app.config import Settings
from app.pipeline.asr import AsrSegment

logger = logging.getLogger(__name__)


@dataclass
class DiarizationTurn:
    start_ms: int
    end_ms: int
    speaker: str


class DiarizationError(Exception):
    pass


def assign_speakers(segments: list[AsrSegment], turns: list[DiarizationTurn]) -> list[AsrSegment]:
    if not turns:
        return segments
    for segment in segments:
        best_turn = None
        best_overlap = 0
        for turn in turns:
            overlap = min(segment.end_ms, turn.end_ms) - max(segment.start_ms, turn.start_ms)
            if overlap > best_overlap:
                best_overlap = overlap
                best_turn = turn
        segment.speaker = best_turn.speaker if best_turn else None
    return segments


class PyannoteDiarizer:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def diarize(self, audio_path: Path) -> list[DiarizationTurn]:
        try:
            from pyannote.audio import Pipeline
        except ImportError as exc:
            raise DiarizationError(
                "pyannote.audio is not installed; install requirements-diarization.txt or disable DIARIZATION_ENABLED"
            ) from exc
        if not self.settings.hf_token:
            raise DiarizationError("HF_TOKEN is required for pyannote diarization")
        try:
            pipeline = Pipeline.from_pretrained(self.settings.pyannote_model, use_auth_token=self.settings.hf_token)
            annotation = pipeline(str(audio_path))
        except Exception as exc:
            raise DiarizationError(f"pyannote diarization failed: {exc}") from exc
        turns: list[DiarizationTurn] = []
        for turn, _, speaker in annotation.itertracks(yield_label=True):
            turns.append(
                DiarizationTurn(
                    start_ms=int(round(float(turn.start) * 1000)),
                    end_ms=int(round(float(turn.end) * 1000)),
                    speaker=str(speaker),
                )
            )
        return turns


def run_diarization(settings: Settings, audio_path: Path, segments: list[AsrSegment]) -> tuple[list[DiarizationTurn], list[str]]:
    warnings: list[str] = []
    if not settings.diarization_enabled:
        return [], warnings
    try:
        turns = PyannoteDiarizer(settings).diarize(audio_path)
        assign_speakers(segments, turns)
        return turns, warnings
    except Exception as exc:
        logger.warning("Diarization disabled for this job: %s", exc)
        warnings.append(f"diarization_failed: {exc}")
        return [], warnings
