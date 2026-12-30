# bbb-reporter

Open-source local **protocolist service for BigBlueButton 4**: it receives BBB `recording-ready` callbacks, reads the local raw archive (`events.xml` + audio), transcribes speech, builds a structured meeting protocol (annotation: purpose + short agenda, summary, decisions, tasks, questions, chapters, quotes) and exposes the result to an external portal via a small REST API and signed webhook.

The service is designed to live **on the BBB server itself** (or next to its raw archive). No SSH access from the portal is needed: BBB talks to the local FastAPI callback endpoint, and the portal pulls results by record id.

Russian documentation is below; API/error messages are localized via **Babel/gettext** (`ru`, `en`).

## Features

- `POST /bbb/recording-ready` — verifies BBB HS256 JWT (`meeting_id`, `record_id`), queues idempotent processing.
- Reads raw archive locally from `/var/bigbluebutton/recording/raw/<internalMeetingID>/` (configurable `BBB_RAW_DIR`).
- Parses `events.xml`: participant mapping, chat/slides/polls/notes timeline, absolute UTC and relative timestamps, `RecordStatusEvent` active intervals.
- Respects recording pause/resume: transcribes only active recording intervals by default (`FILTER_BY_RECORD_INTERVALS=true`).
- Local ASR via `faster-whisper` (optional GPU/CPU), optional `pyannote.audio` diarization.
- Local OpenAI-compatible LLM (Ollama/vLLM/LM Studio) for protocol generation; safe extractive fallback if LLM is disabled/unavailable.
- Internal API for the portal protected by `X-API-Key` / Bearer token.
- Signed webhook (`recording.ready` / `recording.failed`) to one external portal URL.
- SQLite by default (portable, file-based), PostgreSQL/MySQL-compatible via SQLAlchemy `DATABASE_URL`.
- Babel/gettext translations for API messages and protocol labels (`ru`, `en`).
- Docker / docker-compose and systemd deployment examples.

## Architecture

```
Portal (Laravel)
  │  create meeting in BBB 4 with:
  │    record=true (user "Record" checkbox), autoStartRecording,
  │    allowStartStopRecording=true, meetingKeepEvents=true,
  │    recordFullDurationMedia=true,
  │    meta_bbb-recording-ready-url=http://127.0.0.1:8001/bbb/recording-ready
  ▼
BigBlueButton 4 (same host as bbb-reporter)
  │  POST /bbb/recording-ready  (form: signed_parameters=<JWT>)
  ▼
bbb-reporter (FastAPI + worker + own DB)
  ├─ validates JWT with BBB_SECRET
  ├─ resolves internalMeetingID via BBB API getRecordings(recordID)
  ├─ reads local raw archive: events.xml + audio
  ├─ ffmpeg → 16 kHz mono WAV → faster-whisper → optional diarization
  ├─ protocol builder (local LLM or fallback)
  ├─ stores result in its own DB
  └─ signed webhook → portal (POST one external URL)
                              │
Portal ◄──────────────────────┘
  └─ GET /api/v1/recordings/{record_id} (X-API-Key)
       → stores transcript/protocol in own DB, maps speakers to users, shows in UI
```

## Requirements

- Python **3.12+** (3.11 should work; 3.12 is used in Docker image)
- `ffmpeg` and `ffprobe` in `PATH`
- Read access to `/var/bigbluebutton/recording/raw/...` on the BBB host (run as a user in the `bigbluebutton` group or grant read ACL; root is not required)
- Optional: NVIDIA GPU/CUDA for faster-whisper; CPU works but is slower
- Optional: local OpenAI-compatible LLM endpoint for high-quality protocols

## Quick start (local)

```bash
cd bbb-reporter
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
python scripts/compile_messages.py
cp .env.example .env
# edit .env: BBB_API_URL, BBB_SECRET, API_KEY, WEBHOOK_URL/SECRET, DATA_DIR...
uvicorn app.main:app --host 127.0.0.1 --port 8001
```

For real ASR install extra dependency:

```bash
pip install -r requirements-asr.txt
```

For tests/development without a model set `ASR_BACKEND=mock` and `LLM_ENABLED=false`.

Health check:

```bash
curl http://127.0.0.1:8001/healthz
```

## Configuration

All variables are listed in [`.env.example`](.env.example). Key options:

| Variable | Default | Description |
|---|---|---|
| `BBB_API_URL` | `http://127.0.0.1/bigbluebutton/` | BBB API base URL, trailing slash included. `BBB_SERVER_BASE_URL` is accepted as alias. |
| `BBB_SECRET` | — | BBB shared secret. Required to validate `recording-ready` JWT and call `getRecordings`. |
| `BBB_RAW_DIR` | `/var/bigbluebutton/recording/raw` | Raw archive directory on BBB host. |
| `API_KEY` | — | Key for `X-API-Key`/Bearer auth on `/api/v1/*`. If empty the API returns 503. |
| `WEBHOOK_URL` | empty | Portal URL for signed notifications. Empty disables push (portal can poll API). |
| `WEBHOOK_SECRET` | empty | HMAC-SHA256 secret for webhook signature. |
| `DATABASE_URL` | `sqlite:///./data/bbb-reporter.db` | SQLAlchemy URL. |
| `DATA_DIR` | `./data` | Data/tmp root. |
| `WORKER_ENABLED` | `true` | Run in-process worker thread. Set `false` + run `python -m app.worker` separately if desired. |
| `ASR_BACKEND` | `faster-whisper` | `faster-whisper` or `mock` (tests). |
| `WHISPER_MODEL` | `small` | `tiny/base/small/medium/large-v3`; use `large-v3` for best quality if hardware allows. |
| `WHISPER_DEVICE` / `WHISPER_COMPUTE_TYPE` | `auto` / `int8` | e.g. `cuda` + `float16` for GPU. |
| `WHISPER_LANGUAGE` | `ru` | ASR language. |
| `DIARIZATION_ENABLED` | `false` | Requires `pyannote.audio` and `HF_TOKEN`. |
| `LLM_ENABLED` | `false` | Enable OpenAI-compatible LLM protocol generation (OpenAI, Ollama, vLLM, LM Studio, Groq, Gemini, etc.). |
| `LLM_BASE_URL` | `http://127.0.0.1:11434/v1` | OpenAI-compatible base URL, usually ending with `/v1`. |
| `LLM_API_KEY` | empty | API key if provider requires it (`Authorization: Bearer ...`); optional for local Ollama. |
| `LLM_MODEL` | `qwen2.5:14b` | Model name as exposed by provider/Ollama. |
| `LLM_MAX_TOKENS` | `0` | Optional `max_tokens`; `0` omits the parameter for provider compatibility. |
| `LLM_JSON_MODE` | `false` | Send `response_format={"type":"json_object"}` (enable if provider supports it). |
| `LLM_VERIFY_SSL` | `true` | Verify TLS certificate for HTTPS LLM endpoints. |
| `ANNOTATION_ENABLED` | `true` | Include meeting annotation (`purpose` + short `agenda`) in protocol output. In fallback mode uses meeting title and slide chapter titles. |
| `FILTER_BY_RECORD_INTERVALS` | `true` | Exclude transcript outside `RecordStatusEvent` active intervals. |
| `DEFAULT_LANGUAGE` / `SUPPORTED_LANGUAGES` | `ru` / `ru,en` | Babel/gettext localization and default transcript language. |

## BBB 4 integration (Laravel side)

When creating a meeting in BBB 4 via API:

```text
record=true
autoStartRecording=true                 # or user choice, but protocol starts only with recording
allowStartStopRecording=true            # moderator may pause/resume
recordFullDurationMedia=true
meetingKeepEvents=true
meta_bbb-recording-ready-url=http://127.0.0.1:8001/bbb/recording-ready
```

If the FastAPI service is on the same host as BBB, `127.0.0.1` is enough for BBB's callback. If BBB or the service is containerized, use the address reachable from BBB (e.g. `http://<host>:8001/...`). In production, protect the API (reverse proxy + `API_KEY`) and expose only what the portal needs.

**Important:** recording is the only source of audio in BBB. If the user does not enable “Record”, no `recording-ready` is sent and no protocol is built. If recording is paused, only active `RecordStatusEvent` intervals are transcribed (by default). A meeting without a recording gets no protocol.

### Portal webhook handling

`bbb-reporter` sends `POST WEBHOOK_URL` with JSON:

```json
{
  "event": "recording.ready",
  "record_id": "...",
  "meeting_id": "external-bbb-meeting-id",
  "internal_meeting_id": "...",
  "status": "ready",
  "progress": 100,
  "error": null,
  "attempts": 1
}
```

Headers:

- `X-BBB-Reporter-Event`: `recording.ready` or `recording.failed`
- `X-BBB-Reporter-Timestamp`: Unix seconds
- `X-BBB-Reporter-Signature`: `hex(HMAC-SHA256(WEBHOOK_SECRET, "{timestamp}.{raw_body}"))`

Verify signature with the raw body, then fetch details:

```bash
curl -H "X-API-Key: $API_KEY" \
     http://<reporter-host>:8001/api/v1/recordings/<record_id>
```

### API summary

| Method | Path | Auth | Description |
|---|---|---|---|
| `GET` | `/healthz` | public | Health + queue counts. |
| `POST` | `/bbb/recording-ready` | BBB JWT (`form signed_parameters`) | BBB callback; returns 200/202-like JSON with `record_id`. |
| `GET` | `/api/v1/recordings/{record_id}` | `X-API-Key` or Bearer | Full recording, events, intervals, transcript, protocol. |
| `GET` | `/api/v1/meetings/{meeting_id}/recordings` | `X-API-Key` or Bearer | Summary list of recordings of external BBB meeting. |
| `POST` | `/api/v1/recordings/{record_id}/reprocess` | `X-API-Key` or Bearer | Reset and requeue a recording. |
| `GET` | `/` | public | Service info. |

Localization: send `Accept-Language: ru-RU,ru;q=0.9` or `?lang=ru` / `?lang=en`. Status/error labels and fallback protocol labels use Babel translations. Protocol language for LLM/fallback is `PROTOCOL_LANGUAGE` (request locale is used where applicable).

Response shape (`GET /api/v1/recordings/{record_id}`):

```json
{
  "record_id": "...",
  "meeting_id": "...",
  "internal_meeting_id": "...",
  "status": "ready",
  "status_label": "Готово",
  "progress": 100,
  "duration_ms": 3600000,
  "participants": [...],
  "intervals": [{"start_ms": 2000, "end_ms": 6000}],
  "events": [{"module": "PARTICIPANT", "event_name": "ParticipantJoinEvent", "rel_ms": 1000, "ts_utc_ms": 1700000001000, "payload": {...}}],
  "transcript": [{"start_ms": 2100, "end_ms": 4200, "speaker": "SPEAKER_00", "text": "..."}],
  "annotation": {"purpose": "Зачем собирались", "agenda": ["Пункт 1", "Пункт 2"]},
  "protocol": {
    "summary": "...",
    "annotation": {"purpose": "Зачем собирались", "agenda": ["Пункт 1", "Пункт 2"]},
    "decisions": [], "tasks": [], "questions": [], "chapters": [], "quotes": [],
    "participants": [...], "method": "llm|fallback", "model": "...", "generated_at": "..."
  },
  "warnings": []
}
```

Statuses: `queued`, `processing`, `ready`, `failed`.

## Deployment on a BBB server (`/opt/bbb-reporter`)

Recommended native deployment on Ubuntu/Debian BBB host:

```bash
# 0. Host packages (Ubuntu/Debian)
sudo apt-get update
sudo apt-get install -y python3-venv ffmpeg git

# 1. Service user (member of bigbluebutton group to read raw archive)
sudo useradd --system --gid bigbluebutton --home-dir /var/lib/bbb-reporter --shell /usr/sbin/nologin bbb-reporter
sudo mkdir -p /var/lib/bbb-reporter /etc/bbb-reporter /opt/bbb-reporter
sudo chown -R bbb-reporter:bigbluebutton /var/lib/bbb-reporter

# 2. Code
sudo git clone https://github.com/sazanof/bbb-reporter.git /opt/bbb-reporter
cd /opt/bbb-reporter
sudo python3 -m venv .venv
sudo .venv/bin/pip install -r requirements.txt
# optional ASR package (large):
sudo .venv/bin/pip install faster-whisper
sudo .venv/bin/python scripts/compile_messages.py
sudo chown -R root:bigbluebutton /opt/bbb-reporter
sudo chmod -R g+rX,o-rwx /opt/bbb-reporter
```

Create `/etc/bbb-reporter/bbb-reporter.env` from `.env.example`, at least:

```env
BBB_API_URL=https://bbb40.it.mosgortur.ru/bigbluebutton/
BBB_SECRET=...
BBB_RAW_DIR=/var/bigbluebutton/recording/raw
API_KEY=...
WEBHOOK_URL=https://portal.example/api/protocol/webhook
WEBHOOK_SECRET=...
DATA_DIR=/var/lib/bbb-reporter
DATABASE_URL=sqlite:////var/lib/bbb-reporter/bbb-reporter.db
ASR_BACKEND=faster-whisper
WHISPER_MODEL=small
```

```bash
sudo install -m 600 -o root -g root /opt/bbb-reporter/deploy/bbb-reporter.service /etc/systemd/system/bbb-reporter.service
sudo systemctl daemon-reload
sudo systemctl enable --now bbb-reporter
sudo journalctl -u bbb-reporter -f
```

The service binds `127.0.0.1:8001` in the unit. To let the portal call the API from another host, put nginx/reverse proxy with HTTPS in front or restrict the port by firewall to the portal IP. Keep `API_KEY` strong and never expose `/docs` in production (`DOCS_ENABLED=false`).

### Reverse proxy example (nginx, path `/bbb-reporter/`)

Set in the service env:

```env
ROOT_PATH=/bbb-reporter
DOCS_ENABLED=true   # only for testing Swagger; disable in production
```

On the BBB host you can add an include to `/etc/bigbluebutton/nginx/bbb-reporter.nginx` (it is already included by the BBB HTTPS server block):

```nginx
location = /bbb-reporter {
    return 301 /bbb-reporter/;
}

location ^~ /bbb-reporter/ {
    allow 127.0.0.1;
    allow 83.220.49.164;
    allow 83.220.49.170;
    allow 77.95.10.126;
    deny all;

    proxy_pass http://127.0.0.1:8001/;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto https;
    proxy_read_timeout 60s;
}
```

Then reload nginx (`sudo nginx -t && sudo systemctl reload nginx`) and test from an allowed IP:

- Swagger UI: `https://<bbb-host>/bbb-reporter/docs`
- OpenAPI: `https://<bbb-host>/bbb-reporter/openapi.json`
- Health: `https://<bbb-host>/bbb-reporter/healthz`
- API: `https://<bbb-host>/bbb-reporter/api/v1/recordings/{record_id}` with `X-API-Key` (or `Authorization: Bearer <API_KEY>`)

Swagger UI has the **Authorize** button: click it and paste `API_KEY` into the `BearerAuth` field (Swagger sends `Authorization: Bearer <API_KEY>`). The service also accepts `X-API-Key: <API_KEY>` for Laravel/server-to-server calls.

The BBB `recording-ready` callback can still use the local URL `http://127.0.0.1:8001/bbb/recording-ready`. Replace the sample `allow` list with your trusted IPs.

Check raw archive permissions as the service user:

```bash
sudo -u bbb-reporter ls -la /var/bigbluebutton/recording/raw/
```

If files are not readable, add `bbb-reporter` to the `bigbluebutton` group or grant ACL (`setfacl -R -m u:bbb-reporter:rX /var/bigbluebutton/recording/raw`), not root.

### Docker

```bash
cp .env.example .env
docker compose up -d --build
docker compose logs -f bbb-reporter
```

The compose example mounts `/var/bigbluebutton/recording/raw` read-only and keeps data in a named volume. On native BBB hosts set `group_add` in `docker-compose.yml` to the gid of the `bigbluebutton` group so the container user can read the archive. `INSTALL_ASR=0` builds a lightweight image without faster-whisper (use `ASR_BACKEND=mock` or external processing for development).

## Recording stop/resume and `events.xml`

- BBB writes `RecordStatusEvent` (`<status>true|false</status>`) at every recording start/stop.
- bbb-reporter builds active intervals `[start_ms, end_ms]` from these events and closes an open interval at audio duration/meeting end.
- ASR segments are intersected with active intervals: paused parts are excluded from transcript and protocol.
- If a meeting has no `RecordStatusEvent` marks, the whole audio duration is used as one interval.
- If there are marks but no active interval (recording never started), no transcript is produced; the recording still becomes `ready` with a warning / empty transcript or fails if audio archive is missing.
- BBB may emit one or several `record_id`/`recording-ready` callbacks for a meeting depending on version/recording flow. Each `record_id` is idempotently stored and processed; the portal can combine records by `meeting_id` using timestamps.
- `recordFullDurationMedia=true` means raw media may contain paused audio on the BBB server even though transcript excludes it. If `recordFullDurationMedia=false` is used, verify on your BBB version how audio is stored across pauses; the service uses the primary audio file and the events timeline.

Archive discovery expects:

```text
<BBB_RAW_DIR>/<internalMeetingID>/
  events.xml
  audio/*.webm          # BBB 4 microphone stream(s), also wav/mp3/ogg/opus/flac/m4a/aac supported
  presentation/...
```

`audio/` is searched first so unrelated video/screenshare `.webm` files are ignored; fallback uses `AUDIO_PATTERNS`. If raw archive structure differs, adapt `AUDIO_PATTERNS` or `discover_archive()`; multiple audio files with no WAV fallback pick the largest file and add a warning.

## Translations (Babel)

Messages are in `locale/ru/LC_MESSAGES/messages.po` and `locale/en/LC_MESSAGES/messages.po`. `.mo` files are compiled into the repository for out-of-the-box use, but you should recompile after editing:

```bash
python scripts/compile_messages.py
# or: pybabel compile -d locale -D messages
```

Add new message ids in both `.po` files (English msgid; Russian msgstr) and recompile. API errors/status labels and fallback protocol text use `app.i18n.tr`. LLM prompts are localized too.

## Development and tests

```bash
source .venv/bin/activate
pip install -r requirements-dev.txt
python scripts/compile_messages.py
pytest -q
ruff check app tests scripts
```

`ASR_BACKEND=mock` avoids loading Whisper models; tests mock BBB metadata and ffmpeg where needed.

## Logging and debugging

The service logs to stdout; under systemd use journal:

```bash
sudo journalctl -u bbb-reporter -f
sudo journalctl -u bbb-reporter -n 200 --no-pager
```

Logged events: HTTP requests (`http_request method=... path=... status=... duration_ms=... client=...`), `recording_ready_received/accepted/duplicate/invalid_*` with `meeting_id`/`record_id` (never the raw JWT), processing stages (`processing_start`, `bbb_metadata`, `raw_archive_found`, `events_parsed`, `asr_start/finished/filtered`, `protocol_built`, `processing_ready`), webhook results, and `processing_failed` with traceback. Set `LOG_LEVEL=DEBUG` for more detail.

## Security notes

- Never commit `.env`, secrets, API keys, or raw meeting data.
- `POST /bbb/recording-ready` verifies the HS256 JWT with `BBB_SECRET`; keep the secret only on BBB host/server.
- `/api/v1/*` requires `API_KEY`; use HTTPS and restrict network access to the portal.
- Webhook is signed with HMAC-SHA256; portal must verify signature and timestamp before trusting it.
- Run as a non-root user with read-only access to the raw archive; only `DATA_DIR` needs write access.
- `DOCS_ENABLED=false` by default; enable only for private debugging.

## License

MIT — see [LICENSE](LICENSE).
