"""Blink Desktop: a native macOS window for Blink cameras."""

from __future__ import annotations

import asyncio
import logging
import os
import secrets
import socket
import sys
import threading
from pathlib import Path

if getattr(sys, "frozen", False):
    # The bundled OpenSSL looks for trusted certificates where the build machine's
    # Python keeps them, which other Macs don't have. Use the bundled certifi list.
    # This must run before aiohttp is imported, as it builds its SSL context on import.
    import certifi
    os.environ["SSL_CERT_FILE"] = certifi.where()
    os.environ.pop("SSL_CERT_DIR", None)

import webview
from aiohttp import web

from backend import BlinkService, build_app

_log_kwargs = {}
if getattr(sys, "frozen", False):
    # Launched from Finder/Dock there is no terminal, so log to a file.
    _log_dir = Path.home() / "Library" / "Logs" / "BlinkDesktop"
    _log_dir.mkdir(parents=True, exist_ok=True)
    _log_kwargs.update(filename=_log_dir / "blink-desktop.log", filemode="w")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s",
                    **_log_kwargs)
log = logging.getLogger("blink_desktop")
sys.excepthook = lambda *exc: log.critical("Unhandled error", exc_info=exc)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Server:
    def __init__(self) -> None:
        self.port = free_port()
        self.token = secrets.token_urlsafe(32)
        self.loop = asyncio.new_event_loop()
        self.ready = threading.Event()
        self.service: BlinkService | None = None

    def run(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_until_complete(self._start())
        self.ready.set()
        self.loop.run_forever()

    async def _start(self) -> None:
        self.service = BlinkService()
        runner = web.AppRunner(build_app(self.service, self.token), access_log=None)
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", self.port).start()
        # Resume a saved session in the background so the window opens fast.
        self.loop.create_task(self.service.resume())

    def stop(self) -> None:
        if self.service:
            fut = asyncio.run_coroutine_threadsafe(self.service.close(), self.loop)
            try:
                fut.result(timeout=3)
            except Exception:  # noqa: BLE001
                pass
        self.loop.call_soon_threadsafe(self.loop.stop)


def main() -> None:
    log.info("Starting Blink Desktop")
    server = Server()
    threading.Thread(target=server.run, daemon=True).start()
    server.ready.wait()
    url = f"http://127.0.0.1:{server.port}/#t={server.token}"
    log.info("Backend listening on 127.0.0.1:%s", server.port)

    window = webview.create_window(
        "Blink Desktop", url, width=1280, height=820, min_size=(820, 560),
        background_color="#0f1115",
    )
    window.events.closed += server.stop
    webview.start(private_mode=False)


if __name__ == "__main__":
    main()
