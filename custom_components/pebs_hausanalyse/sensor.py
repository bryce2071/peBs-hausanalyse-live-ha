"""Sensoren: Gesamtstatus, alle Befunde, je Bereich ein Status mit Kennzahlen und Befunden, Kennzahlen, Heizkörper-Messung."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import MATCH_ALL
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .analyse import messung
from .analyse.basis import RANG, STUFEN
from .analyse.motor import BEREICHE, NAMEN
from .const import DOMAIN, KENNZAHLEN, SIGNAL_NEU, SIGNAL_RUECKFRAGEN, VERSION
from .rueckfragen import zaehler
from .koordinator import Hausanalyse

STUFEN_OPTIONEN = [*STUFEN, "inaktiv"]
PHASEN = list(messung.PHASEN)
GEZAEHLT = ("alarm", "warnung", "hinweis")


def stufen_zahlen(befunde: list[dict[str, Any]]) -> dict[str, int]:
    """Befunde je Stufe, die in der Zusammenfassung oben zählen (Störung, Warnung, Verbesserung) – nur die vorhandenen.
    Die Karte zeigt daraus je Stufe ein Schildchen am Bereich; zusammen ergeben sie die Zahlen der Zusammenfassung."""
    zahlen = {s: sum(1 for x in befunde if x.get("stufe") == s) for s in GEZAEHLT}
    return {s: n for s, n in zahlen.items() if n}


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    a: Hausanalyse = entry.runtime_data
    entitaeten: list[SensorEntity] = [StatusSensor(a), BefundeSensor(a), MessungSensor(a)]
    entitaeten += [BereichSensor(a, key) for key in BEREICHE if key != "messung"]
    entitaeten += [KennzahlSensor(a, key) for key in KENNZAHLEN]
    async_add_entities(entitaeten)


class Basis(SensorEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, a: Hausanalyse, key: str, name: str, icon: str) -> None:
        self.a = a
        self._attr_unique_id = f"{DOMAIN}_{key}"
        self.entity_id = f"sensor.hausanalyse_{key}"
        self._attr_name = name
        self._attr_icon = icon
        self._attr_device_info = a.geraet_info()

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_NEU, self._neu))

    @callback
    def _neu(self) -> None:
        self.async_write_ha_state()


class StatusSensor(Basis):
    """Gesamtzustand des Hauses: ok, info, hinweis, warnung oder alarm – mit Zusammenfassung. Dazu der Stand der
    Rückfragen an Claude (offen, neue Antworten, Stand zum Neuladen in der Karte)."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = STUFEN_OPTIONEN
    _attr_translation_key = "stufe"
    _unrecorded_attributes = frozenset({"bereiche", "wichtigste", "analyse", "rueckfragen_stand", "rueckfragen_offen",
                                        "rueckfragen_neu"})

    def __init__(self, a: Hausanalyse) -> None:
        super().__init__(a, "status", "Status", "mdi:home-search-outline")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_RUECKFRAGEN, self._neu))

    @property
    def native_value(self) -> str | None:
        return self.a.ergebnis.get("status")

    @property
    def icon(self) -> str:
        return {
            "alarm": "mdi:home-alert",
            "warnung": "mdi:home-alert-outline",
            "hinweis": "mdi:home-edit-outline",
        }.get(self.a.ergebnis.get("status") or "", "mdi:home-search-outline")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        e = self.a.ergebnis
        bereiche = []
        for key, b in (e.get("bereiche") or {}).items():
            bereiche.append({
                "key": key,
                "name": b.get("name"),
                "symbol": b.get("symbol"),
                "status": b.get("status") if b.get("aktiv", True) else "inaktiv",
                "zusammenfassung": b.get("zusammenfassung"),
                "anzahl": len(b.get("befunde") or []),
                "stufen": stufen_zahlen(b.get("befunde") or []),
                "entity_id": "sensor.hausanalyse_heizkoerper_messung" if key == "messung" else f"sensor.hausanalyse_{key}",
            })
        wichtig = [
            {k: b.get(k) for k in ("id", "bereich", "stufe", "titel", "symbol", "kosten_kurz")}
            for b in (e.get("befunde") or []) if RANG.get(b.get("stufe"), 0) >= RANG["hinweis"]
        ][:8]
        rf = zaehler(self.a.rueckfragen.liste)
        return {
            "status_text": e.get("status_text"),
            "zusammenfassung": e.get("zusammenfassung"),
            "anzahl": e.get("anzahl"),
            "letzte_analyse": self.a.status.get("letzte_analyse"),
            "naechste_analyse": self.a.naechste_analyse().isoformat(),
            "version": VERSION,
            "analyse": self.a.status,
            "bereiche": bereiche,
            "wichtigste": wichtig,
            "rueckfragen_stand": self.a.rueckfragen.stand,
            "rueckfragen_offen": rf["offen"],
            "rueckfragen_neu": rf["neu"],
        }


class BefundeSensor(Basis):
    """Alle Befunde sortiert nach Wichtigkeit; Zustand = Anzahl der Hinweise, Warnungen und Störungen."""

    _attr_state_class = SensorStateClass.MEASUREMENT
    _unrecorded_attributes = frozenset({MATCH_ALL})

    def __init__(self, a: Hausanalyse) -> None:
        super().__init__(a, "befunde", "Befunde", "mdi:format-list-checks")

    @property
    def native_value(self) -> int | None:
        befunde = self.a.ergebnis.get("befunde")
        if befunde is None:
            return None
        return sum(1 for b in befunde if RANG.get(b.get("stufe"), 0) >= RANG["hinweis"])

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"anzahl": self.a.ergebnis.get("anzahl"), "befunde": self.a.ergebnis.get("befunde") or []}


class BereichSensor(Basis):
    """Ein Bereich (z. B. Wärmepumpe): Zustand = höchste Stufe, dazu Kennzahlen, Befunde und Zusatzdaten."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = STUFEN_OPTIONEN
    _attr_translation_key = "stufe"
    _unrecorded_attributes = frozenset({MATCH_ALL})

    def __init__(self, a: Hausanalyse, key: str) -> None:
        name, symbol = NAMEN[key]
        super().__init__(a, key, name, symbol)
        self.key = key

    def _b(self) -> dict[str, Any]:
        return (self.a.ergebnis.get("bereiche") or {}).get(self.key) or {}

    @property
    def native_value(self) -> str | None:
        b = self._b()
        if not b:
            return None
        return b.get("status") if b.get("aktiv", True) else "inaktiv"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        b = self._b()
        return {k: v for k, v in b.items() if k not in ("key",)}


class KennzahlSensor(Basis):
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, a: Hausanalyse, key: str) -> None:
        name, einheit, symbol, stellen = KENNZAHLEN[key]
        super().__init__(a, f"kennzahl_{key}", name, symbol)
        self.key = key
        self.stellen = stellen
        self._attr_native_unit_of_measurement = einheit
        self._attr_suggested_display_precision = stellen

    @property
    def native_value(self) -> float | None:
        wert = (self.a.ergebnis.get("kpi") or {}).get(self.key)
        return None if wert is None else round(float(wert), max(self.stellen, 0) + 1)


class MessungSensor(Basis):
    """Geführte Heizkörper-Messung: Phase, Anleitung, Fortschritt, Ergebnisse."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = PHASEN
    _attr_translation_key = "phase"
    _unrecorded_attributes = frozenset({MATCH_ALL})

    def __init__(self, a: Hausanalyse) -> None:
        super().__init__(a, "heizkoerper_messung", "Heizkörper-Messung", "mdi:clipboard-pulse-outline")

    @property
    def native_value(self) -> str | None:
        phase = (self.a.ergebnis.get("messung") or {}).get("phase") or (self.a.zustand.get("messung") or {}).get("phase")
        return phase if phase in PHASEN else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        v = dict(self.a.ergebnis.get("messung") or {})
        v["meldung"] = self.a.letzte_meldung
        return v
