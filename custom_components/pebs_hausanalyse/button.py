"""Knöpfe: jetzt analysieren und die Heizkörper-Messung steuern (starten, weiter, abbrechen)."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN
from .koordinator import Hausanalyse

KNOEPFE = (
    ("jetzt_analysieren", "Jetzt analysieren", "mdi:refresh", None),
    ("messung_starten", "Messung starten", "mdi:play-circle-outline", "starten"),
    ("messung_weiter", "Messung: weiter", "mdi:skip-next-circle-outline", "weiter"),
    ("messung_abbrechen", "Messung abbrechen", "mdi:stop-circle-outline", "abbrechen"),
)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    a: Hausanalyse = entry.runtime_data
    async_add_entities([Knopf(a, *k) for k in KNOEPFE])


class Knopf(ButtonEntity):
    _attr_has_entity_name = True

    def __init__(self, a: Hausanalyse, key: str, name: str, icon: str, aktion: str | None) -> None:
        self.a = a
        self.aktion = aktion
        self._attr_unique_id = f"{DOMAIN}_{key}"
        self.entity_id = f"button.hausanalyse_{key}"
        self._attr_name = name
        self._attr_icon = icon
        self._attr_device_info = a.geraet_info()

    async def async_press(self) -> None:
        if self.aktion:
            await self.a.async_messung(self.aktion)
        else:
            await self.a.async_analysieren("Knopf", voll=True)
