from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from app.config import Settings

logger = logging.getLogger(__name__)


@dataclass
class WordTiming:
    start_ms: int
    end_ms: int
    word: str
    probability: float | None = None


@dataclass
class AsrSegment:
    start_ms: int
    end_ms: int
    text: str
    confidence: float | None = None
    words: list[dict] = field(default_factory=list)
    speaker: str | None = None
    user_id: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


class AsrError(Exception):
    pass


class BaseAsr:
    def transcribe(
        self,
        audio_path: Path,
        language: str | None = None,
        progress_callback: Callable[[int], None] | None = None,
    ) -> list[AsrSegment]:
        raise NotImplementedError


class MockAsr(BaseAsr):
    """Deterministic ASR provider for tests and local smoke runs without a model."""

    def __init__(self, text: str = "Тестовая расшифровка встречи.") -> None:
        self.text = text

    def transcribe(self, audio_path: Path, language: str | None = None, progress_callback=None) -> list[AsrSegment]:
        try:
            from app.pipeline.archive import ffprobe_duration_ms

            duration_ms = ffprobe_duration_ms(audio_path)
        except Exception:
            duration_ms = 5000
        duration_ms = max(duration_ms, 1000)
        mid = duration_ms // 2
        segments = [
            AsrSegment(start_ms=0, end_ms=mid, text=self.text, confidence=0.9),
            AsrSegment(start_ms=mid, end_ms=duration_ms, text="Продолжение расшифровки.", confidence=0.9),
        ]
        if progress_callback:
            progress_callback(100)
        return segments


class FasterWhisperAsr(BaseAsr):
    _models: dict[tuple, object] = {}
    _lock = threading.Lock()

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def _get_model(self):
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise AsrError(
                "faster-whisper is not installed; install requirements-asr.txt or set ASR_BACKEND=mock"
            ) from exc
        key = (
            self.settings.whisper_model,
            self.settings.whisper_device,
            self.settings.whisper_compute_type,
        )
        with self._lock:
            if key not in self._models:
                self._models[key] = WhisperModel(
                    self.settings.whisper_model,
                    device=self.settings.whisper_device,
                    compute_type=self.settings.whisper_compute_type,
                )
            return self._models[key]

    def transcribe(self, audio_path: Path, language: str | None = None, progress_callback=None) -> list[AsrSegment]:
        model = self._get_model()
        language = language or self.settings.whisper_language or None
        try:
            segments_iter, info = model.transcribe(
                str(audio_path),
                language=language,
                beam_size=self.settings.whisper_beam_size,
                vad_filter=self.settings.whisper_vad_filter,
                word_timestamps=True,
            )
        except Exception as exc:
            raise AsrError(f"faster-whisper failed: {exc}") from exc

        total_duration = getattr(info, "duration", None) or 0
        result: list[AsrSegment] = []
        for segment in segments_iter:
            words: list[dict] = []
            probabilities: list[float] = []
            for word in getattr(segment, "words", None) or []:
                probability = getattr(word, "probability", None)
                if probability is not None:
                    probabilities.append(float(probability))
                words.append(
                    {
                        "start_ms": int(round(float(word.start) * 1000)),
                        "end_ms": int(round(float(word.end) * 1000)),
                        "word": str(word.word),
                        "probability": float(probability) if probability is not None else None,
                    }
                )
            confidence = sum(probabilities) / len(probabilities) if probabilities else None
            text = (segment.text or "").strip()
            if text:
                result.append(
                    AsrSegment(
                        start_ms=int(round(float(segment.start) * 1000)),
                        end_ms=int(round(float(segment.end) * 1000)),
                        text=text,
                        confidence=confidence,
                        words=words,
                    )
                )
            if progress_callback and total_duration:
                progress = min(99, int(float(segment.end) / float(total_duration) * 100))
                progress_callback(max(0, progress))
        return result


def get_asr(settings: Settings) -> BaseAsr:
    backend = (settings.asr_backend or "faster-whisper").strip().lower()
    if backend == "mock":
        return MockAsr()
    if backend in {"faster-whisper", "faster_whisper", "whisper"}:
        return FasterWhisperAsr(settings)
    raise AsrError(f"Unsupported ASR_BACKEND: {settings.asr_backend}")
