"""Memolumen – digitaler Bilderrahmen: Steuerung aus Home Assistant."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote

import voluptuous as vol

from homeassistant.auth.permissions.const import POLICY_CONTROL, POLICY_READ
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import (
    ConfigEntryNotReady,
    HomeAssistantError,
    ServiceValidationError,
    Unauthorized,
    UnknownUser,
)
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.typing import ConfigType

from .api import MemolumenApi, MemolumenError
from .connection import async_create_api, async_secure_entry, entry_with_device, reported_device
from .const import (
    CONF_DEVICE_ID,
    CONF_MOTION_SENSORS,
    DOMAIN,
    SERVICE_DISMISS,
    SERVICE_DISPLAY_ON_FOR,
    SERVICE_NOTIFY,
    SERVICE_SHOW_CAMERA,
    SERVICE_SHOW_IMAGE,
)
from .coordinator import MemolumenCoordinator
from .doorbell import Doorbell
from .motion import RoomMotion

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.BINARY_SENSOR, Platform.BUTTON, Platform.NOTIFY, Platform.NUMBER, Platform.SENSOR, Platform.SWITCH]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


@dataclass
class MemolumenData:
    api: MemolumenApi
    coordinator: MemolumenCoordinator
    doorbell: Doorbell


type MemolumenConfigEntry = ConfigEntry[MemolumenData]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Aktionen (Dienste) einmalig registrieren."""
    _register_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: MemolumenConfigEntry) -> bool:
    await async_secure_entry(hass, entry)
    api = await async_create_api(hass, entry.data)
    coordinator = MemolumenCoordinator(hass, entry, api)
    await coordinator.async_config_entry_first_refresh()
    coordinator.device_id = _device_id(hass, entry, coordinator.data)
    doorbell = Doorbell(hass, api, dict(entry.options), entry.title)
    entry.runtime_data = MemolumenData(api, coordinator, doorbell)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    unsub = doorbell.start()
    if unsub:
        entry.async_on_unload(unsub)
    # Bewegungsmelder im Raum koppeln (oder Kopplung aufheben, wenn keiner gewählt ist) – läuft im Hintergrund
    entry.async_on_unload(RoomMotion(hass, entry, coordinator, entry.options.get(CONF_MOTION_SENSORS) or []).start())
    return True


def _device_id(hass: HomeAssistant, entry: MemolumenConfigEntry, state: Mapping[str, Any]) -> str:
    """Kennung des Rahmens: beim ersten Mal merken, danach gilt immer die gemerkte.

    So behalten Gerät und Entitäten ihre Namen, wenn das Tablet umbenannt wird, und ein Rahmen kann nicht die eines
    anderen übernehmen.
    """
    reported, _ = reported_device(state)
    if other := entry_with_device(hass, reported, exclude=entry.entry_id):
        raise ConfigEntryNotReady(
            f"Unter der Adresse von {entry.title} antwortet ein anderer eingerichteter Rahmen ({other.title}). "
            "Bitte die Adresse über „Neu konfigurieren“ prüfen."
        )
    known = entry.data.get(CONF_DEVICE_ID)
    if known is None:
        known = reported or entry.entry_id
        # Auch der Eintrag bekommt diese Kennung: Wurde das Tablet früher umbenannt, ist sein alter Name sonst noch belegt
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_DEVICE_ID: known}, unique_id=reported or entry.unique_id
        )
    elif reported and reported != known:
        _LOGGER.info("Memolumen: %s meldet sich unter neuem Namen (Tablet umbenannt?), Entitäten bleiben unverändert", entry.title)
    return known


async def async_unload_entry(hass: HomeAssistant, entry: MemolumenConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: MemolumenConfigEntry) -> None:
    """Integration entfernt: Kopplung des Bewegungsmelders in Memolumen aufheben (sonst gaelte dort weiter: keine Bewegung)."""
    if not entry.options.get(CONF_MOTION_SENSORS):
        return
    api = await async_create_api(hass, entry.data)
    try:
        await api.set_motion_source(False, [])
    except MemolumenError:
        pass


# ---------- Aktionen ----------
ATTR_DEVICE_ID = "device_id"
ATTR_DURATION = "duration"
ATTR_TITLE = "title"
ATTR_SUBTITLE = "subtitle"
ATTR_MESSAGE = "message"
ATTR_URL = "url"
ATTR_CAMERA = "camera"
ATTR_MINUTES = "minutes"

# Bild einer Entität über die Schnittstelle von Home Assistant (z. B. /api/camera_proxy/camera.tuer) oder des Rahmens
_PROXY_ENTITY = re.compile(
    r"/api/+(?:(?:camera|image|media_player)_proxy(?:_stream)?|ha/+camera)/+(\w+\.\w+)", re.IGNORECASE
)
# Schreibweisen, die der Rahmen anders liest, als sie dastehen: /./ und /../, Backslash, Steuerzeichen
_AMBIGUOUS_URL = re.compile(r"/\.{1,2}(?=[/?#&]|$)|[\\\x00-\x1f\x7f]")

_TARGET = {vol.Optional(ATTR_DEVICE_ID): vol.All(cv.ensure_list, [cv.string])}
_OVERLAY = {
    vol.Optional(ATTR_DURATION, default=30): vol.All(vol.Coerce(int), vol.Range(min=3, max=600)),
    vol.Optional(ATTR_TITLE, default=""): cv.string,
    vol.Optional(ATTR_SUBTITLE, default=""): cv.string,
}


def _entries_for(hass: HomeAssistant, call: ServiceCall) -> list[MemolumenConfigEntry]:
    """Ziel-Rahmen: gewählte Geräte, sonst alle eingerichteten Memolumen-Rahmen."""
    loaded = [e for e in hass.config_entries.async_entries(DOMAIN) if e.state is ConfigEntryState.LOADED]
    device_ids = call.data.get(ATTR_DEVICE_ID)
    if not device_ids:
        if not loaded:
            raise ServiceValidationError("Kein Memolumen-Bilderrahmen eingerichtet")
        return loaded
    registry = dr.async_get(hass)
    by_device = {d.id: e for e in loaded for d in dr.async_entries_for_config_entry(registry, e.entry_id)}
    result = []
    for device_id in device_ids:
        entry = by_device.get(device_id)
        if entry is None:
            raise ServiceValidationError(f"Gerät {device_id} ist kein Memolumen-Bilderrahmen")
        result.append(entry)
    return list({e.entry_id: e for e in result}.values())


async def _check_permission(hass: HomeAssistant, call: ServiceCall, entries: list[MemolumenConfigEntry]) -> None:
    """Darf die aufrufende Person diese Rahmen bedienen? Automationen laufen ohne Person und dürfen es."""
    if not call.context.user_id:
        return
    user = await hass.auth.async_get_user(call.context.user_id)
    if user is None:
        raise UnknownUser(context=call.context, permission=POLICY_CONTROL)
    if user.is_admin:
        return
    registry = er.async_get(hass)
    for entry in entries:
        entities = [e.entity_id for e in er.async_entries_for_config_entry(registry, entry.entry_id) if not e.disabled]
        if not entities or not all(user.permissions.check_entity(e, POLICY_CONTROL) for e in entities):
            raise Unauthorized(context=call.context, config_entry_id=entry.entry_id, permission=POLICY_CONTROL)
    # Was die Person in Home Assistant nicht sehen darf, kommt auch nicht über den Rahmen zu ihr
    shown = _PROXY_ENTITY.findall(_decoded(call.data.get(ATTR_URL, "")))
    for entity_id in (call.data.get(ATTR_CAMERA), *shown):
        if entity_id and not user.permissions.check_entity(entity_id.lower(), POLICY_READ):
            raise Unauthorized(context=call.context, entity_id=entity_id, permission=POLICY_READ)


def _decoded(url: str) -> str:
    """Adresse ohne Prozent-Kodierung, auch wenn sie mehrfach kodiert ist."""
    for _ in range(5):
        if (plain := unquote(url)) == url:
            return url
        url = plain
    raise vol.Invalid("Bildadresse ist zu oft kodiert")


def _image_url(value: Any) -> str:
    """Bildadresse: http(s)://… oder Pfad in Home Assistant, eindeutig geschrieben (sonst greift die Rechteprüfung nicht)."""
    url = cv.string(value).strip()
    if not re.match(r"https?://[^/]|/(?!/)", url, re.IGNORECASE):
        raise vol.Invalid("Bildadresse muss mit http://, https:// oder / beginnen")
    if _AMBIGUOUS_URL.search(_decoded(url)):
        raise vol.Invalid("Bildadresse darf keine Abschnitte „.“ oder „..“, keinen Backslash und keine Steuerzeichen enthalten")
    return url


def _register_services(hass: HomeAssistant) -> None:
    async def run(call: ServiceCall, action) -> None:
        entries = _entries_for(hass, call)
        await _check_permission(hass, call, entries)

        async def run_one(entry: MemolumenConfigEntry) -> None:
            await action(entry.runtime_data.api)
            await entry.runtime_data.coordinator.async_request_refresh()

        # Jeder Rahmen für sich: Ein ausgeschalteter hält die anderen nicht auf
        results = await asyncio.gather(*(run_one(e) for e in entries), return_exceptions=True)
        failed = [(e, r) for e, r in zip(entries, results, strict=True) if isinstance(r, BaseException)]
        for _, err in failed:
            if not isinstance(err, MemolumenError):
                raise err
        if failed:
            text = "; ".join(f"{e.title}: {err}" if len(entries) > 1 else str(err) for e, err in failed)
            raise HomeAssistantError(f"Memolumen: {text}") from failed[0][1]

    async def show_camera(call: ServiceCall) -> None:
        d = call.data
        await run(call, lambda api: api.show_camera(d[ATTR_CAMERA], d[ATTR_DURATION], d[ATTR_TITLE], d[ATTR_SUBTITLE]))

    async def show_image(call: ServiceCall) -> None:
        d = call.data
        await run(call, lambda api: api.show_image(d[ATTR_URL], d[ATTR_DURATION], d[ATTR_TITLE], d[ATTR_SUBTITLE]))

    async def notify(call: ServiceCall) -> None:
        d = call.data
        await run(call, lambda api: api.notify(d[ATTR_MESSAGE], d.get(ATTR_TITLE, ""), d[ATTR_DURATION]))

    async def dismiss(call: ServiceCall) -> None:
        await run(call, lambda api: api.dismiss())

    async def display_on_for(call: ServiceCall) -> None:
        await run(call, lambda api: api.set_display(True, call.data[ATTR_MINUTES]))

    hass.services.async_register(
        DOMAIN, SERVICE_SHOW_CAMERA, show_camera,
        schema=vol.Schema({**_TARGET, vol.Required(ATTR_CAMERA): cv.entity_id, **_OVERLAY}),
    )
    hass.services.async_register(
        DOMAIN, SERVICE_SHOW_IMAGE, show_image,
        schema=vol.Schema({**_TARGET, vol.Required(ATTR_URL): _image_url, **_OVERLAY}),
    )
    hass.services.async_register(
        DOMAIN, SERVICE_NOTIFY, notify,
        schema=vol.Schema({
            **_TARGET,
            vol.Required(ATTR_MESSAGE): cv.string,
            vol.Optional(ATTR_TITLE, default=""): cv.string,
            vol.Optional(ATTR_DURATION, default=10): vol.All(vol.Coerce(int), vol.Range(min=3, max=600)),
        }),
    )
    hass.services.async_register(DOMAIN, SERVICE_DISMISS, dismiss, schema=vol.Schema(_TARGET))
    hass.services.async_register(
        DOMAIN, SERVICE_DISPLAY_ON_FOR, display_on_for,
        schema=vol.Schema({**_TARGET, vol.Required(ATTR_MINUTES): vol.All(vol.Coerce(int), vol.Range(min=1, max=1440))}),
    )
