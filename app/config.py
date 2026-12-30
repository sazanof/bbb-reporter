from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        populate_by_name=True,
    )

    # Service
    app_name: str = "bbb-reporter"
    env: str = "production"
    log_level: str = "INFO"
    host: str = "127.0.0.1"
    port: int = 8001
    root_path: str = Field(default="", validation_alias=AliasChoices("ROOT_PATH"))
    docs_enabled: bool = False
    data_dir: Path = Path("./data")
    database_url: str = "sqlite:///./data/bbb-reporter.db"
    worker_enabled: bool = True
    worker_poll_interval: float = 2.0
    max_attempts: int = 3

    # BBB 4
    bbb_api_url: str = Field(
        default="http://127.0.0.1/bigbluebutton/",
        validation_alias=AliasChoices("BBB_API_URL", "BBB_SERVER_BASE_URL"),
    )
    bbb_secret: str = Field(
        default="",
        validation_alias=AliasChoices("BBB_SECRET"),
    )
    bbb_verify_ssl: bool = Field(
        default=True,
        validation_alias=AliasChoices("BBB_VERIFY_SSL"),
    )
    bbb_timeout: float = Field(
        default=20.0,
        validation_alias=AliasChoices("BBB_TIMEOUT"),
    )
    bbb_raw_dir: Path = Field(
        default=Path("/var/bigbluebutton/recording/raw"),
        validation_alias=AliasChoices("BBB_RAW_DIR"),
    )

    # Laravel API
    api_key: str = Field(default="", validation_alias=AliasChoices("API_KEY"))
    webhook_url: str = Field(default="", validation_alias=AliasChoices("WEBHOOK_URL"))
    webhook_secret: str = Field(default="", validation_alias=AliasChoices("WEBHOOK_SECRET"))
    webhook_timeout: float = Field(default=15.0, validation_alias=AliasChoices("WEBHOOK_TIMEOUT"))

    # Localization
    default_language: str = Field(default="ru", validation_alias=AliasChoices("DEFAULT_LANGUAGE"))
    supported_languages: str = Field(default="ru,en", validation_alias=AliasChoices("SUPPORTED_LANGUAGES"))

    # Recording marks
    filter_by_record_intervals: bool = Field(default=True, validation_alias=AliasChoices("FILTER_BY_RECORD_INTERVALS"))

    # ASR
    asr_backend: str = Field(default="faster-whisper", validation_alias=AliasChoices("ASR_BACKEND"))
    whisper_model: str = Field(default="small", validation_alias=AliasChoices("WHISPER_MODEL"))
    whisper_device: str = Field(default="auto", validation_alias=AliasChoices("WHISPER_DEVICE"))
    whisper_compute_type: str = Field(default="int8", validation_alias=AliasChoices("WHISPER_COMPUTE_TYPE"))
    whisper_language: str = Field(default="ru", validation_alias=AliasChoices("WHISPER_LANGUAGE"))
    whisper_beam_size: int = Field(default=5, validation_alias=AliasChoices("WHISPER_BEAM_SIZE"))
    whisper_vad_filter: bool = Field(default=True, validation_alias=AliasChoices("WHISPER_VAD_FILTER"))
    audio_patterns: str = Field(
        default="**/*.webm,**/*.wav,**/*.mp3,**/*.ogg,**/*.opus,**/*.flac,**/*.m4a,**/*.aac",
        validation_alias=AliasChoices("AUDIO_PATTERNS"),
    )

    # Diarization
    diarization_enabled: bool = Field(default=False, validation_alias=AliasChoices("DIARIZATION_ENABLED"))
    hf_token: str = Field(default="", validation_alias=AliasChoices("HF_TOKEN"))
    pyannote_model: str = Field(
        default="pyannote/speaker-diarization-3.1",
        validation_alias=AliasChoices("PYANNOTE_MODEL"),
    )

    # LLM (OpenAI-compatible: OpenAI, Ollama, vLLM, LM Studio, etc.)
    llm_enabled: bool = Field(default=False, validation_alias=AliasChoices("LLM_ENABLED"))
    llm_base_url: str = Field(default="http://127.0.0.1:11434/v1", validation_alias=AliasChoices("LLM_BASE_URL"))
    llm_api_key: str = Field(default="", validation_alias=AliasChoices("LLM_API_KEY"))
    llm_model: str = Field(default="qwen2.5:14b", validation_alias=AliasChoices("LLM_MODEL"))
    llm_timeout: float = Field(default=180.0, validation_alias=AliasChoices("LLM_TIMEOUT"))
    llm_temperature: float = Field(default=0.2, validation_alias=AliasChoices("LLM_TEMPERATURE"))
    llm_max_chars: int = Field(default=12000, validation_alias=AliasChoices("LLM_MAX_CHARS"))
    llm_max_tokens: int = Field(default=0, validation_alias=AliasChoices("LLM_MAX_TOKENS"))
    llm_json_mode: bool = Field(default=False, validation_alias=AliasChoices("LLM_JSON_MODE"))
    llm_verify_ssl: bool = Field(default=True, validation_alias=AliasChoices("LLM_VERIFY_SSL"))
    protocol_language: str = Field(default="ru", validation_alias=AliasChoices("PROTOCOL_LANGUAGE"))
    annotation_enabled: bool = Field(default=True, validation_alias=AliasChoices("ANNOTATION_ENABLED"))

    @field_validator("data_dir", "bbb_raw_dir", mode="before")
    @classmethod
    def _expand_path(cls, value):
        if isinstance(value, str):
            return Path(value).expanduser()
        return value

    @property
    def languages(self) -> list[str]:
        return [item.strip().lower() for item in self.supported_languages.split(",") if item.strip()]

    @property
    def locale_dir(self) -> Path:
        return Path(__file__).resolve().parent.parent / "locale"

    @property
    def audio_globs(self) -> list[str]:
        return [item.strip() for item in self.audio_patterns.split(",") if item.strip()]

    @property
    def tmp_dir(self) -> Path:
        return self.data_dir / "tmp"


@lru_cache
def get_settings() -> Settings:
    return Settings()
