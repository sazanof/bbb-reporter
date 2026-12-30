from __future__ import annotations

import jwt


class TokenError(Exception):
    pass


def verify_bbb_recording_ready_token(token: str, secret: str) -> tuple[str, str]:
    if not secret:
        raise TokenError("BBB secret is not configured")
    try:
        payload = jwt.decode(token, secret, algorithms=["HS256"], options={"verify_aud": False})
    except Exception as exc:
        raise TokenError(f"Invalid BBB callback token: {exc}") from exc
    meeting_id = payload.get("meeting_id")
    record_id = payload.get("record_id")
    if not isinstance(meeting_id, str) or not meeting_id.strip():
        raise TokenError("BBB token has no meeting_id")
    if not isinstance(record_id, str) or not record_id.strip():
        raise TokenError("BBB token has no record_id")
    return meeting_id.strip(), record_id.strip()
