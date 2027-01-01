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
    MemolumenRedirectError,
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
    monkeypatch.setattr(api_module, "TIMEOUT", 1.5)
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


async def test_umleitung_wird_nicht_gefolgt(api, frame):
    frame.redirect = frame.url + "/woanders"
    with pytest.raises(MemolumenRedirectError) as err:
        await api.motion()
    assert err.value.location == f"{frame.url}/woanders{MOTION}"
    assert [p for p, _ in frame.requests] == [MOTION]


@pytest.mark.parametrize("status", [200, 500])
async def test_zu_grosse_antwort(api, frame, monkeypatch, status):
    monkeypatch.setattr(api_module, "MAX_RESPONSE", 1000)
    frame.raw[STATE] = (status, b'{"a": "' + b"x" * 2000 + b'"}')
    with pytest.raises(MemolumenError, match="zu groß"):
        await api.state()


@pytest.mark.parametrize("content", [b"", b"[]", b'"text"', b"1", b"null", b"<html>", b'{"a": "\xff"}', b"[" * 200_000],
                         ids=["leer", "liste", "text", "zahl", "null", "html", "kein-utf8", "verschachtelt"])
async def test_unbrauchbarer_status(api, frame, content):
    frame.raw[STATE] = (200, content)
    with pytest.raises(MemolumenError, match="Unerwartete Antwort"):
        await api.state()


@pytest.mark.parametrize(("content", "text"), [
    (b'{"error": "Kamera fehlt"}', "Kamera fehlt"),
    (b'{"error": "a\\r\\n2027-01-01 ERROR b\\u001b[31m\\u202ec"}', "a 2027-01-01 ERROR b [31m c"),
    (b'{"error": "' + b"x" * 5000 + b'"}', "x" * 200 + "…"),
    (b'{"error": {"a": 1}}', "HTTP 400"), (b'["error"]', "HTTP 400"), (b"<html>", "HTTP 400"), (b"", "HTTP 400"),
], ids=["text", "steuerzeichen", "lang", "objekt", "liste", "html", "leer"])
async def test_fehlertext_des_rahmens(api, frame, content, text):
    """Fremder Text landet in Meldungen und im Protokoll: eine Zeile, keine Steuerzeichen, begrenzt."""
    frame.raw[MOTION] = (400, content)
    with pytest.raises(MemolumenError) as err:
        await api.motion()
    assert str(err.value) == text
