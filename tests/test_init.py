"""Neuladen bei geänderten Optionen, erneute Anmeldung, Entfernen, Aktionen und Türklingel."""

from __future__ import annotations

import pytest

from homeassistant.components import webhook
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_TOKEN
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr

from custom_components.memolumen.const import (
    CONF_DOORBELL_CAMERA,
    CONF_DOORBELL_TRIGGERS,
    CONF_MOTION_SENSORS,
    DOMAIN,
    SERVICE_DISMISS,
)
from custom_components.memolumen.doorbell import webhook_in_use

from .common import SENSOR, make_entry, set_sensor, settle, setup
from .frame import SOURCE


async def test_optionen_laden_neu(hass, frame):
    """Melder abwählen: die Integration lädt einmal neu und entkoppelt."""
    await set_sensor(hass, "off")
    entry = make_entry(hass, frame)
    await setup(hass, entry)
    before = entry.runtime_data

    flow = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(flow["flow_id"], {CONF_MOTION_SENSORS: []})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await settle(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data is not before
    assert [b["enabled"] for b in frame.bodies(SOURCE)] == [True, False]


async def test_erneute_anmeldung(hass, frame, caplog):
    """Neuer Token: genau einmal neu laden, ohne Hinweis von Home Assistant auf veraltete Verwendung."""
    entry = make_entry(hass, frame)
    await setup(hass, entry)
    frame.token = "neu"
    flow = await entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], {CONF_TOKEN: "neu"})
    assert result["reason"] == "reauth_successful"
    await settle(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert frame.count(SOURCE) == 2
    assert "has an update listener" not in caplog.text


async def test_entfernen_entkoppelt(hass, frame):
    entry = make_entry(hass, frame)
    await setup(hass, entry)
    await hass.config_entries.async_remove(entry.entry_id)
    await settle(hass)
    assert [b["enabled"] for b in frame.bodies(SOURCE)] == [True, False]


async def test_tuerklingel_unveraendert(hass, frame):
    """Klingeln blendet die Kamera ein; ein Abbruch wird dort nicht wiederholt."""
    hass.states.async_set("binary_sensor.klingel", "off")
    entry = make_entry(hass, frame, sensors=[])
    hass.config_entries.async_update_entry(entry, options={
        CONF_DOORBELL_TRIGGERS: ["binary_sensor.klingel"], CONF_DOORBELL_CAMERA: "camera.tuer",
    })
    await setup(hass, entry)
    await set_sensor(hass, "on", "binary_sensor.klingel")
    assert frame.bodies("/api/ext/camera") == [
        {"entity": "camera.tuer", "duration": 60, "title": "Es klingelt", "subtitle": ""}
    ]
    assert hass.states.get(SENSOR) is None


async def test_aktion_fuer_ein_geraet(hass, frame, caplog):
    """Aktion mit gewähltem Gerät – ohne in Home Assistant abgekündigte Eigenschaften."""
    entry = make_entry(hass, frame, sensors=[])
    await setup(hass, entry)
    device = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)[0]
    await hass.services.async_call(DOMAIN, SERVICE_DISMISS, {"device_id": [device.id]}, blocking=True)
    assert frame.count("/api/ext/dismiss") == 1
    assert "deprecated" not in caplog.text

    with pytest.raises(ServiceValidationError, match="kein Memolumen-Bilderrahmen"):
        await hass.services.async_call(DOMAIN, SERVICE_DISMISS, {"device_id": ["unbekannt"]}, blocking=True)


async def test_belegter_webhook_wird_erkannt(hass, frame):
    entry = make_entry(hass, frame, sensors=[])
    await setup(hass, entry)
    webhook.async_register(hass, "test", "Andere Automation", "belegt", lambda *_: None)
    assert webhook_in_use(hass, "belegt", None)
    assert not webhook_in_use(hass, "belegt", "belegt")
    assert not webhook_in_use(hass, "frei", None)
