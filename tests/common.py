"""Hilfsfunktionen der Tests."""

from __future__ import annotations

import logging
from datetime import timedelta

from homeassistant.const import CONF_TOKEN, CONF_URL
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util

try:
    from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
except ImportError:  # älteres Paket, für Home Assistant bis 2026.10
    from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.memolumen.const import CONF_MOTION_SENSORS, CONF_VERIFY_SSL, DOMAIN

from .frame import TOKEN, FakeFrame

SENSOR = "binary_sensor.wohnzimmer"
POLL = 11  # etwas mehr als SCAN_INTERVAL
KEEPALIVE = 61  # etwas mehr als motion.KEEPALIVE


def make_entry(hass: HomeAssistant, frame: FakeFrame, sensors: list[str] | None = None) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Memolumen Test",
        unique_id="rahmen1",
        data={CONF_URL: frame.url, CONF_TOKEN: TOKEN, CONF_VERIFY_SSL: False},
        options={CONF_MOTION_SENSORS: [SENSOR] if sensors is None else sensors},
    )
    entry.add_to_hass(hass)
    return entry


def device_of(hass: HomeAssistant, unique_id: str = "rahmen1") -> dr.DeviceEntry:
    """Gerät des Rahmens mit dieser Kennung."""
    entry = hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, unique_id)
    return dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)[0]


async def settle(hass: HomeAssistant) -> None:
    """Alles Laufende abwarten, auch Hintergrundaufgaben."""
    await hass.async_block_till_done(wait_background_tasks=True)


async def setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)


async def advance(hass: HomeAssistant, seconds: float) -> None:
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=seconds))
    await settle(hass)


async def set_sensor(hass: HomeAssistant, state: str, entity_id: str = SENSOR) -> None:
    hass.states.async_set(entity_id, state, {"friendly_name": "Melder Wohnzimmer"})
    await settle(hass)


def messages(caplog, level: int, logger: str = "custom_components.memolumen.motion") -> list[str]:
    """Meldungen der Bewegungsmelder-Kopplung in genau dieser Stufe."""
    return [r.getMessage() for r in caplog.records if r.levelno == level and r.name == logger]


def warnings(caplog) -> list[str]:
    return messages(caplog, logging.WARNING)
