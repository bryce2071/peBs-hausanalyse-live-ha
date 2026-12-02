"""Geführte Heizkörper-Messung (hydraulischer Abgleich nach Raumverhalten) mit den vorhandenen Thermostaten.

Ablauf
------
* **Vorbereitung** – Checkliste (entlüften, Voreinstellungen notieren …).
* **Runde 1** – die Thermostate bleiben, wo sie sind. Alle Thermostate werden Tag und Nacht auf dieselbe
  Messtemperatur gehalten (andere Regler wie Thermosmart werden so lange pausiert).
* **Umbau** – die Thermostate (und wenn möglich Raumfühler) wandern an die Heizkörper ohne Thermostat.
* **Runde 2** – diese Heizkörper werden gemessen.
* **Umbau** – alles zurück; die Heizkurve wird zum Test eine Stufe abgesenkt.
* **Runde 3** – Heizkurven-Test: Welche Räume schaffen es noch?
* **Ergebnis** – je Heizkörper ein Urteil mit Empfehlung (Voreinstellung, Entlüften, Heizkörper zu klein) und eine
  Empfehlung für die Heizkurve. Alles Verstellte wird wiederhergestellt.

Eine Runde dauert mindestens 72 Stunden, davon 48 Stunden mit Außentemperatur unter 8 °C (sonst verlängert sie sich
bis höchstens 7 Tage). Die ersten 3 Stunden zählen nicht (Einregeln), Stunden mit offenem Fenster ebenso wenig.

Alles hier ist reine Logik: ``schritt`` liefert den neuen Zustand und eine Liste von Aktionen (Schalter, Solltemperatur,
Heizkurve), die die Integration in Home Assistant ausführt.
"""

from __future__ import annotations

import datetime as dt
import re
from itertools import permutations
from typing import Any

from .basis import Bereich, Daten, aufzaehlung, de, mittel, quantil, wert_um, zahl

KEY = "messung"
MIN_STUNDEN = 72
MIN_KALT_STUNDEN = 48
MAX_STUNDEN = 168
EINLAUF_STUNDEN = 3
KALT_GRENZE = 8.0
STANDARD_MESSTEMP = 21.0
HEIZKURVE_SCHRITT = 0.05

ETAGEN_WOERTER = {"kg": -1, "keller": -1, "ug": -1, "eg": 0, "erdgeschoss": 0, "og": 1, "1og": 1, "1.og": 1,
                  "obergeschoss": 1, "dg": 2, "dachgeschoss": 2, "2og": 2, "2.og": 2}
ETAGEN_NAMEN = {-1: "Keller", 0: "Erdgeschoss", 1: "Obergeschoss", 2: "Dachgeschoss"}

URTEILE = {
    "passt": ("ok", "Passt", "Der Raum erreicht die Temperatur zuverlässig."),
    "zu_warm": ("hinweis", "Bekommt mehr als nötig", "Der Raum liegt deutlich über dem Ziel."),
    "knapp": ("hinweis", "Knapp", "Der Raum erreicht das Ziel nur meistens – dieser Heizkörper begrenzt, wie weit die Heizkurve runter darf."),
    "kalt": ("warnung", "Wird nicht richtig warm", "Der Heizkörper bleibt kaum wärmer als der Raum – das warme Wasser kommt nicht an."),
    "zu_klein": ("warnung", "Heizkörper reicht nicht", "Der Heizkörper wird warm, schafft die Temperatur aber trotzdem nicht."),
    "zu_schwach": ("warnung", "Zu schwach", "Der Raum erreicht das Ziel zu selten."),
    "zu_wenig_daten": ("info", "Zu wenig Daten", "Noch nicht genug gültige Stunden für ein Urteil."),
}

EMPFEHLUNG = {
    "passt": "Nichts ändern.",
    "zu_warm": "Voreinstellung am Ventil-Unterteil eine Stufe kleiner stellen (z. B. 4 → 3). Damit bleibt mehr Wasser für die anderen Räume.",
    "knapp": "Voreinstellung eine Stufe größer stellen bzw. ganz öffnen; Heizkurve höchstens vorsichtig absenken.",
    "kalt": "Heizkörper entlüften, Voreinstellung am Ventil-Unterteil auf die höchste Stufe (meist 6 oder N), prüfen ob der Ventilstift "
    "klemmt (Stift muss sich leicht eindrücken lassen und von selbst zurückkommen). Danach Heizkörper, die zu warm werden, eine Stufe drosseln.",
    "zu_klein": "Der Heizkörper ist für diesen Raum zu klein (oder der Raum verliert viel Wärme). Optionen: größerer oder zusätzlicher "
    "Heizkörper/Gebläsekonvektor, Tür geschlossen halten, Fenster/Rollladenkasten prüfen. Die Heizkurve nur dafür anzuheben kostet im ganzen Haus Effizienz.",
    "zu_schwach": "Mit einem Raumfühler im Raum noch einmal messen; bis dahin Voreinstellung größer stellen und entlüften.",
    "zu_wenig_daten": "",
}


# ---------------------------------------------------------------- Heizkörper ohne Thermostat


def _etage_aus_text(text: str) -> int | None:
    for teil in re.split(r"[\s,;|/()]+", text.lower()):
        if teil in ETAGEN_WOERTER:
            return ETAGEN_WOERTER[teil]
    return None


FUELLWOERTER = {"zimmer", "raum", "im", "in", "der", "die", "das", "und", "von", "am", "beim"}
WOHNRAEUME = ("zimmer", "wohn", "kind", "schlaf", "büro", "buero", "arbeit", "küche", "kueche", "bad", "dg", "party")


def _teile(text: str) -> set[str]:
    return {t for t in re.split(r"[\s/,()|-]+", text.lower()) if len(t) > 2 and t not in FUELLWOERTER}


def _passt(a: str, b: str) -> bool:
    """Gehören zwei Raumnamen zusammen? („Flur/Eingang“ ↔ „Eingang“, aber nicht „Emmas Zimmer“ ↔ „Saras Zimmer“)."""
    a, b = a.lower().strip(), b.lower().strip()
    if not a or not b:
        return False
    if a == b or (len(a) > 3 and a in b) or (len(b) > 3 and b in a):
        return True
    return bool(_teile(a) & _teile(b))


def bereich_zu(D: Daten, name: str) -> str | None:
    """Passender Home-Assistant-Bereich zu einem frei eingegebenen Raumnamen (genau, dann enthalten, dann Wortteil)."""
    n = name.lower().strip()
    for bereich in D.etagen:
        if bereich.lower() == n:
            return bereich
    for bereich in D.etagen:
        b = bereich.lower()
        if (len(b) > 3 and b in n) or (len(n) > 3 and n in b):
            return bereich
    for bereich in D.etagen:
        if _teile(bereich) & _teile(name):
            return bereich
    return None


def heizkoerper_ohne(D: Daten) -> list[dict[str, Any]]:
    """Heizkörper ohne Thermostat aus der Einstellung: je Zeile „Name“, optional „| Etage“ und „| aus“."""
    roh = D.c("heizkoerper_ohne", [])
    zeilen = roh.splitlines() if isinstance(roh, str) else [str(x) for x in roh]
    ergebnis = []
    for zeile in zeilen:
        if not zeile.strip():
            continue
        teile = [t.strip() for t in zeile.split("|")]
        name = teile[0]
        rest = " ".join(teile[1:]).lower()
        aus = "aus" in re.split(r"[\s,;()]+", rest) or bool(re.search(r"\((aus|nicht beheizt)\)", name.lower()))
        name = re.sub(r"\s*\((aus|nicht beheizt)\)\s*", "", name, flags=re.I).strip()
        bereich = bereich_zu(D, name)
        etage = _etage_aus_text(rest)
        if etage is None and bereich is not None:
            etage = D.etagen.get(bereich)
        if etage is None:
            n = name.lower()
            etage = -1 if "keller" in n else 0 if any(w in n for w in ("wc", "gäste", "flur", "eingang", "diele")) else 1
        ergebnis.append({"name": name, "etage": etage, "bereich": bereich, "aus": aus})
    return ergebnis


# ---------------------------------------------------------------- Plan


def _trv_etage(D: Daten, trv: str) -> int:
    return D.etagen.get(D.bereiche.get(trv, ""), 0)


def _fuehler_in(D: Daten, raum: str | None) -> str | None:
    if not raum:
        return None
    for f in D.liste("raumfuehler"):
        b = D.bereiche.get(f, "")
        if b and b.lower() == raum.lower():
            return f
    for f in D.liste("raumfuehler"):
        b = D.bereiche.get(f, "")
        if b and _passt(b, raum):
            return f
    return None


def _fuehler_verteilen(D: Daten, ziele: list[dict[str, Any]], fuehler: list[str]) -> list[tuple[dict[str, Any], str]]:
    """Freie Raumfühler so auf Räume ohne Fühler verteilen, dass Wohnräume zuerst einen bekommen und die Wege kurz sind."""
    if not ziele or not fuehler:
        return []

    def gewicht(z: dict[str, Any]) -> int:
        return 10 if any(w in z["heizkoerper"].lower() for w in WOHNRAEUME) else 1

    def etage(f: str) -> int:
        return D.etagen.get(D.bereiche.get(f, ""), 0)

    bestes: tuple[float, list[tuple[dict[str, Any], str]]] | None = None
    n = min(len(ziele), len(fuehler))
    for auswahl in permutations(range(len(ziele)), n):
        for fs in permutations(fuehler, n) if len(fuehler) <= 6 else [tuple(fuehler[:n])]:
            paare = [(ziele[i], f) for i, f in zip(auswahl, fs, strict=False)]
            ohne = [z for i, z in enumerate(ziele) if i not in auswahl]
            kosten = sum(abs(etage(f) - z["etage"]) for z, f in paare) + sum(gewicht(z) * 5 for z in ohne)
            if bestes is None or kosten < bestes[0]:
                bestes = (kosten, paare)
        if len(ziele) > 6:
            break
    return bestes[1] if bestes else []


def plan_erstellen(D: Daten) -> list[dict[str, Any]]:
    trvs = [t for t in D.liste("thermostate")]
    runden: list[dict[str, Any]] = []
    erste = []
    for t in trvs:
        raum = D.bereiche.get(t) or "?"
        erste.append({"thermostat": t, "heizkoerper": f"{raum} – {D.name(t)}", "raum": raum, "fuehler": _fuehler_in(D, raum),
                      "zuhause": raum})
    runden.append({"nr": 1, "art": "ist", "titel": "Runde 1: Heizkörper mit Thermostat", "zuordnung": erste})

    ziele = [h for h in heizkoerper_ohne(D) if not h["aus"]]
    if ziele and trvs:
        rest = sorted(ziele, key=lambda h: h["etage"])
        nr = 2
        while rest:
            frei = list(trvs)
            zuordnung = []
            umbau = []
            for ziel in list(rest):
                if not frei:
                    break
                bester = min(frei, key=lambda t: (abs(_trv_etage(D, t) - ziel["etage"]), trvs.index(t)))
                frei.remove(bester)
                rest.remove(ziel)
                zuordnung.append({"thermostat": bester, "heizkoerper": ziel["name"], "raum": ziel["bereich"] or ziel["name"],
                                  "fuehler": _fuehler_in(D, ziel["bereich"] or ziel["name"]), "zuhause": D.bereiche.get(bester) or "?",
                                  "etage": ziel["etage"]})
                umbau.append({"thermostat": bester, "von": D.bereiche.get(bester) or "?", "nach": ziel["name"]})
            # Raumfühler aus Räumen, deren Thermostat gerade woanders misst, zu Zielen ohne eigenen Fühler
            belegt = {z["fuehler"] for z in zuordnung if z["fuehler"]}
            freie_fuehler = [f for f in D.liste("raumfuehler") if f not in belegt]
            fuehler_umbau = []
            for z, f in _fuehler_verteilen(D, [z for z in zuordnung if not z["fuehler"]], freie_fuehler):
                z["fuehler"] = f
                fuehler_umbau.append({"fuehler": f, "von": D.bereiche.get(f) or "?", "nach": z["raum"]})
            runden.append({"nr": nr, "art": "ohne", "titel": f"Runde {nr}: Heizkörper ohne Thermostat",
                           "zuordnung": zuordnung, "umbau": umbau, "fuehler_umbau": fuehler_umbau})
            nr += 1
    if D.c("messung_heizkurve", True):
        dritte = [dict(z) for z in erste]
        kurve = D.c("heizkurve")
        alt = D.wert(kurve) if kurve else None
        runden.append({
            "nr": len(runden) + 1, "art": "kurve", "titel": f"Runde {len(runden) + 1}: Heizkurve testen", "zuordnung": dritte,
            "heizkurve": {"entity_id": kurve, "alt": alt, "neu": round(alt - HEIZKURVE_SCHRITT, 2) if alt is not None else None},
        })
    return runden


# ---------------------------------------------------------------- Zustand und Schritte


def neu() -> dict[str, Any]:
    return {"phase": "aus", "runde": 0, "runden": [], "gesichert": {}, "messtemp": None, "verlauf": []}


def _jetzt(D: Daten) -> str:
    return D.jetzt.isoformat()


def _messtemp(D: Daten, z: dict[str, Any]) -> float:
    return float(z.get("messtemp") or zahl(D.c("messtemperatur")) or STANDARD_MESSTEMP)


def _solltemp_aktionen(D: Daten, z: dict[str, Any]) -> list[dict[str, Any]]:
    t = _messtemp(D, z)
    return [{"art": "solltemp", "entity_id": trv, "wert": t} for trv in D.liste("thermostate")]


def schritt(D: Daten, z: dict[str, Any], aktion: str) -> tuple[dict[str, Any], list[dict[str, Any]], str]:
    """Nächster Schritt der Messung. Liefert (neuer Zustand, Aktionen für Home Assistant, Meldung)."""
    z = dict(z or neu())
    phase = z.get("phase", "aus")
    aktionen: list[dict[str, Any]] = []
    jetzt = _jetzt(D)

    if aktion == "abbrechen":
        if phase in ("aus", "fertig", "abgebrochen"):
            return z, [], "Es läuft keine Messung."
        z["phase"] = "abgebrochen"
        z["beendet"] = jetzt
        aktionen.append({"art": "wiederherstellen"})
        z["verlauf"] = (z.get("verlauf") or []) + [{"zeit": jetzt, "text": "Messung abgebrochen"}]
        return z, aktionen, "Messung abgebrochen – alle Einstellungen werden zurückgesetzt."

    if aktion == "starten":
        if phase not in ("aus", "fertig", "abgebrochen"):
            return z, [], "Die Messung läuft bereits."
        z = neu()
        z["phase"] = "vorbereitung"
        z["runden"] = plan_erstellen(D)
        z["messtemp"] = zahl(D.c("messtemperatur")) or STANDARD_MESSTEMP
        z["gestartet"] = jetzt
        z["verlauf"] = [{"zeit": jetzt, "text": "Messung vorbereitet"}]
        return z, [], "Messung vorbereitet – bitte die Checkliste abarbeiten und dann „Weiter“."

    if aktion == "zurueck":
        if phase == "umbau":
            z["phase"] = "runde"
            runde = z["runden"][z["runde"] - 1]
            runde.pop("ende", None)
            runde["fertig"] = False
            return z, _solltemp_aktionen(D, z), "Zurück zur laufenden Runde."
        return z, [], "Hier gibt es keinen Schritt zurück."

    if aktion != "weiter":
        return z, [], f"Unbekannte Aktion „{aktion}“."

    if phase == "vorbereitung":
        # Sichern: Schalter (z. B. Thermosmart „Aktive Steuerung“), Solltemperaturen, Heizkurve
        gesichert = {"schalter": {}, "solltemp": {}, "heizkurve": None}
        for s in D.liste("regler_schalter"):
            gesichert["schalter"][s] = D.zustand(s)
            if D.zustand(s) == "on":
                aktionen.append({"art": "schalter", "entity_id": s, "an": False})
        for trv in D.liste("thermostate"):
            gesichert["solltemp"][trv] = zahl(D.attr(trv, "temperature"))
        if D.c("heizkurve"):
            gesichert["heizkurve"] = {"entity_id": D.c("heizkurve"), "wert": D.wert(D.c("heizkurve"))}
        z["gesichert"] = gesichert
        z["phase"] = "runde"
        z["runde"] = 1
        z["runden"][0]["start"] = jetzt
        aktionen += _solltemp_aktionen(D, z)
        z["verlauf"].append({"zeit": jetzt, "text": "Runde 1 gestartet"})
        return z, aktionen, "Runde 1 läuft."

    if phase == "runde":
        nr = z["runde"]
        runde = z["runden"][nr - 1]
        runde["ende"] = jetzt
        runde["fertig"] = True
        runde["ergebnis"] = bewerten(D, z, runde)
        if nr >= len(z["runden"]):
            return _abschliessen(D, z, aktionen)
        z["phase"] = "umbau"
        z["verlauf"].append({"zeit": jetzt, "text": f"Runde {nr} beendet"})
        return z, aktionen, f"Runde {nr} beendet – jetzt umbauen."

    if phase == "umbau":
        nr = z["runde"] + 1
        z["runde"] = nr
        runde = z["runden"][nr - 1]
        runde["start"] = jetzt
        z["phase"] = "runde"
        kurve = runde.get("heizkurve") or {}
        if kurve.get("entity_id") and kurve.get("neu") is not None and D.c("messung_heizkurve_automatisch", True):
            aktionen.append({"art": "zahl", "entity_id": kurve["entity_id"], "wert": kurve["neu"]})
        aktionen += _solltemp_aktionen(D, z)
        z["verlauf"].append({"zeit": jetzt, "text": f"Runde {nr} gestartet"})
        return z, aktionen, f"Runde {nr} läuft."

    if phase in ("aus", "fertig", "abgebrochen"):
        return schritt(D, z, "starten")
    return z, [], "Nichts zu tun."


def _abschliessen(D: Daten, z: dict[str, Any], aktionen: list[dict[str, Any]]) -> tuple[dict[str, Any], list[dict[str, Any]], str]:
    z["phase"] = "fertig"
    z["beendet"] = _jetzt(D)
    z["zusammenfassung"] = gesamturteil(z)
    aktionen.append({"art": "wiederherstellen"})
    z["verlauf"].append({"zeit": z["beendet"], "text": "Messung fertig"})
    return z, aktionen, "Messung fertig – Ergebnis siehe unten. Alle Einstellungen sind wieder wie vorher."


def wiederherstellen_aktionen(z: dict[str, Any]) -> list[dict[str, Any]]:
    g = z.get("gesichert") or {}
    aktionen = []
    for s, wert in (g.get("schalter") or {}).items():
        if wert in ("on", "off"):
            aktionen.append({"art": "schalter", "entity_id": s, "an": wert == "on"})
    for trv, wert in (g.get("solltemp") or {}).items():
        if wert is not None and wert < 100:
            aktionen.append({"art": "solltemp", "entity_id": trv, "wert": wert})
    kurve = g.get("heizkurve") or {}
    if kurve.get("entity_id") and kurve.get("wert") is not None:
        aktionen.append({"art": "zahl", "entity_id": kurve["entity_id"], "wert": kurve["wert"]})
    return aktionen


# ---------------------------------------------------------------- Laufende Runde: Fortschritt und Durchsetzen


def _start(D: Daten, runde: dict[str, Any]) -> dt.datetime | None:
    s = runde.get("start")
    if not s:
        return None
    try:
        return dt.datetime.fromisoformat(s)
    except ValueError:
        return None


def _ende(D: Daten, runde: dict[str, Any]) -> dt.datetime:
    e = runde.get("ende")
    if e:
        try:
            return dt.datetime.fromisoformat(e)
        except ValueError:
            pass
    return D.jetzt


def fortschritt(D: Daten, runde: dict[str, Any]) -> dict[str, Any]:
    start = _start(D, runde)
    if not start:
        return {"stunden": 0, "kalt": 0, "anteil": 0.0, "fertig": False, "text": "noch nicht gestartet"}
    ende = _ende(D, runde)
    stunden = (ende - start).total_seconds() / 3600
    kalt = 0
    aussen = D.c("aussentemp")
    for zl in D.stundenzeilen(aussen, start + dt.timedelta(hours=EINLAUF_STUNDEN), ende):
        if zl.mittel is not None and zl.mittel < KALT_GRENZE:
            kalt += 1
    if not aussen:
        kalt = int(max(0, stunden - EINLAUF_STUNDEN))
    anteil = min(1.0, stunden / MIN_STUNDEN) * 0.5 + min(1.0, kalt / MIN_KALT_STUNDEN) * 0.5
    fertig = (stunden >= MIN_STUNDEN and kalt >= MIN_KALT_STUNDEN) or stunden >= MAX_STUNDEN
    rest = None
    if not fertig:
        rest = max(MIN_STUNDEN - stunden, 0.0)
        if kalt < MIN_KALT_STUNDEN:
            rest = max(rest, float(MIN_KALT_STUNDEN - kalt))
    text = f"{de(stunden, 0)} von mindestens {MIN_STUNDEN} h, davon {kalt} von {MIN_KALT_STUNDEN} h unter {de(KALT_GRENZE, 0)} °C"
    if stunden >= MAX_STUNDEN and kalt < MIN_KALT_STUNDEN:
        text += " – es war meist zu mild, das Ergebnis ist unsicherer"
    return {"stunden": round(stunden, 1), "kalt": kalt, "anteil": round(1.0 if fertig else anteil, 3), "fertig": fertig,
            "rest_stunden": None if rest is None else round(rest, 1), "text": text}


def auto(D: Daten, z: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]], str | None]:
    """Stündlich: Zwischenergebnis aktualisieren; ist eine Runde fertig, geht es zum Umbau bzw. zum Ergebnis."""
    if not z or z.get("phase") != "runde":
        return z, [], None
    nr = z.get("runde", 0)
    if not 0 < nr <= len(z.get("runden", [])):
        return z, [], None
    runde = z["runden"][nr - 1]
    runde["ergebnis"] = bewerten(D, z, runde)
    f = fortschritt(D, runde)
    runde["fortschritt"] = f
    if f["fertig"]:
        return schritt(D, z, "weiter")[0:2] + (f"Runde {nr} ist fertig.",)
    return z, [], None


def durchsetzen(D: Daten, z: dict[str, Any]) -> list[dict[str, Any]]:
    """Alle 5 Minuten: Thermostate auf Messtemperatur halten (Wochenpläne/Regler würden sonst umstellen)."""
    if not z or z.get("phase") != "runde":
        return []
    t = _messtemp(D, z)
    aktionen = []
    for trv in D.liste("thermostate"):
        soll = zahl(D.attr(trv, "temperature"))
        if not D.verfuegbar(trv) or D.zustand(trv) == "off":
            continue
        if soll is None or abs(soll - t) >= 0.4:
            aktionen.append({"art": "solltemp", "entity_id": trv, "wert": t})
    for s in D.liste("regler_schalter"):
        if D.zustand(s) == "on":
            aktionen.append({"art": "schalter", "entity_id": s, "an": False})
    return aktionen


# ---------------------------------------------------------------- Bewertung


def _fenster_im_raum(D: Daten, raum: str) -> list[str]:
    return [w for w in D.liste("fenster") if _passt(D.bereiche.get(w, ""), raum)]


def bewerten(D: Daten, z: dict[str, Any], runde: dict[str, Any]) -> list[dict[str, Any]]:
    start = _start(D, runde)
    if not start:
        return []
    ende = _ende(D, runde)
    ab = start + dt.timedelta(hours=EINLAUF_STUNDEN)
    t_mess = _messtemp(D, z)
    aussen = {zl.start: zl.mittel for zl in D.stundenzeilen(D.c("aussentemp"), ab, ende)}
    ergebnisse = []
    for zu in runde.get("zuordnung", []):
        trv = zu["thermostat"]
        trv_fuehler = D.geschwister.get(trv, {}).get("temp")
        trv_h = {zl.start: zl.mittel for zl in D.stundenzeilen(trv_fuehler, ab, ende)}
        raum_quelle = zu.get("fuehler")
        raum_h = {zl.start: zl.mittel for zl in D.stundenzeilen(raum_quelle, ab, ende)} if raum_quelle else {}
        geschaetzt = not raum_h
        if geschaetzt:
            raum_h = trv_h
        soll_r = D.attr_reihe(trv, "temperature", ab, ende)
        fenster = _fenster_im_raum(D, zu["raum"])
        offen = []
        for w in fenster:
            offen += [(v - dt.timedelta(minutes=20), b + dt.timedelta(minutes=40)) for v, b in D.einschaltungen(w, ab, ende, ("on", "open"))]
        stunden = []
        for zeit in sorted(raum_h):
            r = raum_h[zeit]
            if r is None or zeit + dt.timedelta(hours=1) > ende:
                continue
            if any(v < zeit + dt.timedelta(hours=1) and b > zeit for v, b in offen):
                continue
            s = wert_um(soll_r, zeit + dt.timedelta(minutes=30))
            if s is None or s >= 100:
                s = t_mess
            hk = (trv_h.get(zeit) - r) if (not geschaetzt and trv_h.get(zeit) is not None) else None
            stunden.append({"zeit": zeit, "diff": r - s, "hk": hk, "aussen": aussen.get(zeit)})
        n = len(stunden)
        eintrag: dict[str, Any] = {
            "thermostat": trv, "thermostat_name": D.name(trv), "heizkoerper": zu["heizkoerper"], "raum": zu["raum"],
            "fuehler": raum_quelle, "nur_thermostat": geschaetzt, "stunden": n,
        }
        if n < 24:
            eintrag.update({"urteil": "zu_wenig_daten"})
            ergebnisse.append(_urteil_text(eintrag))
            continue
        diffs = [s["diff"] for s in stunden]
        erreicht = sum(1 for d in diffs if d >= -0.5) / n
        mittel_diff = sum(diffs) / n
        grenze = quantil([s["aussen"] for s in stunden], 0.25)
        kalte = [s["diff"] for s in stunden if grenze is not None and s["aussen"] is not None and s["aussen"] <= grenze]
        bedarf_hk = [s["hk"] for s in stunden if s["hk"] is not None and s["diff"] < -0.3]
        alle_hk = [s["hk"] for s in stunden if s["hk"] is not None]
        hk = mittel(bedarf_hk) if len(bedarf_hk) >= 6 else mittel(alle_hk)
        if erreicht >= 0.9:
            urteil = "zu_warm" if mittel_diff > 1.0 else "passt"
        elif erreicht >= 0.7:
            urteil = "knapp"
        elif hk is not None and hk < 1.5:
            urteil = "kalt"
        elif hk is not None and hk >= 3.0:
            urteil = "zu_klein"
        else:
            urteil = "zu_schwach"
        eintrag.update({
            "urteil": urteil,
            "erreicht": round(erreicht, 3),
            "abweichung": round(mittel_diff, 2),
            "abweichung_kalt": round(mittel(kalte), 2) if kalte else None,
            "heizkoerper_ueber_raum": round(hk, 2) if hk is not None else None,
        })
        ergebnisse.append(_urteil_text(eintrag))
    return ergebnisse


def _urteil_text(e: dict[str, Any]) -> dict[str, Any]:
    stufe, titel, text = URTEILE[e["urteil"]]
    teile = [text]
    if e.get("erreicht") is not None:
        teile.append(f"Ziel in {de(e['erreicht'] * 100, 0)} % der Stunden erreicht, im Mittel {de(e['abweichung'], 1)} K vom Ziel")
        if e.get("abweichung_kalt") is not None:
            teile.append(f"an den kältesten Stunden {de(e['abweichung_kalt'], 1)} K")
    if e.get("heizkoerper_ueber_raum") is not None:
        teile.append(f"Thermostat am Heizkörper im Mittel {de(e['heizkoerper_ueber_raum'], 1)} K über Raumtemperatur")
    if e.get("nur_thermostat"):
        teile.append("ohne Raumfühler gemessen – das Thermostat sitzt am warmen Heizkörper, das Ergebnis ist eher zu gut")
    e.update({"stufe": stufe, "titel": titel, "text": "; ".join(teile) + ".", "empfehlung": EMPFEHLUNG[e["urteil"]]})
    return e


def gesamturteil(z: dict[str, Any]) -> dict[str, Any]:
    """Empfehlungen aus allen Runden: je Heizkörper und für die Heizkurve."""
    heizkoerper: dict[str, dict[str, Any]] = {}
    kurven_runde = None
    for runde in z.get("runden", []):
        if runde.get("art") == "kurve":
            kurven_runde = runde
            continue
        for e in runde.get("ergebnis") or []:
            heizkoerper[e["heizkoerper"]] = e
    probleme = [e for e in heizkoerper.values() if e.get("urteil") in ("kalt", "zu_klein", "zu_schwach", "knapp")]
    zu_warm = [e for e in heizkoerper.values() if e.get("urteil") == "zu_warm"]
    kurve_text = ""
    if kurven_runde and kurven_runde.get("ergebnis"):
        k = kurven_runde.get("heizkurve") or {}
        schlecht = [e for e in kurven_runde["ergebnis"] if e.get("urteil") in ("kalt", "zu_klein", "zu_schwach", "knapp")]
        if not schlecht and k.get("neu") is not None:
            kurve_text = (f"Mit der abgesenkten Heizkurve (Steigung {de(k['neu'], 2)} statt {de(k.get('alt'), 2)}) blieben alle Räume warm. "
                          f"Empfehlung: Steigung dauerhaft auf {de(k['neu'], 2)} stellen – die Integration hat sie nach dem Test wieder "
                          "zurückgestellt, das Umstellen machst du.")
        elif schlecht:
            kurve_text = (f"Mit abgesenkter Heizkurve wurden {aufzaehlung([e['raum'] for e in schlecht])} nicht mehr warm genug. "
                          f"Empfehlung: Steigung {de(k.get('alt'), 2)} lassen und zuerst die genannten Heizkörper verbessern.")
    elif probleme:
        kurve_text = "Die Heizkurve erst absenken, wenn die schwachen Heizkörper verbessert sind."
    elif heizkoerper:
        kurve_text = "Alle Heizkörper schaffen das Ziel – die Heizkurve kann vermutlich eine Stufe runter."
    return {
        "heizkoerper": list(heizkoerper.values()),
        "probleme": [e["heizkoerper"] for e in probleme],
        "zu_warm": [e["heizkoerper"] for e in zu_warm],
        "heizkurve": kurve_text,
    }


# ---------------------------------------------------------------- Ansicht für Sensor und Karte


ANLEITUNG_UMBAU = (
    "**So setzt du ein Thermostat um**\n"
    "1. Am Ziel-Heizkörper den alten Thermostatkopf ganz aufdrehen (höchste Stufe) und abschrauben – Überwurfmutter, notfalls mit "
    "einer Zange. Es tritt kein Wasser aus.\n"
    "2. Das FRITZ!-Thermostat am bisherigen Heizkörper von Hand abschrauben.\n"
    "3. Auf den bisherigen Heizkörper einen normalen Thermostatkopf setzen und auf **3** stellen (≈ 20 °C). Ohne Kopf wäre das "
    "Ventil ganz offen.\n"
    "4. Das FRITZ!-Thermostat auf den Ziel-Heizkörper schrauben (bei Danfoss-Ventilen den beiliegenden Adapter nehmen). Es bleibt "
    "an der FRITZ!Box angemeldet und misst den Ventilweg neu ein.\n"
    "5. Zeigt das Display nach ein paar Minuten wieder eine Temperatur, sitzt es richtig. Bei einer Fehlermeldung noch einmal "
    "abschrauben, Batterien kurz herausnehmen und neu anschrauben.\n"
    "6. Raumfühler auf Sitzhöhe an eine Innenwand stellen – nicht neben den Heizkörper, nicht ans Fenster.\n"
)


def _vorschau(D: Daten, runden: list[dict[str, Any]]) -> str:
    zeilen = []
    for r in runden:
        if r["art"] == "ist":
            zeilen.append(f"- **{r['titel']}** – {len(r['zuordnung'])} Heizkörper, die Thermostate bleiben, wo sie sind.")
        elif r["art"] == "ohne":
            zeilen.append(f"- **{r['titel']}** – " + aufzaehlung([z["heizkoerper"] for z in r["zuordnung"]]) + ".")
        else:
            k = r.get("heizkurve") or {}
            extra = f" (Steigung {de(k.get('alt'), 2)} → {de(k.get('neu'), 2)})" if k.get("alt") is not None else ""
            zeilen.append(f"- **{r['titel']}** – alle Thermostate zurück, Heizkurve eine Stufe tiefer{extra}.")
    return "\n".join(zeilen)


def _umbau_text(D: Daten, z: dict[str, Any], naechste: dict[str, Any], vorige: dict[str, Any]) -> str:
    teile = []
    if naechste["art"] == "ohne":
        teile.append("**Thermostate umsetzen:**")
        for u in naechste.get("umbau", []):
            teile.append(f"- {D.name(u['thermostat'])}: vom Heizkörper in **{u['von']}** an den Heizkörper in **{u['nach']}**")
        bleiben = [t for t in D.liste("thermostate") if t not in {u["thermostat"] for u in naechste.get("umbau", [])}]
        if bleiben:
            teile.append(f"- {aufzaehlung([D.name(t) for t in bleiben])} bleibt, wo es ist.")
        if naechste.get("fuehler_umbau"):
            teile.append("\n**Raumfühler umstellen** (für genauere Werte):")
            for f in naechste["fuehler_umbau"]:
                teile.append(f"- {D.name(f['fuehler'])}: von **{f['von']}** nach **{f['nach']}**")
        ohne = [zu["raum"] for zu in naechste["zuordnung"] if not zu.get("fuehler")]
        if ohne:
            teile.append(f"\nOhne Raumfühler gemessen: {aufzaehlung(ohne)} (dann zählt die Temperatur am Thermostat).")
        teile.append("\n" + ANLEITUNG_UMBAU)
    else:
        if vorige.get("art") == "ohne":
            teile.append("**Alles zurück an den alten Platz:**")
            for u in vorige.get("umbau", []):
                teile.append(f"- {D.name(u['thermostat'])}: aus **{u['nach']}** zurück nach **{u['von']}**")
            for f in vorige.get("fuehler_umbau", []):
                teile.append(f"- {D.name(f['fuehler'])}: zurück nach **{f['von']}**")
            teile.append("\nDie alten Thermostatköpfe wieder auf die Heizkörper ohne FRITZ!-Thermostat setzen (wie vorher eingestellt).")
        if naechste["art"] == "kurve":
            k = naechste.get("heizkurve") or {}
            if k.get("entity_id") and k.get("neu") is not None and D.c("messung_heizkurve_automatisch", True):
                teile.append(f"\n**Heizkurve:** Beim Tippen auf „Weiter“ stellt die Integration die Steigung von {de(k['alt'], 2)} auf "
                             f"{de(k['neu'], 2)}. Am Ende der Runde stellt sie den alten Wert automatisch wieder ein.")
            else:
                teile.append("\n**Heizkurve:** Bitte an der Wärmepumpe die Steigung um 0,05 (bzw. die Raum-Solltemperatur um 1 K) senken "
                             "und am Ende der Runde wieder zurückstellen.")
    teile.append("\nWenn alles erledigt ist: **Weiter** tippen – dann startet die nächste Runde.")
    return "\n".join(teile)


def ansicht(D: Daten, z: dict[str, Any]) -> dict[str, Any]:
    """Was Sensor und Karte zeigen: Phase, Überschrift, Anleitung (Markdown), Fortschritt, Ergebnisse, Knöpfe."""
    z = z or neu()
    phase = z.get("phase", "aus")
    t = _messtemp(D, z)
    runden = z.get("runden") or []
    knoepfe: list[str] = []
    fortschritt_wert = None
    ergebnisse: list[dict[str, Any]] = []
    if phase in ("aus", "abgebrochen"):
        plan = plan_erstellen(D)
        titel = "Heizkörper-Messung" if phase == "aus" else "Heizkörper-Messung abgebrochen"
        dauer_tage = len(plan) * 3 + 1
        anleitung = (
            "Die Messung findet heraus, **welche Heizkörper genug warmes Wasser bekommen** und **wie weit die Heizkurve runter kann**. "
            f"Dazu werden die Thermostate einige Tage auf feste {de(t, 1)} °C gehalten – Tag und Nacht, ohne Absenkung.\n\n"
            f"**Ablauf** (zusammen etwa {dauer_tage}–{dauer_tage + 3} Tage, am besten bei kaltem Wetter):\n" + _vorschau(D, plan) +
            "\n\nJede Runde dauert mindestens 3 Tage, davon 2 Tage unter 8 °C. Was die Integration verstellt (Thermosmart, "
            "Solltemperaturen, Heizkurve), stellt sie am Ende oder beim Abbrechen zurück."
        )
        kalt = _kalte_tage(D)
        if kalt:
            anleitung += f"\n\n**Wetter:** {kalt}"
        knoepfe = ["starten"]
        if phase == "abgebrochen":
            ergebnisse = [e for r in runden for e in (r.get("ergebnis") or [])]
    elif phase == "vorbereitung":
        titel = "Vorbereitung"
        schalter = D.liste("regler_schalter")
        anleitung = (
            "**Bitte vor dem Start erledigen:**\n"
            "1. Alle Heizkörper entlüften (Entlüftungsschlüssel, Lappen). Danach den Wasserdruck am Manometer prüfen und ggf. nachfüllen.\n"
            "2. An jedem Heizkörper die **Voreinstellung** am Ventil-Unterteil ablesen (Ring mit Zahlen 1–6 oder N) und notieren – "
            "noch nichts verstellen.\n"
            "3. Alle Heizkörper ohne FRITZ!-Thermostat so lassen, wie ihr sie sonst nutzt (Thermostatkopf z. B. auf 3).\n"
            "4. In der Messzeit normal leben: Türen wie immer, nur kurz stoßlüften, nicht dauerhaft kippen.\n"
            "5. Heizkurve und Wärmepumpe nicht verstellen.\n\n"
            f"**Was die Integration beim „Weiter“ macht:** alle {len(D.liste('thermostate'))} Thermostate auf {de(t, 1)} °C stellen und "
            "dort halten" + (f", {aufzaehlung([D.name(s) for s in schalter])} ausschalten" if schalter else "") + ". "
            "Am Ende stellt sie alles zurück.\n\n" + _vorschau(D, runden)
        )
        knoepfe = ["weiter", "abbrechen"]
    elif phase == "runde":
        nr = z.get("runde", 1)
        runde = runden[nr - 1]
        f = fortschritt(D, runde)
        fortschritt_wert = f["anteil"]
        titel = f"{runde['titel']} läuft"
        zuordnung = "\n".join(
            f"- {D.name(zu['thermostat'])} → {zu['heizkoerper']}" + ("" if zu.get("fuehler") else " (ohne Raumfühler)")
            for zu in runde.get("zuordnung", [])
        )
        anleitung = (
            f"**Stand:** {f['text']}." + (f" Noch etwa {de(f['rest_stunden'], 0)} h." if f.get("rest_stunden") else "") + "\n\n"
            "Einfach normal weiterleben. Die Thermostate stehen auf " + de(t, 1) + " °C; stellt sie jemand um, setzt die Integration "
            "sie zurück. Fenster nur kurz stoßlüften.\n\n**Gemessen werden:**\n" + zuordnung
        )
        if runde.get("art") == "kurve":
            k = runde.get("heizkurve") or {}
            anleitung += f"\n\nHeizkurve im Test: Steigung {de(k.get('neu'), 2)} (vorher {de(k.get('alt'), 2)})."
        ergebnisse = runde.get("ergebnis") or []
        knoepfe = ["weiter", "abbrechen"]
    elif phase == "umbau":
        nr = z.get("runde", 1)
        vorige = runden[nr - 1]
        naechste = runden[nr]
        titel = f"Umbau für {naechste['titel']}"
        anleitung = f"Runde {nr} ist abgeschlossen.\n\n" + _umbau_text(D, z, naechste, vorige)
        ergebnisse = vorige.get("ergebnis") or []
        knoepfe = ["weiter", "zurueck", "abbrechen"]
    else:  # fertig
        titel = "Heizkörper-Messung: Ergebnis"
        ges = z.get("zusammenfassung") or gesamturteil(z)
        ergebnisse = ges.get("heizkoerper", [])
        teile = []
        if ges.get("probleme"):
            teile.append(f"**Verbessern:** {aufzaehlung(ges['probleme'])}.")
        if ges.get("zu_warm"):
            teile.append(f"**Drosseln:** {aufzaehlung(ges['zu_warm'])} bekommen mehr Wärme als nötig.")
        if not ges.get("probleme") and not ges.get("zu_warm"):
            teile.append("Alle gemessenen Heizkörper sind gut versorgt.")
        if ges.get("heizkurve"):
            teile.append(f"**Heizkurve:** {ges['heizkurve']}")
        teile.append("Die einzelnen Empfehlungen stehen bei jedem Heizkörper. Thermosmart, Solltemperaturen und Heizkurve sind wieder "
                     "wie vor der Messung.")
        anleitung = "\n\n".join(teile)
        knoepfe = ["starten"]
    return {
        "phase": phase,
        "runde": z.get("runde", 0),
        "runden_gesamt": len(runden),
        "titel": titel,
        "anleitung": anleitung,
        "fortschritt": fortschritt_wert,
        "messtemperatur": t,
        "ergebnisse": ergebnisse,
        "knoepfe": knoepfe,
        "gestartet": z.get("gestartet"),
        "beendet": z.get("beendet"),
        "verlauf": (z.get("verlauf") or [])[-10:],
    }


def _kalte_tage(D: Daten) -> str:
    kalt = []
    for tag in D.vorhersage[:7]:
        tmin, tmax = zahl(tag.get("templow")), zahl(tag.get("temperature"))
        if tmax is None:
            continue
        mittel_t = (tmax + tmin) / 2 if tmin is not None else tmax - 4
        datum = str(tag.get("datetime", ""))[:10]
        try:
            d = dt.date.fromisoformat(datum)
        except ValueError:
            continue
        if mittel_t < KALT_GRENZE:
            kalt.append(d)
    if not kalt:
        return "In den nächsten Tagen ist es eher mild – die Runden dauern dann länger."
    namen = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]
    return f"Kalt genug ({len(kalt)} von {min(7, len(D.vorhersage))} Tagen): " + ", ".join(f"{namen[d.weekday()]} {d:%d.%m.}" for d in kalt) + "."


def bereich(D: Daten) -> Bereich:
    """Befunde der Messung für die Gesamtübersicht (nur bei laufender bzw. abgeschlossener Messung)."""
    B = Bereich(KEY, "Heizkörper-Messung", "mdi:clipboard-pulse-outline")
    z = D.messung or neu()
    v = ansicht(D, z)
    B.extra["ansicht"] = v
    B.zusammenfassung = v["titel"]
    if v["phase"] == "runde" and v["fortschritt"] is not None:
        B.kennzahl("fortschritt", "Fortschritt der Runde", v["fortschritt"] * 100, "%", 0, symbol="mdi:progress-clock")
    if v["phase"] == "umbau":
        B.neu("umbau", "hinweis", "Heizkörper-Messung: Umbau nötig", "Eine Runde ist fertig – bitte die Thermostate wie beschrieben umsetzen.",
              tipp="Anleitung im Bereich Heizkörper-Messung.", symbol="mdi:wrench")
    if v["phase"] == "fertig":
        for e in v["ergebnisse"]:
            if e.get("stufe") in ("hinweis", "warnung"):
                B.neu(f"hk_{e['heizkoerper']}", e["stufe"], f"{e['heizkoerper']}: {e['titel']}", e["text"],
                      tipp=e.get("empfehlung", ""), symbol="mdi:radiator")
    return B
