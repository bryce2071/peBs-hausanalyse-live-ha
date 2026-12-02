"""Mess-Solltemperatur der Heizkörper-Messung: darauf stehen die Thermostate der gemessenen Heizkörper (Ventile offen)."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN
from .koordinator import Hausanalyse


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    async_add_entities([Messtemperatur(entry.runtime_data)])


class Messtemperatur(NumberEntity):
    _attr_has_entity_name = True
    _attr_name = "Mess-Solltemperatur"
    _attr_icon = "mdi:thermometer-check"
    _attr_native_min_value = 20.0
    _attr_native_max_value = 28.0
    _attr_native_step = 0.5
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_mode = NumberMode.BOX

    def __init__(self, a: Hausanalyse) -> None:
        self.a = a
        self._attr_unique_id = f"{DOMAIN}_messtemperatur"
        self.entity_id = "number.hausanalyse_messtemperatur"
        self._attr_device_info = a.geraet_info()

    @property
    def native_value(self) -> float:
        return float(self.a.opt.get("test_temperatur") or 24.0)

    async def async_set_native_value(self, value: float) -> None:
        await self.a.async_messtemperatur(float(value))
        self.async_write_ha_state()
