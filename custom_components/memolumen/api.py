"""Zugriff auf die REST-Schnittstelle von Memolumen (/api/ext/…, Bearer-Token)."""

from __future__ import annotations

import asyncio
import json
import ssl
from typing import Any

import aiohttp

# Höchstdauer eines Aufrufs in Sekunden, einschließlich Wiederholung
TIMEOUT = 15

# Größte angenommene Antwort; eine Statusmeldung hat wenige Kilobyte
MAX_RESPONSE = 1024 * 1024
# Längster Fehlertext des Rahmens, der in Meldungen und ins Protokoll übernommen wird
MAX_ERROR_TEXT = 200

STATE_PATH = "/api/ext/state"
CA_PATH = "/memolumen-ca.crt"


class MemolumenError(Exception):
    """Allgemeiner Fehler beim Zugriff auf Memolumen."""


class MemolumenAuthError(MemolumenError):
    """API-Token fehlt oder ist falsch."""


class MemolumenConnectionError(MemolumenError):
    """Rahmen nicht erreichbar: Verbindungsfehler oder Zeitüberschreitung."""


class MemolumenNotFoundError(MemolumenError):
    """HTTP 404 – diese Memolumen-Version kennt den Aufruf nicht."""


class MemolumenCertificateError(MemolumenError):
    """Das Zertifikat der Gegenstelle passt nicht zu dem, was erwartet wird."""


class MemolumenRedirectError(MemolumenError):
    """Umleitung auf eine andere Adresse. Ihr wird nicht gefolgt, sonst ginge der API-Token dorthin mit."""

    def __init__(self, location: str) -> None:
        super().__init__("Der Rahmen leitet auf eine andere Adresse um (HTTPS eingeschaltet oder Adresse geändert?)")
        self.location = location


def _is_disconnect(err: Exception) -> bool:
    """Bestehende Verbindung abgerissen (kein gescheiterter Verbindungsaufbau, keine Zeitüberschreitung)?"""
    if isinstance(err, aiohttp.ClientConnectorError):
        return False
    return isinstance(err, (aiohttp.ServerDisconnectedError, aiohttp.ClientOSError, aiohttp.ClientPayloadError))


def one_line(text: str, limit: int = MAX_ERROR_TEXT) -> str:
    """Fremden Text für Meldungen und Protokoll entschärfen: eine Zeile, keine Steuerzeichen, begrenzte Länge."""
    line = " ".join("".join(ch if ch.isprintable() else " " for ch in text[: 4 * limit]).split())
    return line if len(line) <= limit else line[:limit].rstrip() + "…"


def _parse(raw: bytes) -> Any:
    """JSON-Antwort lesen; leer = None. Löst bei ungültigem Inhalt ValueError aus."""
    if not raw.strip():
        return None
    try:
        return json.loads(raw.decode("utf-8"))
    except RecursionError as err:
        raise ValueError("zu tief verschachtelt") from err


def _error_text(raw: bytes, status: int) -> str:
    """Fehlertext aus der Antwort des Rahmens, sonst der HTTP-Status."""
    try:
        data = _parse(raw)
    except ValueError:
        data = None
    text = data.get("error") if isinstance(data, dict) else None
    return (one_line(text) if isinstance(text, str) else "") or f"HTTP {status}"


class MemolumenApi:
    """Kleiner Client für die Memolumen-Steuerschnittstelle.

    tls: True = Zertifikat mit den bekannten Zertifizierungsstellen prüfen, SSLContext = gegen die gemerkte
    Zertifizierungsstelle des Rahmens prüfen, False = nicht prüfen. Ohne token werden Anfragen unangemeldet gesendet.
    """

    def __init__(self, session: aiohttp.ClientSession, url: str, token: str, tls: bool | ssl.SSLContext) -> None:
        self._session = session
        self._url = url.rstrip("/")
        self._token = token
        self._tls = tls

    @property
    def url(self) -> str:
        return self._url

    async def _request(self, method: str, path: str, body: dict[str, Any] | None = None, *, repeat: bool = False) -> Any:
        """Anfrage an den Rahmen mit JSON-Antwort; repeat siehe _fetch."""
        raw = await self._fetch(method, path, body, repeat=repeat)
        try:
            return _parse(raw)
        except ValueError as err:
            raise MemolumenError(f"Unerwartete Antwort von Memolumen: {one_line(str(err))}") from err

    async def _fetch(self, method: str, path: str, body: dict[str, Any] | None = None, *, repeat: bool = False) -> bytes:
        """Anfrage an den Rahmen; repeat = bei einem Verbindungsabbruch einmal sofort wiederholen.

        Der Rahmen schließt ruhende Verbindungen früher als aiohttp. Erwischt eine Anfrage eine solche Verbindung,
        wiederholt aiohttp nur GET selbst, POST nicht. repeat daher nur für Aufrufe setzen, die doppelt ausgeführt
        nichts ändern.
        """
        try:
            async with asyncio.timeout(TIMEOUT):
                try:
                    return await self._send(method, path, body)
                except aiohttp.ClientError as err:
                    if not repeat or not _is_disconnect(err):
                        raise
                return await self._send(method, path, body)
        except aiohttp.ClientConnectorCertificateError as err:
            raise MemolumenCertificateError("Das Zertifikat des Rahmens ist nicht das erwartete") from err
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            detail = "Zeitüberschreitung (Tablet aus, im Standby oder Adresse falsch?)" if isinstance(err, asyncio.TimeoutError) else (one_line(str(err)) or type(err).__name__)
            raise MemolumenConnectionError(f"Memolumen nicht erreichbar: {detail}") from err
        except ValueError as err:  # z. B. Zeilenumbruch im Token; den Wert nicht in die Meldung übernehmen
            raise MemolumenError("Anfrage an Memolumen nicht möglich: Adresse oder API-Token enthält ungültige Zeichen") from err

    async def _send(self, method: str, path: str, body: dict[str, Any] | None) -> bytes:
        headers = {"Accept-Encoding": "identity"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        async with self._session.request(
            method, f"{self._url}{path}", json=body, headers=headers, ssl=self._tls, allow_redirects=False
        ) as resp:
            if 300 <= resp.status < 400:
                raise MemolumenRedirectError(resp.headers.get("Location", ""))
            if resp.status == 401:
                raise MemolumenAuthError("API-Token fehlt oder ist falsch")
            if resp.status == 404:
                raise MemolumenNotFoundError("Aufruf in dieser Memolumen-Version nicht vorhanden (HTTP 404)")
            raw = await self._read(resp)
            if resp.status >= 400:
                raise MemolumenError(_error_text(raw, resp.status))
            return raw

    @staticmethod
    async def _read(resp: aiohttp.ClientResponse) -> bytes:
        """Antwort höchstens bis MAX_RESPONSE lesen – auch dann, wenn die Gegenstelle endlos sendet."""
        raw = bytearray()
        async for chunk in resp.content.iter_chunked(64 * 1024):
            raw += chunk
            if len(raw) > MAX_RESPONSE:
                raise MemolumenError("Unerwartete Antwort von Memolumen: zu groß")
        return bytes(raw)

    async def probe(self) -> None:
        """Ist der Rahmen erreichbar und sein Zertifikat in Ordnung? „Nicht angemeldet“ ist dabei eine gültige Antwort."""
        try:
            await self._fetch("GET", STATE_PATH)
        except MemolumenAuthError:
            pass

    async def ca_certificate(self) -> str | None:
        """Zertifikat der lokalen Zertifizierungsstelle des Rahmens (PEM), None = er hat keine."""
        try:
            return (await self._fetch("GET", CA_PATH)).decode("ascii", "replace")
        except MemolumenNotFoundError:
            return None

    async def state(self) -> dict[str, Any]:
        data = await self._request("GET", STATE_PATH)
        if not isinstance(data, dict):
            raise MemolumenError("Unerwartete Antwort von Memolumen: kein Status")
        return data

    async def set_display(self, on: bool, minutes: int | None = None) -> None:
        body: dict[str, Any] = {"on": on}
        if minutes:
            body["minutes"] = minutes
        await self._request("POST", "/api/ext/display", body)

    async def set_away(self, on: bool) -> None:
        await self._request("POST", "/api/ext/away", {"on": on})

    async def set_schedule(self, on: bool) -> None:
        await self._request("POST", "/api/ext/schedule", {"on": on})

    async def set_brightness(self, value: int) -> None:
        await self._request("POST", "/api/ext/brightness", {"value": value})

    async def command(self, name: str) -> None:
        await self._request("POST", f"/api/ext/command/{name}")

    async def notify(self, message: str, title: str = "", duration: int = 10) -> None:
        await self._request("POST", "/api/ext/notify", {"title": title, "message": message, "duration": duration})

    async def show_camera(self, entity: str, duration: int = 30, title: str = "", subtitle: str = "") -> None:
        await self._request(
            "POST", "/api/ext/camera", {"entity": entity, "duration": duration, "title": title, "subtitle": subtitle}
        )

    async def show_image(self, url: str, duration: int = 30, title: str = "", subtitle: str = "") -> None:
        await self._request(
            "POST", "/api/ext/image", {"url": url, "duration": duration, "title": title, "subtitle": subtitle}
        )

    async def motion(self) -> None:
        await self._request("POST", "/api/ext/motion", {}, repeat=True)

    async def set_motion_source(self, enabled: bool, sensors: list[str]) -> None:
        await self._request("POST", "/api/ext/motion-source", {"enabled": enabled, "sensors": sensors}, repeat=True)

    async def set_schedule_full(self, schedule: dict[str, Any]) -> None:
        """{on, entries?, nightMode} – Memolumen 3.0.0+"""
        await self._request("POST", "/api/ext/schedule", schedule)

    async def set_motion_settings(self, settings: dict[str, Any]) -> None:
        await self._request("POST", "/api/ext/motion-settings", settings)

    async def dismiss(self) -> None:
        await self._request("POST", "/api/ext/dismiss")
