"""Gemeinsame Energie-Rechnungen: Gesamtverbrauch aus Netz, PV und Akku, Wärmepumpen-Strom, Haushaltsstrom."""

from __future__ import annotations

import datetime as dt
import re
from collections import Counter
from collections.abc import Iterable

from .basis import Daten, median_oder_none, zahl

# Einspeisung je Stunde, ab der wirklich Strom übrig war (darunter nur Regelschwankungen am Netzzähler)
UEBERSCHUSS_MIN = 0.1

GERAETE_ARTEN = ("kuehlschrank", "waschmaschine", "trockner", "geschirrspueler")
GERAETE_NAMEN = {
    "kuehlschrank": "Kühlschrank",
    "waschmaschine": "Waschmaschine",
    "trockner": "Trockner",
    "geschirrspueler": "Geschirrspüler",
}


def geraet_slug(key: str) -> str:
    """Kurzname eines Geräts für Dateien und Entitäten: „kuehlschrank“, „sensor.s6_nas_energie“ → „s6_nas_energie“."""
    return re.sub(r"[^a-z0-9_]+", "_", key.split(".", 1)[-1].lower()).strip("_") or "geraet"


def pv_ids(D: Daten) -> list[str]:
    return D.liste("pv_energie")


def wp_strom_ids(D: Daten) -> list[str]:
    """Stromzähler der Wärmepumpe: gemessener Zähler, sonst die ISG-Werte (Heizen + Warmwasser)."""
    if D.c("wp_strom_messung"):
        return [D.c("wp_strom_messung")]
    return [e for e in (D.c("wp_strom_heizen"), D.c("wp_strom_ww")) if e]


def wp_isg_ids(D: Daten) -> list[str]:
    return [e for e in (D.c("wp_strom_heizen"), D.c("wp_strom_ww")) if e]


def geraete_ids(D: Daten) -> dict[str, str]:
    return {art: D.c(art) for art in GERAETE_ARTEN if D.c(art)}


def gesamtverbrauch(D: Daten, start: dt.datetime, ende: dt.datetime) -> float | None:
    """Verbrauch im Haus = Netzbezug − Einspeisung + PV − Akku laden + Akku entladen."""
    bezug = D.summe(D.c("netz_bezug"), start, ende)
    if bezug is None:
        return None
    einsp = D.summe(D.c("netz_einspeisung"), start, ende) or 0.0
    pv = sum(D.summe(e, start, ende) or 0.0 for e in pv_ids(D))
    laden = D.summe(D.c("akku_laden"), start, ende) or 0.0
    entladen = D.summe(D.c("akku_entladen"), start, ende) or 0.0
    wert = bezug - einsp + pv - laden + entladen
    return max(0.0, wert)


def tag_gesamt(D: Daten, tag: dt.date) -> float | None:
    start = D.tagesbeginn(tag)
    return gesamtverbrauch(D, start, start + dt.timedelta(days=1))


def summe_ids(D: Daten, ids: list[str], start: dt.datetime, ende: dt.datetime) -> float | None:
    werte = [D.summe(e, start, ende) for e in ids]
    werte = [w for w in werte if w is not None]
    return sum(werte) if werte else None


def wp_strom(D: Daten, start: dt.datetime, ende: dt.datetime) -> float | None:
    return summe_ids(D, wp_strom_ids(D), start, ende)


def wallbox(D: Daten, start: dt.datetime, ende: dt.datetime) -> float | None:
    return D.summe(D.c("wallbox_energie"), start, ende)


def haushalt(D: Daten, start: dt.datetime, ende: dt.datetime) -> float | None:
    """Haushaltsstrom: Gesamtverbrauch ohne Wärmepumpe und Wallbox."""
    g = gesamtverbrauch(D, start, ende)
    if g is None:
        return None
    return g - (wp_strom(D, start, ende) or 0.0) - (wallbox(D, start, ende) or 0.0)


def preis(D: Daten, key: str, standard: float) -> float:
    eid = D.c(f"{key}_entitaet")
    if eid:
        w = D.wert(eid)
        if w is not None and 0 < w < 5:
            return w
    w = zahl(D.c(key))
    return w if w is not None and w > 0 else standard


def typisch_bis_jetzt(D: Daten, tage: int = 14) -> float | None:
    """Median des Verbrauchs der letzten Tage jeweils von 0 Uhr bis zur aktuellen Uhrzeit."""
    seit_mitternacht = D.jetzt - D.tagesbeginn(D.heute)
    werte = []
    for i in range(1, tage + 1):
        start = D.tagesbeginn(D.heute - dt.timedelta(days=i))
        werte.append(gesamtverbrauch(D, start, start + seit_mitternacht))
    return median_oder_none(werte)


def pv_jetzt_kw(D: Daten) -> float:
    """Aktuelle PV-Leistung in kW (Sensoren in W oder kW)."""
    summe = 0.0
    for eid in D.liste("pv_leistung"):
        w = D.wert(eid)
        if w is None:
            continue
        einheit = str(D.attr(eid, "unit_of_measurement") or "").lower()
        summe += abs(w) / 1000 if einheit == "w" or (einheit not in ("kw",) and abs(w) > 100) else abs(w)
    return summe


def pv_spitze_kw(D: Daten, tage: int = 30) -> float | None:
    """Größte PV-Erzeugung einer Stunde in den letzten Tagen (kWh in einer Stunde ≈ mittlere kW)."""
    ids = pv_ids(D)
    if not ids:
        return None
    start = D.jetzt - dt.timedelta(days=tage)
    je_stunde: dict[dt.datetime, float] = {}
    for eid in ids:
        for z in D.stundenzeilen(eid, start):
            if z.delta is not None:
                je_stunde[z.start] = je_stunde.get(z.start, 0.0) + z.delta
    return max(je_stunde.values()) if je_stunde else None


def ueberschuss_je_stunde(D: Daten, start: dt.datetime, ende: dt.datetime) -> dict[dt.datetime, float] | None:
    """Sonnenstrom, der wirklich übrig war: die Einspeisung je Stunde in kWh (Stunden unter 0,1 kWh fehlen).

    Was Akku, Wärmepumpe, Auto und Haus aufnehmen, ist nicht übrig – ein Gerät, das stattdessen mittags läuft, nimmt
    ihnen den Strom nur weg, und der Akku hat abends entsprechend weniger. Verschenkt ist nur, was ins Netz geht; im Winter
    ist das praktisch nichts. None ohne Einspeisezähler (oder ohne seine Werte): Dann lässt sich nicht prüfen, ob etwas
    übrig war.
    """
    zeilen = D.stundenzeilen(D.c("netz_einspeisung"), start, ende)
    if not zeilen:
        return None
    return {z.start: z.delta for z in zeilen if z.delta is not None and z.delta >= UEBERSCHUSS_MIN}


def stunden_des_tages(D: Daten, tag: dt.date) -> list[dt.datetime]:
    """Beginn jeder Stunde eines Tages – in UTC gezählt, damit bei der Zeitumstellung keine fehlt oder doppelt ist."""
    beginn = D.tagesbeginn(tag).astimezone(dt.UTC)
    ende = D.tagesbeginn(tag + dt.timedelta(days=1)).astimezone(dt.UTC)
    return [beginn + dt.timedelta(hours=i) for i in range(int((ende - beginn).total_seconds() // 3600))]


def bestes_fenster(ueberschuss: dict[dt.datetime, float], stunden: list[dt.datetime], laenge: int) -> tuple[float, list[dt.datetime]]:
    """Die ``laenge`` aufeinanderfolgenden Stunden mit dem meisten Überschuss: (kWh, Stunden). (0, []) ohne Überschuss."""
    beste: tuple[float, list[dt.datetime]] = (0.0, [])
    for i in range(max(0, len(stunden) - laenge) + 1):
        fenster = stunden[i:i + laenge]
        summe = sum(ueberschuss.get(h, 0.0) for h in fenster)
        if summe > beste[0] + 1e-9:
            beste = (summe, fenster)
    return beste


def ueberschuss_zeiten(D: Daten, ueberschuss: dict[dt.datetime, float], tage: Iterable[dt.date], mindestens: float = 0.5) -> tuple[int, int] | None:
    """Von wann bis wann (volle Stunden, Ortszeit) an diesen Tagen meist Strom übrig war – an mindestens der Hälfte."""
    tage = list(tage)
    zaehler: Counter[int] = Counter()
    for tag in tage:
        for h in stunden_des_tages(D, tag):
            if ueberschuss.get(h, 0.0) >= mindestens:
                zaehler[h.astimezone(D.tz).hour] += 1
    oft = sorted(stunde for stunde, n in zaehler.items() if n * 2 >= len(tage))
    return (oft[0], oft[-1] + 1) if oft else None


def stunden_leistung(D: Daten, eid: str | None, start: dt.datetime, ende: dt.datetime) -> dict[dt.datetime, float]:
    """Mittlere Leistung je Stunde in W (die Statistik wird beim Abruf schon in W umgerechnet)."""
    if not eid:
        return {}
    return {z.start: z.mittel for z in D.stundenzeilen(eid, start, ende) if z.mittel is not None}


def ladestunden(D: Daten, start: dt.datetime, ende: dt.datetime) -> set[dt.datetime] | None:
    """Stunden, in denen die Wallbox geladen hat (aus ihrer Leistung). None, wenn es dafür keine Daten gibt."""
    leistung = stunden_leistung(D, D.c("wallbox_leistung"), start, ende)
    if not leistung:
        return None
    return {t for t, w in leistung.items() if w > 150}


def ladetage(D: Daten, tage: list[dt.date]) -> set[dt.date]:
    """Tage, an denen das Auto geladen wurde.

    Die Ladezähler (Wallbox-Cloud, evcc) buchen einen Ladevorgang oft erst an seinem Ende auf einmal – über Mitternacht
    landet er dann am Folgetag. Deshalb zählt die Ladeleistung; ohne sie der Zähler an diesem oder dem nächsten Tag.
    """
    if not D.c("wallbox_energie") and not D.c("wallbox_leistung"):
        return set()
    ergebnis: set[dt.date] = set()
    for tag in tage:
        s, e = D.tagesbeginn(tag), D.tagesbeginn(tag + dt.timedelta(days=1))
        stunden = ladestunden(D, s, e)
        if stunden is not None and len(D.stundenzeilen(D.c("wallbox_leistung"), s, e)) >= 12:
            if stunden:
                ergebnis.add(tag)
            continue
        heute = wallbox(D, s, e) or 0.0
        morgen = wallbox(D, e, D.tagesbeginn(tag + dt.timedelta(days=2))) or 0.0
        if heute > 0.5 or morgen > 0.5:
            ergebnis.add(tag)
    return ergebnis
