"""Kosten: Strompreis, Einspeisevergütung, Beträge als Text – für die Kosten-Angabe bei jedem Befund.

Gerechnet wird mit dem Strompreis für Netzbezug. Wo Sonnenstrom im Spiel ist, zählt nur die entgangene
Einspeisevergütung; das steht dann beim Befund dabei. Beträge unter 1 € erscheinen in Cent.
"""

from __future__ import annotations

import datetime as dt

from .basis import Daten, de, median_oder_none
from .energie import preis

# Für Befunde ohne Geldwert (Sensor offline, Messfehler …) – so steht bei jedem Befund etwas zu den Kosten
KEINE = "keine direkten"
NUR_AUSWERTUNG = "keine – betrifft nur die Auswertung, abgerechnet wird am Zähler des Netzbetreibers"


def strompreis(D: Daten) -> float:
    """€ je kWh aus dem Netz."""
    return preis(D, "strompreis", 0.35)


def verguetung(D: Daten) -> float:
    """€ je eingespeister kWh."""
    return preis(D, "einspeiseverguetung", 0.08)


def _zahl(wert: float, stellen: int = 2) -> str:
    """Bis zu ``stellen`` Nachkommastellen, ohne Nullen am Ende: 37,25 · 35 · 8,2."""
    text = de(wert, stellen)
    if "," in text:
        text = text.rstrip("0").rstrip(",")
    return text


def ct(preis_eur: float) -> str:
    """Preis je kWh: „37,25 ct/kWh“."""
    return f"{_zahl(preis_eur * 100)} ct/kWh"


def euro(betrag: float | None, vorzeichen: bool = False, genau: bool = False) -> str:
    """Betrag lesbar: unter 1 € in Cent („0,4 ct“, „19 ct“), bis 10 € mit Cent („4,06 €“), darüber ganze Euro („28 €“,
    „1.234 €“) – Schätzungen sollen nicht genauer wirken, als sie sind. ``genau`` (gemessene Beträge): Cent bis 1.000 €."""
    if betrag is None:
        return "–"
    b = abs(betrag)
    zeichen = ("+" if betrag > 0 else "−" if betrag < 0 else "") if vorzeichen else ("−" if betrag < 0 else "")
    if b < 1e-6:
        return "0 €"
    if b * 100 < 0.05:
        return "unter 0,1 ct"
    if b < 0.995:
        cent = b * 100
        return f"{zeichen}{_zahl(cent, 1) if cent < 9.95 else de(cent, 0)} ct"
    if b < (999.995 if genau else 9.995):
        return f"{zeichen}{de(b, 2)} €"
    return f"{zeichen}{de(b, 0)} €"


def kurz(betrag: float | None, zeitraum: str = "", vorzeichen: bool = False, ca: bool = True) -> str:
    """Betrag für die Titelzeile: „≈ 29 €/Jahr“, „+8 ct“."""
    if betrag is None:
        return ""
    text = euro(betrag, vorzeichen) + (f"/{zeitraum}" if zeitraum else "")
    return f"≈ {text}" if ca and not vorzeichen else text


def speist_ein(D: Daten) -> bool | None:
    """Geht gerade Strom ins Netz? (Netzleistung negativ; None ohne Messwert)"""
    w = D.wert(D.c("netz_leistung"))
    if w is None:
        return None
    einheit = str(D.attr(D.c("netz_leistung"), "unit_of_measurement") or "").lower()
    kw = w if einheit == "kw" or (einheit != "w" and abs(w) < 100) else w / 1000
    return kw < -0.05


def netzkosten(D: Daten, start: dt.datetime, ende: dt.datetime, abdeckung: float = 0.75) -> float | None:
    """Was der Zeitraum am Netzzähler gekostet hat: Bezug × Strompreis − Einspeisung × Vergütung."""
    bezug = D.summe(D.c("netz_bezug"), start, ende, abdeckung=abdeckung)
    if bezug is None:
        return None
    einsp = D.summe(D.c("netz_einspeisung"), start, ende, abdeckung=abdeckung) or 0.0
    return bezug * strompreis(D) - einsp * verguetung(D)


def tag_netzkosten(D: Daten, tag: dt.date) -> float | None:
    s = D.tagesbeginn(tag)
    return netzkosten(D, s, s + dt.timedelta(days=1))


def typische_netzkosten_bis_jetzt(D: Daten, tage: int = 14) -> float | None:
    """Median der Netzkosten der letzten Tage jeweils von 0 Uhr bis zur aktuellen Uhrzeit."""
    seit_mitternacht = D.jetzt - D.tagesbeginn(D.heute)
    werte = []
    for i in range(1, tage + 1):
        s = D.tagesbeginn(D.heute - dt.timedelta(days=i))
        werte.append(netzkosten(D, s, s + seit_mitternacht, abdeckung=0.5))
    return median_oder_none(werte)


def strom_wert(D: Daten, start: dt.datetime, ende: dt.datetime) -> float:
    """Was eine kWh Sonnenstrom im Zeitraum wert war: selbst genutzt spart sie den Strompreis, eingespeist bringt sie
    die Vergütung (gemischt nach dem Anteil der Einspeisung an der Erzeugung)."""
    p, e = strompreis(D), verguetung(D)
    pv = sum(D.summe(eid, start, ende, abdeckung=0.3) or 0.0 for eid in D.liste("pv_energie"))
    einsp = D.summe(D.c("netz_einspeisung"), start, ende, abdeckung=0.3)
    if pv <= 0.1 or einsp is None:
        return p
    anteil = max(0.0, min(1.0, einsp / pv))
    return anteil * e + (1 - anteil) * p
