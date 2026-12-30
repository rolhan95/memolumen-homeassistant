"""REST-Client: Fehlerarten und Wiederholung bei Verbindungsabbruch."""

from __future__ import annotations

import asyncio

import pytest

from homeassistant.helpers.aiohttp_client import async_get_clientsession

from custom_components.memolumen import api as api_module
from custom_components.memolumen.api import (
    MemolumenApi,
    MemolumenAuthError,
    MemolumenConnectionError,
    MemolumenError,
    MemolumenNotFoundError,
)

from .frame import MOTION, SOURCE, STATE, TOKEN


@pytest.fixture
async def api(hass, frame) -> MemolumenApi:
    return MemolumenApi(async_get_clientsession(hass, verify_ssl=False), frame.url, TOKEN, False)


@pytest.mark.parametrize(("path", "call"), [
    (MOTION, lambda api: api.motion()),
    (SOURCE, lambda api: api.set_motion_source(True, ["Melder"])),
])
async def test_abbruch_wird_einmal_wiederholt(api, frame, path, call):
    frame.drop[path] = 1
    await call(api)
    assert frame.count(path) == 2

    frame.requests.clear()
    frame.drop[path] = -1
    with pytest.raises(MemolumenConnectionError, match="Server disconnected"):
        await call(api)
    assert frame.count(path) == 2


@pytest.mark.parametrize(("path", "call"), [
    ("/api/ext/command/next", lambda api: api.command("next")),
    ("/api/ext/notify", lambda api: api.notify("Hallo")),
    ("/api/ext/camera", lambda api: api.show_camera("camera.tuer")),
    ("/api/ext/image", lambda api: api.show_image("http://127.0.0.1/bild.jpg")),
    ("/api/ext/display", lambda api: api.set_display(True, 5)),
    ("/api/ext/dismiss", lambda api: api.dismiss()),
])
async def test_andere_aufrufe_werden_nicht_wiederholt(api, frame, path, call):
    frame.drop[path] = 1
    with pytest.raises(MemolumenConnectionError):
        await call(api)
    assert frame.count(path) == 1


async def test_wiederverwendete_verbindung(api, frame):
    """Abbruch auf einer schon benutzten Verbindung (der Auslöser beim Start): Bewegung kommt trotzdem an."""
    await api.state()
    frame.drop[MOTION] = 1
    await api.motion()
    assert [p for p, _ in frame.requests] == [STATE, MOTION, MOTION]


async def test_zeitueberschreitung(api, frame, monkeypatch):
    monkeypatch.setattr(api_module, "TIMEOUT", 0.2)
    frame.hang[MOTION] = asyncio.Event()
    with pytest.raises(MemolumenConnectionError, match="Zeitüberschreitung"):
        await api.motion()
    assert frame.count(MOTION) == 1


async def test_rahmen_aus(api, frame):
    """Kein Verbindungsaufbau möglich."""
    await frame.stop()
    with pytest.raises(MemolumenConnectionError):
        await api.motion()


@pytest.mark.parametrize(("status", "error"), [
    (401, MemolumenAuthError), (404, MemolumenNotFoundError), (400, MemolumenError), (500, MemolumenError),
])
async def test_http_fehler(api, frame, status, error):
    frame.status[MOTION] = status
    with pytest.raises(MemolumenError) as err:
        await api.motion()
    assert type(err.value) is error
    assert frame.count(MOTION) == 1
