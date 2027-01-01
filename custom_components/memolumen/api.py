"""Zugriff auf die REST-Schnittstelle von Memolumen (/api/ext/…, Bearer-Token)."""

from __future__ import annotations

import asyncio
from typing import Any

import aiohttp

# Höchstdauer eines Aufrufs in Sekunden, einschließlich Wiederholung
TIMEOUT = 15


class MemolumenError(Exception):
    """Allgemeiner Fehler beim Zugriff auf Memolumen."""


class MemolumenAuthError(MemolumenError):
    """API-Token fehlt oder ist falsch."""


class MemolumenConnectionError(MemolumenError):
    """Rahmen nicht erreichbar: Verbindungsfehler oder Zeitüberschreitung."""


class MemolumenNotFoundError(MemolumenError):
    """HTTP 404 – diese Memolumen-Version kennt den Aufruf nicht."""


def _is_disconnect(err: Exception) -> bool:
    """Bestehende Verbindung abgerissen (kein gescheiterter Verbindungsaufbau, keine Zeitüberschreitung)?"""
    if isinstance(err, aiohttp.ClientConnectorError):
        return False
    return isinstance(err, (aiohttp.ServerDisconnectedError, aiohttp.ClientOSError, aiohttp.ClientPayloadError))


class MemolumenApi:
    """Kleiner Client für die Memolumen-Steuerschnittstelle."""

    def __init__(self, session: aiohttp.ClientSession, url: str, token: str, verify_ssl: bool) -> None:
        self._session = session
        self._url = url.rstrip("/")
        self._token = token
        self._ssl = None if verify_ssl else False

    @property
    def url(self) -> str:
        return self._url

    async def _request(self, method: str, path: str, body: dict[str, Any] | None = None, *, repeat: bool = False) -> Any:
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
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            detail = "Zeitüberschreitung (Tablet aus, im Standby oder Adresse falsch?)" if isinstance(err, asyncio.TimeoutError) else (str(err) or type(err).__name__)
            raise MemolumenConnectionError(f"Memolumen nicht erreichbar: {detail}") from err
        except ValueError as err:
            raise MemolumenError(f"Unerwartete Antwort von Memolumen: {err}") from err

    async def _send(self, method: str, path: str, body: dict[str, Any] | None) -> Any:
        headers = {"Authorization": f"Bearer {self._token}"}
        async with self._session.request(
            method, f"{self._url}{path}", json=body, headers=headers, ssl=self._ssl
        ) as resp:
            if resp.status == 401:
                raise MemolumenAuthError("API-Token fehlt oder ist falsch")
            if resp.status == 404:
                raise MemolumenNotFoundError("Aufruf in dieser Memolumen-Version nicht vorhanden (HTTP 404)")
            data = await resp.json(content_type=None)
            if resp.status >= 400:
                raise MemolumenError((data or {}).get("error") or f"HTTP {resp.status}")
            return data

    async def state(self) -> dict[str, Any]:
        return await self._request("GET", "/api/ext/state")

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
