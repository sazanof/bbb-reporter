from __future__ import annotations

import argparse
import logging
import sys

import uvicorn

from app.config import get_settings


def compile_translations(locale_dir: str | None = None) -> int:
    from pathlib import Path

    from babel.messages.mofile import write_mo
    from babel.messages.pofile import read_po

    root = Path(locale_dir) if locale_dir else get_settings().locale_dir
    compiled = 0
    for po_path in sorted(root.glob("*/LC_MESSAGES/messages.po")):
        mo_path = po_path.with_suffix(".mo")
        with po_path.open("rb") as source, mo_path.open("wb") as target:
            catalog = read_po(source, locale=po_path.parent.parent.name)
            write_mo(target, catalog)
        compiled += 1
        print(f"compiled {po_path} -> {mo_path}")
    return compiled


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bbb-reporter", description="BigBlueButton 4 protocolist service")
    parser.add_argument("command", nargs="?", default="serve", choices=["serve", "worker", "compile-translations", "check"])
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    args = parser.parse_args(argv)
    settings = get_settings()
    logging.basicConfig(level=getattr(logging, settings.log_level.upper(), logging.INFO))

    if args.command == "compile-translations":
        count = compile_translations(str(settings.locale_dir))
        return 0 if count else 1
    if args.command == "worker":
        from app.database import Database
        from app.worker import worker_loop

        db = Database(settings.database_url)
        db.create_all()
        worker_loop(db, settings)
        return 0
    if args.command == "check":
        print(f"API: {settings.bbb_api_url}")
        print(f"Raw dir: {settings.bbb_raw_dir}")
        print(f"DB: {settings.database_url}")
        print(f"Worker: {settings.worker_enabled}")
        print(f"Locale dir: {settings.locale_dir}")
        return 0

    host = args.host or settings.host
    port = args.port or settings.port
    uvicorn.run("app.main:app", host=host, port=port, log_level=settings.log_level.lower())
    return 0


if __name__ == "__main__":
    sys.exit(main())
