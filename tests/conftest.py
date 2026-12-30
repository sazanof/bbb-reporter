from __future__ import annotations

import sys
from pathlib import Path

import jwt
import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import Settings  # noqa: E402
from app.i18n import _translation  # noqa: E402
from app.main import create_app  # noqa: E402

TEST_BBB_SECRET = "test-bbb-secret-that-is-long-enough-for-hs256"
TEST_API_KEY = "test-api-key"


@pytest.fixture(autouse=True)
def _clear_translation_cache():
    _translation.cache_clear()
    yield
    _translation.cache_clear()


@pytest.fixture
def settings(tmp_path):
    return Settings(
        database_url=f"sqlite:///{tmp_path / 'test.db'}",
        data_dir=tmp_path / "data",
        bbb_api_url="http://bbb.test/bigbluebutton/",
        bbb_secret=TEST_BBB_SECRET,
        bbb_verify_ssl=False,
        bbb_raw_dir=tmp_path / "raw",
        api_key=TEST_API_KEY,
        webhook_url="",
        webhook_secret="",
        worker_enabled=False,
        asr_backend="mock",
        llm_enabled=False,
        annotation_enabled=True,
        diarization_enabled=False,
        default_language="ru",
        supported_languages="ru,en",
    )


@pytest.fixture
def app(settings):
    return create_app(settings)


@pytest.fixture
def client(app):
    with TestClient(app) as test_client:
        yield test_client


def make_ready_token(record_id: str, meeting_id: str, secret: str = TEST_BBB_SECRET) -> str:
    return jwt.encode({"meeting_id": meeting_id, "record_id": record_id}, secret, algorithm="HS256")
