"""Verlauf der Befunde: jeder Befund mit allen Texten – auch wenn er nicht mehr angezeigt wird.

Ein Eintrag steht für einen Befund, solange er besteht („seit“ … „bis“). Am selben Tag wird er mit dem neuesten Text
fortgeschrieben. Ändert sich der Text an einem neuen Tag (z. B. „Licht brannte nachts“ für die nächste Nacht), wird der
alte Eintrag abgeschlossen und ein neuer beginnt – so bleibt der Stand jedes Tages erhalten. Taucht ein Befund kurz nach
seinem Ende wieder auf, geht der alte Eintrag weiter (kein Flackern im Verlauf).
"""

from __future__ import annotations

import datetime as dt
from typing import Any

VERSION = 1
INHALT = ("bereich", "stufe", "titel", "text", "kosten", "kosten_kurz", "warum", "tipp", "quelle", "symbol")
VERGLEICH = ("stufe", "titel", "text", "kosten", "warum", "tipp")
AUFBEWAHREN_TAGE = 400
HOECHSTENS = 2500
WIEDER_AUF_MIN = 30


def neu() -> dict[str, Any]:
    return {"version": VERSION, "eintraege": []}


def gueltig(v: Any) -> dict[str, Any]:
    """Gespeicherten Verlauf prüfen – Kaputtes wird verworfen, statt die Integration zu stören."""
    if not isinstance(v, dict) or not isinstance(v.get("eintraege"), list):
        return neu()
    eintraege = [e for e in v["eintraege"] if isinstance(e, dict) and e.get("befund") and _zeit(e.get("seit"))]
    return {"version": VERSION, "eintraege": eintraege}


def _zeit(wert: Any) -> dt.datetime | None:
    if not wert:
        return None
    try:
        t = dt.datetime.fromisoformat(str(wert))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=dt.UTC)


def _werte(werte: Any) -> dict[str, Any]:
    """Nur einfache Zahlen und kurze Texte aufheben (keine Listen, Tabellen oder Fehlerprotokolle)."""
    if not isinstance(werte, dict):
        return {}
    return {k: v for k, v in werte.items()
            if isinstance(v, (bool, int, float)) or (isinstance(v, str) and len(v) <= 120)}


def _inhalt(befund: dict[str, Any]) -> dict[str, Any]:
    return {k: str(befund.get(k) or "") for k in INHALT}


def _gleich(eintrag: dict[str, Any], inhalt: dict[str, Any]) -> bool:
    return all((eintrag.get(k) or "") == inhalt[k] for k in VERGLEICH)


def fortschreiben(v: dict[str, Any], befunde: list[dict[str, Any]], jetzt: dt.datetime) -> bool:
    """Nimmt die aktuellen Befunde auf. True, wenn ein Eintrag begonnen, beendet oder wieder aufgenommen wurde – nur dann
    muss sofort gespeichert werden (neue Uhrzeit oder Text am selben Tag reicht beim stündlichen Speichern)."""
    stempel = jetzt.isoformat()
    heute = jetzt.date()
    eintraege: list[dict[str, Any]] = v.setdefault("eintraege", [])
    offen = {e["befund"]: e for e in eintraege if not e.get("bis")}
    aktuell: dict[str, dict[str, Any]] = {}
    for b in befunde:
        if b.get("id"):
            aktuell[str(b["id"])] = b
    geaendert = False

    for bid, b in aktuell.items():
        inhalt = _inhalt(b)
        antwort = b.get("antwort") or None
        e = offen.get(bid)
        if e is not None and (e.get("antwort") or None) != antwort:
            e["antwort"] = antwort
            geaendert = True
        if e is not None:
            seit = _zeit(e["seit"])
            if _gleich(e, inhalt) or (seit is not None and seit.astimezone(jetzt.tzinfo).date() == heute):
                if not _gleich(e, inhalt):
                    e["stand"] = stempel
                e.update(inhalt)
                e["werte"] = _werte(b.get("werte"))
                e["zuletzt"] = stempel
                e["anzahl"] = int(e.get("anzahl") or 0) + 1
                continue
            # neuer Tag, neuer Stand: den alten Eintrag mit seinem Text abschließen
            e["bis"] = stempel
            e["ende"] = "neu"
            geaendert = True
        else:
            frueher = next((x for x in reversed(eintraege) if x["befund"] == bid), None)
            bis = _zeit(frueher.get("bis")) if frueher else None
            if (frueher and frueher.get("ende") == "weg" and bis and bis.astimezone(jetzt.tzinfo).date() == heute
                    and jetzt - bis <= dt.timedelta(minutes=WIEDER_AUF_MIN)):
                if not _gleich(frueher, inhalt):
                    frueher["stand"] = stempel
                frueher.update(inhalt)
                frueher.update({"werte": _werte(b.get("werte")), "zuletzt": stempel, "bis": None, "ende": None,
                                "anzahl": int(frueher.get("anzahl") or 0) + 1, "antwort": antwort})
                geaendert = True
                continue
        eintraege.append({"id": f"{bid}@{stempel}", "befund": bid, **inhalt, "werte": _werte(b.get("werte")),
                          "seit": stempel, "stand": stempel, "zuletzt": stempel, "bis": None, "ende": None, "anzahl": 1,
                          "antwort": antwort})
        geaendert = True

    for bid, e in offen.items():
        if bid not in aktuell and not e.get("bis"):
            e["bis"] = stempel
            e["ende"] = "weg"
            geaendert = True
    if geaendert:
        aufraeumen(v, jetzt)
    return geaendert


def aufraeumen(v: dict[str, Any], jetzt: dt.datetime) -> None:
    """Sehr alte beendete Einträge entfernen; höchstens ``HOECHSTENS`` Einträge (die ältesten beendeten gehen zuerst)."""
    grenze = jetzt - dt.timedelta(days=AUFBEWAHREN_TAGE)
    eintraege = [e for e in v["eintraege"] if not e.get("bis") or (_zeit(e["bis"]) or jetzt) >= grenze]
    zu_viel = len(eintraege) - HOECHSTENS
    if zu_viel > 0:
        beendet = sorted((e for e in eintraege if e.get("bis")), key=lambda e: _zeit(e["bis"]) or jetzt)[:zu_viel]
        weg = {id(e) for e in beendet}
        eintraege = [e for e in eintraege if id(e) not in weg]
    v["eintraege"] = eintraege


def abfragen(v: dict[str, Any], jetzt: dt.datetime, tage: float = 14, bereich: str | None = None,
             nur_beendet: bool = False, grenze: int = 500) -> list[dict[str, Any]]:
    """Einträge, die in den letzten ``tage`` Tagen bestanden – die neuesten zuerst."""
    ab = jetzt - dt.timedelta(days=tage)
    treffer = []
    for e in v.get("eintraege") or []:
        zuletzt = _zeit(e.get("bis")) or _zeit(e.get("zuletzt")) or _zeit(e.get("seit"))
        if zuletzt is None or zuletzt < ab:
            continue
        if bereich and e.get("bereich") != bereich:
            continue
        if nur_beendet and not e.get("bis"):
            continue
        treffer.append(e)
    treffer.sort(key=lambda e: _zeit(e.get("seit")) or ab, reverse=True)
    return [dict(e) for e in treffer[:grenze]]
