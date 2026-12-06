"""Geführte Heizkörper-Messung mit Anlegefühlern (z. B. SONOFF SNZB-02LD mit Edelstahlsonde).

Frage: Wie viel Wärme kommt an welchem Heizkörper an – und hängt das Wohnzimmer am Flur-Heizkörper?

Ablauf
------
* **Fühler zuordnen** – die Fühler werden in Home Assistant gekoppelt. Für jede Messstelle wird ein Fühler kurz in der
  Hand angewärmt; die Integration erkennt ihn am Temperaturanstieg und hakt die Stelle ab. Dann kommt er ans Rohr:
  Vorlauf = Zulauf am Thermostatventil, Rücklauf = Ablauf an der Rücklaufverschraubung, beides dick eingepackt.
* **Runde 1 – Flur-Test** (Test-Raum, z. B. Wohnzimmer, und Test-Heizkörper, z. B. Flur): drei Abschnitte à mindestens
  12 Stunden – A „Flur wie immer“, B „Flur zu“, A „Flur wieder auf“. Die Thermostate im Test-Raum stehen dabei fest auf
  der Mess-Solltemperatur (Ventile offen), der Raum-Regler (Thermosmart) pausiert.
* **Rundgang** (optional) – je Runde drei weitere Heizkörper (Vor- und Rücklauf) und ein Fühler frei in der Raumluft,
  mindestens 12 Stunden, Ventile ganz offen.
* **Ergebnis** – je Heizkörper: wie viel der Heizkreis-Vorlauftemperatur am Zulauf ankommt, Spreizung, Urteil und was zu
  tun ist; beim Flur-Test, ob und wie stark der Test-Raum vom Test-Heizkörper abhängt und warum.

Gemessen wird nur, solange der Heizkreis warmes Wasser liefert (Vorlauf mindestens 8 K über Raum, kein Abtauen); die
erste Stunde jedes Abschnitts zählt nicht (Einregeln).

Alles hier ist reine Logik: ``schritt`` und ``fuehler_wert`` liefern den neuen Zustand (und bei ``schritt`` Aktionen für
Schalter und Solltemperaturen), die die Integration in Home Assistant ausführt.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any

from .basis import Bereich, Daten, aufzaehlung, de, mittel, prozent, wert_um, zahl

KEY = "messung"
# Ergebnisse der Messung betreffen die Wärmeverteilung, nicht direkt die Kosten
KOSTEN_MESSUNG = "keine direkten – es geht um die Verteilung der Wärme; Entlüften und Voreinstellung kosten meist nichts."
ZUSTAND_VERSION = 2
MIN_STUNDEN = 12.0  # je Abschnitt
MIN_HEIZSTUNDEN = 4.0  # davon mit warmem Heizkreis
FRUEH_HEIZSTUNDEN = 2.0  # ab hier darf ein Abschnitt vorzeitig beendet werden
MAX_STUNDEN = 30.0
EINLAUF = dt.timedelta(minutes=60)
WARM_SCHWELLE = 2.0  # K Anstieg, an dem ein angewärmter Fühler erkannt wird
STANDARD_TESTTEMP = 24.0
HEIZ_ABSTAND = 8.0  # K – Heizkreis-Vorlauf mindestens so viel über 20 °C
RAUM_ANNAHME = 20.0
MIN_FENSTER = 12  # 5-Minuten-Werte (= 1 Stunde) für einen Mittelwert

PHASEN = ("aus", "zuordnung", "bereit", "messen", "warten", "zwischenergebnis", "fertig", "abgebrochen")
LAUFEND = ("zuordnung", "bereit", "messen", "warten", "zwischenergebnis")
SEITEN = {"VL": "Vorlauf", "RL": "Rücklauf", "LUFT": "Raumluft"}

ANLEITUNG_ANBRINGEN = (
    "**So kommt ein Fühler ans Rohr:**\n"
    "- **Vorlauf** = das Rohr, das in den Heizkörper **hinein**geht – meist oben, dort wo der Thermostatkopf sitzt. Die "
    "Metallspitze möglichst nah am Heizkörper anlegen (zwischen Ventil und Heizkörper).\n"
    "- **Rücklauf** = das Rohr, das **heraus**kommt – meist unten auf der anderen Seite, an der Verschraubung ohne Kopf. "
    "Auch hier nah am Heizkörper.\n"
    "- Beide Anschlüsse unten (Ventilheizkörper)? Vorlauf ist der, der zum Thermostatkopf führt. Im Zweifel einfach anbringen – "
    "vertauschte Fühler erkennt die Integration selbst.\n"
    "- Spitze **längs** aufs Rohr legen, mit 2 Kabelbindern oder Alu-Klebeband fest andrücken und dann **dick einpacken** "
    "(Rohrisolierung, Schaumstoff, mehrere Lagen Isolierband oder eine alte Socke), damit die Raumluft sie nicht kühlt.\n"
    "- Das Gerät mit dem Display **nicht oben** auf den heißen Heizkörper: seitlich unten per Magnet anheften, ans Ventil "
    "hängen oder auf den Boden legen. Kabel locker führen, nicht knicken.\n"
    "- **Raumluft**-Fühler: frei im Raum auf etwa 1 m Höhe – nicht am Heizkörper, am Fenster oder in der Sonne."
)

KOPPELN = (
    "**Fühler koppeln:** Einstellungen → Geräte & Dienste → Zigbee (ZHA) → „Gerät hinzufügen“, dann am Fühler den "
    "Isolierstreifen der Batterie ziehen: Beim ersten Einschalten koppelt er von selbst (Funk-Symbol im Display blinkt "
    "langsam, etwa 3 Minuten). Klappt es nicht: Batteriedeckel ab, die Taste darunter mit einer Büroklammer 5 Sekunden "
    "halten, bis das Funk-Symbol wieder blinkt. Am besten in der Nähe eines Zigbee-Geräts mit Netzstecker koppeln, einen "
    "Fühler nach dem anderen. Der Name in Home Assistant ist egal – die Integration findet die Fühler selbst."
)


# ---------------------------------------------------------------- Räume und Heizkörper

ETAGEN_WOERTER = {"kg": -1, "keller": -1, "ug": -1, "eg": 0, "erdgeschoss": 0, "og": 1, "1og": 1, "1.og": 1,
                  "obergeschoss": 1, "dg": 2, "dachgeschoss": 2, "2og": 2, "2.og": 2}
FUELLWOERTER = {"zimmer", "raum", "im", "in", "der", "die", "das", "und", "von", "am", "beim"}


def _etage_aus_text(text: str) -> int | None:
    for teil in re.split(r"[\s,;|/()]+", text.lower()):
        if teil in ETAGEN_WOERTER:
            return ETAGEN_WOERTER[teil]
    return None


def _teile(text: str) -> set[str]:
    return {t for t in re.split(r"[\s/,()|:-]+", text.lower()) if len(t) > 2 and t not in FUELLWOERTER}


def _passt(a: str, b: str) -> bool:
    """Gehören zwei Raumnamen zusammen? („Flur/Eingang“ ↔ „Eingang“, aber nicht „Emilys Zimmer“ ↔ „Sannes Zimmer“)."""
    a, b = (a or "").lower().strip(), (b or "").lower().strip()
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
    """Heizkörper ohne Funk-Thermostat aus der Einstellung: je Zeile „Name“, optional „| Etage“ und „| aus“."""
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


_CODE = re.compile(r"^[A-ZÄÖÜ]{1,3}\d{1,2}$")


def _ohne_code(name: str) -> str:
    """Gerätecode vorne weglassen („H3 Esstisch rechts“ → „Esstisch rechts“) – auf Dashboards ohne Codes."""
    kurz = re.sub(r"^[A-ZÄÖÜ]{1,3}\d{1,2}\s+", "", name.strip())
    return kurz or name


def _hk_name(D: Daten, trv: str) -> str:
    """Anzeigename eines Heizkörpers mit Funk-Thermostat: der Raum, bei mehreren im Raum „Raum – Bezeichnung“."""
    raum = D.bereiche.get(trv) or ""
    name = _ohne_code(D.name(trv))
    if not raum:
        return "Heizkörper" if _CODE.match(name) else name
    im_raum = sorted(t for t in D.liste("thermostate") if (D.bereiche.get(t) or "") == raum)
    if len(im_raum) <= 1:
        return raum
    # „Wohnzimmer Fenster“ im Raum Wohnzimmer → „Fenster“; nur ein Code („H4“) → „Heizkörper 2“
    kurz = re.sub(rf"^{re.escape(raum)}[\s\-–:]+", "", name, flags=re.IGNORECASE).strip() or name
    if _CODE.match(kurz) or _passt(raum, kurz):
        kurz = f"Heizkörper {im_raum.index(trv) + 1}" if trv in im_raum else "Heizkörper"
    return f"{raum} – {kurz}"


def heizkoerper_liste(D: Daten) -> list[dict[str, Any]]:
    """Alle beheizten Heizkörper: mit Funk-Thermostat und ohne (aus der Einstellung)."""
    hks = []
    for trv in D.liste("thermostate"):
        raum = D.bereiche.get(trv) or ""
        hks.append({"name": _hk_name(D, trv), "trv": trv, "raum": raum, "etage": D.etagen.get(raum, 0)})
    for h in heizkoerper_ohne(D):
        if not h["aus"]:
            hks.append({"name": h["name"], "trv": None, "raum": h["bereich"] or h["name"], "etage": h["etage"]})
    return hks


def _fuehler_in(D: Daten, raum: str | None) -> str | None:
    """Raumfühler (Einstellung „Raumfühler“) im Raum."""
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


def _hat_raumtemperatur(D: Daten, h: dict[str, Any]) -> bool:
    """Raum mit Raumfühler oder Funk-Thermostat (misst selbst) – der Raumluft-Fühler geht in Räume ohne beides."""
    return bool(_fuehler_in(D, h.get("raum")) or h.get("trv"))


def kandidaten(D: Daten) -> list[str]:
    """Anlegefühler: aus der Einstellung und von der Integration gefundene (Modell SNZB-02LD)."""
    ids: list[str] = []
    for eid in [*D.liste("messfuehler"), *(D.meta.get("fuehler") or [])]:
        if eid and eid not in ids:
            ids.append(eid)
    return ids


def testtemp(D: Daten, z: dict[str, Any] | None = None) -> float:
    return float((z or {}).get("testtemp") or zahl(D.c("test_temperatur")) or STANDARD_TESTTEMP)


def testraum(D: Daten) -> str:
    return str(D.c("test_raum") or "").strip() or "Wohnzimmer"


def test_heizkoerper(D: Daten) -> dict[str, Any] | None:
    """Der Heizkörper, der beim Flur-Test zugedreht wird (Einstellung, sonst ein Flur/Eingang ohne Funk-Thermostat)."""
    name = str(D.c("test_heizkoerper") or "").strip()
    liste = [h for h in heizkoerper_ohne(D) if not h["aus"]]
    if name:
        for h in liste:
            if _passt(h["name"], name):
                return h
        return {"name": name, "etage": 0, "bereich": bereich_zu(D, name), "aus": False}
    for h in liste:
        n = h["name"].lower()
        if any(w in n for w in ("flur", "eingang", "diele")) and "keller" not in n:
            return h
    return None


# ---------------------------------------------------------------- Plan


def _position(nr: int, i: int, hk: dict[str, Any], seite: str) -> dict[str, Any]:
    return {"id": f"r{nr}p{i}", "hk": hk["name"], "trv": hk.get("trv"), "raum": hk.get("raum") or hk["name"],
            "etage": hk.get("etage", 0), "seite": seite, "fuehler": None}


def plan_erstellen(D: Daten, anzahl: int | None = None) -> list[dict[str, Any]]:
    """Runden: zuerst der Flur-Test (Test-Raum + Test-Heizkörper), dann der Rundgang über alle übrigen Heizkörper."""
    k = len(kandidaten(D))
    n = max(2, anzahl or (k if k >= 2 else 7))
    alle = heizkoerper_liste(D)
    raum = testraum(D)
    test = test_heizkoerper(D)
    im_raum = [h for h in alle if h["raum"] and _passt(h["raum"], raum) and not (test and _passt(h["name"], test["name"]))]
    runden: list[dict[str, Any]] = []
    gemessen: set[str] = set()
    if im_raum and test:
        test_hk = {"name": test["name"], "trv": None, "raum": test["bereich"] or test["name"], "etage": test["etage"]}
        platz = n - 1
        auswahl: list[tuple[dict[str, Any], str]] = []
        for seite in ("VL", "RL"):
            for h in im_raum:
                if platz > 0:
                    auswahl.append((h, seite))
                    platz -= 1
        auswahl.append((test_hk, "VL"))
        if platz > 0:
            auswahl.append((test_hk, "RL"))
        reihenfolge = [h["name"] for h in im_raum] + [test_hk["name"]]
        auswahl.sort(key=lambda p: (reihenfolge.index(p[0]["name"]), p[1] != "VL"))
        runden.append({
            "nr": 1, "art": "flurtest", "titel": f"Flur-Test: {raum} und {test['name']}",
            "testraum": raum, "test_hk": test_hk["name"],
            "positionen": [_position(1, i, h, s) for i, (h, s) in enumerate(auswahl)],
            "abschnitte": [
                {"key": "A1", "titel": f"{test['name']} wie immer", "aufgabe": None},
                {"key": "B", "titel": f"{test['name']} zu",
                 "aufgabe": f"Jetzt den Thermostatkopf am Heizkörper **{test['name']}** ganz zudrehen (✱ bzw. 0)."},
                {"key": "A2", "titel": f"{test['name']} wieder auf",
                 "aufgabe": f"Jetzt den Thermostatkopf am Heizkörper **{test['name']}** wieder auf die gewohnte Stufe drehen."},
            ],
            "abschnitt": 0,
        })
        gemessen = {h["name"] for h in im_raum} | {test_hk["name"]}
    rest = [h for h in alle if h["name"] not in gemessen]
    rest.sort(key=lambda h: (-int(h.get("etage") or 0), h["name"]))
    pro = max(1, n // 2)  # je Heizkörper 2 Fühler; ein freier Fühler misst die Raumluft
    for i in range(0, len(rest), pro):
        gruppe = rest[i:i + pro]
        nr = len(runden) + 1
        auswahl = []
        for h in gruppe:
            auswahl.append((h, "VL"))
            if len(auswahl) < n:
                auswahl.append((h, "RL"))
        if len(auswahl) < n:
            ohne = next((h for h in gruppe if not _hat_raumtemperatur(D, h)), None)
            if ohne:
                auswahl.append((ohne, "LUFT"))
        nr_rundgang = nr - (1 if runden and runden[0]["art"] == "flurtest" else 0)
        runden.append({
            "nr": nr, "art": "rundgang", "titel": f"Rundgang {nr_rundgang}: {aufzaehlung([h['name'] for h in gruppe])}",
            "positionen": [_position(nr, j, h, s) for j, (h, s) in enumerate(auswahl)],
            "abschnitte": [{"key": "M", "titel": "Messung mit offenen Ventilen", "aufgabe": None}],
            "abschnitt": 0,
        })
    return runden


# ---------------------------------------------------------------- Zustand


def neu() -> dict[str, Any]:
    return {"version": ZUSTAND_VERSION, "phase": "aus", "runde": 0, "runden": [], "gesichert": {}, "testtemp": None,
            "verlauf": [], "zuordnung": {}}


def gueltig(z: Any) -> dict[str, Any]:
    """Gespeicherter Zustand – ältere Formate (Messung mit umgesetzten Thermostaten) werden verworfen."""
    if isinstance(z, dict) and z.get("version") == ZUSTAND_VERSION and z.get("phase") in PHASEN:
        z.setdefault("verlauf", [])
        z.setdefault("gesichert", {})
        z.setdefault("zuordnung", {})
        return z
    return neu()


def _runde(z: dict[str, Any]) -> dict[str, Any] | None:
    nr = z.get("runde", 0)
    runden = z.get("runden") or []
    return runden[nr - 1] if 0 < nr <= len(runden) else None


def _iso(s: Any) -> dt.datetime | None:
    if not s:
        return None
    try:
        return dt.datetime.fromisoformat(str(s))
    except ValueError:
        return None


def _notiz(z: dict[str, Any], jetzt: str, text: str) -> None:
    z["verlauf"] = [*(z.get("verlauf") or []), {"zeit": jetzt, "text": text}][-30:]


def _werte(D: Daten) -> dict[str, float]:
    return {e: w for e in kandidaten(D) if (w := D.wert(e)) is not None}


def _zuordnung_starten(D: Daten, z: dict[str, Any]) -> None:
    runde = _runde(z)
    if runde is None:
        return
    for p in runde["positionen"]:
        p["fuehler"] = None
        p.pop("erkannt", None)
    if not runde.get("alle_positionen"):
        runde["alle_positionen"] = [dict(p) for p in runde["positionen"]]
    else:
        runde["positionen"] = [dict(p) for p in runde["alle_positionen"]]
    z["phase"] = "zuordnung"
    z["zuordnung"] = {"basis": _werte(D)}


def _offene(runde: dict[str, Any]) -> list[dict[str, Any]]:
    return [p for p in runde["positionen"] if not p.get("fuehler")]


def fuehler_wert(z: dict[str, Any], eid: str, wert: float | None, jetzt: str) -> tuple[dict[str, Any], str | None]:
    """Live-Wert eines Anlegefühlers. Beim Zuordnen: der angewärmte Fühler bekommt die nächste offene Messstelle."""
    z = gueltig(z)
    if z.get("phase") != "zuordnung" or wert is None:
        return z, None
    runde = _runde(z)
    if runde is None or any(p.get("fuehler") == eid for p in runde["positionen"]):
        return z, None
    basis = z.setdefault("zuordnung", {}).setdefault("basis", {})
    alt = zahl(basis.get(eid))
    if alt is None or wert < alt:
        basis[eid] = wert
        return z, None
    if wert - alt < WARM_SCHWELLE:
        return z, None
    offen = _offene(runde)
    if not offen:
        return z, None
    p = offen[0]
    p["fuehler"] = eid
    p["erkannt"] = jetzt
    basis.pop(eid, None)
    meldung = f"Erkannt: Fühler für {p['hk']} – {SEITEN[p['seite']]}."
    if len(offen) == 1:
        z["phase"] = "bereit"
        meldung += " Alle Messstellen haben jetzt einen Fühler."
    _notiz(z, jetzt, meldung)
    return z, meldung


# ---------------------------------------------------------------- Schritte


def schritt(D: Daten, z: dict[str, Any], aktion: str) -> tuple[dict[str, Any], list[dict[str, Any]], str]:
    """Nächster Schritt der Messung. Liefert (neuer Zustand, Aktionen für Home Assistant, Meldung)."""
    z = gueltig(z)
    phase = z["phase"]
    jetzt = D.jetzt.isoformat()
    runde = _runde(z)

    if aktion == "abbrechen":
        if phase not in LAUFEND:
            return z, [], "Es läuft keine Messung."
        if runde and phase in ("messen", "warten") and not runde.get("ergebnis_fertig"):
            runde["ergebnis"] = bewerten(D, z, runde)
        z["phase"] = "abgebrochen"
        z["beendet"] = jetzt
        _notiz(z, jetzt, "Messung abgebrochen")
        return z, [{"art": "wiederherstellen"}], "Messung abgebrochen – Thermostate und Regler sind wieder wie vorher."

    if aktion == "starten":
        if phase in LAUFEND:
            return z, [], "Die Messung läuft bereits."
        k = len(kandidaten(D))
        if k < 2:
            return z, [], (f"Erst mindestens zwei Anlegefühler koppeln (gefunden: {k}) – Anleitung unten. "
                           "Danach erscheint „Messung starten“.")
        z = neu()
        z["runden"] = plan_erstellen(D, k)
        z["plan_fuehler"] = k
        if not z["runden"]:
            return z, [], "Keine Heizkörper gefunden – bitte in den Optionen Thermostate und Heizkörper ohne Thermostat eintragen."
        z["testtemp"] = testtemp(D)
        z["gestartet"] = jetzt
        z["runde"] = 1
        _zuordnung_starten(D, z)
        _notiz(z, jetzt, "Messung gestartet – Fühler zuordnen")
        return z, [], "Messung gestartet – jetzt die Fühler nacheinander anwärmen und anbringen."

    if aktion == "neu_zuordnen":
        if phase not in ("zuordnung", "bereit"):
            return z, [], "Neu zuordnen geht nur vor dem Messen."
        _zuordnung_starten(D, z)
        return z, [], "Zuordnung zurückgesetzt – bitte die Fühler noch einmal nacheinander anwärmen."

    if aktion == "beenden":
        if phase not in LAUFEND:
            return z, [], "Es läuft keine Messung."
        if runde and phase in ("messen", "warten") and not runde.get("ergebnis_fertig"):
            runde["ergebnis"] = bewerten(D, z, runde)
            runde["ende"] = jetzt
        return _abschliessen(D, z, [{"art": "wiederherstellen"}])

    if aktion == "rundgang" and phase == "zwischenergebnis":
        aktion = "weiter"
    if aktion != "weiter":
        return z, [], f"Unbekannte Aktion „{aktion}“."
    if runde is None:
        return schritt(D, z, "starten")

    if phase == "zuordnung":
        belegt = [p for p in runde["positionen"] if p.get("fuehler")]
        if len(belegt) < 2:
            return z, [], "Erst mindestens zwei Fühler zuordnen (Metallspitze in der Hand anwärmen)."
        runde["positionen"] = belegt
        z["phase"] = "bereit"
        return z, [], "Zuordnung übernommen – jetzt anbringen und „Messung starten“."

    if phase == "bereit":
        aktionen = _sichern_und_stellen(D, z, runde)
        runde["start"] = jetzt
        runde["abschnitt"] = 0
        runde["abschnitte"][0]["start"] = jetzt
        z["phase"] = "messen"
        _notiz(z, jetzt, f"{runde['titel']}: {runde['abschnitte'][0]['titel']} gestartet")
        return z, aktionen, f"Messung läuft: {runde['abschnitte'][0]['titel']}."

    if phase == "messen":
        f = fortschritt(D, runde)
        if f["heizstunden"] < FRUEH_HEIZSTUNDEN:
            return z, [], (f"Noch zu wenig Messzeit ({de(f['heizstunden'], 1)} h mit warmem Heizkreis, mindestens "
                           f"{de(FRUEH_HEIZSTUNDEN, 0)} h) – bitte noch etwas warten.")
        return _abschnitt_ende(D, z, runde)

    if phase == "warten":
        ab = runde["abschnitte"][runde["abschnitt"]]
        ab["start"] = jetzt
        z["phase"] = "messen"
        _notiz(z, jetzt, f"{runde['titel']}: {ab['titel']} gestartet")
        return z, [], f"Danke! Jetzt läuft: {ab['titel']} (mindestens {de(MIN_STUNDEN, 0)} h)."

    if phase == "zwischenergebnis":
        nr = z["runde"] + 1
        if nr > len(z["runden"]):
            return _abschliessen(D, z, [])
        z["runde"] = nr
        _zuordnung_starten(D, z)
        _notiz(z, jetzt, f"{z['runden'][nr - 1]['titel']}: Fühler umsetzen")
        return z, [], f"{z['runden'][nr - 1]['titel']}: Fühler umsetzen und neu zuordnen."

    return z, [], "Nichts zu tun."


def anpassen(D: Daten, z: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    """Vor dem ersten Messen: Plan an die Zahl der gekoppelten Fühler anpassen (z. B. 6 statt 7, oder später gekoppelte).

    Schon zugeordnete Fühler behalten ihre Messstelle, wenn es sie im neuen Plan noch gibt.
    """
    z = gueltig(z)
    if z.get("phase") not in ("zuordnung", "bereit") or z.get("runde") != 1 or not z.get("runden"):
        return z, None
    if any(r.get("start") for r in z["runden"]):
        return z, None
    k = len(kandidaten(D))
    if k < 2 or k == z.get("plan_fuehler"):
        return z, None
    plan = plan_erstellen(D, k)
    if not plan:
        return z, None
    alt = z["runden"][0]
    belegt = {(p["hk"], p["seite"]): p for p in alt["positionen"] if p.get("fuehler")}
    erste = plan[0]
    erste["alle_positionen"] = [dict(p) for p in erste["positionen"]]
    vergeben: set[str] = set()
    for p in erste["positionen"]:
        b = belegt.get((p["hk"], p["seite"]))
        if b and b["fuehler"] not in vergeben:
            p["fuehler"], p["erkannt"] = b["fuehler"], b.get("erkannt")
            vergeben.add(b["fuehler"])
    z["runden"] = plan
    z["plan_fuehler"] = k
    z["phase"] = "zuordnung" if _offene(erste) else "bereit"
    basis = z.setdefault("zuordnung", {}).setdefault("basis", {})
    for eid, wert in _werte(D).items():
        if eid not in vergeben:
            basis.setdefault(eid, wert)
    meldung = f"Plan an {k} Anlegefühler angepasst: {len(erste['positionen'])} Messstellen in Runde 1."
    _notiz(z, D.jetzt.isoformat(), meldung)
    return z, meldung


def auto(D: Daten, z: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]], str | None]:
    """Stündlich: Zwischenstand aktualisieren; ist ein Abschnitt fertig, geht es weiter (bzw. wartet auf dich)."""
    z = gueltig(z)
    if z["phase"] != "messen":
        return z, [], None
    runde = _runde(z)
    if runde is None:
        return z, [], None
    f = fortschritt(D, runde)
    runde["abschnitte"][runde["abschnitt"]]["fortschritt"] = f
    runde["zwischenstand"] = bewerten(D, z, runde)
    if f["fertig"]:
        return _abschnitt_ende(D, z, runde)
    return z, [], None


def _abschnitt_ende(D: Daten, z: dict[str, Any], runde: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]], str]:
    jetzt = D.jetzt.isoformat()
    i = runde["abschnitt"]
    ab = runde["abschnitte"][i]
    ab["fortschritt"] = fortschritt(D, runde)
    ab["ende"] = jetzt
    _notiz(z, jetzt, f"{runde['titel']}: {ab['titel']} fertig")
    if i + 1 < len(runde["abschnitte"]):
        runde["abschnitt"] = i + 1
        naechster = runde["abschnitte"][i + 1]
        runde["zwischenstand"] = bewerten(D, z, runde)
        if naechster.get("aufgabe"):
            z["phase"] = "warten"
            return z, [], re.sub(r"\*\*", "", naechster["aufgabe"]) + " Danach „Erledigt“ tippen."
        naechster["start"] = jetzt
        return z, [], f"Weiter mit: {naechster['titel']}."
    runde["ende"] = jetzt
    runde["ergebnis"] = bewerten(D, z, runde)
    runde["ergebnis_fertig"] = True
    aktionen = _wiederherstellen_runde(z, runde)
    if z["runde"] < len(z["runden"]):
        z["phase"] = "zwischenergebnis"
        return z, aktionen, f"{runde['titel']} ist fertig – das Ergebnis steht im Bereich Heizkörper-Messung."
    return _abschliessen(D, z, aktionen)


def _abschliessen(D: Daten, z: dict[str, Any], aktionen: list[dict[str, Any]]) -> tuple[dict[str, Any], list[dict[str, Any]], str]:
    jetzt = D.jetzt.isoformat()
    z["phase"] = "fertig"
    z["beendet"] = jetzt
    z["zusammenfassung"] = gesamturteil(z)
    _notiz(z, jetzt, "Messung fertig")
    return z, aktionen, "Messung fertig – Ergebnis siehe Bereich Heizkörper-Messung. Thermostate und Regler sind wieder wie vorher."


# ---------------------------------------------------------------- Thermostate und Regler


def _runde_trvs(runde: dict[str, Any]) -> list[str]:
    trvs: list[str] = []
    for p in runde.get("positionen", []):
        if p.get("trv") and p["seite"] != "LUFT" and p["trv"] not in trvs:
            trvs.append(p["trv"])
    return trvs


def _slug(text: str) -> str:
    t = text.lower().replace("ä", "a").replace("ö", "o").replace("ü", "u").replace("ß", "ss")
    return re.sub(r"[^a-z0-9]+", "_", t).strip("_")


def _runde_regler(D: Daten, runde: dict[str, Any]) -> list[str]:
    """Regler-Schalter (z. B. Thermosmart „Aktive Steuerung“) der Räume, deren Thermostate gemessen werden."""
    raeume = {D.bereiche.get(t) or "" for t in _runde_trvs(runde)} - {""}
    schalter = []
    for s in D.liste("regler_schalter"):
        b = D.bereiche.get(s, "")
        if (b and any(_passt(b, r) for r in raeume)) or any(_slug(r) and _slug(r) in s for r in raeume):
            schalter.append(s)
    return schalter


def _sichern_und_stellen(D: Daten, z: dict[str, Any], runde: dict[str, Any]) -> list[dict[str, Any]]:
    g = z.setdefault("gesichert", {})
    g.setdefault("schalter", {})
    g.setdefault("solltemp", {})
    aktionen: list[dict[str, Any]] = []
    schalter = _runde_regler(D, runde)
    for s in schalter:
        g["schalter"].setdefault(s, D.zustand(s))
        if D.zustand(s) == "on":
            aktionen.append({"art": "schalter", "entity_id": s, "an": False})
    t = testtemp(D, z)
    trvs = _runde_trvs(runde)
    for trv in trvs:
        g["solltemp"].setdefault(trv, zahl(D.attr(trv, "temperature")))
        aktionen.append({"art": "solltemp", "entity_id": trv, "wert": t})
    runde["gestellt"] = {"trvs": trvs, "schalter": schalter}
    return aktionen


def _zurueck(eid: str, art: str, wert: Any) -> dict[str, Any] | None:
    if art == "schalter":
        return {"art": "schalter", "entity_id": eid, "an": wert == "on"} if wert in ("on", "off") else None
    w = zahl(wert)
    if w is None:
        return None
    if w <= 7.5:  # FRITZ!: „AUS“ wird als 0 gemeldet
        return {"art": "aus", "entity_id": eid}
    return {"art": "solltemp", "entity_id": eid, "wert": w}


def _wiederherstellen_runde(z: dict[str, Any], runde: dict[str, Any]) -> list[dict[str, Any]]:
    g = z.get("gesichert") or {}
    gestellt = runde.get("gestellt") or {}
    aktionen = []
    for s in gestellt.get("schalter", []):
        if (a := _zurueck(s, "schalter", (g.get("schalter") or {}).pop(s, None))) is not None:
            aktionen.append(a)
    for trv in gestellt.get("trvs", []):
        if (a := _zurueck(trv, "solltemp", (g.get("solltemp") or {}).pop(trv, None))) is not None:
            aktionen.append(a)
    return aktionen


def wiederherstellen_aktionen(z: dict[str, Any]) -> list[dict[str, Any]]:
    """Alles zurück, was noch verstellt ist (Abbrechen, Beenden)."""
    g = (z or {}).get("gesichert") or {}
    aktionen = []
    for s, wert in (g.get("schalter") or {}).items():
        if (a := _zurueck(s, "schalter", wert)) is not None:
            aktionen.append(a)
    for trv, wert in (g.get("solltemp") or {}).items():
        if (a := _zurueck(trv, "solltemp", wert)) is not None:
            aktionen.append(a)
    return aktionen


def durchsetzen(D: Daten, z: dict[str, Any]) -> list[dict[str, Any]]:
    """Alle 5 Minuten: gemessene Thermostate auf der Mess-Solltemperatur halten, Raum-Regler pausiert lassen."""
    z = gueltig(z)
    if z["phase"] not in ("messen", "warten"):
        return []
    runde = _runde(z)
    if runde is None:
        return []
    gestellt = runde.get("gestellt") or {}
    t = testtemp(D, z)
    aktionen = []
    for trv in gestellt.get("trvs", []):
        if not D.verfuegbar(trv) or D.zustand(trv) == "off":
            continue
        soll = zahl(D.attr(trv, "temperature"))
        if soll is None or abs(soll - t) >= 0.4:
            aktionen.append({"art": "solltemp", "entity_id": trv, "wert": t})
    for s in gestellt.get("schalter", []):
        if D.zustand(s) == "on":
            aktionen.append({"art": "schalter", "entity_id": s, "an": False})
    return aktionen


def raeume_im_test(D: Daten) -> set[str]:
    """Räume, deren Thermostate gerade für die Messung festgehalten werden."""
    z = gueltig(D.messung)
    if z["phase"] not in ("messen", "warten"):
        return set()
    runde = _runde(z)
    return {D.bereiche.get(t) or "" for t in ((runde or {}).get("gestellt") or {}).get("trvs", [])} - {""}


# ---------------------------------------------------------------- Messdaten


def heizfenster(D: Daten, start: dt.datetime, ende: dt.datetime) -> list[dt.datetime]:
    """5-Minuten-Zeitpunkte, in denen der Heizkreis warmes Wasser liefert (und die Wärmepumpe nicht abtaut)."""
    hk = D.c("hk_vorlauf_ist") or D.c("wp_vorlauf")
    if not hk or ende <= start:
        return []
    abt = ([(v, b, 1.0 if (zz or "").lower() == "on" else 0.0) for v, b, zz, _ in D.segmente(D.c("abtauen"), start, ende)]
           if D.c("abtauen") else [])
    fenster = []
    for zl in D.fuenfzeilen(hk, start, ende):
        if zl.mittel is None or zl.mittel < RAUM_ANNAHME + HEIZ_ABSTAND:
            continue
        if abt and wert_um(abt, zl.start + dt.timedelta(minutes=2, seconds=30)) == 1.0:
            continue
        fenster.append(zl.start)
    return fenster


def _fenster_mittel(D: Daten, eid: str | None, fenster: list[dt.datetime]) -> float | None:
    if not eid or not fenster:
        return None
    werte = {z.start: z.mittel for z in D.fuenfzeilen(eid, fenster[0], fenster[-1] + dt.timedelta(minutes=5)) if z.mittel is not None}
    w = [werte[t] for t in fenster if t in werte]
    return sum(w) / len(w) if len(w) >= MIN_FENSTER else None


def _abschnitt_zeit(D: Daten, ab: dict[str, Any]) -> tuple[dt.datetime | None, dt.datetime]:
    return _iso(ab.get("start")), _iso(ab.get("ende")) or D.jetzt


def fortschritt(D: Daten, runde: dict[str, Any]) -> dict[str, Any]:
    ab = runde["abschnitte"][runde.get("abschnitt", 0)]
    start, ende = _abschnitt_zeit(D, ab)
    if not start:
        return {"stunden": 0.0, "heizstunden": 0.0, "anteil": 0.0, "fertig": False, "rest_stunden": None,
                "text": "noch nicht gestartet"}
    stunden = max(0.0, (ende - start).total_seconds() / 3600)
    heiz = len(heizfenster(D, start + EINLAUF, ende)) * 5 / 60
    fertig = (stunden >= MIN_STUNDEN and heiz >= MIN_HEIZSTUNDEN) or stunden >= MAX_STUNDEN
    anteil = 1.0 if fertig else min(1.0, stunden / MIN_STUNDEN) * 0.6 + min(1.0, heiz / MIN_HEIZSTUNDEN) * 0.4
    rest = None if fertig else max(MIN_STUNDEN - stunden, 0.0)
    text = (f"{de(stunden, 1)} von mindestens {de(MIN_STUNDEN, 0)} h, davon {de(heiz, 1)} h mit warmem Heizkreis "
            f"(mindestens {de(MIN_HEIZSTUNDEN, 0)} h)")
    if stunden >= MAX_STUNDEN and heiz < MIN_HEIZSTUNDEN:
        text += " – es wurde kaum geheizt, das Ergebnis ist unsicher"
    return {"stunden": round(stunden, 2), "heizstunden": round(heiz, 2), "anteil": round(anteil, 3), "fertig": fertig,
            "rest_stunden": None if rest is None else round(rest, 1), "text": text}


def _raum_temp(D: Daten, runde: dict[str, Any], p: dict[str, Any], start: dt.datetime, ende: dt.datetime,
               fenster: list[dt.datetime]) -> tuple[float, str]:
    for q in runde["positionen"]:
        if q["seite"] == "LUFT" and q.get("fuehler") and _passt(q["raum"], p["raum"]):
            w = _fenster_mittel(D, q["fuehler"], fenster)
            if w is not None:
                return w, "Raumluft-Fühler"
    f = _fuehler_in(D, p["raum"])
    if f and (w := D.mittelwert(f, start, ende)) is not None:
        return w, D.name(f)
    if p.get("trv"):
        t = (D.geschwister.get(p["trv"]) or {}).get("temp")
        if t and (w := D.mittelwert(t, start, ende)) is not None:
            return w, "Thermostat"
        if (w := zahl(D.attr(p["trv"], "current_temperature"))) is not None:
            return w, "Thermostat"
    return RAUM_ANNAHME, "geschätzt"


def _starts_je_stunde(D: Daten, start: dt.datetime, ende: dt.datetime) -> float | None:
    eid = D.c("verdichter")
    if not eid:
        return None
    seg = D.segmente(eid, start, ende)
    if not seg:
        return None
    starts = sum(1 for i, (_, _, z, _) in enumerate(seg) if (z or "").lower() == "on" and i > 0
                 and (seg[i - 1][2] or "").lower() != "on")
    stunden = max(0.5, (ende - start).total_seconds() / 3600)
    return starts / stunden


def _abschnitt_werte(D: Daten, z: dict[str, Any], runde: dict[str, Any], ab: dict[str, Any]) -> dict[str, Any] | None:
    start, ende = _abschnitt_zeit(D, ab)
    if not start:
        return None
    fenster = heizfenster(D, start + EINLAUF, ende)
    if len(fenster) < MIN_FENSTER:
        return {"fenster": len(fenster), "zu_wenig": True, "hks": {}}
    hk_id = D.c("hk_vorlauf_ist") or D.c("wp_vorlauf")
    thk = _fenster_mittel(D, hk_id, fenster)
    hks: dict[str, dict[str, Any]] = {}
    for p in runde["positionen"]:
        if p["seite"] == "LUFT" or not p.get("fuehler"):
            continue
        h = hks.setdefault(p["hk"], {"trv": p.get("trv"), "raum": p["raum"]})
        h[p["seite"].lower()] = _fenster_mittel(D, p["fuehler"], fenster)
    t_test = testtemp(D, z)
    for name, h in hks.items():
        p0 = next(p for p in runde["positionen"] if p["hk"] == name)
        traum, quelle = _raum_temp(D, runde, p0, start, ende, fenster)
        h["traum"], h["traum_quelle"] = traum, quelle
        vl, rl = h.get("vl"), h.get("rl")
        if vl is not None and rl is not None and rl > vl + 0.5:
            h["vl"], h["rl"], h["getauscht"] = rl, vl, True
            vl, rl = rl, vl
        if thk is not None and vl is not None and thk - traum >= 5:
            h["ankommen"] = max(0.0, min(1.2, (vl - traum) / (thk - traum)))
        if vl is not None and rl is not None:
            h["spreizung"] = vl - rl
        if h.get("trv"):
            h["satt"] = traum >= t_test - 0.5
    wp_spreizung = None
    if D.c("wp_vorlauf") and D.c("wp_ruecklauf"):
        vor, rueck = _fenster_mittel(D, D.c("wp_vorlauf"), fenster), _fenster_mittel(D, D.c("wp_ruecklauf"), fenster)
        if vor is not None and rueck is not None:
            wp_spreizung = vor - rueck
    return {"fenster": len(fenster), "thk": thk, "hks": hks, "starts_h": _starts_je_stunde(D, start + EINLAUF, ende),
            "wp_spreizung": wp_spreizung}


# ---------------------------------------------------------------- Bewertung


def _detail(h: dict[str, Any], thk: float | None) -> str:
    teile = []
    if h.get("vl") is not None:
        teile.append(f"Vorlauf {de(h['vl'])} °C")
    if h.get("rl") is not None:
        teile.append(f"Rücklauf {de(h['rl'])} °C")
    if h.get("traum") is not None:
        teile.append(f"Raum {de(h['traum'])} °C" + (" (geschätzt)" if h.get("traum_quelle") == "geschätzt" else ""))
    if thk is not None:
        teile.append(f"Heizkreis {de(thk)} °C")
    return " · ".join(teile)


def _urteil(h: dict[str, Any]) -> tuple[str, str, str, str]:
    """(Stufe, Titel, Text, Empfehlung) für einen Heizkörper aus Ankommen und Spreizung."""
    a, sp = h.get("ankommen"), h.get("spreizung")
    if a is None:
        return ("info", "Zu wenig Daten", "Für diesen Heizkörper kamen nicht genug Messwerte zusammen.",
                "Prüfen, ob der Fühler noch Werte schickt (Batterie, Funk), und die Runde wiederholen.")
    sp_text = f", Spreizung {de(sp)} K" if sp is not None else ""
    satt = (" Der Raum war dabei zeitweise so warm wie die Mess-Solltemperatur – dann schließt das Thermostat, und es kommt "
            "zwangsläufig weniger an.") if h.get("satt") else ""
    if a < 0.3:
        return ("warnung", "Kommt kaum Wärme an",
                f"Am Zulauf kommen nur {prozent(a)} der Heizkreis-Vorlauftemperatur an{sp_text} – das Wasser fließt fast nicht.{satt}",
                "Thermostatkopf abschrauben: Der Ventilstift muss sich leicht eindrücken lassen und von selbst zurückkommen "
                "(klemmt er, vorsichtig mit einer Zange bewegen). Voreinstellung am Ventil auf die höchste Stufe, "
                "Rücklaufverschraubung ganz öffnen, entlüften.")
    if a < 0.55 or (sp is not None and sp > 18):
        return ("warnung", "Bekommt zu wenig warmes Wasser",
                f"Am Zulauf kommen {prozent(a)} der Heizkreis-Vorlauftemperatur an{sp_text}.{satt}",
                "Entlüften, Voreinstellung am Ventil eine Stufe höher (oder ganz auf), Rücklaufverschraubung prüfen. "
                "Heizkörper mit sehr kleiner Spreizung an anderer Stelle eine Stufe drosseln – dann bleibt mehr Wasser für diesen.")
    if a < 0.8 or (sp is not None and sp > 12):
        return ("hinweis", "Knapp versorgt",
                f"Am Zulauf kommen {prozent(a)} der Heizkreis-Vorlauftemperatur an{sp_text}.{satt}",
                "Voreinstellung eine Stufe höher. Senkt man die Heizkurve, wird es hier zuerst knapp.")
    if sp is not None and sp < 3:
        return ("info", "Gut versorgt, viel Durchfluss",
                f"Am Zulauf kommen {prozent(a)} an, die Spreizung ist mit {de(sp)} K klein – hier fließt viel Wasser.",
                "Für die Wärmepumpe ist das günstig. Nur wenn andere Heizkörper zu wenig bekommen: hier die Voreinstellung "
                "eine Stufe kleiner.")
    return ("ok", "Gut versorgt", f"Am Zulauf kommen {prozent(a)} der Heizkreis-Vorlauftemperatur an{sp_text}.", "Nichts ändern.")


def bewerten(D: Daten, z: dict[str, Any], runde: dict[str, Any]) -> dict[str, Any]:
    """Ergebnis einer Runde (auch als Zwischenstand während der Messung)."""
    werte = {ab["key"]: _abschnitt_werte(D, z, runde, ab) for ab in runde["abschnitte"] if ab.get("start")}
    if runde["art"] == "flurtest":
        return _bewerten_flurtest(runde, werte)
    return _bewerten_rundgang(runde, werte)


def _kompakt(werte: dict[str, Any]) -> dict[str, Any]:
    def r(x: Any) -> Any:
        if isinstance(x, float):
            return round(x, 3)
        if isinstance(x, dict):
            return {k: r(v) for k, v in x.items()}
        return x
    return {k: r(v) for k, v in werte.items() if v is not None}


def _bewerten_rundgang(runde: dict[str, Any], werte: dict[str, Any]) -> dict[str, Any]:
    w = werte.get("M") or {}
    zeilen = []
    for name, h in (w.get("hks") or {}).items():
        stufe, titel, text, tipp = _urteil(h)
        if h.get("getauscht"):
            text += " (Vor- und Rücklauf-Fühler waren vertauscht – schon korrigiert.)"
        zeilen.append({"heizkoerper": name, "thermostat_name": _detail(h, w.get("thk")), "stufe": stufe, "titel": titel,
                       "text": text, "empfehlung": tipp, "ankommen": h.get("ankommen"), "spreizung": h.get("spreizung")})
    if w.get("zu_wenig"):
        fazit = {"stufe": "info", "titel": "Noch zu wenig Messwerte",
                 "text": "Der Heizkreis war bisher zu selten warm – die Messung braucht noch Zeit.", "was_tun": []}
    else:
        schlecht = [zl["heizkoerper"] for zl in zeilen if zl["stufe"] == "warnung"]
        knapp = [zl["heizkoerper"] for zl in zeilen if zl["stufe"] == "hinweis"]
        if schlecht:
            fazit = {"stufe": "warnung", "titel": f"{aufzaehlung(schlecht)} bekommt zu wenig",
                     "text": f"Bei {aufzaehlung(schlecht)} kommt zu wenig warmes Wasser an.", "was_tun": []}
        elif knapp:
            fazit = {"stufe": "hinweis", "titel": f"{aufzaehlung(knapp)} knapp versorgt",
                     "text": f"{aufzaehlung(knapp)} ist knapp versorgt, die übrigen gut.", "was_tun": []}
        else:
            fazit = {"stufe": "ok", "titel": "Alle gemessenen Heizkörper gut versorgt",
                     "text": "An allen gemessenen Heizkörpern kommt genug warmes Wasser an.", "was_tun": []}
    return {"zeilen": zeilen, "fazit": fazit, "werte": _kompakt(werte)}


def _bewerten_flurtest(runde: dict[str, Any], werte: dict[str, Any]) -> dict[str, Any]:
    test, raum = runde["test_hk"], runde["testraum"]
    gut = {k: v for k, v in werte.items() if v and not v.get("zu_wenig")}
    a_keys = [k for k in ("A1", "A2") if k in gut]
    b = gut.get("B")
    namen: list[str] = []
    for p in runde["positionen"]:
        if p["hk"] != test and p["seite"] != "LUFT" and p["hk"] not in namen:
            namen.append(p["hk"])

    def a_mittel(name: str, key: str) -> float | None:
        return mittel(gut[k]["hks"].get(name, {}).get(key) for k in a_keys)

    def b_wert(name: str, key: str) -> float | None:
        return (b["hks"].get(name, {}).get(key) if b else None)

    zeilen = []
    a_alle, b_alle, deltas = [], [], []
    for name in namen:
        a_an, b_an = a_mittel(name, "ankommen"), b_wert(name, "ankommen")
        a_sp, b_sp = a_mittel(name, "spreizung"), b_wert(name, "spreizung")
        ref = gut[a_keys[0]]["hks"].get(name, {}) if a_keys else {}
        h = {**ref, "ankommen": a_an, "spreizung": a_sp,
             "satt": any(gut[k]["hks"].get(name, {}).get("satt") for k in a_keys)}
        stufe, titel, text, tipp = _urteil(h)
        eigen = stufe  # Versorgung mit offenem Test-Heizkörper – die zählt für den Abgleich
        abhaengig = False
        if a_an is not None:
            a_alle.append(a_an)
        if b_an is not None:
            b_alle.append(b_an)
        if a_an is not None and b_an is not None:
            deltas.append(a_an - b_an)
            text += f" Mit {test} zu: {prozent(b_an)}" + (f", Spreizung {de(b_sp)} K." if b_sp is not None else ".")
            if a_an - b_an >= 0.25:
                abhaengig = True
                stufe = "warnung"
                titel = f"Hängt am Heizkörper {test}"
                if eigen in ("ok", "info"):
                    tipp = f"Selbst gut versorgt, solange {test} offen ist – siehe Fazit."
        detail = (f"{test} offen: {prozent(a_an)} kommen an" + (f" · Spreizung {de(a_sp)} K" if a_sp is not None else "")
                  + (f" — {test} zu: {prozent(b_an)}" if b_an is not None else ""))
        zeilen.append({"heizkoerper": name, "thermostat_name": detail, "stufe": stufe, "titel": titel, "text": text,
                       "empfehlung": tipp, "ankommen": a_an, "ankommen_zu": b_an, "spreizung": a_sp,
                       "eigen": eigen, "abhaengig": abhaengig})

    flur_a, flur_b = a_mittel(test, "ankommen"), b_wert(test, "ankommen")
    flur_zu = flur_b is not None and flur_b < 0.35
    zeilen.append({"heizkoerper": test, "thermostat_name": (f"offen: {prozent(flur_a)} kommen an · zu: {prozent(flur_b)}"),
                   "stufe": "info" if flur_b is None or flur_zu else "hinweis",
                   "titel": "Test-Heizkörper" if flur_b is None or flur_zu else "War in Abschnitt B nicht ganz zu",
                   "text": (f"Mit offenem Ventil kamen {prozent(flur_a)} an." if flur_a is not None else "")
                   + ("" if flur_b is None else f" Zugedreht noch {prozent(flur_b)}."), "empfehlung": ""})

    was_tun: list[str] = []
    if not a_keys or b is None:
        fazit = {"stufe": "info", "titel": "Flur-Test noch nicht vollständig",
                 "text": "Es fehlen noch Messwerte mit offenem und mit zugedrehtem Heizkörper " + test + ".", "was_tun": []}
        return {"zeilen": zeilen, "fazit": fazit, "werte": _kompakt(werte)}

    a_m, b_m, d = mittel(a_alle), mittel(b_alle), mittel(deltas)
    thk_a = mittel(gut[k].get("thk") for k in a_keys)
    sp_a = mittel(gut[k].get("wp_spreizung") for k in a_keys)
    st_a = mittel(gut[k].get("starts_h") for k in a_keys)
    thk_b, sp_b, st_b = b.get("thk"), b.get("wp_spreizung"), b.get("starts_h")
    traum_a = mittel(gut[k]["hks"].get(n, {}).get("traum") for k in a_keys for n in namen)
    traum_b = mittel(b["hks"].get(n, {}).get("traum") for n in namen)
    satt = any(gut[k]["hks"].get(n, {}).get("satt") for k in a_keys for n in namen)

    if flur_b is not None and not flur_zu:
        fazit = {"stufe": "info", "titel": f"{test} war beim Test nicht ganz zu",
                 "text": f"Im Abschnitt „zu“ kamen am Heizkörper {test} noch {prozent(flur_b)} an – das Ventil war nicht dicht "
                 "geschlossen. Das Ergebnis ist deshalb unsicher.",
                 "was_tun": [f"Den Flur-Test wiederholen und den Thermostatkopf an {test} dabei ganz auf ✱/0 drehen."]}
    elif d is not None and d >= 0.25 and (b_m or 0) < 0.6:
        gesamt = ((sp_a is not None and sp_b is not None and sp_b >= sp_a + 2)
                  or (st_a is not None and st_b is not None and st_b >= st_a * 1.5 + 0.3)
                  or (thk_a is not None and thk_b is not None and thk_b < thk_a - 2))
        text = (f"Mit {test} offen kamen an den Heizkörpern im Raum {raum} im Mittel {prozent(a_m)} der Vorlauftemperatur an, "
                f"mit {test} zu nur {prozent(b_m)}.")
        if gesamt:
            titel = f"Ohne {test} fehlt dem ganzen Heizkreis Durchfluss"
            text += (" Gleichzeitig " + aufzaehlung([t for t in (
                f"stieg die Spreizung an der Wärmepumpe von {de(sp_a)} auf {de(sp_b)} K" if sp_a is not None and sp_b is not None and sp_b >= sp_a + 2 else "",
                f"taktete die Wärmepumpe öfter ({de(st_a, 1)} → {de(st_b, 1)} Starts je Stunde)" if st_a is not None and st_b is not None and st_b >= st_a * 1.5 + 0.3 else "",
                f"fiel der Heizkreis-Vorlauf von {de(thk_a)} auf {de(thk_b)} °C" if thk_a is not None and thk_b is not None and thk_b < thk_a - 2 else "",
            ) if t]) + ".")
            warum = (f"Der Heizkörper {test} ist offenbar ein wichtiger Weg für das Heizungswasser: Ist er zu, kommt im ganzen "
                     "Heizkreis zu wenig Wasser in Bewegung (Mindestdurchfluss der Wärmepumpe, Pumpe, fehlendes Überströmventil).")
            was_tun = [
                f"Sofort: den Thermostatkopf an {test} nie ganz zudrehen – mindestens Stufe 2 und mit den Begrenzungsstiften am "
                "Kopf festlegen (oder einen Kopf ohne Zu-Stellung aufsetzen).",
                "Fachbetrieb: Pumpeneinstellung (Konstantdruck statt Proportionaldruck, Stufe), Überströmventil bzw. Puffer-Einbindung "
                "und Mindestdurchfluss der Wärmepumpe prüfen lassen.",
                "Hydraulischen Abgleich machen lassen (Verfahren B) – die gemessenen Spreizungen helfen dabei.",
            ]
        else:
            titel = f"{raum} hängt am Heizkörper {test}"
            text += " Die Wärmepumpe selbst lief dabei unverändert weiter."
            warum = (f"Das passt zu einer Rohrführung, bei der das Wasser für den Raum {raum} durch den Heizkörper {test} bzw. "
                     "sein Ventil muss – z. B. eine Reihen- oder Einrohrschaltung oder ein gemeinsamer Strang ohne Umgehung.")
            was_tun = [
                f"Sofort: den Thermostatkopf an {test} nie ganz zudrehen – mindestens Stufe 2 und mit den Begrenzungsstiften am "
                "Kopf festlegen (oder einen Kopf ohne Zu-Stellung aufsetzen).",
                f"Fachbetrieb: Rohrführung prüfen lassen (hängt {raum} hinter {test}?). Bei Einrohr- oder Reihenschaltung hilft ein "
                f"Ventil mit einstellbarer Umgehung (Bypass) an {test}, dann darf er auch zu sein.",
                "Hydraulischen Abgleich machen lassen (Verfahren B) – die gemessenen Spreizungen helfen dabei.",
            ]
        fazit = {"stufe": "warnung", "titel": titel, "text": text, "warum": warum, "was_tun": was_tun}
    elif d is not None and d >= 0.12:
        fazit = {"stufe": "hinweis", "titel": f"{raum} hängt etwas am Heizkörper {test}",
                 "text": f"Mit {test} offen kamen im Mittel {prozent(a_m)} an, mit {test} zu {prozent(b_m)} – ein spürbarer, "
                 "aber kein großer Unterschied.",
                 "was_tun": [f"Den Thermostatkopf an {test} im Winter nicht ganz zudrehen (Stufe 1–2 reicht).",
                             "Beim nächsten Termin mit dem Fachbetrieb den hydraulischen Abgleich ansprechen."]}
    else:
        text = (f"Die Heizkörper im Raum {raum} bekamen mit und ohne {test} gleich viel warmes Wasser "
                f"({prozent(a_m)} bzw. {prozent(b_m)} der Vorlauftemperatur).")
        if traum_a is not None and traum_b is not None and traum_a - traum_b >= 0.7:
            text += (f" Der Raum war mit {test} zu aber {de(traum_a - traum_b)} K kühler – er verliert dann Wärme an den kalten "
                     "Flur (offene Tür, Durchgang).")
            was_tun = [f"Tür zwischen {raum} und Flur zu halten oder den Flur leicht mitheizen (Stufe 2) – das ist meist günstiger "
                       f"als {raum} höher zu heizen."]
        else:
            was_tun = [f"Fühlen sich die Heizkörper im Raum {raum} kalt an, haben meist die Thermostate zugemacht, weil es warm "
                       "genug ist – das ist normal."]
        fazit = {"stufe": "ok", "titel": f"Kein Einfluss von {test} messbar", "text": text, "was_tun": was_tun}
    if satt:
        fazit["text"] += (f" Hinweis: Der Raum {raum} war zeitweise so warm wie die Mess-Solltemperatur – dann schließen die "
                          "Thermostate, das kann die Werte drücken.")
    fazit["werte"] = {"ankommen_offen": a_m, "ankommen_zu": b_m, "unterschied": d, "test_offen": flur_a, "test_zu": flur_b,
                      "heizkreis_offen": thk_a, "heizkreis_zu": thk_b, "wp_spreizung_offen": sp_a, "wp_spreizung_zu": sp_b,
                      "starts_offen": st_a, "starts_zu": st_b}
    return {"zeilen": zeilen, "fazit": fazit, "werte": _kompakt(werte)}


def gesamturteil(z: dict[str, Any]) -> dict[str, Any]:
    """Alle Runden zusammen: Fazits, alle Heizkörper und eine Liste, was zu tun ist."""
    fazits, zeilen, was_tun = [], [], []
    for r in z.get("runden") or []:
        erg = r.get("ergebnis")
        if not erg:
            continue
        fazit = erg.get("fazit") or {}
        if fazit:
            fazits.append({**fazit, "runde": r["titel"]})
            for t in fazit.get("was_tun") or []:
                if t not in was_tun:
                    was_tun.append(t)
        zeilen += erg.get("zeilen") or []
    # Unterversorgt heißt: mit offenem Test-Heizkörper zu wenig (die Abhängigkeit vom Flur steht schon im Fazit)
    schlecht = [zl for zl in zeilen if zl.get("eigen", zl.get("stufe")) == "warnung" and zl.get("ankommen") is not None]
    viel = [zl for zl in zeilen if zl.get("spreizung") is not None and zl["spreizung"] < 3 and (zl.get("ankommen") or 0) >= 0.8]
    for zl in schlecht:
        t = f"{zl['heizkoerper']}: {zl['empfehlung']}"
        if zl.get("empfehlung") and t not in was_tun:
            was_tun.append(t)
    if schlecht and viel:
        was_tun.append(f"Damit mehr Wasser bei {aufzaehlung([zl['heizkoerper'] for zl in schlecht])} ankommt: "
                       f"{aufzaehlung([zl['heizkoerper'] for zl in viel])} (sehr kleine Spreizung) eine Stufe drosseln.")
    if len(schlecht) >= 2 and not any("Abgleich" in t for t in was_tun):
        was_tun.append("Mehrere Heizkörper sind unterversorgt – ein hydraulischer Abgleich (Verfahren B) lohnt sich, bei einer "
                       "Wärmepumpe besonders.")
    return {"fazits": fazits, "heizkoerper": zeilen, "was_tun": was_tun}


# ---------------------------------------------------------------- Ansicht für Sensor und Karte


def _knopf(aktion: str, text: str, icon: str, art: str = "") -> dict[str, str]:
    return {"aktion": aktion, "text": text, "icon": icon, "art": art}


ABBRECHEN = _knopf("abbrechen", "Abbrechen", "mdi:stop-circle-outline", "gefahr")


def _dauer_text(runden: list[dict[str, Any]]) -> str:
    teile = []
    for r in runden:
        teile.append(f"{len(r['abschnitte'])} × mindestens {de(MIN_STUNDEN, 0)} h")
    return ", ".join(teile)


def _messpunkte(runde: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not runde:
        return []
    return [{"id": p["id"], "text": f"{p['hk']} – {SEITEN[p['seite']]}", "fuehler": p.get("fuehler"),
             "status": "erkannt" if p.get("fuehler") else "offen"} for p in runde["positionen"]]


def _ergebnis_zeilen(erg: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not erg:
        return []
    fazit = erg.get("fazit") or {}
    zeilen = []
    if fazit:
        zeilen.append({"heizkoerper": "Fazit", "thermostat_name": "", "stufe": fazit.get("stufe", "info"),
                       "titel": fazit.get("titel", ""), "text": fazit.get("text", ""),
                       "empfehlung": " ".join(fazit.get("was_tun") or [])})
    return zeilen + list(erg.get("zeilen") or [])


def _flur_stellen(runde: dict[str, Any]) -> str:
    """„Esstisch rechts und TV je Vor- und Rücklauf, Esstisch links nur Vorlauf, dazu Flur/Eingang (Vorlauf)“."""
    test = runde["test_hk"]
    voll, nur_vl = [], []
    for name in dict.fromkeys(p["hk"] for p in runde["positionen"] if p["hk"] != test and p["seite"] != "LUFT"):
        seiten = {p["seite"] for p in runde["positionen"] if p["hk"] == name}
        (voll if "RL" in seiten else nur_vl).append(name.split(" – ", 1)[-1])
    teile = []
    if voll:
        teile.append(aufzaehlung(voll) + (" je Vor- und Rücklauf" if len(voll) > 1 else " Vor- und Rücklauf"))
    if nur_vl:
        teile.append(aufzaehlung(nur_vl) + " nur Vorlauf")
    test_seiten = {p["seite"] for p in runde["positionen"] if p["hk"] == test}
    teile.append(f"dazu {test} ({'Vor- und Rücklauf' if 'RL' in test_seiten else 'Vorlauf'})")
    return ", ".join(teile)


def ansicht(D: Daten, z: dict[str, Any]) -> dict[str, Any]:
    """Was Sensor und Karte zeigen: Phase, Überschrift, Anleitung (Markdown), Fortschritt, Messstellen, Ergebnisse, Knöpfe."""
    z = gueltig(z)
    phase = z["phase"]
    t = testtemp(D, z)
    runden = z.get("runden") or []
    runde = _runde(z)
    n_fuehler = len(kandidaten(D))
    knoepfe: list[dict[str, str]] = []
    hilfe = ""
    fortschritt_wert = None
    ergebnisse: list[dict[str, Any]] = []
    messpunkte: list[dict[str, Any]] = []

    if phase in ("aus", "abgebrochen"):
        plan = plan_erstellen(D)
        titel = "Heizkörper-Messung" if phase == "aus" else "Heizkörper-Messung abgebrochen"
        erste = plan[0] if plan else None
        teile = [
            "Mit den Anlegefühlern misst die Integration, **wie viel Wärme an jedem Heizkörper ankommt** – am Rohr, das in den "
            "Heizkörper hineingeht (Vorlauf), und am Rohr, das herauskommt (Rücklauf).",
            "**Ablauf:**",
            "1. **Fühler koppeln und zuordnen** (etwa 20 Minuten): Für jede Messstelle einen Fühler kurz in der Hand anwärmen – "
            "die Integration erkennt ihn – und ans Rohr klemmen.",
        ]
        if erste and erste["art"] == "flurtest":
            teile.append(
                f"2. **{erste['titel']}** (etwa 1½–2 Tage): {_flur_stellen(erste)}. "
                f"Drei Abschnitte à mindestens {de(MIN_STUNDEN, 0)} h: wie immer → zugedreht → wieder auf. Zum Umschalten "
                f"sagt dir die Karte Bescheid. Die Thermostate im Raum {erste['testraum']} stehen dabei auf {de(t, 1)} °C, "
                "damit die Ventile offen sind."
            )
        rund = [r for r in plan if r["art"] == "rundgang"]
        if rund:
            alle_rund = [h for r in rund for h in dict.fromkeys(p["hk"] for p in r["positionen"] if p["seite"] != "LUFT")]
            teile.append(
                f"{3 if erste and erste['art'] == 'flurtest' else 2}. **Rundgang** (freiwillig, {len(rund)} Runden à mindestens "
                f"{de(MIN_STUNDEN, 0)} h, je Runde bis zu {max(len({p['hk'] for p in r['positionen']}) for r in rund)} Heizkörper): "
                f"{aufzaehlung(alle_rund)} – die Ventile sind dabei ganz offen."
            )
        teile.append(
            "**Was ich daraus ablese:** je Heizkörper, wie viel der Heizkreis-Vorlauftemperatur am Zulauf ankommt (ab etwa 80 % gut, "
            "unter etwa 55 % bekommt er zu wenig warmes Wasser) und die Spreizung zwischen Vor- und Rücklauf (sehr groß = zu wenig "
            "Durchfluss, sehr klein = viel Durchfluss). Beim Flur-Test: ob der Raum weniger bekommt, sobald der Flur zu ist – und ob "
            "dann der ganze Heizkreis leidet (Wärmepumpe taktet, Spreizung steigt) oder nur dieser Raum (Rohrführung). Am Ende steht, "
            "was zu tun ist."
        )
        if n_fuehler >= 2:
            teile.append(f"Gefunden: **{n_fuehler} Anlegefühler** – der Plan oben ist für genau diese Zahl.")
        else:
            teile.append(("Noch keine Anlegefühler gefunden" if not n_fuehler else "Erst ein Anlegefühler gefunden")
                         + " – erst koppeln (Anleitung unten). Sobald mindestens zwei da sind, erscheint hier "
                         "„Messung starten“ und der Plan passt sich an ihre Zahl an.")
        teile.append("Was die Integration verstellt (Thermostate, Thermosmart), stellt sie nach jeder Runde und beim Abbrechen zurück.")
        anleitung = "\n\n".join(teile)
        hilfe = KOPPELN + "\n\n" + ANLEITUNG_ANBRINGEN
        if n_fuehler >= 2:
            knoepfe = [_knopf("starten", "Messung starten", "mdi:play-circle-outline", "haupt")]
        if phase == "abgebrochen":
            ergebnisse = [zl for r in runden for zl in _ergebnis_zeilen(r.get("ergebnis"))]

    elif phase == "zuordnung" and runde:
        offen = _offene(runde)
        aktuell = offen[0] if offen else None
        titel = f"{runde['titel']}: Fühler zuordnen"
        teile = []
        if runde["nr"] > 1:
            teile.append("Fühler von der letzten Runde abnehmen. Thermostatköpfe ohne Funk wieder auf eure gewohnte Stufe drehen.")
        if aktuell:
            teile.append(f"**Jetzt dran:** {aktuell['hk']} – **{SEITEN[aktuell['seite']]}**")
            teile.append("Nimm einen Fühler und halte die **Metallspitze fest in der Hand**, bis hier „✅“ erscheint (etwa eine Minute). "
                         "Dann bring ihn genau dort an und nimm den nächsten.")
        teile.append(f"Gefunden: {n_fuehler} Anlegefühler" + ("." if n_fuehler >= len(runde["positionen"])
                                                              else f" – für alle {len(runde['positionen'])} Messstellen fehlen noch welche."))
        anleitung = "\n\n".join(teile)
        hilfe = KOPPELN + "\n\n" + ANLEITUNG_ANBRINGEN
        messpunkte = _messpunkte(runde)
        belegt = len(runde["positionen"]) - len(offen)
        if belegt >= 2:
            knoepfe.append(_knopf("weiter", f"Mit {belegt} Fühlern weiter", "mdi:check-circle-outline", "haupt"))
        knoepfe += [_knopf("neu_zuordnen", "Zuordnung neu", "mdi:restore"), ABBRECHEN]

    elif phase == "bereit" and runde:
        titel = f"{runde['titel']}: bereit"
        vorher = []
        if runde["art"] == "flurtest":
            vorher.append(f"Den Heizkörper **{runde['test_hk']}** so lassen, wie ihr ihn sonst habt – merk dir die Stufe.")
        else:
            ohne = sorted({p["hk"] for p in runde["positionen"] if not p.get("trv") and p["seite"] != "LUFT"})
            if ohne:
                vorher.append(f"Die Thermostatköpfe an {aufzaehlung(ohne)} ganz aufdrehen (Stufe 5) – nach der Runde wieder zurück.")
        trvs = _runde_trvs(runde)
        if trvs:
            namen = list(dict.fromkeys(p["hk"] for p in runde["positionen"] if p.get("trv")))
            vorher.append(f"Beim Start stellt die Integration die Thermostate an {aufzaehlung(namen)} auf {de(t, 1)} °C"
                          + (" und pausiert die Raum-Regler dort" if _runde_regler(D, runde) else "") + ".")
        anleitung = "\n\n".join(x for x in [
            "Alle Messstellen haben einen Fühler. **Jetzt (falls noch nicht) anbringen** – Anleitung unten.",
            ("**Vor dem Start:**\n" + "\n".join(f"- {v}" for v in vorher)) if vorher else "",
        ] if x)
        hilfe = ANLEITUNG_ANBRINGEN
        messpunkte = _messpunkte(runde)
        knoepfe = [_knopf("weiter", "Messung starten", "mdi:play-circle-outline", "haupt"),
                   _knopf("neu_zuordnen", "Zuordnung neu", "mdi:restore"), ABBRECHEN]

    elif phase in ("messen", "warten") and runde:
        ab = runde["abschnitte"][runde["abschnitt"]]
        nr_ab = runde["abschnitt"] + 1
        if phase == "warten":
            titel = f"{runde['titel']}: du bist dran"
            anleitung = (f"👉 {ab['aufgabe']}\n\nDanach „Erledigt“ tippen – dann läuft Abschnitt {nr_ab} von "
                         f"{len(runde['abschnitte'])} ({ab['titel']}, mindestens {de(MIN_STUNDEN, 0)} h).")
            knoepfe = [_knopf("weiter", "Erledigt", "mdi:check-circle-outline", "haupt"), ABBRECHEN]
        else:
            f = fortschritt(D, runde)
            fortschritt_wert = f["anteil"]
            titel = f"{runde['titel']} läuft"
            teil = f"Abschnitt {nr_ab} von {len(runde['abschnitte'])}: **{ab['titel']}**\n\n" if len(runde["abschnitte"]) > 1 else ""
            anleitung = (teil + f"**Stand:** {f['text']}." + (f" Noch etwa {de(f['rest_stunden'], 0)} h." if f.get("rest_stunden") else "")
                         + "\n\nEinfach normal weiterleben, Fühler hängen lassen. Thermostate im Test stehen auf "
                         f"{de(t, 1)} °C; stellt sie jemand um, setzt die Integration sie zurück.")
            if f["heizstunden"] >= FRUEH_HEIZSTUNDEN:
                knoepfe.append(_knopf("weiter", "Abschnitt jetzt beenden", "mdi:skip-next-circle-outline"))
            knoepfe.append(ABBRECHEN)
        messpunkte = _messpunkte(runde)
        ergebnisse = _ergebnis_zeilen(runde.get("zwischenstand"))

    elif phase == "zwischenergebnis" and runde:
        erg = runde.get("ergebnis") or {}
        fazit = erg.get("fazit") or {}
        naechste = runden[z["runde"]] if z["runde"] < len(runden) else None
        titel = f"{runde['titel']}: Ergebnis"
        teile = [f"**{fazit.get('titel', 'Fertig')}**", fazit.get("text", "")]
        if fazit.get("warum"):
            teile.append(f"**Warum:** {fazit['warum']}")
        if fazit.get("was_tun"):
            teile.append("**Was tun:**\n" + "\n".join(f"- {x}" for x in fazit["was_tun"]))
        teile.append("Die Thermostate und Regler sind wieder wie vorher.")
        if naechste:
            teile.append(f"**Weiter mit {naechste['titel']}?** Dafür die Fühler umsetzen ("
                         f"{len(naechste['positionen'])} Messstellen). Oder die Messung hier beenden.")
        anleitung = "\n\n".join(x for x in teile if x)
        ergebnisse = _ergebnis_zeilen(erg)
        knoepfe = [_knopf("weiter", "Rundgang starten" if runde["art"] == "flurtest" else "Nächste Runde",
                          "mdi:skip-next-circle-outline", "haupt"),
                   _knopf("beenden", "Messung beenden", "mdi:flag-checkered")]

    else:  # fertig
        titel = "Heizkörper-Messung: Ergebnis"
        ges = z.get("zusammenfassung") or gesamturteil(z)
        teile = []
        for fz in ges.get("fazits", []):
            teile.append(f"**{fz.get('titel')}** – {fz.get('text')}")
            if fz.get("warum"):
                teile.append(f"Warum: {fz['warum']}")
        if ges.get("was_tun"):
            teile.append("**Was tun:**\n" + "\n".join(f"{i}. {x}" for i, x in enumerate(ges["was_tun"], 1)))
        teile.append("Thermostate und Regler sind wieder wie vor der Messung. Die Fühler können ab.")
        anleitung = "\n\n".join(teile)
        ergebnisse = list(ges.get("heizkoerper") or [])
        knoepfe = [_knopf("starten", "Neue Messung", "mdi:play-circle-outline")]

    return {
        "phase": phase,
        "runde": z.get("runde", 0),
        "runden_gesamt": len(runden),
        "titel": titel,
        "anleitung": anleitung,
        "hilfe": hilfe,
        "fortschritt": fortschritt_wert,
        "messtemperatur": t,
        "messpunkte": messpunkte,
        "fuehler_gefunden": n_fuehler,
        "ergebnisse": ergebnisse,
        "knoepfe": knoepfe,
        "gestartet": z.get("gestartet"),
        "beendet": z.get("beendet"),
        "verlauf": (z.get("verlauf") or [])[-10:],
        "dauer": _dauer_text(runden) if runden else "",
    }


def bereich(D: Daten) -> Bereich:
    """Befunde der Messung für die Gesamtübersicht."""
    B = Bereich(KEY, "Heizkörper-Messung", "mdi:clipboard-pulse-outline")
    z = gueltig(D.messung)
    v = ansicht(D, z)
    B.extra["ansicht"] = v
    B.zusammenfassung = v["titel"]
    phase = v["phase"]
    runde = _runde(z)
    if phase == "messen" and v["fortschritt"] is not None:
        B.kennzahl("fortschritt", "Fortschritt des Abschnitts", v["fortschritt"] * 100, "%", 0, symbol="mdi:progress-clock")
    if phase == "warten" and runde:
        ab = runde["abschnitte"][runde["abschnitt"]]
        B.neu("warten", "hinweis", "Heizkörper-Messung wartet auf dich", re.sub(r"\*\*", "", ab.get("aufgabe") or ""),
              kosten="keine – nur ein Arbeitsschritt der Messung.",
              tipp="Danach im Bereich Heizkörper-Messung „Erledigt“ tippen.", symbol="mdi:hand-back-right-outline")
    if phase in ("zuordnung", "bereit") and runde:
        B.neu("zuordnung", "info", "Heizkörper-Messung: Fühler anbringen",
              f"{runde['titel']}: {len(runde['positionen'])} Messstellen – Anleitung im Bereich Heizkörper-Messung.",
              kosten="keine – nur ein Arbeitsschritt der Messung.", symbol="mdi:thermometer-probe")
    if phase == "zwischenergebnis" and runde:
        fazit = (runde.get("ergebnis") or {}).get("fazit") or {}
        B.neu("zwischenergebnis", "hinweis" if fazit.get("stufe") in (None, "ok", "info") else fazit["stufe"],
              f"{runde['titel']}: {fazit.get('titel', 'fertig')}", fazit.get("text", ""), kosten=KOSTEN_MESSUNG,
              tipp="Ergebnis und „Was tun“ im Bereich Heizkörper-Messung – dort geht es auch mit dem Rundgang weiter.",
              symbol="mdi:clipboard-check-outline")
    if phase == "fertig":
        ges = z.get("zusammenfassung") or gesamturteil(z)
        for i, fz in enumerate(ges.get("fazits", [])):
            if fz.get("stufe") in ("hinweis", "warnung"):
                B.neu(f"fazit_{i}", fz["stufe"], fz.get("titel", ""), fz.get("text", ""), warum=fz.get("warum", ""), kosten=KOSTEN_MESSUNG,
                      tipp=" ".join(fz.get("was_tun") or []), symbol="mdi:clipboard-check-outline")
        for zl in ges.get("heizkoerper", []):
            if zl.get("stufe") in ("hinweis", "warnung") and zl.get("heizkoerper") != "Fazit":
                B.neu(f"hk_{zl['heizkoerper']}", zl["stufe"], f"{zl['heizkoerper']}: {zl['titel']}", zl["text"], kosten=KOSTEN_MESSUNG,
                      tipp=zl.get("empfehlung", ""), symbol="mdi:radiator")
    return B
