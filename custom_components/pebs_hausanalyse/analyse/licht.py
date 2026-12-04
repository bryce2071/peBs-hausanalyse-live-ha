"""Licht: Brenndauer und Kosten je Lampe, Lampen, die lange oder nachts brennen, Licht bei Abwesenheit oder Sonne.

Die Kosten rechnen mit der Leistung jeder Lampe, wenn sie brennt: eingetragen (Einstellung „Leistung einzelner
Lampen“), gemessen (Leistungs- oder Energiesensor am selben Gerät, z. B. von Powercalc) oder geschätzt (Einstellung
„Leistung je Lampe ohne Messung“).
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any

from .basis import Bereich, Daten, aufzaehlung, dauer_text, de, median_oder_none, mittel, zahl
from .energie import pv_jetzt_kw, pv_spitze_kw
from .kosten import KEINE, ct, euro, kurz, speist_ein, strompreis, verguetung

KEY = "licht"
ZUHAUSE = {"home", "zuhause", "daheim"}
STANDARD_WATT = 8.0
MESS_TAGE = 14


def anwesenheit(D: Daten) -> str:
    """„da“, „weg“ oder „unbekannt“ (wenn eine Person keinen Zustand hat)."""
    personen = D.liste("personen_entitaeten")
    if not personen:
        return "unbekannt"
    zustaende = [(D.zustand(p) or "").lower() for p in personen]
    if any(z in ZUHAUSE for z in zustaende):
        return "da"
    if any(z in ("unknown", "unavailable", "") for z in zustaende):
        return "unbekannt"
    return "weg"


def _watt(w: float) -> str:
    return f"{de(w, 0 if abs(w - round(w)) < 0.05 or w >= 20 else 1)} W"


def eingetragen(D: Daten) -> dict[str, float]:
    """Leistung einzelner Lampen aus der Einstellung: je Zeile „Name = Watt“ (Name oder Entität, klein geschrieben)."""
    ergebnis: dict[str, float] = {}
    for zeile in str(D.c("lampen_watt", "") or "").splitlines():
        m = re.match(r"^\s*(.+?)\s*[=:]\s*(\d+(?:[.,]\d+)?)\s*(?:w|watt)?\s*$", zeile, re.IGNORECASE)
        w = zahl(m.group(2)) if m else None
        if m and w is not None and w > 0:
            ergebnis[m.group(1).strip().lower()] = w
    return ergebnis


def gemessen(D: Daten, lampe: str) -> tuple[float | None, str]:
    """Leistung der Lampe beim Brennen aus dem Sensor am selben Gerät: (Watt, Hinweis bei unplausibler Messung).

    Jede Stunde, in der die Lampe mindestens halb an war, ergibt einen Wert (der Standby der übrigen Zeit wird
    abgezogen); es gilt der Median. Zeigt der Sensor beim Brennen kaum mehr als ausgeschaltet, stimmt die Messung nicht.
    """
    sensoren = D.lampen.get(lampe) or {}
    if not sensoren:
        return None, ""
    start = D.tagesbeginn(D.heute - dt.timedelta(days=MESS_TAGE))
    zeilen: list[tuple[dt.datetime, float]] = []
    if sensoren.get("leistung"):
        zeilen = [(z.start, z.mittel) for z in D.stundenzeilen(sensoren["leistung"], start, D.jetzt) if z.mittel is not None]
    if not zeilen and sensoren.get("energie"):
        zeilen = [(z.start, z.delta * 1000) for z in D.stundenzeilen(sensoren["energie"], start, D.jetzt) if z.delta is not None]
    intervalle = D.einschaltungen(lampe, start, D.jetzt)
    an: list[tuple[float, float]] = []
    aus: list[float] = []
    i = 0
    for beginn, watt in zeilen:
        ende = beginn + dt.timedelta(hours=1)
        while i < len(intervalle) and intervalle[i][1] <= beginn:
            i += 1
        sekunden = 0.0
        j = i
        while j < len(intervalle) and intervalle[j][0] < ende:
            sekunden += max(0.0, (min(ende, intervalle[j][1]) - max(beginn, intervalle[j][0])).total_seconds())
            j += 1
        anteil = sekunden / 3600
        if anteil <= 0.02:
            aus.append(watt)
        elif anteil >= 0.5:
            an.append((watt, anteil))
    standby = median_oder_none(aus) or 0.0
    watt_an = median_oder_none((w - standby * (1 - f)) / f for w, f in an) if len(an) >= 2 else None
    if watt_an is None and D.zustand(lampe) == "on" and sensoren.get("leistung"):
        watt_an = D.wert(sensoren["leistung"])
        if watt_an is not None and str(D.attr(sensoren["leistung"], "unit_of_measurement") or "").lower() == "kw":
            watt_an *= 1000
    if watt_an is None:
        return None, ""
    if watt_an < 1.0 or watt_an < standby + 0.5:
        return None, f"Messung zeigt beim Brennen nur {_watt(watt_an)}"
    return watt_an, ""


def leistungen(D: Daten) -> dict[str, dict[str, Any]]:
    """Je Lampe die Leistung beim Brennen: {"watt", "herkunft" (eingetragen/gemessen/geschätzt), "hinweis"}."""
    standard = zahl(D.c("lampe_watt")) or STANDARD_WATT
    liste = eingetragen(D)
    ergebnis: dict[str, dict[str, Any]] = {}
    for lampe in D.liste("lichter"):
        w = liste.get(lampe.lower()) or liste.get(D.name(lampe).lower())
        if w:
            ergebnis[lampe] = {"watt": w, "herkunft": "eingetragen", "hinweis": ""}
            continue
        w, hinweis = gemessen(D, lampe)
        if w is not None:
            ergebnis[lampe] = {"watt": w, "herkunft": "gemessen", "hinweis": ""}
        else:
            ergebnis[lampe] = {"watt": standard, "herkunft": "geschätzt", "hinweis": hinweis}
    return ergebnis


def analysieren(D: Daten) -> Bereich:
    B = Bereich(KEY, "Licht", "mdi:lightbulb-group-outline")
    lichter = D.liste("lichter")
    if not lichter:
        B.aktiv = False
        B.zusammenfassung = "Keine Lampen ausgewählt."
        return B
    p = strompreis(D)
    leistung = leistungen(D)
    standard = zahl(D.c("lampe_watt")) or STANDARD_WATT

    def kosten(lampe: str, stunden: float, preis: float | None = None) -> float:
        return leistung[lampe]["watt"] * stunden / 1000 * (p if preis is None else preis)

    def grundlage(lampen: list[str], preis: float | None = None) -> str:
        """Rechengrundlage in Klammern: Strompreis und welche Lampen geschätzt sind."""
        teile = [ct(p if preis is None else preis)]
        geschaetzt = [D.name(lampe) for lampe in lampen if leistung[lampe]["herkunft"] == "geschätzt"]
        if geschaetzt:
            teile.append(f"{aufzaehlung(geschaetzt)} mit {'je ' if len(geschaetzt) > 1 else ''}{_watt(standard)} geschätzt")
        return " (" + "; ".join(teile) + ")"

    def brenndauer(eid: str, tag: dt.date) -> float:
        s = D.tagesbeginn(tag)
        return D.dauer(eid, s, min(D.jetzt, s + dt.timedelta(days=1))) / 3600

    gestern = D.gestern()
    vortage = [D.heute - dt.timedelta(days=i) for i in range(2, 15)]
    je_lampe_gestern = {lampe: brenndauer(lampe, gestern) for lampe in lichter}
    je_lampe_vorher = {lampe: [brenndauer(lampe, t) for t in vortage] for lampe in lichter}
    summe_gestern = sum(je_lampe_gestern.values())
    ueblich = median_oder_none(sum(je_lampe_vorher[lampe][j] for lampe in lichter) for j in range(len(vortage)))
    kosten_gestern = sum(kosten(lampe, h) for lampe, h in je_lampe_gestern.items())
    kosten_vorher = [sum(kosten(lampe, je_lampe_vorher[lampe][j]) for lampe in lichter) for j in range(len(vortage))]
    kosten_ueblich = median_oder_none(kosten_vorher)
    kosten_tag = mittel([kosten_gestern, *kosten_vorher]) or 0.0
    je_lampe_heute = {lampe: brenndauer(lampe, D.heute) for lampe in lichter}
    heute = sum(je_lampe_heute.values())
    kosten_heute = sum(kosten(lampe, h) for lampe, h in je_lampe_heute.items())
    an_jetzt = [lampe for lampe in lichter if D.zustand(lampe) == "on"]
    benutzt = [lampe for lampe in lichter if je_lampe_gestern[lampe] + sum(je_lampe_vorher[lampe]) + je_lampe_heute[lampe] >= 1]

    B.kennzahl("an", "Lampen an", len(an_jetzt), "", 0, symbol="mdi:lightbulb-on-outline",
               vergleich=aufzaehlung([D.name(lampe) for lampe in an_jetzt[:4]]) + (" …" if len(an_jetzt) > 4 else "") if an_jetzt else "alle aus")
    B.kennzahl("gestern", "Lampenstunden gestern", summe_gestern, "h", 1, symbol="mdi:clock-outline",
               vergleich=f"üblich {de(ueblich, 1)} h" if ueblich is not None else None)
    B.kennzahl("heute", "Lampenstunden heute", heute, "h", 1, symbol="mdi:clock-start",
               vergleich=f"bisher {euro(kosten_heute)}")
    B.kennzahl("kosten_gestern", "Lichtkosten gestern", kosten_gestern, "€", 2, text=euro(kosten_gestern), symbol="mdi:currency-eur",
               vergleich=(f"üblich {euro(kosten_ueblich)} · " if kosten_ueblich is not None else "")
               + f"Ø der letzten 14 Tage aufs Jahr ≈ {euro(kosten_tag * 365)}")
    B.kpi["lichtstunden_gestern"] = summe_gestern
    B.kpi["lichtkosten_gestern"] = kosten_gestern
    B.extra["lampen"] = {lampe: {"name": D.name(lampe), "watt": round(w["watt"], 2), "herkunft": w["herkunft"],
                                 "hinweis": w["hinweis"]} for lampe, w in leistung.items()}

    # --- Lampen, die gerade sehr lange brennen
    for lampe in an_jetzt:
        seit = D.seit(lampe)
        if seit is None:
            continue
        dauer = (D.jetzt - seit).total_seconds()
        if dauer >= 10 * 3600:
            bisher = kosten(lampe, dauer / 3600)
            B.neu(
                f"lang_{lampe}", "hinweis", f"{D.name(lampe)} brennt seit {dauer_text(dauer)}",
                f"{D.name(lampe)} ist seit {seit.astimezone(D.tz):%d.%m. %H:%M} Uhr an.",
                kosten=f"bisher {euro(bisher)}; ständig an wären es {euro(kosten(lampe, 8760))} im Jahr "
                f"({_watt(leistung[lampe]['watt'])} {leistung[lampe]['herkunft']}, {ct(p)}).",
                kosten_kurz=kurz(bisher),
                warum="Vergessen? Lampen, die über Nacht oder den ganzen Tag laufen, summieren sich.",
                tipp="Eine Automation „aus, wenn niemand im Raum“ oder ein Zeitplan hilft.",
                werte={"kosten_eur": round(bisher, 4), "watt": round(leistung[lampe]["watt"], 2)},
                symbol="mdi:lightbulb-alert-outline",
            )

    # --- Gestern viel mehr Licht als sonst?
    if ueblich is not None and summe_gestern > ueblich * 1.5 and summe_gestern - ueblich >= 5:
        mehr = []
        for lampe in lichter:
            sonst = median_oder_none(je_lampe_vorher[lampe]) or 0.0
            diff_h = je_lampe_gestern[lampe] - sonst
            if diff_h >= 2:
                mehr.append((kosten(lampe, diff_h), f"{D.name(lampe)} {de(je_lampe_gestern[lampe], 1)} h statt {de(sonst, 1)} h "
                                                    f"({euro(kosten(lampe, diff_h), vorzeichen=True)})"))
        mehr.sort(key=lambda x: -x[0])
        diff_k = kosten_gestern - (kosten_ueblich or 0.0)
        B.neu(
            "gestern_viel", "info", "Gestern brannte deutlich mehr Licht",
            f"Zusammen {de(summe_gestern, 1)} Lampenstunden – sonst etwa {de(ueblich, 1)}.",
            kosten=f"gestern {euro(kosten_gestern)}, sonst etwa {euro(kosten_ueblich)} – also {euro(abs(diff_k))} "
            f"{'mehr' if diff_k >= 0 else 'weniger'}; jeden Tag so wären es {euro(abs(diff_k) * 365)} "
            f"{'mehr' if diff_k >= 0 else 'weniger'} im Jahr" + grundlage([lampe for lampe in lichter if je_lampe_gestern[lampe] > 0]) + ".",
            kosten_kurz=kurz(diff_k, vorzeichen=True),
            warum=("Vor allem: " + aufzaehlung([t for _, t in mehr[:4]]) + ".") if mehr else "",
            werte={"kosten_gestern_eur": round(kosten_gestern, 4), "kosten_ueblich_eur": round(kosten_ueblich or 0.0, 4)},
            symbol="mdi:lightbulb-group",
        )

    # --- Nachts an (1–5 Uhr)
    nacht_s = D.tagesbeginn(D.heute) + dt.timedelta(hours=1)
    if D.jetzt < nacht_s + dt.timedelta(hours=4):
        nacht_s -= dt.timedelta(days=1)
    nacht_e = nacht_s + dt.timedelta(hours=4)
    nachts = [(lampe, D.dauer(lampe, nacht_s, nacht_e)) for lampe in lichter]
    nachts = [(lampe, s) for lampe, s in nachts if s >= 3600]
    if nachts:
        k = sum(kosten(lampe, s / 3600) for lampe, s in nachts)
        B.neu(
            "nachts", "info", "Licht brannte nachts",
            "Zwischen 1 und 5 Uhr waren an: "
            + aufzaehlung([f"{D.name(lampe)} ({dauer_text(s)}, {euro(kosten(lampe, s / 3600))})" for lampe, s in nachts]) + ".",
            kosten=f"diese Nacht {euro(k)} – jede Nacht so wären es {euro(k * 365)} im Jahr"
            + grundlage([lampe for lampe, _ in nachts]) + ".",
            kosten_kurz=kurz(k),
            warum="Vergessen oder bewusst als Nachtlicht?",
            werte={"kosten_eur": round(k, 4)},
            symbol="mdi:weather-night",
        )

    # --- Licht bei Abwesenheit
    da = anwesenheit(D)
    if an_jetzt and da == "weg":
        watt = sum(leistung[lampe]["watt"] for lampe in an_jetzt)
        je_h = watt / 1000 * p
        B.neu(
            "abwesend", "hinweis", "Licht an, obwohl niemand zu Hause ist",
            f"An: {aufzaehlung([D.name(lampe) for lampe in an_jetzt])}.",
            kosten=f"zusammen etwa {_watt(watt)} – jede Stunde {euro(je_h)}, ein ganzer Tag {euro(je_h * 24)}" + grundlage(an_jetzt) + ".",
            kosten_kurz=kurz(je_h, "h"),
            tipp="Ausschalten – oder eine Automation „alles aus beim Verlassen“ anlegen.",
            werte={"watt": round(watt, 1), "kosten_je_stunde_eur": round(je_h, 4)},
            symbol="mdi:home-export-outline",
        )

    # --- Licht trotz kräftiger Sonne
    spitze = pv_spitze_kw(D)
    if an_jetzt and spitze and pv_jetzt_kw(D) >= max(1.0, 0.5 * spitze):
        lange = [lampe for lampe in an_jetzt if D.seit(lampe) and (D.jetzt - D.seit(lampe)).total_seconds() >= 3600]
        if lange:
            einspeisen = speist_ein(D)
            preis_jetzt = verguetung(D) if einspeisen else p
            bisher = sum(kosten(lampe, (D.jetzt - D.seit(lampe)).total_seconds() / 3600, preis_jetzt) for lampe in lange)  # type: ignore[operator]
            je_h = sum(leistung[lampe]["watt"] for lampe in lange) / 1000 * preis_jetzt
            B.neu(
                "sonne", "info", "Licht an bei viel Sonne",
                f"Draußen ist es hell (PV liefert viel), trotzdem brennt seit über einer Stunde: {aufzaehlung([D.name(lampe) for lampe in lange])}.",
                kosten=f"seit dem Einschalten {euro(bisher)}, jede weitere Stunde {euro(je_h)}"
                + (" – weil gerade Strom ins Netz geht, zählt nur die entgangene Einspeisevergütung" if einspeisen else "")
                + grundlage(lange, preis_jetzt) + ".",
                kosten_kurz=kurz(bisher),
                werte={"kosten_eur": round(bisher, 4)},
                symbol="mdi:white-balance-sunny",
            )

    # --- Lampen ohne brauchbare Leistungsmessung (nur, wenn sie zuletzt auch gebrannt haben)
    ohne = [lampe for lampe in benutzt if leistung[lampe]["herkunft"] == "geschätzt"]
    if ohne:
        unplausibel = [f"{D.name(lampe)}: {leistung[lampe]['hinweis']}" for lampe in ohne if leistung[lampe]["hinweis"]]
        B.neu(
            "ohne_messung", "info", "Lichtkosten teils geschätzt",
            f"Für {aufzaehlung([D.name(lampe) for lampe in ohne])} rechnet die Analyse mit {_watt(standard)}, weil es keine "
            "brauchbare Leistungsmessung gibt.",
            kosten=f"{KEINE} – betrifft nur die Genauigkeit der Lichtkosten.",
            warum=("Unplausibel: " + "; ".join(unplausibel) + " – vermutlich ist die Lampe in Powercalc falsch hinterlegt "
                   "oder der Sensor gehört zu einem anderen Licht.") if unplausibel else
            "Für diese Lampen gibt es am selben Gerät keinen Leistungs- oder Energiesensor.",
            tipp="Genauer wird es mit Powercalc für diese Lampen – oder die Watt unter Konfigurieren → Haushaltsgeräte und Licht → "
            "„Leistung einzelner Lampen“ eintragen, z. B. „LED-Leiste TV = 14“.",
            symbol="mdi:lightbulb-question-outline",
        )

    B.zusammenfassung = ((f"{len(an_jetzt)} Lampen an · " if an_jetzt else "alle Lampen aus · ")
                         + f"gestern {de(summe_gestern, 1)} Lampenstunden ({euro(kosten_gestern)})")
    return B
