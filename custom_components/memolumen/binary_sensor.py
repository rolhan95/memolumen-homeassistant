"""Bewegungsmelder (Kamera des Bilderrahmens)."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import MemolumenConfigEntry
from .const import MOTION_HOLD_SECONDS
from .entity import MemolumenEntity, parse_time


async def async_setup_entry(hass: HomeAssistant, entry: MemolumenConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    async_add_entities([MemolumenMotion(entry.runtime_data.coordinator, "motion")])


class MemolumenMotion(MemolumenEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.MOTION

    @property
    def available(self) -> bool:
        return super().available and bool(self.coordinator.data.get("motionEnabled"))

    @property
    def is_on(self) -> bool:
        when = parse_time(self.coordinator.data.get("lastMotion"))
        return bool(when and (dt_util.utcnow() - when).total_seconds() < MOTION_HOLD_SECONDS)

    @property
    def extra_state_attributes(self):
        last = self.coordinator.data.get("lastMotion")
        return {"last_motion": last if parse_time(last) else None}
