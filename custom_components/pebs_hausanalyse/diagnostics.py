"""Diagnose-Download: Einstellungen, Status, letztes Ergebnis und Zustand der Messung."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .koordinator import Hausanalyse


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, Any]:
    a: Hausanalyse = entry.runtime_data
    daten = a.daten or {}
    return {
        "optionen": dict(entry.options),
        "status": a.status,
        "ergebnis": a.ergebnis,
        "messung": a.zustand.get("messung"),
        "ausgeblendet": a.zustand.get("ausgeblendet"),
        "antworten": a.zustand.get("antworten"),
        "befund_verlauf": {"gespeichert": len(a.befund_verlauf.get("eintraege") or []),
                           "letzte": (a.befund_verlauf.get("eintraege") or [])[-30:]},
        # Rückfragen an Claude: nur Stand und Zahl, keine Fragen und Antworten
        "rueckfragen": {"anzahl": len(a.rueckfragen.liste), "stand": a.rueckfragen.stand,
                        "status": {s: sum(1 for x in a.rueckfragen.liste if x.get("status") == s)
                                   for s in ("geplant", "faellig", "laeuft", "beantwortet", "abgebrochen", "fehler")},
                        "sofort": a.rueckfragen.sofort},
        "daten": {
            "statistiken_stunde": {k: len(v) for k, v in (daten.get("stunden") or {}).items()},
            "statistiken_tag": {k: len(v) for k, v in (daten.get("tage") or {}).items()},
            "statistiken_5min": {k: len(v) for k, v in (daten.get("fuenf") or {}).items()},
            "verlauf": {k: len(v) for k, v in (daten.get("verlauf") or {}).items()},
            "bereiche": daten.get("bereiche"),
            "etagen": daten.get("etagen"),
            "geschwister": daten.get("geschwister"),
            "lampen": daten.get("lampen"),
            "spruenge": daten.get("spruenge"),
            "vorhersage_tage": len(daten.get("vorhersage") or []),
        },
    }
