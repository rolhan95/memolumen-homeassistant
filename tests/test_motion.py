"""Bewegungsmelder im Raum: Kopplung, Meldung, Ausfälle und Entladen."""

from __future__ import annotations

import asyncio
import logging

from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState

from .common import KEEPALIVE, POLL, SENSOR, advance, make_entry, messages, set_sensor, settle, setup, warnings
from .frame import MOTION, SOURCE, STATE

PAIRED = {"enabled": True, "sensors": ["Melder Wohnzimmer"]}
UNPAIRED = {"enabled": False, "sensors": []}


async def test_startfehler_wird_nachgeholt(hass, frame, caplog):
    """Kopplung scheitert beim Start, klappt bei der nächsten Abfrage, Bewegung wird gemeldet (Fehlerbild aus 2.0.1)."""
    await set_sensor(hass, "off")
    frame.drop[SOURCE] = -1
    await setup(hass, make_entry(hass, frame))
    assert frame.count(SOURCE) >= 1

    frame.drop.clear()
    frame.requests.clear()
    await advance(hass, POLL)
    assert frame.bodies(SOURCE) == [PAIRED]

    await set_sensor(hass, "on")
    await settle(hass)
    assert frame.count(MOTION) == 1

    # Eine Warnung ohne falschen Versionshinweis, danach eine Info-Meldung
    assert len(warnings(caplog)) == 1
    assert "3.0.0" not in warnings(caplog)[0]
    assert len(messages(caplog, logging.INFO)) == 1


async def test_einzelner_abbruch_beim_start(hass, frame, caplog):
    """Ein einzelner Abbruch wird sofort wiederholt – ohne Warnung und ohne auf die nächste Abfrage zu warten."""
    await set_sensor(hass, "off")
    frame.drop[SOURCE] = 1
    await setup(hass, make_entry(hass, frame))
    assert frame.bodies(SOURCE) == [PAIRED, PAIRED]
    assert warnings(caplog) == []

    await advance(hass, POLL)
    assert frame.count(SOURCE) == 2  # gekoppelt, keine weiteren Versuche


async def test_einrichtung_wartet_nicht_auf_kopplung(hass, frame):
    frame.hang[SOURCE] = asyncio.Event()
    entry = make_entry(hass, frame)
    async with asyncio.timeout(5):
        assert await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.LOADED
    frame.hang[SOURCE].set()
    await settle(hass)


async def test_nie_zwei_versuche_gleichzeitig(hass, frame):
    await set_sensor(hass, "off")
    frame.hang[SOURCE] = asyncio.Event()
    entry = make_entry(hass, frame)
    assert await hass.config_entries.async_setup(entry.entry_id)
    coordinator = entry.runtime_data.coordinator
    for state in ("on", "off", "on"):
        await coordinator.async_refresh()
        hass.states.async_set(SENSOR, state)
    assert frame.count(STATE) >= 4
    assert frame.count(SOURCE) == 1

    frame.hang[SOURCE].set()
    await settle(hass)
    assert frame.count(SOURCE) == 1
    assert frame.max_running[SOURCE] == 1
    assert frame.count(MOTION) == 1


async def test_bewegung_vor_der_kopplung(hass, frame, caplog):
    """Kein Absturz und keine Meldung ins Leere; die Bewegung stößt selbst einen neuen Versuch an."""
    await set_sensor(hass, "off")
    frame.drop[SOURCE] = -1
    await setup(hass, make_entry(hass, frame))
    await set_sensor(hass, "on")
    await set_sensor(hass, "off")
    assert frame.count(MOTION) == 0
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]

    # Kurzer Impuls: schon wieder „aus“, bevor die Kopplung steht
    frame.drop.clear()
    hass.states.async_set(SENSOR, "on")
    hass.states.async_set(SENSOR, "off")
    await settle(hass)
    assert frame.count(MOTION) == 1


async def test_melder_ist_beim_koppeln_an(hass, frame):
    await set_sensor(hass, "on")
    await setup(hass, make_entry(hass, frame))
    assert [p for p, _ in frame.requests if p in (SOURCE, MOTION)] == [SOURCE, MOTION]


async def test_ausfall_und_rueckkehr(hass, frame, caplog):
    await set_sensor(hass, "off")
    await setup(hass, make_entry(hass, frame))
    await advance(hass, POLL)
    assert frame.count(SOURCE) == 1

    frame.down = True
    await advance(hass, POLL)
    await set_sensor(hass, "on")
    await advance(hass, KEEPALIVE)
    assert len(warnings(caplog)) == 1  # mehrere Fehlversuche, eine Warnung

    frame.down = False
    frame.requests.clear()
    await advance(hass, POLL)
    assert frame.bodies(SOURCE) == [PAIRED]
    assert frame.count(MOTION) == 1  # Melder steht noch auf „an“
    await advance(hass, POLL)
    assert frame.count(SOURCE) == 1

    # Nächster Ausfall darf wieder einmal warnen
    frame.down = True
    await set_sensor(hass, "off")
    await set_sensor(hass, "on")
    assert len(warnings(caplog)) == 2


async def test_ausfall_waehrend_der_kopplung(hass, frame):
    """Eine Kopplung von vor dem Ausfall zählt nach der Rückkehr nicht."""
    frame.hang[SOURCE] = asyncio.Event()
    entry = make_entry(hass, frame)
    assert await hass.config_entries.async_setup(entry.entry_id)
    coordinator = entry.runtime_data.coordinator
    frame.down = True
    await coordinator.async_refresh()
    frame.down = False
    await coordinator.async_refresh()
    frame.hang[SOURCE].set()
    await settle(hass)
    assert frame.count(SOURCE) == 1
    await advance(hass, POLL)
    assert frame.count(SOURCE) == 2


async def test_dauerstoerung_warnt_einmal(hass, frame, caplog):
    frame.drop[SOURCE] = -1
    await setup(hass, make_entry(hass, frame))
    for _ in range(3):
        await advance(hass, POLL)
    assert frame.count(SOURCE) == 8  # vier Versuche mit je einer sofortigen Wiederholung
    assert len(warnings(caplog)) == 1


async def test_memolumen_zu_alt(hass, frame, caplog):
    """HTTP 404: kein Dauerversuch, genau eine Warnung; nach einem Ausfall ein neuer Versuch."""
    await set_sensor(hass, "off")
    frame.status = {SOURCE: 404, MOTION: 404}
    await setup(hass, make_entry(hass, frame))
    for _ in range(4):
        await advance(hass, POLL)
    await set_sensor(hass, "on")
    assert frame.count(SOURCE) == 1
    assert frame.count(MOTION) == 0
    assert len(warnings(caplog)) == 1
    assert "Memolumen 3.0.0 oder neuer nötig" in warnings(caplog)[0]

    frame.down = True
    await advance(hass, POLL)
    frame.down = False
    await advance(hass, POLL)
    assert frame.count(SOURCE) == 2
    assert len(warnings(caplog)) == 1

    # Rahmen inzwischen aktualisiert: nächste Rückkehr koppelt
    frame.down = True
    await advance(hass, POLL)
    frame.down, frame.status = False, {}
    await advance(hass, POLL)
    assert frame.count(MOTION) == 1


async def test_token_falsch(hass, frame, caplog):
    """Kein Dauerversuch; die Statusabfrage stößt die Neuanmeldung an."""
    frame.status[SOURCE] = 401
    await setup(hass, make_entry(hass, frame))
    await advance(hass, POLL)
    await advance(hass, POLL)
    assert frame.count(SOURCE) == 1
    assert warnings(caplog) == []

    frame.token = "neu"
    await advance(hass, POLL)
    flows = hass.config_entries.flow.async_progress()
    assert [f["context"]["source"] for f in flows] == [SOURCE_REAUTH]


async def test_entkoppeln_wird_nachgeholt(hass, frame, caplog):
    frame.drop[SOURCE] = -1
    await setup(hass, make_entry(hass, frame, sensors=[]))
    frame.drop.clear()
    frame.requests.clear()
    await advance(hass, POLL)
    assert frame.bodies(SOURCE) == [UNPAIRED]

    # Einmal genügt, auch nach einem Ausfall
    frame.down = True
    await advance(hass, POLL)
    frame.down = False
    await advance(hass, POLL)
    assert frame.count(SOURCE) == 1
    assert warnings(caplog) == []


async def test_praesenz_wird_wiederholt(hass, frame):
    await set_sensor(hass, "on")
    await setup(hass, make_entry(hass, frame))
    assert frame.count(MOTION) == 1
    await advance(hass, KEEPALIVE)
    assert frame.count(MOTION) == 2
    await set_sensor(hass, "off")
    await advance(hass, KEEPALIVE * 2)
    assert frame.count(MOTION) == 2


async def test_entladen_waehrend_der_kopplung(hass, frame, caplog):
    """Laufender Versuch wird abgebrochen, danach kommt nichts mehr."""
    await set_sensor(hass, "off")
    frame.hang[SOURCE] = asyncio.Event()
    entry = make_entry(hass, frame)
    assert await hass.config_entries.async_setup(entry.entry_id)
    names = {t.get_name() for t in asyncio.all_tasks()}
    assert "memolumen motion pairing" in names

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert not [t for t in asyncio.all_tasks() if t.get_name().startswith("memolumen")]
    frame.requests.clear()
    await set_sensor(hass, "on")
    await advance(hass, KEEPALIVE)
    assert frame.requests == []
    assert "did not complete in time" not in caplog.text


async def test_entladen_nach_der_kopplung(hass, frame):
    await set_sensor(hass, "on")
    entry = make_entry(hass, frame)
    await setup(hass, entry)
    assert frame.count(MOTION) == 1

    # Eine Meldung ist gerade unterwegs
    frame.hang[MOTION] = asyncio.Event()
    hass.states.async_set(SENSOR, "off")
    hass.states.async_set(SENSOR, "on")
    await asyncio.sleep(0.05)
    assert frame.count(MOTION) == 2
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert not [t for t in asyncio.all_tasks() if t.get_name().startswith("memolumen")]

    frame.requests.clear()
    await set_sensor(hass, "off")
    await set_sensor(hass, "on")
    await advance(hass, KEEPALIVE)
    assert frame.requests == []
