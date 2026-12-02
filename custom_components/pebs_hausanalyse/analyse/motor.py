"""Führt alle Analysen aus und fasst sie zusammen: Gesamtstatus, Befunde nach Wichtigkeit, Kennzahlen."""

from __future__ import annotations

import datetime as dt
import traceback
from typing import Any

from . import (
    fenster,
    geraete,
    licht,
    messung,
    messwerte,
    mobilitaet,
    pv,
    raeume,
    strom,
    waermepumpe,
)
from .basis import RANG, STUFE_TEXT, Bereich, Daten, hoechste

MODULE = (waermepumpe, raeume, strom, pv, mobilitaet, geraete, licht, fenster, messwerte)
NAMEN = {
    waermepumpe.KEY: ("Wärmepumpe", "mdi:heat-pump"),
    raeume.KEY: ("Räume & Heizkörper", "mdi:radiator"),
    strom.KEY: ("Strom & Verbrauch", "mdi:home-lightning-bolt"),
    pv.KEY: ("PV & Akku", "mdi:solar-power-variant"),
    mobilitaet.KEY: ("Wallbox & E-Auto", "mdi:car-electric"),
    geraete.KEY: ("Haushaltsgeräte", "mdi:washing-machine"),
    licht.KEY: ("Licht", "mdi:lightbulb-group-outline"),
    fenster.KEY: ("Fenster & Lüften", "mdi:window-open-variant"),
    messwerte.KEY: ("Messwerte & Sensoren", "mdi:database-check-outline"),
    messung.KEY: ("Heizkörper-Messung", "mdi:clipboard-pulse-outline"),
}
BEREICHE = tuple(m.KEY for m in MODULE) + (messung.KEY,)


def _ausgeblendet(D: Daten, befund_id: str) -> bool:
    bis = (D.meta.get("ausgeblendet") or {}).get(befund_id)
    if not bis:
        return False
    try:
        return dt.datetime.fromisoformat(bis) > D.jetzt
    except ValueError:
        return False


def analysieren(D: Daten) -> dict[str, Any]:
    ergebnisse: list[Bereich] = []
    for modul in MODULE:
        try:
            ergebnisse.append(modul.analysieren(D))
        except Exception as err:  # noqa: BLE001 – ein Modul darf die anderen nicht mitreißen
            name, symbol = NAMEN[modul.KEY]
            b = Bereich(modul.KEY, name, symbol)
            b.neu("fehler", "info", "Analyse fehlgeschlagen", f"{type(err).__name__}: {err}",
                  werte={"verlauf": traceback.format_exc(limit=4)[-1500:]}, symbol="mdi:bug-outline")
            ergebnisse.append(b)
    try:
        ergebnisse.append(messung.bereich(D))
    except Exception as err:  # noqa: BLE001
        b = Bereich(messung.KEY, *NAMEN[messung.KEY])
        b.neu("fehler", "info", "Anzeige der Messung fehlgeschlagen", f"{type(err).__name__}: {err}", symbol="mdi:bug-outline")
        ergebnisse.append(b)

    for b in ergebnisse:
        b.befunde = [x for x in b.befunde if not _ausgeblendet(D, x.id)]

    befunde = sorted(
        (x for b in ergebnisse for x in b.befunde),
        key=lambda x: (-RANG.get(x.stufe, 0), BEREICHE.index(x.bereich) if x.bereich in BEREICHE else 99, x.titel),
    )
    status = hoechste((x.stufe for x in befunde if x.stufe != "info"), "ok")
    anzahl = {s: sum(1 for x in befunde if x.stufe == s) for s in ("alarm", "warnung", "hinweis", "info")}
    wichtig = [x for x in befunde if RANG[x.stufe] >= RANG["hinweis"]]
    if status == "ok":
        text = "Alles in Ordnung" + (f" – {anzahl['info']} Infos" if anzahl["info"] else "") + "."
    else:
        teile = []
        for s, wort in (("alarm", "Störung"), ("warnung", "Warnung"), ("hinweis", "Verbesserung")):
            n = anzahl[s]
            if n:
                teile.append(f"{n} {wort}{'en' if n > 1 and s != 'alarm' else ''}" if s != "alarm" else f"{n} Störung{'en' if n > 1 else ''}")
        text = ", ".join(teile) + ": " + "; ".join(x.titel for x in wichtig[:3]) + ("…" if len(wichtig) > 3 else "")
    kpi: dict[str, float | None] = {}
    for b in ergebnisse:
        kpi.update(b.kpi)
    messung_bereich = next((b for b in ergebnisse if b.key == messung.KEY), None)
    return {
        "zeit": D.jetzt.isoformat(),
        "status": status,
        "status_text": STUFE_TEXT[status],
        "zusammenfassung": text,
        "anzahl": anzahl,
        "bereiche": {b.key: b.als_dict() for b in ergebnisse},
        "befunde": [x.als_dict() for x in befunde[:60]],
        "kpi": kpi,
        "messung": (messung_bereich.extra.get("ansicht") if messung_bereich else None) or {},
    }
