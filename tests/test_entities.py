"""Anzeigewerte, Türklingel und Vorbelegung des Zeitplans."""

from __future__ import annotations

import logging

import pytest

from homeassistant.components import webhook
from homeassistant.util import dt as dt_util

from custom_components.memolumen import operation
from custom_components.memolumen.const import (
    CONF_DOORBELL_CAMERA,
    CONF_DOORBELL_COOLDOWN,
    CONF_DOORBELL_TRIGGERS,
    CONF_DOORBELL_WEBHOOK,
    CONF_DOORBELL_WEBHOOK_ID,
)

from .common import device_of, make_entry, set_sensor, setup

CAMERA = "/api/ext/camera"
BELL = "binary_sensor.klingel"


def entity(hass, domain: str):
    return next(s for s in hass.states.async_all(domain) if s.entity_id.startswith(f"{domain}.memolumen"))


async def test_letzte_bewegung(hass, frame):
    now = dt_util.utcnow().isoformat()
    frame.state = {"motionEnabled": True, "lastMotion": now}
    await setup(hass, make_entry(hass, frame, sensors=[]))
    state = entity(hass, "binary_sensor")
    assert (state.state, state.attributes["last_motion"]) == ("on", now)


@pytest.mark.parametrize("value", [None, "gestern", "2027-99-99T99:99:99Z", 5, {"a": 1}, ["x"], "x" * 10_000])
async def test_letzte_bewegung_unbrauchbar(hass, frame, value):
    """Nur eine echte Zeitangabe wird als Attribut veröffentlicht."""
    frame.state = {"motionEnabled": True, "lastMotion": value, "nextOn": value, "version": ["x"]}
    await setup(hass, make_entry(hass, frame, sensors=[]))
    state = entity(hass, "binary_sensor")
    assert (state.state, state.attributes["last_motion"]) == ("off", None)
    assert device_of(hass).sw_version is None


async def test_zeit_ohne_zeitzone(hass, frame):
    frame.state = {"motionEnabled": True, "lastMotion": dt_util.utcnow().replace(tzinfo=None).isoformat()}
    await setup(hass, make_entry(hass, frame, sensors=[]))
    assert entity(hass, "binary_sensor").state == "on"


async def test_klingeln_kurz_nach_dem_start_des_rechners(hass, frame, monkeypatch):
    """Die Uhr beginnt beim Start des Rechners bei null: Das erste Klingeln zählt trotzdem, das zweite fällt in die Sperrzeit."""
    monkeypatch.setattr("custom_components.memolumen.doorbell.time.monotonic", lambda: 20.0)
    hass.states.async_set(BELL, "off")
    entry = make_entry(hass, frame, sensors=[])
    hass.config_entries.async_update_entry(entry, options={
        CONF_DOORBELL_TRIGGERS: [BELL], CONF_DOORBELL_CAMERA: "camera.tuer", CONF_DOORBELL_COOLDOWN: 300,
    })
    await setup(hass, entry)
    for state in ("on", "off", "on"):
        await set_sensor(hass, state, BELL)
    assert frame.count(CAMERA) == 1


@pytest.mark.parametrize("taken", [False, True])
async def test_webhook_id_steht_nicht_im_protokoll(hass, frame, caplog, taken):
    entry = make_entry(hass, frame, sensors=[])
    hass.config_entries.async_update_entry(entry, options={
        CONF_DOORBELL_CAMERA: "camera.tuer", CONF_DOORBELL_WEBHOOK: True, CONF_DOORBELL_WEBHOOK_ID: "geheime-id",
    })
    if taken:
        webhook.async_register(hass, "test", "Andere Automation", "geheime-id", lambda *_: None)
    await setup(hass, entry)
    own = [r for r in caplog.records if r.name == "custom_components.memolumen.doorbell"]
    assert [r.levelno for r in own] == [logging.ERROR if taken else logging.DEBUG]
    assert "geheime-id" not in own[0].getMessage()


@pytest.mark.parametrize(("schedule_on", "idle", "mode", "shown"), [
    (True, 0, "schedule", 0), (True, 15, "schedule", 15), (False, 15, "motion", 15), (False, 0, "always", 30),
])
def test_ausschalten_nie_bleibt_nie(schedule_on, idle, mode, shown):
    """Öffnen und unverändert speichern darf die Einstellung im Rahmen nicht ändern."""
    state = {
        "schedule": {"enabled": schedule_on, "entries": [{"days": [1], "on": "07:00", "off": "22:00"}]},
        "motionSettings": {"idleOffMinutes": idle},
    }
    values = operation.defaults(state)
    assert (values[operation.MODE], values[operation.IDLE_OFF]) == (mode, shown)
    schedule, motion, error = operation.to_memolumen(values)
    assert error is None
    assert (schedule["on"], motion["idleOffMinutes"]) == (schedule_on, idle)
