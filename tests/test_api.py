from __future__ import annotations

from tests.conftest import TEST_API_KEY, make_ready_token


def test_healthz(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["database"] == "ok"


def test_recording_ready_requires_valid_token(client):
    response = client.post("/bbb/recording-ready", data={"signed_parameters": "not-a-jwt"})
    assert response.status_code == 401
    assert "Неверный или просроченный токен" in response.json()["detail"]

    response = client.post("/bbb/recording-ready", data={})
    assert response.status_code == 422
    assert "signed_parameters" in response.json()["detail"]


def test_recording_ready_localized_en(client):
    token = make_ready_token("rec-locale", "meet-locale")
    ok = client.post(
        "/bbb/recording-ready",
        data={"signed_parameters": token},
        headers={"Accept-Language": "en-US,en;q=0.9"},
    )
    assert ok.status_code == 200
    assert ok.json()["message"] == "Recording accepted for processing"

    response = client.get(f"/api/v1/recordings/{ok.json()['record_id']}", headers={"X-API-Key": TEST_API_KEY, "Accept-Language": "en"})
    assert response.status_code == 200
    assert response.json()["status_label"] == "Queued"


def test_recording_ready_idempotent_and_api_auth(client):
    token = make_ready_token("rec-1", "meet-1")
    first = client.post("/bbb/recording-ready", data={"signed_parameters": token})
    second = client.post("/bbb/recording-ready", data={"signed_parameters": token})
    assert first.status_code == 200
    assert second.status_code == 200
    assert "уже известна" in second.json()["message"]

    unauthorized = client.get("/api/v1/recordings/rec-1")
    assert unauthorized.status_code == 401
    assert "Неверный API-ключ" in unauthorized.json()["detail"]

    response = client.get("/api/v1/recordings/rec-1", headers={"X-API-Key": TEST_API_KEY})
    assert response.status_code == 200
    data = response.json()
    assert data["record_id"] == "rec-1"
    assert data["meeting_id"] == "meet-1"
    assert data["status"] == "queued"
    assert data["status_label"] == "В очереди"

    missing = client.get("/api/v1/recordings/unknown", headers={"X-API-Key": TEST_API_KEY})
    assert missing.status_code == 404


def test_meeting_recordings_and_reprocess(client):
    for record_id in ("rec-a", "rec-b"):
        response = client.post(
            "/bbb/recording-ready", data={"signed_parameters": make_ready_token(record_id, "meet-2")}
        )
        assert response.status_code == 200

    response = client.get("/api/v1/meetings/meet-2/recordings", headers={"X-API-Key": TEST_API_KEY})
    assert response.status_code == 200
    assert [item["record_id"] for item in response.json()["recordings"]] == ["rec-a", "rec-b"]

    response = client.post("/api/v1/recordings/rec-a/reprocess", headers={"X-API-Key": TEST_API_KEY})
    assert response.status_code == 200
    assert response.json()["recording_status"] == "queued"


def test_openapi_has_bearer_security_scheme(app):
    schema = app.openapi()
    schemes = schema.get("components", {}).get("securitySchemes", {})
    assert "BearerAuth" in schemes
    assert schemes["BearerAuth"]["scheme"] == "bearer"
    recording_get = schema["paths"]["/api/v1/recordings/{record_id}"]["get"]
    assert recording_get.get("security") == [{"BearerAuth": []}]


def test_api_key_via_bearer_header(client):
    client.post("/bbb/recording-ready", data={"signed_parameters": make_ready_token("rec-bearer", "meet-bearer")})
    response = client.get("/api/v1/recordings/rec-bearer", headers={"Authorization": f"Bearer {TEST_API_KEY}"})
    assert response.status_code == 200
    assert response.json()["record_id"] == "rec-bearer"


def test_api_key_not_configured(tmp_path):
    from fastapi.testclient import TestClient

    from app.config import Settings
    from app.main import create_app

    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'noapi.db'}",
        data_dir=tmp_path / "data",
        bbb_secret="secret",
        api_key="",
        worker_enabled=False,
    )
    with TestClient(create_app(settings)) as test_client:
        response = test_client.get("/api/v1/recordings/x")
        assert response.status_code == 503
