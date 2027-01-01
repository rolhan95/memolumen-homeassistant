"""Bewegungsmelder im Raum: Bewegung aus Home Assistant an den Rahmen melden.
Memolumen wendet darauf die Regeln aus „Bewegung“ an (nachts einschalten, Dauer, tagsüber ausschalten ohne Bewegung).

Der Rahmen nimmt Bewegungen erst nach der Kopplung an. Sie wird im Hintergrund hergestellt und nach jeder erfolgreichen
Statusabfrage wiederholt, bis sie klappt – ebenso, wenn der Rahmen nach einem Ausfall wieder erreichbar ist."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_ON
from homeassistant.core import CALLBACK_TYPE, Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval

from .api import MemolumenAuthError, MemolumenError, MemolumenNotFoundError
from .coordinator import MemolumenCoordinator

_LOGGER = logging.getLogger(__name__)

# Präsenzmelder bleiben bei Anwesenheit „an“ – dann regelmäßig erneut melden
KEEPALIVE = timedelta(seconds=60)


class RoomMotion:
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, coordinator: MemolumenCoordinator, sensors: list[str]) -> None:
        self.hass = hass
        self.entry = entry
        self.coordinator = coordinator
        self.api = coordinator.api
        self.sensors = list(sensors or [])
        self._paired = False
        # Weitere Versuche sinnlos (Memolumen zu alt, Token falsch) – bis zum Neuladen oder nächsten Ausfall
        self._blocked = False
        self._pairing: asyncio.Task[None] | None = None
        # Zählt Ausfälle: Eine Kopplung von vor dem Ausfall gilt danach nicht mehr
        self._outages = 0
        self._reachable = True
        # Bewegung während der laufenden Kopplung, wird danach gemeldet
        self._waiting: str | None = None
        self._warned = False
        self._warned_version = False

    def _names(self) -> list[str]:
        names = []
        for eid in self.sensors:
            st = self.hass.states.get(eid)
            names.append(st.name if st else eid)
        return names

    def _active(self) -> str | None:
        """Erster Melder, der gerade „an“ ist."""
        return next((e for e in self.sensors if (st := self.hass.states.get(e)) is not None and st.state == STATE_ON), None)

    @callback
    def start(self) -> CALLBACK_TYPE:
        """Listener anmelden und Kopplung anstoßen, ohne darauf zu warten; liefert eine Abmeldefunktion.
        Laufende Versuche und Meldungen bricht Home Assistant beim Entladen ab (Hintergrundaufgaben des Eintrags)."""
        self._reachable = self.coordinator.last_update_success
        unsubs = [self.coordinator.async_add_listener(self._polled)]
        if self.sensors:
            unsubs.append(async_track_state_change_event(self.hass, self.sensors, self._changed))
            unsubs.append(async_track_time_interval(self.hass, self._keepalive, KEEPALIVE))
        self._pair()

        @callback
        def unsub_all() -> None:
            for u in unsubs:
                u()
        return unsub_all

    # ---------- Kopplung ----------
    @callback
    def _polled(self) -> None:
        """Nach jeder Statusabfrage: Ausfall und Rückkehr erkennen, fehlende Kopplung nachholen."""
        reachable = self.coordinator.last_update_success
        if reachable and not self._reachable:
            self._outages += 1
            self._blocked = False
            # Entkoppeln genügt einmal, eine Kopplung wird nach jedem Ausfall erneuert
            if self.sensors:
                self._paired = False
        self._reachable = reachable
        if reachable:
            self._pair()

    @callback
    def _pair(self) -> None:
        """Kopplung im Hintergrund versuchen – nie zwei Versuche gleichzeitig."""
        if self._paired or self._blocked or (self._pairing and not self._pairing.done()):
            return
        self._pairing = self.entry.async_create_background_task(self.hass, self._async_pair(), "memolumen motion pairing")

    async def _async_pair(self) -> None:
        outages = self._outages
        try:
            await self.api.set_motion_source(bool(self.sensors), self._names())
        except MemolumenError as err:
            self._waiting = None
            self._pair_failed(err, outages)
            return
        source, self._waiting = self._waiting or self._active(), None
        if outages != self._outages:
            return  # Rahmen war zwischendurch weg – die nächste Abfrage koppelt erneut
        self._paired = True
        self._warned = self._warned_version = False
        if not self.sensors:
            _LOGGER.debug("Memolumen: kein Bewegungsmelder gewählt, Kopplung aufgehoben")
            return
        _LOGGER.info("Memolumen: Bewegungsmelder gekoppelt (%s)", ", ".join(self.sensors))
        if source:
            await self._report(source)

    @callback
    def _pair_failed(self, err: MemolumenError, outages: int) -> None:
        if isinstance(err, (MemolumenNotFoundError, MemolumenAuthError)):
            self._blocked = outages == self._outages
        if not self.sensors:
            _LOGGER.debug("Memolumen: Entkoppeln nicht möglich: %s", err)
        elif isinstance(err, MemolumenAuthError):
            # Die Statusabfrage bekommt denselben Fehler und stößt die Neuanmeldung an
            _LOGGER.debug("Memolumen: Bewegungsmelder nicht gekoppelt: %s", err)
        elif isinstance(err, MemolumenNotFoundError):
            if not self._warned_version:
                _LOGGER.warning("Memolumen: Bewegungsmelder konnte nicht gekoppelt werden (Memolumen 3.0.0 oder neuer nötig): %s", err)
                self._warned_version = True
        else:
            self._warn("Memolumen: Bewegungsmelder noch nicht gekoppelt, neuer Versuch nach der nächsten Statusabfrage: %s", err)

    @callback
    def _warn(self, message: str, err: MemolumenError) -> None:
        """Pro Ausfall nur eine Warnung, danach nur noch im ausführlichen Protokoll."""
        _LOGGER.log(logging.DEBUG if self._warned else logging.WARNING, message, err)
        self._warned = True

    # ---------- Bewegung ----------
    @callback
    def _changed(self, event: Event[EventStateChangedData]) -> None:
        new = event.data.get("new_state")
        old = event.data.get("old_state")
        if new is not None and new.state == STATE_ON and (old is None or old.state != STATE_ON):
            self._motion(event.data["entity_id"])

    @callback
    def _keepalive(self, _now: datetime) -> None:
        if self._paired and (source := self._active()):
            self._motion(source)

    @callback
    def _motion(self, source: str) -> None:
        if self._paired:
            self.entry.async_create_background_task(self.hass, self._report(source), "memolumen motion report")
        elif not self._blocked:
            # Ohne Kopplung lehnt der Rahmen ab: gleich koppeln, die Meldung folgt danach
            self._waiting = source
            self._pair()

    async def _report(self, source: str) -> None:
        try:
            await self.api.motion()
        except MemolumenError as err:
            self._warn("Memolumen: Bewegung konnte nicht gemeldet werden: %s", err)
            return
        self._warned = False
        _LOGGER.debug("Memolumen: Bewegung von %s gemeldet", source)
