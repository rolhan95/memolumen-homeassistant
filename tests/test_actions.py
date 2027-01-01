"""Aktionen: Berechtigung der aufrufenden Person, mehrere Rahmen, Eingaben."""

from __future__ import annotations

import pytest
import voluptuous as vol

from homeassistant.auth.const import GROUP_ID_READ_ONLY, GROUP_ID_USER
from homeassistant.auth.permissions import PolicyPermissions
from homeassistant.auth.permissions.models import PermissionLookup
from homeassistant.const import CONF_TOKEN, CONF_URL
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError, Unauthorized, UnknownUser
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.memolumen.const import CONF_VERIFY_SSL, DOMAIN

from .common import MockConfigEntry, device_of, make_entry, setup
from .frame import TOKEN, FakeFrame

CAMERA = "/api/ext/camera"
DISMISS = "/api/ext/dismiss"
IMAGE = "/api/ext/image"


async def call(hass, action: str, data: dict | None = None, user_id: str | None = None) -> None:
    await hass.services.async_call(DOMAIN, action, data or {}, blocking=True, context=Context(user_id=user_id))


async def user_in(hass, *groups: str):
    await hass.auth.async_create_user("Besitzer", group_ids=[GROUP_ID_USER])  # der erste wird Besitzer und darf alles
    return await hass.auth.async_create_user("Gast", group_ids=list(groups))


@pytest.fixture
async def two(hass, frame, start) -> tuple[FakeFrame, FakeFrame]:
    """Zwei eingerichtete Rahmen."""
    second = await start(FakeFrame())
    second.device = {"id": "rahmen2", "name": "Zwei"}
    other = MockConfigEntry(
        domain=DOMAIN, title="Zwei", unique_id="rahmen2",
        data={CONF_URL: second.url, CONF_TOKEN: TOKEN, CONF_VERIFY_SSL: False},
    )
    first = make_entry(hass, frame, sensors=[])
    other.add_to_hass(hass)
    await setup(hass, first)
    return frame, second


async def test_ohne_berechtigung(hass, two):
    user = await user_in(hass, GROUP_ID_READ_ONLY)
    for action, data in (("dismiss", {}), ("show_camera", {"camera": "camera.tuer"}), ("notify", {"message": "x"})):
        with pytest.raises(Unauthorized):
            await call(hass, action, data, user.id)
    with pytest.raises(UnknownUser):
        await call(hass, "dismiss", user_id="gibtesnicht")
    assert all(frame.count(p) == 0 for frame in two for p in (DISMISS, CAMERA, "/api/ext/notify"))


async def test_mit_berechtigung(hass, two):
    user = await user_in(hass, GROUP_ID_USER)
    assert not user.is_admin
    await call(hass, "dismiss", user_id=user.id)
    await call(hass, "dismiss")  # Automation
    assert [frame.count(DISMISS) for frame in two] == [2, 2]


async def test_berechtigung_nur_fuer_einen_rahmen(hass, two):
    user = await user_in(hass, GROUP_ID_USER)
    devices = {name: device_of(hass, name).id for name in ("rahmen1", "rahmen2")}
    user.permissions = PolicyPermissions(
        {"entities": {"device_ids": {devices["rahmen1"]: True}}}, PermissionLookup(er.async_get(hass), dr.async_get(hass))
    )
    await call(hass, "dismiss", {"device_id": devices["rahmen1"]}, user.id)
    for data in ({"device_id": devices["rahmen2"]}, {}):
        with pytest.raises(Unauthorized):
            await call(hass, "dismiss", data, user.id)
    # Eine Kamera, die die Person nicht sehen darf, kommt auch nicht über den Rahmen zu ihr
    with pytest.raises(Unauthorized):
        await call(hass, "show_camera", {"device_id": devices["rahmen1"], "camera": "camera.tuer"}, user.id)
    for url in (
        "/api/camera_proxy/camera.tuer",
        "http://ha/api/camera_proxy_stream/Camera%2Etuer",
        "/api/image_proxy/image.a",
        "/api/media_player_proxy/media_player.tv?token=x",
        "/api//camera_proxy//camera.tuer",
        "/api/camera_proxy/camera%252Etuer",
        "https://localhost:8443/api/ha/camera/camera.tuer/snapshot",
        "https://localhost:8443/api/ha/proxy?path=%2Fapi%2Fcamera_proxy%2Fcamera.tuer",
    ):
        with pytest.raises(Unauthorized):
            await call(hass, "show_image", {"device_id": devices["rahmen1"], "url": url}, user.id)
    await call(hass, "show_image", {"device_id": devices["rahmen1"], "url": "/local/a.jpg"}, user.id)
    assert two[0].count(IMAGE) == 1
    assert [frame.count(DISMISS) for frame in two] == [1, 0]
    assert two[0].count(CAMERA) == 0


async def test_ausgefallener_rahmen_haelt_andere_nicht_auf(hass, two):
    two[0].drop[DISMISS] = -1
    with pytest.raises(HomeAssistantError, match="Memolumen Test: Memolumen nicht erreichbar") as err:
        await call(hass, "dismiss")
    assert "Zwei" not in str(err.value)
    assert two[1].count(DISMISS) == 1

    two[1].drop[DISMISS] = -1
    with pytest.raises(HomeAssistantError, match="Memolumen Test: .*; Zwei: "):
        await call(hass, "dismiss")


async def test_geraet_doppelt_angegeben(hass, two):
    device = device_of(hass).id
    await call(hass, "dismiss", {"device_id": [device, device]})
    assert two[0].count(DISMISS) == 1


async def test_bildadresse(hass, two):
    good = [
        "http://ha.local/a.jpg",
        "HTTPS://ha.local/a.jpg",
        "/api/camera_proxy/camera.tuer",
        "/local/a.jpg",
        "/local/.ordner/a..b.jpg?v=1.2",
        "https://bilder.example/o/album%2Fbild%201.jpg?alt=media&sig=a%2Bb%3D",
        "/local/100%25.jpg",
        "/local/100%.jpg",
    ]
    for url in good:
        await call(hass, "show_image", {"url": url})
    for url in ("//boese.example/a.jpg", "file:///c:/a.jpg", "javascript:x", "a.jpg", "", "http:///a.jpg"):
        with pytest.raises(vol.Invalid):
            await call(hass, "show_image", {"url": url})
    await call(hass, "show_image", {"url": "/local/b.jpg\n"})
    assert [b["url"] for b in two[0].bodies(IMAGE)] == [*good, "/local/b.jpg"]


@pytest.mark.parametrize(
    "url",
    [
        "/api/camera_proxy/./camera.tuer",
        "/api/x/../camera_proxy/camera.tuer",
        "/local/../api/camera_proxy/camera.tuer",
        "/api/camera_proxy/%2e/camera.tuer",
        "/api/camera_proxy/%252e/camera.tuer",
        "/api/x/.%2E/camera_proxy/camera.tuer",
        "/api/camera_proxy\\camera.tuer",
        "http://ha/api/camera_proxy/.\\camera.tuer",
        "/api/camera_proxy/\tcamera.tuer",
        "/api/camera_proxy/.\n/camera.tuer",
        "https://localhost:8443/api/ha/proxy?path=/api/camera_proxy/./camera.tuer",
        "/local/a.jpg/..",
        "/local/%" + "25" * 2000 + "2e/a.jpg",
    ],
    ids=range(13),
)
async def test_mehrdeutige_bildadresse(hass, two, url):
    """Der Rahmen löst solche Adressen anders auf, als sie dastehen – die Rechteprüfung liefe ins Leere."""
    with pytest.raises(vol.Invalid):
        await call(hass, "show_image", {"url": url})
    assert two[0].count(IMAGE) == 0
