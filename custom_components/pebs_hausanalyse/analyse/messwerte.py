"""Messwerte und Sensoren: Was fehlt, was ist nicht erreichbar, wo springen Zähler, wer ist unbekannt?"""

from __future__ import annotations

from .basis import Bereich, Daten, aufzaehlung
from .energie import pv_jetzt_kw
from .kosten import KEINE

KEY = "messwerte"

# Einstellungen, die auf Entitäten zeigen (ohne Listen von Lampen/Fenstern – die prüfen ihre eigenen Bereiche)
ENTITAETEN = (
    "netz_bezug", "netz_einspeisung", "akku_laden", "akku_entladen", "akku_soc", "pv_prognose_heute",
    "wp_waerme_heizen", "wp_waerme_ww", "wp_strom_heizen", "wp_strom_ww", "wp_strom_messung", "aussentemp",
    "hk_vorlauf_ist", "hk_vorlauf_soll", "wp_vorlauf", "wp_ruecklauf", "verdichter", "wallbox_energie",
    "kuehlschrank", "waschmaschine", "trockner", "geschirrspueler",
)
NACHTS_NORMAL = ("pv_energie", "wechselrichter_fehler")


def analysieren(D: Daten) -> Bereich:
    B = Bereich(KEY, "Messwerte & Sensoren", "mdi:database-check-outline")
    fehlend = []
    for key in ENTITAETEN:
        eid = D.c(key)
        if eid and not D.verfuegbar(eid):
            fehlend.append(D.name(eid))
    for key in ("thermostate", "raumfuehler"):
        for eid in D.liste(key):
            if not D.verfuegbar(eid):
                fehlend.append(D.name(eid))
    if pv_jetzt_kw(D) > 0.05:
        for key in NACHTS_NORMAL:
            for eid in D.liste(key):
                if not D.verfuegbar(eid):
                    fehlend.append(D.name(eid))
    if fehlend:
        B.neu(
            "nicht_verfuegbar", "hinweis", f"{len(fehlend)} Messwert{'e' if len(fehlend) > 1 else ''} gerade nicht verfügbar",
            aufzaehlung(sorted(set(fehlend))) + ".",
            kosten=f"{KEINE} – betrifft nur die Genauigkeit der Analyse (auch der Kosten).",
            warum="Fehlende Werte machen einzelne Auswertungen ungenau; die Analyse lässt sie dann aus.",
            tipp="Gerät/Integration prüfen (Einstellungen → Geräte & Dienste).",
            symbol="mdi:lan-disconnect",
        )
    personen = D.liste("personen_entitaeten")
    unbekannt = [D.name(p) for p in personen if (D.zustand(p) or "unknown").lower() in ("unknown", "unavailable")]
    if unbekannt:
        B.neu(
            "anwesenheit", "info", "Anwesenheit teils unbekannt",
            f"Für {aufzaehlung(unbekannt)} kennt Home Assistant den Aufenthaltsort nicht.",
            kosten=f"{KEINE}.",
            warum="Dann kann die Analyse nicht sicher sagen, ob niemand zu Hause ist (z. B. für „Licht an, obwohl niemand da“).",
            tipp="In der Companion-App bei diesen Handys den Standort freigeben bzw. die Person mit dem Handy verknüpfen.",
            symbol="mdi:account-question-outline",
        )
    spruenge = {e: n for e, n in (D.meta.get("spruenge") or {}).items() if n}
    wp_ids = {D.c(k) for k in ("wp_waerme_heizen", "wp_waerme_ww", "wp_strom_heizen", "wp_strom_ww")}
    lampen_ids = {s for g in D.lampen.values() for s in g.values()}  # Lampen-Zähler nutzt nur die Lichtkosten
    andere = {e: n for e, n in spruenge.items() if e not in wp_ids and e not in lampen_ids}
    if andere:
        B.neu(
            "spruenge", "info", "Zähler mit unplausiblen Sprüngen",
            aufzaehlung([f"{D.name(e)} ({n}×)" for e, n in andere.items()]) + ".",
            kosten="keine – betrifft nur die Auswertung.",
            warum="Negative oder riesige Sprünge (Neustart des Geräts, Übertragungsfehler) lässt die Analyse aus.",
            symbol="mdi:chart-timeline-variant-shimmer",
        )
    konfiguriert = sum(1 for k in ENTITAETEN if D.c(k)) + len(D.liste("thermostate")) + len(D.liste("raumfuehler"))
    B.kennzahl("quellen", "Messwerte in der Analyse", konfiguriert, "", 0, symbol="mdi:database")
    B.kennzahl("fehlend", "davon gerade nicht verfügbar", len(set(fehlend)), "", 0, symbol="mdi:database-alert-outline")
    B.zusammenfassung = "alle Messwerte da" if not fehlend else f"{len(set(fehlend))} Messwerte fehlen gerade"
    return B
