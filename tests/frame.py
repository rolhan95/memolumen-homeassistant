"""Nachgebildeter Bilderrahmen: echter HTTP-Server auf 127.0.0.1, der sich auf Wunsch wie ein gestörter Rahmen verhält."""

from __future__ import annotations

import asyncio
import ssl
from typing import Any

from aiohttp import web

TOKEN = "test-token"

STATE = "/api/ext/state"
MOTION = "/api/ext/motion"
SOURCE = "/api/ext/motion-source"
CA = "/memolumen-ca.crt"


class FakeFrame:
    def __init__(self, tls: ssl.SSLContext | None = None, ca_pem: str | None = None) -> None:
        self.url = ""
        # Mit Zertifikat: HTTPS; ca_pem wie beim echten Rahmen ohne Anmeldung unter CA abrufbar
        self.tls = tls
        self.ca_pem = ca_pem
        # Leitet wie ein Rahmen mit eingeschaltetem HTTPS alles außer der Zertifizierungsstelle dorthin um
        self.redirect: str | None = None
        self.device: Any = {"id": "rahmen1", "name": "Test"}
        # Abweichende Statusfelder
        self.state: dict[str, Any] = {}
        # Pfad → (HTTP-Status, Inhalt) statt der üblichen Antwort
        self.raw: dict[str, tuple[int, bytes]] = {}
        # Jeder Token, der hier angekommen ist
        self.tokens: list[str] = []
        self.token = TOKEN
        self.requests: list[tuple[str, dict[str, Any] | None]] = []
        # Pfad → so viele Anfragen ohne Antwort abbrechen („Server disconnected“); -1 = alle
        self.drop: dict[str, int] = {}
        # Rahmen ganz aus: jede Anfrage wird abgebrochen
        self.down = False
        # Pfad → fester HTTP-Fehler
        self.status: dict[str, int] = {}
        # Pfad → Anfrage hängt, bis das Ereignis gesetzt wird
        self.hang: dict[str, asyncio.Event] = {}
        # Gleichzeitig laufende Anfragen je Pfad (Höchstwert)
        self.running: dict[str, int] = {}
        self.max_running: dict[str, int] = {}
        self._runner: web.AppRunner | None = None

    async def start(self, port: int = 0) -> None:
        app = web.Application()
        app.router.add_route("*", "/{path:.*}", self._handle)
        self._runner = web.AppRunner(app, shutdown_timeout=0.1)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", port, ssl_context=self.tls)
        await site.start()
        self.url = f"{'https' if self.tls else 'http'}://127.0.0.1:{self._runner.addresses[0][1]}"

    async def stop(self) -> None:
        for event in self.hang.values():
            event.set()
        await self._runner.cleanup()

    def count(self, path: str) -> int:
        return len(self.bodies(path))

    def bodies(self, path: str) -> list[dict[str, Any] | None]:
        return [body for p, body in self.requests if p == path]

    async def _handle(self, request: web.Request) -> web.StreamResponse:
        path = request.path
        body = await request.json() if request.can_read_body else None
        self.requests.append((path, body))
        if token := request.headers.get("Authorization"):
            self.tokens.append(token.removeprefix("Bearer "))
        self.running[path] = self.running.get(path, 0) + 1
        self.max_running[path] = max(self.max_running.get(path, 0), self.running[path])
        try:
            if path in self.hang:
                await self.hang[path].wait()
            return self._answer(request, path)
        finally:
            self.running[path] -= 1

    def _answer(self, request: web.Request, path: str) -> web.StreamResponse:
        left = self.drop.get(path, 0)
        if self.down or left:
            if left > 0:
                self.drop[path] = left - 1
            request.transport.abort()
            return web.Response()
        if path == CA:
            return web.Response(text=self.ca_pem) if self.ca_pem else web.Response(status=404)
        if self.redirect:
            return web.Response(status=301, headers={"Location": f"{self.redirect}{path}"})
        if request.headers.get("Authorization") != f"Bearer {self.token}":
            return web.json_response({"error": "Nicht angemeldet"}, status=401)
        if path in self.status:
            return web.json_response({"error": "Nicht gefunden"}, status=self.status[path])
        if path in self.raw:
            status, content = self.raw[path]
            return web.Response(status=status, body=content, content_type="application/json")
        if path == STATE:
            return web.json_response({
                "version": "3.2.0", "device": self.device, "displayOn": True, "photos": 3,
                "brightness": 50, "motionEnabled": False, "scheduleEnabled": True,
                **self.state,
            })
        return web.json_response({"ok": True})
