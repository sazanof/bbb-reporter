from __future__ import annotations

import gettext
from functools import lru_cache

from app.config import Settings


@lru_cache(maxsize=32)
def _translation(locale: str, locale_dir: str) -> gettext.NullTranslations:
    try:
        return gettext.translation(
            "messages",
            localedir=locale_dir,
            languages=[locale],
            fallback=True,
        )
    except Exception:
        return gettext.NullTranslations()


def normalize_locale(value: str | None, settings: Settings) -> str:
    supported = settings.languages or [settings.default_language]
    if not value:
        return settings.default_language if settings.default_language in supported else supported[0]
    # Accept headers like "ru-RU,ru;q=0.9,en;q=0.8" and simple "ru".
    for part in value.replace(";", ",").split(","):
        candidate = part.strip().split("-")[0].split("_")[0].lower()
        if candidate in supported:
            return candidate
    return settings.default_language if settings.default_language in supported else supported[0]


def tr(locale: str, message: str, **kwargs) -> str:
    from app.config import get_settings

    settings = get_settings()
    lang = normalize_locale(locale, settings)
    translated = _translation(lang, str(settings.locale_dir)).gettext(message)
    if kwargs:
        try:
            return translated.format(**kwargs)
        except Exception:
            return translated
    return translated
