"""Bilder: das Foto vom Typenschild je Gerät (über die Karte hochgeladen, liegt in config/pebs_hausanalyse/).

Ausgeblendete Geräte haben kein Bild – beim Aus- bzw. Einblenden wird es entfernt bzw. neu angelegt.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

from homeassistant.components.image import ImageEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .analyse.energie import geraet_slug
from .const import DOMAIN, SIGNAL_GERAETE, SIGNAL_NEU, SIGNAL_TYPENSCHILD
from .koordinator import Hausanalyse

PRAEFIX = f"{DOMAIN}_typenschild_"


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    a: Hausanalyse = entry.runtime_data
    bilder: dict[str, Typenschild] = {}

    @callback
    def abgleichen() -> None:
        bilder_abgleichen(hass, entry, a, bilder, async_add_entities)

    abgleichen()
    entry.async_on_unload(async_dispatcher_connect(hass, SIGNAL_GERAETE, abgleichen))


@callback
def bilder_abgleichen(hass: HomeAssistant, entry: ConfigEntry, a: Hausanalyse, bilder: dict[str, Typenschild],
                      async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    """Je Gerät der Liste ein Bild: neue anlegen; Bilder ausgeblendeter (oder nicht mehr eingestellter) Geräte ganz
    entfernen – auch aus der Entitätsliste, damit dort nichts „nicht mehr verfügbar“ zurückbleibt."""
    soll = dict(a.geraete_liste())
    neu = [Typenschild(hass, a, key, name) for key, name in soll.items() if key not in bilder]
    bilder.update((b.key, b) for b in neu)
    if neu:
        async_add_entities(neu)
    for key in [k for k in bilder if k not in soll]:
        bilder.pop(key)
    bleiben = {f"{PRAEFIX}{geraet_slug(k)}" for k in soll}
    reg = er.async_get(hass)
    for eintrag in er.async_entries_for_config_entry(reg, entry.entry_id):
        if eintrag.domain == "image" and str(eintrag.unique_id).startswith(PRAEFIX) and eintrag.unique_id not in bleiben:
            reg.async_remove(eintrag.entity_id)


class Typenschild(ImageEntity):
    """Foto vom Typenschild eines Geräts – Zustand ist der Zeitpunkt des Fotos."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_icon = "mdi:card-text-outline"

    def __init__(self, hass: HomeAssistant, a: Hausanalyse, key: str, name: str) -> None:
        super().__init__(hass)
        self.a = a
        self.key = key
        slug = geraet_slug(key)
        self._attr_unique_id = f"{PRAEFIX}{slug}"
        self.entity_id = f"image.hausanalyse_typenschild_{slug}"
        self._attr_name = f"Typenschild {name}"
        self._attr_device_info = a.geraet_info()
        self._stand()

    def _stand(self) -> bool:
        """Stand aus den gespeicherten Gerätedaten übernehmen; True, wenn sich etwas geändert hat."""
        g = (self.a.zustand.get("geraete") or {}).get(self.key) or {}
        zeit: dt.datetime | None = dt_util.parse_datetime(g["foto"]) if g.get("foto") else None
        typ = g.get("foto_typ") or "image/jpeg"
        neu = zeit != self._attr_image_last_updated or typ != getattr(self, "_attr_content_type", None)
        self._attr_image_last_updated = zeit
        self._attr_content_type = typ
        return neu

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_TYPENSCHILD, self._typenschild))
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_NEU, self._aktualisieren))

    @callback
    def _typenschild(self, key: str | None) -> None:
        """Neues Foto oder neue Daten für dieses Gerät – None: alle (gespeicherte Daten nach dem Start geladen)."""
        if key is None or key == self.key:
            self._stand()
            self.async_write_ha_state()

    @callback
    def _aktualisieren(self) -> None:
        if self._stand():
            self.async_write_ha_state()

    async def async_image(self) -> bytes | None:
        pfad = Path(self.a.typenschild_pfad(self.key))
        return await self.hass.async_add_executor_job(_lesen, pfad)


def _lesen(pfad: Path) -> bytes | None:
    return pfad.read_bytes() if pfad.is_file() else None
