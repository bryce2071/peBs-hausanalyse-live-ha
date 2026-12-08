"""Rückfragen an Claude: Zeitpunkte, Prüfung der Antworten, Zusammenhang für die Claude-Aufgabe, Messwerte lesen –
und der Home-Assistant-Teil (Sofort-Start über den peBs Assistenten, Abholen, Beantworten, Vorschläge übernehmen)."""

from __future__ import annotations

import copy
import datetime as dt

import ha_attrappe
import pytest
from ha_attrappe import UHR, ZEITZONE, FakeHass, ServiceValidationError
from pebs_hausanalyse import auftraege, rueckfragen
from pebs_hausanalyse.analyse.basis import Zeile
from pebs_hausanalyse.const import ASSISTENT_SENSOR, STANDARD

TZ = ZEITZONE
JETZT = dt.datetime(2026, 12, 8, 9, 15, tzinfo=TZ)
UHRZEITEN = {"mittag": "12:00", "abend": "18:00", "morgen": "07:00"}

BEFUND = {
    "id": "strom.netz_wallbox", "bereich": "strom", "stufe": "warnung",
    "titel": "Netzzähler sieht weniger, als die Wallbox lädt", "text": "In 7 Tagen zählte die Wallbox 30,1 kWh, der Netzzähler 12,5 kWh.",
    "kosten": "keine – betrifft nur die Auswertung", "kosten_kurz": "", "warum": "Ein Zähler misst falsch.",
    "tipp": "Zuordnung prüfen.", "quelle": "", "werte": {"netz": 12.5, "wallbox": 30.1, "liste": list(range(100))},
    "symbol": "mdi:ev-station", "antwort": None,
}
VERSTECKT = {**BEFUND, "id": "strom.grundlast_hoch", "titel": "Grundlast hoch", "stufe": "hinweis"}
ERGEBNIS = {
    "status": "warnung", "zusammenfassung": "1 Warnung: Netzzähler sieht weniger, als die Wallbox lädt",
    "anzahl": {"alarm": 0, "warnung": 1, "hinweis": 0, "info": 0},
    "bereiche": {
        "strom": {"key": "strom", "name": "Strom & Verbrauch", "symbol": "mdi:home-lightning-bolt", "aktiv": True,
                  "status": "warnung", "zusammenfassung": "heute 1,1 kWh",
                  "kennzahlen": [{"key": "verbrauch_heute", "name": "Verbrauch heute", "wert": 1.1, "einheit": "kWh",
                                  "text": "1,1 kWh", "vergleich": "üblich bis jetzt 2,3 kWh", "stufe": ""}],
                  "befunde": [BEFUND], "kpi": {}},
        "messung": {"key": "messung", "name": "Heizkörper-Messung", "symbol": "mdi:clipboard-pulse-outline", "aktiv": True,
                    "status": "ok", "zusammenfassung": "", "kennzahlen": [], "befunde": [],
                    "extra": {"ansicht": {"phase": "aus"}}},
    },
    "befunde": [BEFUND],
    "messung": {"phase": "aus", "hilfe": "Lange feste Anleitung …", "anleitung": "Fühler koppeln", "ergebnisse": []},
}


def _zeilen(start: dt.datetime, deltas: list[float | None], schritt: dt.timedelta) -> list[Zeile]:
    return [Zeile(start=start + i * schritt, delta=d) for i, d in enumerate(deltas)]


DATEN = {
    "stunden": {
        "sensor.netz": _zeilen(dt.datetime(2026, 12, 6, 0, tzinfo=TZ), [0.5] * 24 + [1.0] * 24, dt.timedelta(hours=1)),
        "sensor.aussen": [Zeile(start=dt.datetime(2026, 12, 7, h, tzinfo=TZ), mittel=float(h), minimum=h - 0.5,
                                maximum=h + 0.5) for h in range(24)],
    },
    "tage": {"sensor.wp_waerme": _zeilen(dt.datetime(2026, 12, 1, tzinfo=TZ), [20.0, 22.0, None, 25.0],
                                          dt.timedelta(days=1))},
    "fuenf": {},
    "verlauf": {"binary_sensor.fenster_bad": [
        (dt.datetime(2026, 12, 7, 6, 0, tzinfo=TZ), "off", None),
        (dt.datetime(2026, 12, 7, 7, 30, tzinfo=TZ), "on", None),
        (dt.datetime(2026, 12, 7, 7, 45, tzinfo=TZ), "off", None),
    ], "climate.h3": [
        (dt.datetime(2026, 12, 7, 6, 0, tzinfo=TZ), "heat", {"temperature": 21, "current_temperature": 19.5, "friendly_name": "H3",
                                                            "supported_features": 17}),
    ]},
}


def _da(eid: str) -> bool:
    return eid in ("sensor.netz", "sensor.netz_neu", "sensor.aussen", "sensor.wallbox", "light.a", "light.b")


# ---------------------------------------------------------------- Grundbausteine und Zeitpunkte

def test_zeitpunkte():
    assert rueckfragen.faellig_ab("sofort", None, JETZT, UHRZEITEN) == ("sofort", JETZT, "")
    assert rueckfragen.faellig_ab("lauf", None, JETZT, UHRZEITEN) == ("lauf", None, "")
    assert rueckfragen.faellig_ab("stunden", "2", JETZT, UHRZEITEN)[1] == JETZT + dt.timedelta(hours=2)
    assert "48" in rueckfragen.faellig_ab("stunden", 60, JETZT, UHRZEITEN)[2]
    assert rueckfragen.faellig_ab("abend", None, JETZT, UHRZEITEN)[1] == JETZT.replace(hour=18, minute=0)
    assert rueckfragen.faellig_ab("morgen", None, JETZT, UHRZEITEN)[1] == dt.datetime(2026, 12, 9, 7, 0, tzinfo=TZ)
    spaet = JETZT.replace(hour=20)
    assert "vorbei" in rueckfragen.faellig_ab("abend", None, spaet, UHRZEITEN)[2]
    assert rueckfragen.faellig_ab("irgendwann", None, JETZT, UHRZEITEN)[2]
    assert rueckfragen.zeit_text(dt.datetime(2026, 12, 9, 7, 0, tzinfo=TZ), JETZT) == "morgen 07:00"
    assert rueckfragen.naechster_lauf("06:33, 19:33", JETZT) == JETZT.replace(hour=19, minute=33)
    assert rueckfragen.plan_liste("25:00") is None
    assert rueckfragen.neue_id().startswith("h") and len(rueckfragen.neue_id()) == 11


def test_bezug_und_aufraeumen():
    assert rueckfragen.bezug_aus("strom.x", "messung") == {"art": "befund", "id": "strom.x"}
    assert rueckfragen.bezug_aus("", "messung") == {"art": "bereich", "id": "messung"}
    assert rueckfragen.bezug_aus(None, None) == {"art": "allgemein", "id": ""}
    assert rueckfragen.bezug_schluessel({"art": "bereich", "id": "strom"}) == "bereich:strom"
    assert rueckfragen.bezug_schluessel(None) == "allgemein"
    assert rueckfragen.befund_bereich("waermepumpe.cop_niedrig") == "waermepumpe"
    alt = (JETZT - dt.timedelta(days=500)).isoformat()
    liste = [
        {"id": "a", "status": "beantwortet", "beantwortet": alt, "gelesen": alt, "bezug": {"art": "allgemein"}},
        {"id": "b", "status": "beantwortet", "beantwortet": alt, "gelesen": None, "bezug": {"art": "allgemein"}},
        {"id": "c", "status": "faellig", "erstellt": alt, "bezug": {"art": "allgemein"}},
    ] + [{"id": f"x{i}", "status": "abgebrochen", "beendet": JETZT.isoformat(), "bezug": {"art": "bereich", "id": "strom"}}
         for i in range(25)]
    rest = rueckfragen.aufraeumen(liste, JETZT, je_bezug=20, gesamt=300, tage=400)
    ids = [a["id"] for a in rest]
    assert "a" not in ids and "b" in ids and "c" in ids  # ungelesene und offene bleiben
    assert len([i for i in ids if i.startswith("x")]) == 20 and "x24" in ids


def test_abgeholt_ohne_antwort():
    a = {"id": "h1", "status": "laeuft", "gestartet": (JETZT - dt.timedelta(minutes=70)).isoformat(), "versuche": 1}
    assert rueckfragen.abgelaufene_freigeben([a], JETZT, 3600, 3) and a["status"] == "faellig"
    a.update(status="laeuft", versuche=3)
    assert rueckfragen.abgelaufene_freigeben([a], JETZT, 3600, 3) and a["status"] == "fehler" and a["fehler"]


# ---------------------------------------------------------------- Vorschläge prüfen

def test_einstellung_pruefen():
    assert rueckfragen.einstellung_pruefen("strompreis", "0,41", _da) == (0.41, "")
    assert "erlaubt" in rueckfragen.einstellung_pruefen("strompreis", 5, _da)[1]
    assert rueckfragen.einstellung_pruefen("personen", "4.0", _da) == (4, "")
    assert rueckfragen.einstellung_pruefen("wp_luft", "nein", _da) == (False, "")
    assert rueckfragen.einstellung_pruefen("waermetraeger", "Wasser", _da) == ("wasser", "")
    assert rueckfragen.einstellung_pruefen("netz_bezug", "Sensor.Netz_Neu", _da) == ("sensor.netz_neu", "")
    assert "gibt es in Home Assistant nicht" in rueckfragen.einstellung_pruefen("netz_bezug", "sensor.weg", _da)[1]
    assert "passt nicht" in rueckfragen.einstellung_pruefen("netz_bezug", "light.a", _da)[1]
    assert rueckfragen.einstellung_pruefen("netz_bezug", "", _da) == ("", "")
    assert rueckfragen.einstellung_pruefen("lichter", "light.a, light.b,light.a", _da) == (["light.a", "light.b"], "")
    assert "gibt es nicht" in rueckfragen.einstellung_pruefen("geheim", 1, _da)[1]
    assert rueckfragen.einstellung_pruefen("heizkoerper_ohne", "Bad\n\n\n\nFlur", _da) == ("Bad\n\nFlur", "")


def test_antwort_pruefen():
    befunde = {BEFUND["id"]: BEFUND["titel"]}
    geraete = {"kuehlschrank": "Kühlschrank"}
    alt = {**STANDARD, "netz_bezug": "sensor.netz", "lichter": ["light.a"], "strompreis": 0.3725}
    namen = {"netz_bezug": "Netzbezug (Zähler)", "lichter": "Lampen", "strompreis": "Strompreis"}
    roh = {
        "antwort": "  Der Netzzähler zählt zu wenig.\n\nIBAN DE12 3456 7890 1234 5678 90 nicht nötig.  ",
        "vorschlaege": [
            {"art": "befund", "befund": BEFUND["id"], "antwort": "notiz", "notiz": "Zähler wird getauscht"},
            {"art": "ausblenden", "befund": BEFUND["id"], "tage": 3},
            {"art": "geraet", "geraet": "kuehlschrank", "felder": {"etikett_kwh": "150,5", "klasse": "A++", "baujahr": 2012}},
            {"art": "einstellung", "feld": "netz_bezug", "wert": "sensor.netz_neu", "notiz": "richtiger Zähler"},
            {"art": "einstellung", "feld": "lichter", "wert": ["light.a", "light.b"]},
            {"art": "einstellung", "feld": "strompreis", "wert": 0.41},  # nur fünf werden geprüft
        ],
        "quellen": [{"titel": "Stromspiegel", "url": "https://www.stromspiegel.de"}, {"titel": "unsicher", "url": "http://x.de"},
                    {"titel": "Netz", "entitaet": "sensor.netz"}, {"entitaet": "sensor.gibts_nicht"}, "falsch"],
    }
    sauber, fehler = rueckfragen.antwort_pruefen(roh, befunde=befunde, geraete=geraete, entitaet_da=_da, feld_namen=namen,
                                                alt=alt, name=lambda e: {"sensor.netz": "Netz", "sensor.netz_neu": "Netz neu"}.get(e, e))
    assert not fehler, fehler
    assert sauber["antwort"].startswith("Der Netzzähler zählt zu wenig.\n\nIBAN [IBAN]")
    v = sauber["vorschlaege"]
    assert len(v) == 5 and all(x["uebernommen"] is None for x in v)
    assert v[0]["text"] == "Befund „Netzzähler sieht weniger, als die Wallbox lädt“: Notiz – Zähler wird getauscht"
    assert v[1]["text"].endswith("3 Tage ausblenden") and v[1]["tage"] == 3
    assert v[2]["felder"] == {"etikett_kwh": 150.5, "klasse": "A++", "baujahr": 2012}
    assert "Verbrauch laut Energielabel → 150,5 kWh" in v[2]["text"]
    assert v[3]["text"] == "Einstellung „Netzbezug (Zähler)“: Netz → Netz neu – richtiger Zähler"
    assert v[4]["text"] == "Einstellung „Lampen“: + light.b"
    # nur https, Entitäten nur, wenn es sie gibt
    assert sauber["quellen"] == [{"titel": "Stromspiegel", "url": "https://www.stromspiegel.de"},
                                 {"titel": "Netz", "entitaet": "sensor.netz"}]
    # Fehler mit verständlichem Text
    _, fehler = rueckfragen.antwort_pruefen({"antwort": "", "vorschlaege": [
        {"art": "befund", "befund": "weg.x", "antwort": "gewollt"},
        {"art": "befund", "befund": BEFUND["id"], "antwort": "notiz"},
        {"art": "ausblenden", "befund": BEFUND["id"], "tage": 0},
        {"art": "geraet", "geraet": "toaster", "felder": {"klasse": "A"}},
        {"art": "einstellung", "feld": "strompreis", "wert": 0.3725},
    ]}, befunde=befunde, geraete=geraete, entitaet_da=_da, alt=alt)
    text = " ".join(fehler)
    assert "antwort fehlt" in text and "unbekannter Befund" in text and "fehlt der Text" in text
    assert "1 bis 365" in text and "unbekanntes Gerät" in text and "schon diesen Wert" in text
    _, fehler = rueckfragen.antwort_pruefen({"antwort": "x", "vorschlaege": [{"art": "schalten"}]}, befunde=befunde,
                                            geraete=geraete, entitaet_da=_da)
    assert "art muss" in fehler[0]


# ---------------------------------------------------------------- Zusammenhang für die Claude-Aufgabe

def test_frage_kontext():
    verlauf = [{"befund": BEFUND["id"], "bereich": "strom", "titel": BEFUND["titel"], "stufe": "warnung", "seit": "2026-12-01T08:04:00+01:00",
                "bis": None, "text": "t"},
               {"befund": "strom.alt", "bereich": "strom", "titel": "Alt", "seit": "2026-11-20T08:04:00+01:00",
                "bis": "2026-11-21T08:04:00+01:00", "ende": "weg"}]
    frueher = {"id": "h0", "status": "beantwortet", "text": "Vorher?", "antwort": "Damals.", "beantwortet": "2026-12-07T10:00:00+01:00",
               "bezug": {"art": "befund", "id": BEFUND["id"]}}
    a = {"id": "h1", "text": "Woran liegt das?", "bezug": {"art": "befund", "id": BEFUND["id"], "titel": BEFUND["titel"]}}
    k = rueckfragen.frage_kontext(a, ERGEBNIS, [BEFUND], verlauf, [frueher, a])
    assert k["befund"]["titel"] == BEFUND["titel"] and "angezeigt" not in k["befund"]
    assert len(k["befund"]["werte"]["liste"]) == 41  # gekürzt: 40 und ein Hinweis
    assert k["bereich"]["kennzahlen"][0]["text"] == "1,1 kWh" and k["bereich"]["befunde"][0]["id"] == BEFUND["id"]
    assert [e["befund"] for e in k["befund_verlauf"]] == [BEFUND["id"]]
    assert k["frueher"] == [{"frage": "Vorher?", "antwort": "Damals.", "beantwortet": "2026-12-07T10:00:00+01:00"}]
    # ausgeblendeter Befund: aus allen Befunden dieses Laufs
    k = rueckfragen.frage_kontext({**a, "bezug": {"art": "befund", "id": VERSTECKT["id"]}}, ERGEBNIS, [BEFUND, VERSTECKT], [], [])
    assert k["befund"]["angezeigt"] is False
    # nicht mehr vorhanden: Hinweis und Verlauf
    k = rueckfragen.frage_kontext({**a, "bezug": {"art": "befund", "id": "strom.alt"}}, ERGEBNIS, [BEFUND], verlauf, [])
    assert "besteht gerade nicht mehr" in k["hinweis"] and k["befund_verlauf"][0]["ende"] == "weg"
    # Bereich Messung: Ansicht ohne die feste Anleitung, Verlauf des Bereichs
    k = rueckfragen.frage_kontext({**a, "bezug": {"art": "bereich", "id": "messung"}}, ERGEBNIS, [], verlauf, [])
    assert k["messung"]["anleitung"] == "Fühler koppeln" and "hilfe" not in k["messung"]
    assert "extra" not in k["bereich"] and k["bereich_verlauf"] == []
    # allgemein: Übersicht aller Bereiche
    k = rueckfragen.frage_kontext({**a, "bezug": {"art": "allgemein", "id": ""}}, ERGEBNIS, [], [], [])
    assert k["uebersicht"]["bereiche"][0]["kennzahlen"] == ["Verbrauch heute: 1,1 kWh"]
    assert rueckfragen.befunde_liste(ERGEBNIS) == [{"id": BEFUND["id"], "stufe": "warnung", "titel": BEFUND["titel"],
                                                    "bereich": "strom"}]


# ---------------------------------------------------------------- Messwerte lesen

def test_daten_katalog_und_lesen():
    opt = {"netz_bezug": "sensor.netz", "fenster": ["binary_sensor.fenster_bad"], "thermostate": ["climate.h3"]}
    katalog = rueckfragen.daten_katalog(DATEN, opt, lambda e: e.upper(), lambda e: "kWh" if e == "sensor.netz" else "")
    netz = next(e for e in katalog if e["entitaet"] == "sensor.netz")
    assert netz["felder"] == ["netz_bezug"] and netz["art"] == "zaehler" and netz["einheit"] == "kWh"
    assert netz["stunde"][0].startswith("2026-12-06T00:00") and netz["tag"] == "aus den Stundenwerten"
    assert next(e for e in katalog if e["entitaet"] == "binary_sensor.fenster_bad")["art"] == "zustand"
    assert next(e for e in katalog if e["entitaet"] == "sensor.wp_waerme")["tag"][0].startswith("2026-12-01")

    von, bis, fehler = rueckfragen.zeitraum("2026-12-06", "2026-12-06", "stunde", JETZT)
    assert not fehler and von == dt.datetime(2026, 12, 6, tzinfo=TZ) and bis == dt.datetime(2026, 12, 7, tzinfo=TZ)
    erg = rueckfragen.daten_lesen(DATEN, "sensor.netz", "stunde", von, bis, 500)
    assert erg["art"] == "zaehler" and erg["anzahl"] == 24 and erg["summe"] == 12.0
    assert erg["zeilen"][0] == {"zeit": "2026-12-06T00:00:00+01:00", "verbrauch": 0.5}
    # Tage aus den Stundenwerten
    erg = rueckfragen.daten_lesen(DATEN, "sensor.netz", "tag", *rueckfragen.zeitraum("2026-12-06", "2026-12-07", "tag", JETZT)[:2], 500)
    assert erg["aus_stundenwerten"] and [z["verbrauch"] for z in erg["zeilen"]] == [12.0, 24.0]
    # echte Tageswerte, Lücke bleibt None
    erg = rueckfragen.daten_lesen(DATEN, "sensor.wp_waerme", "tag", dt.datetime(2026, 12, 1, tzinfo=TZ),
                                  dt.datetime(2026, 12, 5, tzinfo=TZ), 500)
    assert [z["verbrauch"] for z in erg["zeilen"]] == [20.0, 22.0, None, 25.0] and erg["summe"] == 67.0
    # Messwerte: Mittel, Min, Max
    erg = rueckfragen.daten_lesen(DATEN, "sensor.aussen", "stunde", dt.datetime(2026, 12, 7, 10, tzinfo=TZ),
                                  dt.datetime(2026, 12, 7, 13, tzinfo=TZ), 500)
    assert erg["art"] == "messwert" and erg["zeilen"][0] == {"zeit": "2026-12-07T10:00:00+01:00", "mittel": 10.0, "min": 9.5,
                                                             "max": 10.5}
    assert erg["mittel"] == 11.0 and erg["min"] == 9.5 and erg["max"] == 12.5
    # Zustände: Stand vor dem Zeitraum, Wechsel, nur erlaubte Attribute
    erg = rueckfragen.daten_lesen(DATEN, "binary_sensor.fenster_bad", "verlauf", dt.datetime(2026, 12, 7, 7, tzinfo=TZ),
                                  dt.datetime(2026, 12, 7, 8, tzinfo=TZ), 500)
    assert [(z["zustand"], z.get("schon_vorher", False)) for z in erg["zeilen"]] == [("off", True), ("on", False), ("off", False)]
    erg = rueckfragen.daten_lesen(DATEN, "climate.h3", "verlauf", dt.datetime(2026, 12, 7, 5, tzinfo=TZ),
                                  dt.datetime(2026, 12, 7, 8, tzinfo=TZ), 500)
    assert erg["zeilen"][0] == {"zeit": "2026-12-07T06:00:00+01:00", "zustand": "heat", "temperature": 21, "current_temperature": 19.5}
    # zu viele Zeilen: die neuesten
    erg = rueckfragen.daten_lesen(DATEN, "sensor.netz", "stunde", dt.datetime(2026, 12, 6, tzinfo=TZ),
                                  dt.datetime(2026, 12, 8, tzinfo=TZ), 10)
    assert erg["gekuerzt"] and len(erg["zeilen"]) == 10 and erg["anzahl"] == 48 and erg["zeilen"][-1]["verbrauch"] == 1.0
    assert rueckfragen.zeitraum("gestern", None, "stunde", JETZT)[2]
    assert rueckfragen.zeitraum("2026-12-08", "2026-12-01", "tag", JETZT)[2] == "von muss vor bis liegen."
    v, b, _ = rueckfragen.zeitraum(None, None, "5min", JETZT)
    assert b == JETZT and b - v == dt.timedelta(hours=6)


# ---------------------------------------------------------------- Home-Assistant-Teil

class Analyse:
    """Nachbau der Teile von koordinator.Hausanalyse, die die Rückfragen nutzen."""

    def __init__(self, hass, nummer):
        self.hass = hass
        self.entry = ha_attrappe.ConfigEntry(options={"netz_bezug": "sensor.netz", "strompreis": 0.3725},
                                             entry_id=f"rf{nummer}")
        self.opt = {**STANDARD, **self.entry.options}
        self.ergebnis = copy.deepcopy(ERGEBNIS)
        self._alle = [copy.deepcopy(BEFUND), copy.deepcopy(VERSTECKT)]
        self.befund_verlauf = {"eintraege": [{"befund": "strom.alt", "bereich": "strom", "titel": "Grundlast war hoch",
                                              "seit": "2026-12-01T08:04:00+01:00", "bis": "2026-12-02T08:04:00+01:00",
                                              "zuletzt": "2026-12-02T08:04:00+01:00", "ende": "weg"}]}
        self.daten = copy.deepcopy(DATEN)
        self.status = {"letzte_analyse": "2026-12-08T09:04:00+01:00"}
        self.zustand = {"geraete": {"kuehlschrank": {"hersteller_modell": "Bosch"}}}
        self.aufrufe = []

    @property
    def alle_befunde(self):
        return self._alle

    def wirksame_optionen(self):
        return self.opt

    def geraete_liste(self):
        return [("kuehlschrank", "Kühlschrank")]

    async def async_beantworten(self, bid, antwort, notiz):
        self.aufrufe.append(("beantworten", bid, antwort, notiz))

    async def async_ausblenden(self, bid, tage):
        self.aufrufe.append(("ausblenden", bid, tage))

    async def async_geraet_angaben(self, key, felder):
        self.aufrufe.append(("geraet", key, felder))

    async def async_einstellung(self, feld, wert):
        self.aufrufe.append(("einstellung", feld, wert))


ZAEHLER = iter(range(1000))


def _aufbau(*, assistent=True, token=True, plan="06:33, 19:33"):
    UHR.jetzt = JETZT
    hass = FakeHass()
    for eid, attr in {"sensor.netz": {"friendly_name": "Netzbezug", "device_class": "energy", "unit_of_measurement": "Wh",
                                      "state_class": "total_increasing"},
                      "sensor.netz_neu": {"friendly_name": "Netz neu", "device_class": "energy"},
                      "sensor.aussen": {"friendly_name": "Außen", "device_class": "temperature", "unit_of_measurement": "°C"}}.items():
        hass.states.setzen(eid, "1234", attr)
    starts, status = [], {"wartet": {}, "laeuft": False, "letzter_start": ""}
    if assistent:
        def starten(daten):
            starts.append(daten)
            if not token:
                return {"ok": True, "start": "aus"}
            status["wartet"] = {daten["quelle"]: daten["ids"]}
            return {"ok": True, "start": "geplant"}

        hass.services.fremd_anmelden("pebs_assistent", "claude_starten", starten)
        hass.services.fremd_anmelden("pebs_assistent", "claude_status", lambda _d: {"ok": True, "aktiv": token, **status})
        from types import SimpleNamespace as NS

        hass.config_entries.liste.append(NS(domain="pebs_assistent", options={"plan": plan}))
        hass.states.setzen(ASSISTENT_SENSOR, "0", {"sofort_start": token, "letzte_auswertung": None,
                                                   "wartet_auf_auswertung": 0})
    a = Analyse(hass, next(ZAEHLER))
    r = auftraege.Rueckfragen(a)
    return hass, a, r, starts, status


async def test_sofort_ueber_den_assistenten():
    hass, a, r, starts, status = _aufbau()
    await r.async_laden()
    assert r.feld_namen["netz_bezug"] == "Netzbezug (Zähler)"
    r.async_start()
    stand_vorher = r.stand
    erg = await r.async_auftrag({"befund_id": BEFUND["id"], "text": "Woran liegt das?", "wann": "sofort"})
    assert erg["ok"] and "gleich" in erg["hinweis"] and "beim Befund" in erg["hinweis"]
    x = r.liste[0]
    assert x["id"].startswith("h") and x["status"] == "faellig" and x["bezug"]["titel"] == BEFUND["titel"]
    assert r.stand and stand_vorher
    # zweite Frage in der Sammelpause → eine Bitte an den Assistenten
    await r.async_auftrag({"bereich": "strom", "text": "Warum gestern so viel?"})
    await hass.zeit_vor(seconds=31)
    assert len(starts) == 1 and starts[0]["quelle"] == "pebs_hausanalyse" and len(starts[0]["ids"]) == 2
    assert [y["starts"] for y in r.liste] == [1, 1] and r.sofort["gefeuert"]
    # die Bitte wartet beim Assistenten bzw. der Lauf ist unterwegs → kein weiterer Start
    await hass.takt()
    status.update(wartet={}, laeuft=True, letzter_start=UHR.jetzt.isoformat())
    await hass.zeit_vor(minutes=5)
    await hass.takt()
    assert len(starts) == 1
    # die Aufgabe holt ab und antwortet
    assert await r.async_offene({"nur_anzahl": True}) == {"anzahl_offen": 2}
    assert all(y["status"] == "faellig" for y in r.liste)  # nur_anzahl ändert nichts
    geholt = await r.async_offene({"max": 5})
    assert geholt["anzahl_offen"] == 2 and len(geholt["auftraege"]) == 2 and not geholt["fehler"]
    assert all(y["status"] == "laeuft" for y in r.liste)
    assert geholt["einstellungen"]["netz_bezug"]["entitaeten"] == [{"entitaet": "sensor.netz", "name": "Netzbezug",
                                                                    "zustand": "1234 Wh", "device_class": "energy",
                                                                    "state_class": "total_increasing"}]
    assert geholt["einstellungen"]["strompreis"] == {"name": "Strompreis", "abschnitt": "haus", "art": "zahl", "wert": 0.3725,
                                                     "einheit": "€/kWh", "bereich": [0, 2]}
    assert next(e for e in geholt["daten"] if e["entitaet"] == "sensor.netz")["einheit"] == "kWh"
    assert geholt["geraete"] == [{"key": "kuehlschrank", "name": "Kühlschrank", "angaben": {"hersteller_modell": "Bosch"}}]
    assert geholt["auftraege"][0]["befund"]["id"] == BEFUND["id"] and geholt["auftraege"][1]["bezug"]["art"] == "bereich"
    assert geholt["wochentag"] == "Dienstag" and geholt["hinweis"]
    erg = r.async_antwort_speichern({"auftrag": r.liste[0]["id"], "antwort": "Der Netzzähler misst zu wenig.",
                                     "vorschlaege": [{"art": "befund", "befund": BEFUND["id"], "antwort": "gewollt"}],
                                     "quellen": [{"titel": "Netzbezug", "entitaet": "sensor.netz"}]})
    assert erg == {"ok": True}
    assert r.liste[0]["status"] == "beantwortet" and r.liste[0]["gelesen"] is None
    assert rueckfragen.zaehler(r.liste) == {"offen": 1, "neu": 1}
    assert ha_attrappe.Store.gespeichert[f"pebs_hausanalyse.{a.entry.entry_id}.rueckfragen"]["auftraege"][0]["antwort"]
    # Fehler gehen verständlich an die Aufgabe zurück
    assert not r.async_antwort_speichern({"auftrag": "hgibtsnicht", "antwort": "x"})["ok"]
    erg = r.async_antwort_speichern({"auftrag": r.liste[1]["id"], "antwort": "x",
                                     "vorschlaege": [{"art": "einstellung", "feld": "netz_bezug", "wert": "sensor.weg"}]})
    assert not erg["ok"] and "gibt es in Home Assistant nicht" in erg["fehler"]
    # gelesen: kein neuer Stand (die Karte muss nicht neu laden), Zähler sinkt
    stand = r.stand
    UHR.jetzt += dt.timedelta(minutes=1)
    await r.async_auftrag({"aktion": "gelesen", "auftrag": r.liste[0]["id"]})
    assert r.stand == stand and rueckfragen.zaehler(r.liste)["neu"] == 0
    # nach einer Stunde ohne Antwort wieder fällig
    UHR.jetzt += dt.timedelta(minutes=61)
    status.update(laeuft=False)
    await hass.takt()
    assert r.liste[1]["status"] in ("faellig", "laeuft") and r.liste[1]["starts"] == 2
    r.async_stop()


async def test_ohne_assistent_ohne_token_und_zeitpunkte():
    hass, a, r, starts, _ = _aufbau(assistent=False)
    await r.async_laden()
    r.async_start()
    erg = await r.async_auftrag({"text": "Wo kann ich sparen?", "wann": "sofort"})
    assert "nicht eingerichtet" in erg["hinweis"]
    await hass.zeit_vor(seconds=40)
    await hass.takt()
    assert r.liste[0]["status"] == "faellig" and r.liste[0]["starts"] == 0
    assert r.anzeige()["assistent"]["da"] is False
    r.async_stop()

    hass, a, r, starts, _ = _aufbau(token=False)
    await r.async_laden()
    r.async_start()
    erg = await r.async_auftrag({"text": "Wo kann ich sparen?", "wann": "sofort"})
    assert "Ohne Sofort-Start" in erg["hinweis"] and "19:33" in erg["hinweis"]
    await hass.zeit_vor(seconds=40)
    assert not starts  # ohne Token wird gar nicht erst gefragt
    # heute Abend: geplant, um 18:00 fällig
    erg = await r.async_auftrag({"bereich": "messung", "text": "Ergebnis?", "wann": "abend"})
    x = r.liste[-1]
    assert x["status"] == "geplant" and x["bezug"]["titel"] == "Heizkörper-Messung" and "am Ende des Bereichs" not in erg["hinweis"]
    await hass.zeit_vor(hours=9)
    assert x["status"] == "faellig"
    r.async_stop()


async def test_karte_aktionen_und_vorschlaege():
    hass, a, r, starts, _ = _aufbau()
    await r.async_laden()
    with pytest.raises(ServiceValidationError, match="Frage"):
        await r.async_auftrag({"text": "  "})
    with pytest.raises(ServiceValidationError, match="Bereich"):
        await r.async_auftrag({"bereich": "garage", "text": "?"})
    with pytest.raises(ServiceValidationError, match="Befund"):
        await r.async_auftrag({"befund_id": "strom.gibts_nicht", "text": "?"})
    # nur noch im Verlauf: Titel von dort
    erg = await r.async_auftrag({"befund_id": "strom.alt", "text": "Warum war das?", "wann": "lauf"})
    assert r.liste[-1]["bezug"]["titel"] == "Grundlast war hoch" and "nächsten geplanten Lauf" in erg["hinweis"]
    await r.async_auftrag({"aktion": "abbrechen", "auftrag": r.liste[-1]["id"]})
    assert r.liste[-1]["status"] == "abgebrochen"
    with pytest.raises(ServiceValidationError, match="erledigt"):
        await r.async_auftrag({"aktion": "abbrechen", "auftrag": r.liste[-1]["id"]})
    await r.async_auftrag({"aktion": "entfernen", "auftrag": r.liste[-1]["id"]})
    assert not r.liste
    # beantwortete Rückfrage mit allen Arten von Vorschlägen
    await r.async_auftrag({"befund_id": BEFUND["id"], "text": "Was tun?"})
    x = r.liste[0]
    assert r.async_antwort_speichern({"auftrag": x["id"], "antwort": "So.", "vorschlaege": [
        {"art": "befund", "befund": BEFUND["id"], "antwort": "geaendert", "notiz": "Zähler getauscht"},
        {"art": "ausblenden", "befund": VERSTECKT["id"], "tage": 3},
        {"art": "geraet", "geraet": "kuehlschrank", "felder": {"etikett_kwh": 150}},
        {"art": "einstellung", "feld": "netz_bezug", "wert": "sensor.netz_neu"},
    ]}) == {"ok": True}
    for nr in range(4):
        erg = await r.async_auftrag({"aktion": "uebernehmen", "auftrag": x["id"], "vorschlag": nr})
        assert erg["ok"]
    assert a.aufrufe == [("beantworten", BEFUND["id"], "geaendert", "Zähler getauscht"),
                         ("ausblenden", VERSTECKT["id"], 3.0), ("geraet", "kuehlschrank", {"etikett_kwh": 150.0}),
                         ("einstellung", "netz_bezug", "sensor.netz_neu")]
    assert "startet dafür neu" in erg["hinweis"] and all(v["uebernommen"] for v in x["vorschlaege"]) and x["gelesen"]
    gespeichert = ha_attrappe.Store.gespeichert[f"pebs_hausanalyse.{a.entry.entry_id}.rueckfragen"]
    assert gespeichert["auftraege"][0]["vorschlaege"][3]["uebernommen"]  # vor dem Neustart gespeichert
    with pytest.raises(ServiceValidationError, match="schon übernommen"):
        await r.async_auftrag({"aktion": "uebernehmen", "auftrag": x["id"], "vorschlag": 0})
    with pytest.raises(ServiceValidationError, match="Unbekannter Vorschlag"):
        await r.async_auftrag({"aktion": "uebernehmen", "auftrag": x["id"], "vorschlag": 9})
    # Aufgabe aus peBs Familienaufgaben merken
    assert (await r.async_auftrag({"aktion": "aufgabe", "auftrag": x["id"], "aufgabe_id": "6ab9143404",
                                   "aufgabe_titel": "Zähler prüfen"}))["ok"]
    assert x["aufgaben"][0]["id"] == "6ab9143404"
    anzeige = r.anzeige()
    assert anzeige["auftraege"][0]["id"] == x["id"] and anzeige["stunden"] == [1, 2, 3, 6, 12] and anzeige["stand"] == r.stand


async def test_daten_lesen_dienst():
    hass, a, r, _, _ = _aufbau()
    await r.async_laden()
    erg = r.daten_lesen({"feld": "netz_bezug", "aufloesung": "tage", "von": "2026-12-06", "bis": "2026-12-07"})
    assert erg["ok"] and erg["entitaet"] == "sensor.netz" and erg["name"] == "Netzbezug" and erg["einheit"] == "kWh"
    assert [z["verbrauch"] for z in erg["zeilen"]] == [12.0, 24.0]
    assert not r.daten_lesen({"entitaet": "sensor.unbekannt"})["ok"]
    assert "aufloesung" in r.daten_lesen({"entitaet": "sensor.netz", "aufloesung": "woche"})["fehler"]
    assert "keine Entität" in r.daten_lesen({"feld": "wallbox_energie"})["fehler"]
    leer = r.daten_lesen({"entitaet": "sensor.netz", "aufloesung": "5min"})
    assert leer["ok"] and not leer["zeilen"] and "vorhanden: stunde, tag" in leer["hinweis"]
    erg = r.daten_lesen({"entitaet": "binary_sensor.fenster_bad", "aufloesung": "verlauf", "von": "2026-12-07"})
    assert erg["art"] == "zustand" and "einheit" not in erg and len(erg["zeilen"]) == 3
