"""Licht: Brenndauer je Lampe und Tag, Lampen, die lange oder nachts brennen, Licht bei Abwesenheit oder Sonne."""

from __future__ import annotations

import datetime as dt

from .basis import Bereich, Daten, aufzaehlung, dauer_text, de, median_oder_none
from .energie import pv_jetzt_kw, pv_spitze_kw

KEY = "licht"
ZUHAUSE = {"home", "zuhause", "daheim"}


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


def analysieren(D: Daten) -> Bereich:
    B = Bereich(KEY, "Licht", "mdi:lightbulb-group-outline")
    lichter = D.liste("lichter")
    if not lichter:
        B.aktiv = False
        B.zusammenfassung = "Keine Lampen ausgewählt."
        return B

    def brenndauer(eid: str, tag: dt.date) -> float:
        s = D.tagesbeginn(tag)
        return D.dauer(eid, s, min(D.jetzt, s + dt.timedelta(days=1))) / 3600

    gestern = D.gestern()
    je_lampe_gestern = {lampe: brenndauer(lampe, gestern) for lampe in lichter}
    summe_gestern = sum(je_lampe_gestern.values())
    summen_vorher = [sum(brenndauer(lampe, D.heute - dt.timedelta(days=i)) for lampe in lichter) for i in range(2, 15)]
    ueblich = median_oder_none(summen_vorher)
    heute = sum(brenndauer(lampe, D.heute) for lampe in lichter)
    an_jetzt = [lampe for lampe in lichter if D.zustand(lampe) == "on"]

    B.kennzahl("an", "Lampen an", len(an_jetzt), "", 0, symbol="mdi:lightbulb-on-outline",
               vergleich=aufzaehlung([D.name(lampe) for lampe in an_jetzt[:4]]) + (" …" if len(an_jetzt) > 4 else "") if an_jetzt else "alle aus")
    B.kennzahl("gestern", "Lampenstunden gestern", summe_gestern, "h", 1, symbol="mdi:clock-outline",
               vergleich=f"üblich {de(ueblich, 1)} h" if ueblich is not None else None)
    B.kennzahl("heute", "Lampenstunden heute", heute, "h", 1, symbol="mdi:clock-start")
    B.kpi["lichtstunden_gestern"] = summe_gestern

    # --- Lampen, die gerade sehr lange brennen
    for lampe in an_jetzt:
        seit = D.seit(lampe)
        if seit is None:
            continue
        dauer = (D.jetzt - seit).total_seconds()
        if dauer >= 10 * 3600:
            B.neu(
                f"lang_{lampe}", "hinweis", f"{D.name(lampe)} brennt seit {dauer_text(dauer)}",
                f"{D.name(lampe)} ist seit {seit.astimezone(D.tz):%d.%m. %H:%M} Uhr an.",
                warum="Vergessen? Lampen, die über Nacht oder den ganzen Tag laufen, summieren sich.",
                tipp="Eine Automation „aus, wenn niemand im Raum“ oder ein Zeitplan hilft.",
                symbol="mdi:lightbulb-alert-outline",
            )

    # --- Gestern viel mehr Licht als sonst?
    if ueblich is not None and summe_gestern > ueblich * 1.5 and summe_gestern - ueblich >= 5:
        mehr = []
        for lampe in lichter:
            sonst = median_oder_none(brenndauer(lampe, D.heute - dt.timedelta(days=i)) for i in range(2, 15)) or 0
            if je_lampe_gestern[lampe] - sonst >= 2:
                mehr.append(f"{D.name(lampe)} {de(je_lampe_gestern[lampe], 1)} h statt {de(sonst, 1)} h")
        B.neu(
            "gestern_viel", "info", "Gestern brannte deutlich mehr Licht",
            f"Zusammen {de(summe_gestern, 1)} Lampenstunden – sonst etwa {de(ueblich, 1)}.",
            warum=("Vor allem: " + aufzaehlung(mehr[:4]) + ".") if mehr else "",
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
        B.neu(
            "nachts", "info", "Licht brannte nachts",
            "Zwischen 1 und 5 Uhr waren an: " + aufzaehlung([f"{D.name(lampe)} ({dauer_text(s)})" for lampe, s in nachts]) + ".",
            warum="Vergessen oder bewusst als Nachtlicht?",
            symbol="mdi:weather-night",
        )

    # --- Licht bei Abwesenheit
    da = anwesenheit(D)
    if an_jetzt and da == "weg":
        B.neu(
            "abwesend", "hinweis", "Licht an, obwohl niemand zu Hause ist",
            f"An: {aufzaehlung([D.name(lampe) for lampe in an_jetzt])}.",
            tipp="Ausschalten – oder eine Automation „alles aus beim Verlassen“ anlegen.",
            symbol="mdi:home-export-outline",
        )

    # --- Licht trotz kräftiger Sonne
    spitze = pv_spitze_kw(D)
    if an_jetzt and spitze and pv_jetzt_kw(D) >= max(1.0, 0.5 * spitze):
        lange = [lampe for lampe in an_jetzt if D.seit(lampe) and (D.jetzt - D.seit(lampe)).total_seconds() >= 3600]
        if lange:
            B.neu(
                "sonne", "info", "Licht an bei viel Sonne",
                f"Draußen ist es hell (PV liefert viel), trotzdem brennt seit über einer Stunde: {aufzaehlung([D.name(lampe) for lampe in lange])}.",
                symbol="mdi:white-balance-sunny",
            )

    B.zusammenfassung = (f"{len(an_jetzt)} Lampen an · " if an_jetzt else "alle Lampen aus · ") + f"gestern {de(summe_gestern, 1)} Lampenstunden"
    return B
