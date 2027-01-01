"""Gemeinsame Basis für alle Memolumen-Entitäten."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .connection import reported_device
from .const import DOMAIN
from .coordinator import MemolumenCoordinator


def parse_time(value: Any) -> datetime | None:
    """Zeitangabe des Rahmens lesen; alles andere ergibt None."""
    try:
        when = dt_util.parse_datetime(value) if isinstance(value, str) else None
    except ValueError:
        return None
    return when.replace(tzinfo=UTC) if when and when.tzinfo is None else when


class MemolumenEntity(CoordinatorEntity[MemolumenCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: MemolumenCoordinator, key: str) -> None:
        super().__init__(coordinator)
        device_id = coordinator.device_id
        _, name = reported_device(coordinator.data)
        version = coordinator.data.get("version")
        self._attr_unique_id = f"{device_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device_id)},
            name=f"Memolumen {name}".strip(),
            manufacturer="Roland Hanz",
            model="Memolumen Bilderrahmen",
            sw_version=version if isinstance(version, str) else None,
            configuration_url=coordinator.api.url + "/admin/",
        )

    async def _refresh(self) -> None:
        await self.coordinator.async_request_refresh()
