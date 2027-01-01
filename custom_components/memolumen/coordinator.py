"""Regelmäßige Abfrage des Memolumen-Status."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    MemolumenApi,
    MemolumenAuthError,
    MemolumenCertificateError,
    MemolumenError,
    MemolumenRedirectError,
)
from .const import DOMAIN, SCAN_INTERVAL

_LOGGER = logging.getLogger(__name__)


class MemolumenCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Holt /api/ext/state und verteilt ihn an alle Entitäten."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, api: MemolumenApi) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name=DOMAIN, update_interval=SCAN_INTERVAL)
        self.api = api
        # Kennung, aus der Gerät und Entitäten entstehen; beim Laden festgelegt (siehe async_setup_entry)
        self.device_id = entry.entry_id

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            return await self.api.state()
        except MemolumenAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except MemolumenCertificateError as err:
            # Nachfragen, aber weiter abfragen: Passt das Zertifikat wieder (z. B. Adresse kurz anders vergeben), läuft es weiter
            self.config_entry.async_start_reauth(self.hass)
            raise UpdateFailed(str(err)) from err
        except MemolumenRedirectError as err:
            # Im Rahmen wurde HTTPS eingeschaltet: Neuladen übernimmt die neue Adresse. Beim Laden selbst nicht, sonst
            # liefe es im Kreis
            if self.config_entry.state is ConfigEntryState.LOADED:
                self.hass.config_entries.async_schedule_reload(self.config_entry.entry_id)
            raise UpdateFailed(str(err)) from err
        except MemolumenError as err:
            raise UpdateFailed(str(err)) from err
