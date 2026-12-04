"""Kosten bei jedem Befund, Lampenleistung (gemessen, eingetragen, geschätzt) und der Verlauf der Befunde."""

from __future__ import annotations

import datetime as dt

import hausdaten
import pytest
from pebs_hausanalyse.analyse import licht, motor, verlauf
from pebs_hausanalyse.analyse.basis import Zeile, Zustand
from pebs_hausanalyse.analyse.kosten import ct, euro, kurz

TZ = hausdaten.TZ
JETZT = hausdaten.JETZT


def test_betraege_lesbar():
    assert euro(0) == "0 €"
    assert euro(0.0002) == "unter 0,1 ct"
    assert euro(0.004) == "0,4 ct"
    assert euro(0.05) == "5 ct"
    assert euro(0.19) == "19 ct"
    assert euro(4.056) == "4,06 €"
    assert euro(27.83) == "28 €"
    assert euro(27.83, genau=True) == "27,83 €"
    assert euro(1234.4) == "1.234 €"
    assert euro(-0.5, vorzeichen=True) == "−50 ct"
    assert euro(0.08, vorzeichen=True) == "+8 ct"
    assert kurz(29.2, "Jahr") == "≈ 29 €/Jahr"
    assert kurz(0.031, vorzeichen=True) == "+3,1 ct"
    assert kurz(None) == ""
    assert ct(0.3725) == "37,25 ct/kWh" and ct(0.35) == "35 ct/kWh" and ct(0.08) == "8 ct/kWh"


def test_jeder_befund_hat_kosten():
    erg = motor.analysieren(hausdaten.bauen())
    befunde = [b for bereich in erg["bereiche"].values() for b in bereich["befunde"]]
    assert len(befunde) >= 15
    ohne = [b["id"] for b in befunde if not b.get("kosten") and not b["id"].endswith(".fehler")]
    assert not ohne, ohne
    # Beträge, wo es um Verbrauch geht
    nach_id = {b["id"]: b for b in befunde}
    assert "€" in nach_id["geraete.kuehlschrank_hoch"]["kosten"] and nach_id["geraete.kuehlschrank_hoch"]["kosten_kurz"]
    assert "ct" in nach_id["licht.nachts"]["kosten"]
    assert nach_id["waermepumpe.vorlauf_hoch"]["kosten_kurz"].endswith("/Jahr")
    assert nach_id["heizung.batterie_climate.h3"]["kosten"] == "nur zwei AA-Batterien."


def _lampe_mit_messung(D, lampe: str, sensor: str, watt_an: float, standby: float = 0.4):
    """Stundenwerte eines Leistungssensors passend zum Verlauf der Lampe (an = Watt, aus = Standby)."""
    D.lampen[lampe] = {"leistung": sensor}
    start = D.tagesbeginn(D.heute - dt.timedelta(days=14))
    intervalle = D.einschaltungen(lampe, start, D.jetzt)
    zeilen = []
    t = start
    while t < D.jetzt:
        ende = t + dt.timedelta(hours=1)
        an = sum(max(0.0, (min(ende, b) - max(t, a)).total_seconds()) for a, b in intervalle) / 3600
        zeilen.append(Zeile(start=t, mittel=watt_an * an + standby * (1 - an)))
        t = ende
    D.stunden[sensor] = zeilen


def test_lampenleistung_gemessen_eingetragen_geschaetzt():
    D = hausdaten.bauen()
    _lampe_mit_messung(D, "light.esstisch", "sensor.esstisch_power", 5.7)
    w = licht.leistungen(D)
    assert w["light.esstisch"]["herkunft"] == "gemessen"
    assert w["light.esstisch"]["watt"] == pytest.approx(5.7, abs=0.05)
    assert w["light.stehlampe"] == {"watt": 8.0, "herkunft": "geschätzt", "hinweis": ""}

    # Messung, die beim Brennen nur den Standby zeigt (Powercalc falsch zugeordnet) → geschätzt, mit Hinweis
    D = hausdaten.bauen()
    _lampe_mit_messung(D, "light.esstisch", "sensor.esstisch_power", 0.4)
    w = licht.leistungen(D)
    assert w["light.esstisch"]["herkunft"] == "geschätzt"
    assert "0,4 W" in w["light.esstisch"]["hinweis"]
    befunde = {b.id: b for b in licht.analysieren(D).befunde}
    assert "Powercalc" in befunde["licht.ohne_messung"].warum

    # eingetragen (Name oder Entität) geht vor Messung und Schätzung
    D = hausdaten.bauen(cfg={"lampen_watt": "Esstisch = 12,5 W\nlight.stehlampe: 3\nUnsinn", "lampe_watt": 6})
    _lampe_mit_messung(D, "light.esstisch", "sensor.esstisch_power", 5.7)
    w = licht.leistungen(D)
    assert w["light.esstisch"] == {"watt": 12.5, "herkunft": "eingetragen", "hinweis": ""}
    assert w["light.stehlampe"]["watt"] == 3.0


def test_lichtkosten_in_den_befunden():
    D = hausdaten.bauen(cfg={"lampen_watt": "Esstisch = 10\nStehlampe zur Küche = 5"})
    B = licht.analysieren(D)
    befunde = {b.id: b for b in B.befunde}
    nachts = befunde["licht.nachts"]
    # Stehlampe brennt die ganze Nacht 1–5 Uhr: 4 h × 5 W = 20 Wh × 35 ct = 0,7 ct
    assert "(4 h, 0,7 ct)" in nachts.text
    assert nachts.kosten.startswith("diese Nacht 0,7 ct – jede Nacht so wären es 2,55 € im Jahr")
    assert nachts.kosten_kurz == "≈ 0,7 ct"
    lang = befunde["licht.lang_light.stehlampe"]
    assert "bisher" in lang.kosten and "5 W eingetragen" in lang.kosten
    kz = {k["key"]: k for k in B.kennzahlen}
    assert kz["kosten_gestern"]["text"].endswith("ct")
    assert "licht.ohne_messung" not in befunde


def test_verlauf_fortschreiben_und_abfragen():
    v = verlauf.neu()
    t0 = dt.datetime(2026, 12, 3, 10, 4, tzinfo=TZ)
    b = {"id": "licht.nachts", "bereich": "licht", "stufe": "info", "titel": "Licht brannte nachts", "text": "A",
         "kosten": "1 ct", "kosten_kurz": "≈ 1 ct", "warum": "W", "tipp": "", "quelle": "", "symbol": "mdi:x", "werte": {"k": 1, "liste": [1]}}
    assert verlauf.fortschreiben(v, [b], t0) is True
    assert len(v["eintraege"]) == 1 and v["eintraege"][0]["werte"] == {"k": 1}
    # gleicher Text eine Stunde später: nur fortgeschrieben, nichts Neues zu speichern
    assert verlauf.fortschreiben(v, [b], t0 + dt.timedelta(hours=1)) is False
    e = v["eintraege"][0]
    assert e["anzahl"] == 2 and e["zuletzt"] == (t0 + dt.timedelta(hours=1)).isoformat()
    # neuer Text am selben Tag: der Eintrag zeigt den neuesten Stand
    verlauf.fortschreiben(v, [{**b, "text": "B"}], t0 + dt.timedelta(hours=2))
    assert len(v["eintraege"]) == 1 and v["eintraege"][0]["text"] == "B"
    # neuer Text am nächsten Tag: alter Eintrag bleibt mit seinem Text, ein neuer beginnt
    t1 = t0 + dt.timedelta(days=1)
    assert verlauf.fortschreiben(v, [{**b, "text": "C"}], t1) is True
    alt, neu = v["eintraege"]
    assert alt["text"] == "B" and alt["ende"] == "neu" and alt["bis"] == t1.isoformat()
    assert neu["text"] == "C" and neu["bis"] is None
    # Befund verschwindet → beendet; taucht nach 10 Minuten wieder auf → derselbe Eintrag geht weiter
    verlauf.fortschreiben(v, [], t1 + dt.timedelta(hours=1))
    assert neu["ende"] == "weg"
    verlauf.fortschreiben(v, [{**b, "text": "C"}], t1 + dt.timedelta(hours=1, minutes=10))
    assert len(v["eintraege"]) == 2 and neu["bis"] is None
    # … nach zwei Stunden aber als neuer Eintrag
    verlauf.fortschreiben(v, [], t1 + dt.timedelta(hours=2))
    verlauf.fortschreiben(v, [{**b, "text": "C"}], t1 + dt.timedelta(hours=4))
    assert len(v["eintraege"]) == 3

    jetzt = t1 + dt.timedelta(hours=5)
    alle = verlauf.abfragen(v, jetzt, tage=14)
    assert [e["text"] for e in alle] == ["C", "C", "B"]  # neueste zuerst
    assert [e["text"] for e in verlauf.abfragen(v, jetzt, tage=14, nur_beendet=True)] == ["C", "B"]
    assert verlauf.abfragen(v, jetzt, tage=14, bereich="strom") == []
    assert verlauf.abfragen(v, jetzt + dt.timedelta(days=30), tage=14) == []  # nur der offene Eintrag … beendet? nein:
    # der offene Eintrag zählt über „zuletzt gesehen“ – nach 30 Tagen ohne Lauf fällt er aus dem Zeitraum


def test_verlauf_kaputt_und_aufraeumen(monkeypatch):
    assert verlauf.gueltig(None) == verlauf.neu()
    assert verlauf.gueltig({"eintraege": [{"befund": "x"}, "Unsinn", {"befund": "y", "seit": "2026-12-01T10:00:00+01:00"}]})["eintraege"] == [
        {"befund": "y", "seit": "2026-12-01T10:00:00+01:00"}]
    monkeypatch.setattr(verlauf, "HOECHSTENS", 3)
    v = verlauf.neu()
    t = dt.datetime(2026, 12, 1, 8, tzinfo=TZ)
    for i in range(6):
        verlauf.fortschreiben(v, [{"id": f"b{i}", "titel": str(i)}], t + dt.timedelta(days=i))
    assert len(v["eintraege"]) == 3
    assert v["eintraege"][-1]["befund"] == "b5" and v["eintraege"][-1]["bis"] is None


def test_alter_lampenzustand_ohne_sensoren():
    """Ohne Lampen-Sensoren und mit einer Lampe, die nie brannte, gibt es keinen Hinweis „teils geschätzt“."""
    D = hausdaten.bauen(cfg={"lichter": ["light.nie"]})
    D.zustaende["light.nie"] = Zustand("off", {"friendly_name": "Nie"}, JETZT - dt.timedelta(days=40))
    B = licht.analysieren(D)
    assert not [b for b in B.befunde if b.id == "licht.ohne_messung"]
    assert B.extra["lampen"]["light.nie"]["herkunft"] == "geschätzt"


def test_antworten_gewollt_geaendert():
    D = hausdaten.bauen()
    D.meta["antworten"] = {
        "heizung.komfort_an_climate.h3": {"art": "gewollt", "notiz": "Ventile offen", "zeit": JETZT.isoformat(), "tag": JETZT.date().isoformat()},
        "geraete.kuehlschrank_hoch": {"art": "geaendert", "notiz": "", "zeit": (JETZT - dt.timedelta(hours=2)).isoformat(),
                                      "tag": JETZT.date().isoformat(), "text": "egal"},
        "fenster.gestern_lange": {"art": "geaendert", "zeit": (JETZT - dt.timedelta(hours=13)).isoformat(),
                                  "tag": JETZT.date().isoformat(), "text": "egal"},
        "pv.gibt_es_nicht": {"art": "geaendert", "zeit": JETZT.isoformat(), "tag": JETZT.date().isoformat()},
    }
    erg = motor.analysieren(D)
    befunde = {b["id"]: b for bereich in erg["bereiche"].values() for b in bereich["befunde"]}
    gewollt = befunde["heizung.komfort_an_climate.h3"]
    assert gewollt["stufe"] == "ok" and gewollt["antwort"]["art"] == "gewollt" and gewollt["antwort"]["stufe_vorher"] == "info"
    assert "geraete.kuehlschrank_hoch" not in befunde  # geändert gemeldet, noch keine 12 Stunden her
    assert befunde["fenster.gestern_lange"]["antwort"]["besteht"] is True  # nach 12 Stunden immer noch da
    assert "pv.gibt_es_nicht" in erg["_antworten_erledigt"]  # Befund ist weg → Antwort erledigt
    alle = {b["id"] for b in erg["_alle"]}
    assert "geraete.kuehlschrank_hoch" in alle  # der Verlauf bekommt auch die ausgeblendeten
    # Folge-Empfehlung zu „Ventile bewusst offen“
    offen = befunde["heizung.ventile_offen"]
    assert "H3 Esstisch rechts" in offen["text"] and "Begrenz" not in offen["titel"]
    assert "1–2 K über die Wunschtemperatur" in offen["tipp"]


def test_geaendert_am_neuen_tag_mit_neuem_stand_ist_erledigt():
    D = hausdaten.bauen()
    gestern = JETZT - dt.timedelta(days=1)
    D.meta["antworten"] = {"licht.nachts": {"art": "geaendert", "zeit": gestern.isoformat(), "tag": gestern.date().isoformat(),
                                            "text": "alter Text von gestern"}}
    erg = motor.analysieren(D)
    befunde = {b["id"]: b for bereich in erg["bereiche"].values() for b in bereich["befunde"]}
    assert befunde["licht.nachts"]["antwort"] is None
    assert erg["_antworten_erledigt"] == ["licht.nachts"]


def test_verlauf_merkt_sich_die_antwort():
    v = verlauf.neu()
    b = {"id": "x.y", "titel": "T", "text": "A"}
    verlauf.fortschreiben(v, [b], JETZT)
    assert verlauf.fortschreiben(v, [{**b, "antwort": {"art": "gewollt", "notiz": "so ist es"}}], JETZT + dt.timedelta(minutes=5)) is True
    assert v["eintraege"][0]["antwort"] == {"art": "gewollt", "notiz": "so ist es"}


def test_lampen_zaehler_nicht_bei_den_spruengen():
    from pebs_hausanalyse.analyse import messwerte

    D = hausdaten.bauen()
    D.lampen = {"light.esstisch": {"leistung": "sensor.esstisch_power", "energie": "sensor.esstisch_energy"}}
    D.meta["spruenge"] = {"sensor.esstisch_energy": 3, "sensor.nas": 2}
    befund = next(b for b in messwerte.analysieren(D).befunde if b.id == "messwerte.spruenge")
    assert "esstisch" not in befund.text.lower() and "nas" in befund.text.lower()


def test_geraetedaten_vom_typenschild():
    """Mit dem Verbrauch laut Energielabel wird gegen das eigene Gerät verglichen statt gegen typische Werte."""
    D = hausdaten.bauen()
    D.meta["geraete_daten"] = {"kuehlschrank": {"hersteller_modell": "Bosch KGV36VL32", "etikett_kwh": 300},
                               "waschmaschine": {"etikett_kwh": 0.5}, "sensor.nas": {"etikett_kwh": 100}}
    g = motor.analysieren(D)["bereiche"]["geraete"]
    nach_id = {b["id"]: b for b in g["befunde"]}
    b = nach_id["geraete.kuehlschrank_etikett"]
    assert b["stufe"] == "warnung" and "Bosch KGV36VL32" in b["text"] and "2,5-mal" in b["text"]
    assert b["kosten_kurz"] == "+156 €/Jahr" and "Bosch KGV36VL32" in b["quelle"]
    assert "geraete.kuehlschrank_hoch" not in nach_id
    assert nach_id["geraete.waschmaschine_energie"]["titel"].endswith("als laut Etikett")
    assert "laut Etikett" in nach_id["geraete.waschmaschine_energie"]["kosten"]
    assert nach_id["geraete.etikett_sensor.nas"]["kosten"]
    kz = {k["key"]: k for k in g["kennzahlen"]}
    assert "laut Etikett 300 kWh" in kz["kuehlschrank"]["vergleich"] and "laut Etikett 0,50 kWh" in kz["waschmaschine"]["vergleich"]
    daten = {x["key"]: x for x in g["extra"]["geraete_daten"]}
    assert daten["kuehlschrank"]["hersteller_modell"] == "Bosch KGV36VL32" and daten["kuehlschrank"]["einheit"] == "kWh/Jahr"
    assert daten["waschmaschine"]["einheit"] == "kWh je Lauf" and daten["sensor.nas"]["einheit"] == "kWh/Jahr"
    assert daten["sensor.nas"]["bild"] == "image.hausanalyse_typenschild_nas"

    # Verbrauch passt zum Etikett: kein Defekt, aber ein Stromfresser
    D = hausdaten.bauen()
    D.meta["geraete_daten"] = {"kuehlschrank": {"etikett_kwh": 700}}
    nach_id = {b["id"]: b for b in motor.analysieren(D)["bereiche"]["geraete"]["befunde"]}
    assert nach_id["geraete.kuehlschrank_hoch"]["titel"].endswith("so viel wie laut Etikett")
    assert "geraete.kuehlschrank_etikett" not in nach_id

    # ohne Gerätedaten: der Tipp sagt, wo man sie einträgt
    nach_id = {b["id"]: b for b in motor.analysieren(hausdaten.bauen())["bereiche"]["geraete"]["befunde"]}
    assert "Typenschilder" in nach_id["geraete.kuehlschrank_hoch"]["tipp"]
