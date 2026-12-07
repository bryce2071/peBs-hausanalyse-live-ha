"""Tests der Analyse mit synthetischen Hausdaten (ohne Home Assistant)."""

from __future__ import annotations

import datetime as dt
import math

import hausdaten
import pytest
from pebs_hausanalyse.analyse import basis, geraete, messung, motor, pv
from pebs_hausanalyse.analyse.basis import Daten, Zeile, Zustand


def ids(ergebnis):
    return {b["id"] for b in ergebnis["befunde"]}


def test_zahlen_und_texte():
    assert basis.de(1234.56, 1, "kWh") == "1.234,6 kWh"
    assert basis.de(None) == "–"
    assert basis.prozent(0.256) == "26 %"
    assert basis.prozent(0.1, vorzeichen=True) == "+10 %"
    assert basis.zahl("3,5") == 3.5
    assert basis.zahl("unavailable") is None
    assert basis.dauer_text(5400) == "1 h 30 min"
    assert basis.aufzaehlung(["a", "b", "c"]) == "a, b und c"
    assert basis.gradtage(5.0) == 15.0
    assert basis.gradtage(16.0) == 0.0
    a, b, r2 = basis.regression([(x, 2 + 3 * x) for x in range(10)])
    assert a == pytest.approx(2) and b == pytest.approx(3) and r2 == pytest.approx(1)
    assert basis.hoechste(["info", "hinweis", "ok"]) == "hinweis"


def test_verlauf_dauer_und_einschaltungen():
    jetzt = dt.datetime(2026, 12, 2, 12, tzinfo=dt.UTC)
    D = Daten(jetzt=jetzt)
    D.verlauf["light.x"] = [
        (jetzt - dt.timedelta(hours=10), "off", None),
        (jetzt - dt.timedelta(hours=5), "on", None),
        (jetzt - dt.timedelta(hours=3), "off", None),
        (jetzt - dt.timedelta(hours=2, minutes=59), "on", None),
        (jetzt - dt.timedelta(hours=1), "off", None),
    ]
    assert D.dauer("light.x", jetzt - dt.timedelta(hours=10)) == pytest.approx((2 * 3600) + (1 * 3600 + 59 * 60))
    laeufe = D.einschaltungen("light.x", jetzt - dt.timedelta(hours=10), luecke_s=120)
    assert len(laeufe) == 1


def test_summe_mit_luecken():
    jetzt = dt.datetime(2026, 12, 2, 12, tzinfo=dt.UTC)
    D = Daten(jetzt=jetzt)
    start = jetzt - dt.timedelta(hours=10)
    D.stunden["sensor.e"] = [Zeile(start=start + dt.timedelta(hours=i), delta=1.0 if i != 3 else None) for i in range(10)]
    assert D.summe("sensor.e", start, jetzt) == pytest.approx(9.0)
    D.stunden["sensor.f"] = [Zeile(start=start, delta=1.0)]
    assert D.summe("sensor.f", start, jetzt) == pytest.approx(1.0)


def test_gesamtanalyse_findet_typische_auffaelligkeiten():
    D = hausdaten.bauen()
    erg = motor.analysieren(D)
    gefunden = ids(erg)
    erwartet = {
        "waermepumpe.messung_plausibel",
        "waermepumpe.vorlauf_hoch",
        "waermepumpe.leistung_negativ",
        "heizung.ziel_hoch_Emilys Zimmer",
        "heizung.batterie_climate.h3",
        "geraete.kuehlschrank_hoch",
        "geraete.kuehlschrank_dauerlauf",
        "licht.lang_light.stehlampe",
        "fenster.nicht_erreichbar_binary_sensor.k1_party",
        "fenster.gestern_lange",
    }
    assert erwartet <= gefunden, erwartet - gefunden
    assert erg["status"] == "warnung"
    assert not [b for b in erg["befunde"] if b["titel"] == "Analyse fehlgeschlagen"]
    # Emilys Ziel von 26 °C ist unrealistisch hoch → kein „zu kalt“, sondern „Ziel gewollt?“ mit dem Ist-Wert
    assert "heizung.kalt_Emilys Zimmer" not in gefunden
    emily = next(b for b in erg["befunde"] if b["id"] == "heizung.ziel_hoch_Emilys Zimmer")
    assert emily["stufe"] == "hinweis" and "Erreicht werden gerade" in emily["text"]
    plaus = next(b for b in erg["befunde"] if b["id"] == "waermepumpe.messung_plausibel")
    assert "zeigt also zu viel an" in plaus["warum"] and "unrealistisch" in plaus["warum"]
    assert "Tagen ohne Autoladen" in plaus["warum"]
    assert erg["kpi"]["cop_7_tage"] == pytest.approx(3.9, abs=0.2)
    assert 18 < erg["kpi"]["wp_strom_m2"] < 22


def test_ausblenden():
    D = hausdaten.bauen()
    bis = (D.jetzt + dt.timedelta(days=1)).isoformat()
    D.meta["ausgeblendet"] = {"geraete.kuehlschrank_hoch": bis}
    assert "geraete.kuehlschrank_hoch" not in ids(motor.analysieren(D))


def test_modulfehler_reisst_nicht_alles_mit(monkeypatch):
    D = hausdaten.bauen()
    from pebs_hausanalyse.analyse import licht

    def kaputt(_):
        raise ValueError("kaputt")

    monkeypatch.setattr(licht, "analysieren", kaputt)
    erg = motor.analysieren(D)
    assert erg["bereiche"]["licht"]["befunde"][0]["titel"] == "Analyse fehlgeschlagen"
    assert erg["bereiche"]["waermepumpe"]["befunde"]


def test_laeufe_erkennung():
    t0 = dt.datetime(2026, 12, 1, 10, tzinfo=dt.UTC)
    zeilen = []
    for i in range(48):
        t = t0 + dt.timedelta(minutes=5 * i)
        an = i < 12 or 20 <= i < 30  # zwei Blöcke mit 40 min Pause
        zeilen.append(Zeile(start=t, delta=0.05 if an else 0.0001))
    # Waschmaschine: Pause > 20 min → zwei Läufe
    assert len(geraete.laeufe(zeilen, 0.004, 20, 0.15)) == 2
    # Spülmaschine: Pause bis 50 min erlaubt → ein Lauf
    assert len(geraete.laeufe(zeilen, 0.004, 50, 0.25)) == 1
    # Verbrauch je Stunde wird mitgeführt und ergibt zusammen den Lauf
    lauf = geraete.laeufe(zeilen, 0.004, 50, 0.25)[0]
    assert sum(lauf["je_stunde"].values()) == pytest.approx(lauf["kwh"])
    assert lauf["je_stunde"][t0] == pytest.approx(0.6)
    assert lauf["je_stunde"][t0 + dt.timedelta(hours=1)] == pytest.approx(8 * 0.0001 + 4 * 0.05)  # Pause, dann Lauf ab 11:40


# ---------------------------------------------------------------- Sonnenstrom: nur, wenn wirklich genug übrig war


def _einspeisen(D: Daten, kwh_je_stunde: float, von: int = 10, bis: int = 16) -> Daten:
    """Synthetisches Haus mit Einspeisung zwischen ``von`` und ``bis`` Uhr an allen Tagen (wie im Sommer)."""
    for z in D.stunden["sensor.einspeisung"]:
        if von <= z.start.hour < bis:
            z.delta = kwh_je_stunde
    return D


def _haus(einspeisung: dict[int, dict[int, float]], laeufe: dict[str, dict[int, float]], tage: int = 14) -> Daten:
    """Kleines Haus nur mit Stundenwerten: Einspeisung {Tag vor heute: {Stunde: kWh}}, Geräte {Gerät: {Stunde: kWh}} täglich."""
    jetzt = dt.datetime(2026, 6, 20, 18, 30, tzinfo=hausdaten.TZ)
    ids = {"waschmaschine": "sensor.wasch", "geschirrspueler": "sensor.spuel", "trockner": "sensor.trockner"}
    D = Daten(jetzt=jetzt, cfg={"netz_einspeisung": "sensor.einsp", "personen": 4,
                                **{art: eid for art, eid in ids.items() if art in laeufe}})
    for i in range(tage, -1, -1):
        tag = D.tagesbeginn(D.heute - dt.timedelta(days=i))
        for h in range(24):
            t = tag + dt.timedelta(hours=h)
            if t >= jetzt.replace(minute=0):
                break
            D.stunden.setdefault("sensor.einsp", []).append(Zeile(start=t, delta=einspeisung.get(i, {}).get(h, 0.0)))
            for art, je_stunde in laeufe.items():
                D.stunden.setdefault(ids[art], []).append(Zeile(start=t, delta=je_stunde.get(h, 0.001)))
    return D


def test_sonnenstrom_im_winter_kein_hinweis():
    """Wie Anfang Dezember: Die PV liefert, aber Wärmepumpe und Akku nehmen alles auf – nichts geht ins Netz."""
    D = hausdaten.bauen()
    assert sum(z.delta or 0 for z in D.stunden["sensor.einspeisung"]) == 0
    assert "geraete.ohne_sonne" not in ids(motor.analysieren(D))
    # auch kein „Heute viel Sonne – Geräte mittags laufen lassen“ am Vormittag
    morgens = hausdaten.bauen(jetzt=hausdaten.JETZT.replace(hour=9, minute=10))
    assert morgens.wert("sensor.pv_prognose") >= 10
    assert "pv.sonne_heute" not in {b.id for b in pv.analysieren(morgens).befunde}
    # ohne Einspeisezähler lässt sich nichts prüfen → kein Hinweis, auch bei Einspeisung
    ohne = _einspeisen(hausdaten.bauen(cfg={"netz_einspeisung": None}), 2.0)
    assert "geraete.ohne_sonne" not in {b.id for b in geraete.analysieren(ohne).befunde}


def test_sonnenstrom_hinweis_wenn_wirklich_uebrig():
    """Wie im Sommer: mittags 2 kWh je Stunde übrig, die Spülmaschine läuft trotzdem abends – Waschmaschine und Trockner mittags."""
    D = _einspeisen(hausdaten.bauen(), 2.0)
    befund = next(b for b in geraete.analysieren(D).befunde if b.id == "geraete.ohne_sonne")
    assert "Geschirrspüler (14 von 14 Läufen)" in befund.text
    assert "Waschmaschine" not in befund.text and "Trockner" not in befund.text
    assert "zwischen 10 und 16 Uhr" in befund.text
    assert befund.werte["tage_mit_ueberschuss"] == 14
    assert befund.werte["verschiebbar_kwh"] > 5
    # und am Vormittag der Tipp für heute – mit dem, was an ähnlichen Tagen übrig war
    morgens = _einspeisen(hausdaten.bauen(jetzt=hausdaten.JETZT.replace(hour=9, minute=10)), 2.0)
    tipp = next(b for b in pv.analysieren(morgens).befunde if b.id == "pv.sonne_heute")
    assert "rund 12 kWh übrig, meist zwischen 10 und 16 Uhr" in tipp.text


def test_sonnenstrom_zu_wenig_uebrig():
    """Etwas Einspeisung, aber zu wenig für einen Lauf: kein Hinweis."""
    # 0,3 kWh je Stunde mittags: in zwei Stunden nicht einmal 1 kWh
    D = _haus({i: {12: 0.3, 13: 0.3} for i in range(1, 15)}, {"geschirrspueler": {20: 0.5, 21: 0.5}})
    assert "geraete.ohne_sonne" not in {b.id for b in geraete.analysieren(D).befunde}
    # 1 kWh am Tag übrig, der Trockner braucht aber 2 kWh – der Akku müsste das meiste liefern
    D = _haus({i: {12: 0.5, 13: 0.5} for i in range(1, 15)}, {"trockner": {19: 1.0, 20: 1.0}})
    assert "geraete.ohne_sonne" not in {b.id for b in geraete.analysieren(D).befunde}


def test_sonnenstrom_ueberschuss_zaehlt_nur_einmal():
    """Ein Überschuss-Tag reicht für einen Lauf – nicht für die Waschmaschine und die Spülmaschine zugleich."""
    uebrig = {i: {12: 0.6, 13: 0.6} for i in (12, 10, 8, 6, 4)}
    D = _haus(uebrig, {"waschmaschine": {18: 0.5, 19: 0.5}, "geschirrspueler": {20: 0.5, 21: 0.5}})
    befund = next(b for b in geraete.analysieren(D).befunde if b.id == "geraete.ohne_sonne")
    # fünf Tage mit Überschuss → fünf verschiebbare Läufe (jeweils die Waschmaschine des Vortags)
    assert befund.werte["laeufe"] == {"waschmaschine": {"laeufe": 14, "sonne": 0, "verschiebbar": 5, "kwh": pytest.approx(5.0, abs=0.1)}}
    assert "Waschmaschine (5 von 14 Läufen)" in befund.text and "Geschirrspüler" not in befund.text
    assert befund.werte["tage_mit_ueberschuss"] == 5
    # nur an drei Tagen übrig (wie Mitte November): 3 von 14 Läufen sind nicht „oft“ → kein Hinweis
    D = _haus({i: {12: 0.6, 13: 0.6} for i in (10, 7, 4)}, {"waschmaschine": {18: 0.5, 19: 0.5}})
    assert "geraete.ohne_sonne" not in {b.id for b in geraete.analysieren(D).befunde}


def _sieben_thermostate():
    D = hausdaten.bauen(cfg={
        "thermostate": ["climate.h1", "climate.h2", "climate.h3", "climate.h4", "climate.h5", "climate.h6", "climate.h7"],
        "raumfuehler": ["sensor.tl_wz", "sensor.tl_bad", "sensor.tl_dg", "sensor.tl_emily", "sensor.tl_party"],
    })
    D.bereiche.update({"climate.h2": "DG-Pia", "climate.h4": "Wohnzimmer", "climate.h5": "Küche", "climate.h7": "Wohnzimmer",
                       "sensor.tl_bad": "Bad", "sensor.tl_dg": "DG-Pia"})
    namen = {"climate.h2": "H2 DG-Pia", "climate.h4": "H4 TV", "climate.h5": "H5 Küche", "climate.h7": "H7 Esstisch links"}
    for t, name in namen.items():
        D.zustaende[t] = Zustand("heat", {"temperature": 21.0, "current_temperature": 21.0, "friendly_name": name})
    return D


def test_heizkoerper_namen_ohne_codes():
    D = _sieben_thermostate()
    namen = {h["trv"]: h["name"] for h in messung.heizkoerper_liste(D) if h.get("trv")}
    assert namen["climate.h3"] == "Wohnzimmer – Esstisch rechts"
    assert namen["climate.h4"] == "Wohnzimmer – TV"
    assert namen["climate.h2"] == "DG-Pia"
    D.zustaende["climate.h4"] = Zustand("heat", {"friendly_name": "H4"})
    D.zustaende["climate.h7"] = Zustand("heat", {"friendly_name": "Wohnzimmer Fenster"})
    namen = {h["trv"]: h["name"] for h in messung.heizkoerper_liste(D) if h.get("trv")}
    assert namen["climate.h4"] == "Wohnzimmer – Heizkörper 2"
    assert namen["climate.h7"] == "Wohnzimmer – Fenster"


FUEHLER = [f"sensor.snzb_{i}" for i in range(1, 8)]


def _mit_fuehlern(D):
    D.meta["fuehler"] = list(FUEHLER)
    for f in FUEHLER:
        D.zustaende[f] = Zustand("20.0", {"friendly_name": f"SNZB {f[-1]}", "unit_of_measurement": "°C"})
    D.bereiche["switch.ts_wz"] = "Wohnzimmer"
    D.bereiche["switch.ts_emily"] = "Emilys Zimmer"
    return D


def _zuordnen(z, fuehler):
    """Fühler der Reihe nach „anwärmen“ – jeder bekommt die nächste offene Messstelle."""
    for f in fuehler:
        z, _ = messung.fuehler_wert(z, f, 20.0, "t")
        z, meldung = messung.fuehler_wert(z, f, 24.5, "t")
        assert meldung and "Erkannt" in meldung
    return z


def test_plan_flurtest_und_rundgang():
    D = _mit_fuehlern(_sieben_thermostate())
    plan = messung.plan_erstellen(D)
    erste = plan[0]
    assert erste["art"] == "flurtest" and erste["test_hk"] == "Flur/Eingang" and erste["testraum"] == "Wohnzimmer"
    stellen = [(p["hk"], p["seite"]) for p in erste["positionen"]]
    wz = [hk for hk, _ in stellen if hk != "Flur/Eingang"]
    # drei Wohnzimmer-Heizkörper je Vor- und Rücklauf, dazu der Flur-Vorlauf = 7 Fühler
    assert len(stellen) == 7 and len(set(wz)) == 3 and ("Flur/Eingang", "VL") in stellen
    assert [a["key"] for a in erste["abschnitte"]] == ["A1", "B", "A2"]
    rund = plan[1:]
    gemessen = {p["hk"] for r in rund for p in r["positionen"]}
    # alle übrigen Heizkörper, aber nicht der Kellerflur („aus“) und nicht doppelt Flur/Wohnzimmer
    assert "Flur im Keller" not in gemessen and "Flur/Eingang" not in gemessen
    assert {"Bad", "Coras Zimmer", "Sannes Zimmer", "Kellerraum", "Gäste-WC"} <= gemessen
    assert all(len({p["hk"] for p in r["positionen"] if p["seite"] != "LUFT"}) <= 3 for r in rund)
    # ein Fühler misst die Raumluft in einem Raum ohne Raumfühler
    luft = [p for r in rund for p in r["positionen"] if p["seite"] == "LUFT"]
    assert luft and all(p["hk"] in ("Coras Zimmer", "Sannes Zimmer", "Kellerraum", "Gäste-WC") for p in luft)


def _fuehler_setzen(D, anzahl):
    D.meta["fuehler"] = FUEHLER[:anzahl]
    return D


def test_plan_mit_sechs_fuehlern():
    D = _fuehler_setzen(_mit_fuehlern(_sieben_thermostate()), 6)
    plan = messung.plan_erstellen(D)
    stellen = [(p["hk"], p["seite"]) for p in plan[0]["positionen"]]
    # Flur-Vorlauf bleibt (Kontrolle, ob der Flur wirklich zu war); ein Wohnzimmer-Heizkörper nur mit Vorlauf
    assert len(stellen) == 6 and ("Flur/Eingang", "VL") in stellen
    assert sum(1 for _, s in stellen if s == "RL") == 2
    assert messung._flur_stellen(plan[0]) == ("Esstisch rechts und TV je Vor- und Rücklauf, Esstisch links nur Vorlauf, "
                                              "dazu Flur/Eingang (Vorlauf)")
    # Rundgang: alle 6 Fühler je Runde genutzt (3 Heizkörper), keine halb leeren Runden
    rund = plan[1:]
    assert len(rund) == 3
    assert all(len(r["positionen"]) == 6 for r in rund)
    v = messung.ansicht(D, messung.neu())
    assert "Esstisch links nur Vorlauf" in v["anleitung"] and "Gefunden: **6 Anlegefühler**" in v["anleitung"]
    assert [k["aktion"] for k in v["knoepfe"]] == ["starten"]


def test_start_erst_mit_gekoppelten_fuehlern():
    D = _fuehler_setzen(_mit_fuehlern(_sieben_thermostate()), 0)
    v = messung.ansicht(D, messung.neu())
    assert v["knoepfe"] == [] and "Noch keine Anlegefühler gefunden" in v["anleitung"]
    z, aktionen, meldung = messung.schritt(D, messung.neu(), "starten")
    assert z["phase"] == "aus" and not aktionen and "mindestens zwei" in meldung


def test_plan_passt_sich_an_spaeter_gekoppelte_fuehler_an():
    D = _fuehler_setzen(_mit_fuehlern(_sieben_thermostate()), 4)
    z, _, _ = messung.schritt(D, messung.neu(), "starten")
    assert len(z["runden"][0]["positionen"]) == 4 and z["plan_fuehler"] == 4
    z = _zuordnen(z, FUEHLER[:2])
    zugeordnet = {(p["hk"], p["seite"]): p["fuehler"] for p in z["runden"][0]["positionen"] if p["fuehler"]}
    # zwei weitere Fühler gekoppelt → Plan für 6, die schon angebrachten behalten ihre Stelle
    _fuehler_setzen(D, 6)
    z, meldung = messung.anpassen(D, z)
    assert meldung and "6 Anlegefühler" in meldung
    pos = z["runden"][0]["positionen"]
    assert len(pos) == 6 and z["phase"] == "zuordnung" and z["plan_fuehler"] == 6
    assert {(p["hk"], p["seite"]): p["fuehler"] for p in pos if p["fuehler"]} == zugeordnet
    assert len(z["runden"][0]["alle_positionen"]) == 6
    # die neuen Fühler lassen sich danach ganz normal zuordnen
    z = _zuordnen(z, FUEHLER[2:6])
    assert z["phase"] == "bereit"
    # nichts zu tun, solange sich die Zahl nicht ändert – und nie nach dem Start der Messung
    assert messung.anpassen(D, z)[1] is None
    z, _, _ = messung.schritt(D, z, "weiter")
    _fuehler_setzen(D, 7)
    assert messung.anpassen(D, z)[1] is None


def _reihe(D, eid, abschnitte):
    """5-Minuten-Werte für eine Entität: [(von, bis, wert)]."""
    zeilen = D.fuenf.setdefault(eid, [])
    for von, bis, wert in abschnitte:
        t = von
        while t < bis:
            zeilen.append(Zeile(start=t, mittel=wert))
            t += dt.timedelta(minutes=5)
    zeilen.sort(key=lambda z: z.start)


def test_flurtest_ablauf_und_ergebnis():
    D = _mit_fuehlern(_sieben_thermostate())
    J = D.jetzt.replace(minute=0, second=0, microsecond=0)
    D.jetzt = J
    z, akt, meldung = messung.schritt(D, messung.neu(), "starten")
    assert z["phase"] == "zuordnung" and not akt and "anwärmen" in meldung
    v = messung.ansicht(D, z)
    assert "Jetzt dran" in v["anleitung"] and v["messpunkte"][0]["status"] == "offen" and v["hilfe"]
    # Ein Fühler, der nur wenig wärmer wird, wird nicht erkannt
    z, m = messung.fuehler_wert(z, FUEHLER[0], 21.0, "t")
    assert m is None
    z = _zuordnen(z, FUEHLER)
    assert z["phase"] == "bereit"
    positionen = z["runden"][0]["positionen"]
    assert [p["fuehler"] for p in positionen] == FUEHLER

    z, akt, _ = messung.schritt(D, z, "weiter")
    assert z["phase"] == "messen"
    trvs = {a["entity_id"] for a in akt if a["art"] == "solltemp"}
    assert trvs == {"climate.h3", "climate.h4", "climate.h7"} and all(a["wert"] == 24.0 for a in akt if a["art"] == "solltemp")
    assert {"art": "schalter", "entity_id": "switch.ts_wz", "an": False} in akt
    assert "switch.ts_emily" not in {a["entity_id"] for a in akt}
    # Durchsetzen: Thermostat steht noch auf 22 °C → zurück auf 24 °C
    assert {"art": "solltemp", "entity_id": "climate.h3", "wert": 24.0} in messung.durchsetzen(D, z)

    # Messwerte: Heizkreis 35 °C; Wohnzimmer bekommt nur mit offenem Flur warmes Wasser
    a1, b, a2 = (J - dt.timedelta(hours=40), J - dt.timedelta(hours=27)), (J - dt.timedelta(hours=27), J - dt.timedelta(hours=14)), \
        (J - dt.timedelta(hours=14), J)
    _reihe(D, "sensor.hk_ist", [(a1[0], J, 35.0)])
    werte = {"VL": (33.0, 23.5, 33.0), "RL": (29.5, 22.5, 29.5)}
    for p in positionen:
        if p["hk"] == "Flur/Eingang":
            reihe = (33.0, 20.5, 33.0) if p["seite"] == "VL" else (29.0, 20.5, 29.0)
        else:
            reihe = werte[p["seite"]]
        _reihe(D, p["fuehler"], [(a1[0], a1[1], reihe[0]), (b[0], b[1], reihe[1]), (a2[0], a2[1], reihe[2])])

    runde = z["runden"][0]
    runde["abschnitte"][0]["start"] = a1[0].isoformat()
    z, akt, meldung = messung.auto(D, z)
    assert z["phase"] == "warten" and "zudrehen" in meldung
    runde["abschnitte"][0]["ende"] = a1[1].isoformat()
    v = messung.ansicht(D, z)
    assert v["knoepfe"][0]["text"] == "Erledigt" and "zudrehen" in v["anleitung"]

    z, _, _ = messung.schritt(D, z, "weiter")
    assert z["phase"] == "messen"
    runde["abschnitte"][1]["start"] = b[0].isoformat()
    z, _, meldung = messung.auto(D, z)
    assert z["phase"] == "warten" and "wieder" in meldung
    runde["abschnitte"][1]["ende"] = b[1].isoformat()
    z, _, _ = messung.schritt(D, z, "weiter")
    runde["abschnitte"][2]["start"] = a2[0].isoformat()
    z, akt, meldung = messung.auto(D, z)
    assert z["phase"] == "zwischenergebnis"
    # Thermostate und Wohnzimmer-Regler zurück
    assert {"art": "schalter", "entity_id": "switch.ts_wz", "an": True} in akt
    assert {"art": "solltemp", "entity_id": "climate.h3", "wert": 22.0} in akt

    erg = runde["ergebnis"]
    fazit = erg["fazit"]
    assert fazit["stufe"] == "warnung" and "hängt am Heizkörper Flur/Eingang" in fazit["titel"]
    assert fazit["werte"]["ankommen_offen"] > 0.7 and fazit["werte"]["ankommen_zu"] < 0.3
    assert any("nie ganz zudrehen" in t for t in fazit["was_tun"])
    wz_zeilen = [zl for zl in erg["zeilen"] if zl["heizkoerper"] not in ("Flur/Eingang",)]
    assert all(zl["stufe"] == "warnung" for zl in wz_zeilen)
    v = messung.ansicht(D, z)
    assert v["knoepfe"][0]["text"] == "Rundgang starten" and "Was tun" in v["anleitung"]

    # Rundgang starten → neue Zuordnung; dann beenden → Ergebnis
    z, _, _ = messung.schritt(D, z, "rundgang")
    assert z["phase"] == "zuordnung" and z["runde"] == 2
    assert all(p["fuehler"] is None for p in z["runden"][1]["positionen"])
    z, akt, _ = messung.schritt(D, z, "beenden")
    assert z["phase"] == "fertig" and {"art": "wiederherstellen"} in akt
    ges = z["zusammenfassung"]
    assert ges["fazits"] and ges["was_tun"]
    v = messung.ansicht(D, z)
    assert "Was tun" in v["anleitung"] and v["knoepfe"][0]["aktion"] == "starten"


def test_flurtest_ohne_abhaengigkeit_und_urteile():
    assert messung._urteil({"ankommen": 0.9, "spreizung": 6})[0] == "ok"
    assert messung._urteil({"ankommen": 0.9, "spreizung": 2})[1] == "Gut versorgt, viel Durchfluss"
    assert messung._urteil({"ankommen": 0.7, "spreizung": 8})[0] == "hinweis"
    assert messung._urteil({"ankommen": 0.45, "spreizung": 8})[1] == "Bekommt zu wenig warmes Wasser"
    assert messung._urteil({"ankommen": 0.2})[1] == "Kommt kaum Wärme an"
    assert messung._urteil({"ankommen": 0.9, "spreizung": 20})[0] == "warnung"
    runde = {"art": "flurtest", "test_hk": "Flur", "testraum": "Wohnzimmer",
             "positionen": [{"hk": "WZ 1", "seite": "VL"}, {"hk": "Flur", "seite": "VL"}], "abschnitte": []}
    hks = lambda wz, flur: {"WZ 1": {"ankommen": wz, "traum": 21.0}, "Flur": {"ankommen": flur, "traum": 20.0}}  # noqa: E731
    werte = {"A1": {"hks": hks(0.85, 0.8), "thk": 35}, "B": {"hks": hks(0.83, 0.05), "thk": 35}, "A2": {"hks": hks(0.86, 0.8), "thk": 35}}
    erg = messung._bewerten_flurtest(runde, werte)
    assert erg["fazit"]["stufe"] == "ok" and "Kein Einfluss" in erg["fazit"]["titel"]
    # Flur war im Abschnitt B gar nicht zu → unsicher
    werte["B"]["hks"]["Flur"]["ankommen"] = 0.7
    assert "nicht ganz zu" in messung._bewerten_flurtest(runde, werte)["fazit"]["titel"]


def test_alter_messzustand_wird_verworfen():
    alt = {"phase": "runde", "runde": 1, "runden": [{"zuordnung": []}]}
    assert messung.gueltig(alt)["phase"] == "aus"



def test_wechselrichter_nachts_kein_fehler():
    from pebs_hausanalyse.analyse.basis import Zustand

    D = hausdaten.bauen()
    D.zustaende["sensor.wr_fehler"] = Zustand("too_little_dc_power_for_feed_in_operation", {}, D.jetzt)
    assert not [i for i in ids(motor.analysieren(D)) if i.startswith("pv.fehler_")]
    D.zustaende["sensor.wr_fehler"] = Zustand("isolation_error", {}, D.jetzt)
    assert "pv.fehler_sensor.wr_fehler" in ids(motor.analysieren(D))


def test_wallbox_gegen_netzzaehler():
    """Lädt die Wallbox mit 10,3 kW, zeigt der Netzzähler aber nur 7 kW (nachts, Akku leer) → Warnung, Haushalt unsicher."""
    from pebs_hausanalyse.analyse import energie, strom
    from pebs_hausanalyse.analyse.basis import Zeile

    D = hausdaten.bauen(cfg={"netz_leistung": "sensor.netz_kw"})
    wb, netz = [], []
    t = (D.jetzt - dt.timedelta(days=8)).replace(minute=0, second=0, microsecond=0)
    while t < D.jetzt.replace(minute=0, second=0, microsecond=0):
        laedt = t.weekday() in (0, 3) and 1 <= t.hour <= 3
        wb.append(Zeile(start=t, mittel=10300.0 if laedt else 0.0))
        netz.append(Zeile(start=t, mittel=7000.0 if laedt else 900.0))
        t += dt.timedelta(hours=1)
    D.stunden["sensor.wallbox_kw"] = wb
    D.stunden["sensor.netz_kw"] = netz
    erg = strom.wallbox_gegen_netz(D)
    assert erg and erg["stunden"] >= 4 and erg["wallbox_w"] == pytest.approx(10300)
    alles = motor.analysieren(D)
    assert "strom.wallbox_netz" in ids(alles)
    hh = next(b for b in alles["befunde"] if b["id"] == "strom.haushalt_vergleich")
    assert "unsicher" in hh["titel"]
    # Ladetage kommen aus der Ladeleistung
    tage = [D.heute - dt.timedelta(days=i) for i in range(1, 8)]
    assert {t.weekday() for t in energie.ladetage(D, tage)} == {0, 3}


def test_abbrechen_stellt_zurueck():
    D = _mit_fuehlern(_sieben_thermostate())
    z, _, _ = messung.schritt(D, messung.neu(), "starten")
    z = _zuordnen(z, FUEHLER)
    z, _, _ = messung.schritt(D, z, "weiter")
    z, akt, _ = messung.schritt(D, z, "abbrechen")
    assert z["phase"] == "abgebrochen" and akt == [{"art": "wiederherstellen"}]
    wieder = messung.wiederherstellen_aktionen(z)
    assert {"art": "schalter", "entity_id": "switch.ts_wz", "an": True} in wieder
    assert {"art": "solltemp", "entity_id": "climate.h4", "wert": 21.0} in wieder
    assert messung.ansicht(D, z)["knoepfe"][0]["aktion"] == "starten"


def _kennzahl(ergebnis, key):
    for bereich in ergebnis["bereiche"].values() if isinstance(ergebnis.get("bereiche"), dict) else ergebnis.get("bereiche", []):
        for k in bereich.get("kennzahlen", []):
            if k["key"] == key:
                return k
    return None


def test_grundlast_aus_peBs_grundlast():
    """Mit eingestellter Integration peBs Grundlast gilt deren geprüfter Wert – samt bekannten Geräten im Befund."""
    D = hausdaten.bauen(cfg={"grundlast_quelle": "sensor.grundlast"})
    D.zustaende["sensor.grundlast"] = Zustand("392.3", {
        "qualitaet": "gut", "vorher_w": 380.0, "unbekannt_w": 250.0,
        "bekannte_geraete": {"NAS": 19.0, "Kühlschrank": 94.0, "Aquarium": 29.0},
    })
    alles = motor.analysieren(D)
    k = _kennzahl(alles, "grundlast")
    assert k and k["wert"] == pytest.approx(392.3)
    hoch = next(b for b in alles["befunde"] if b["id"] == "strom.grundlast_hoch")
    assert "Kühlschrank 94 W, Aquarium 29 W und NAS 19 W" in hoch["warum"] and "unbekannt bleiben ≈ 250 W" in hoch["warum"]


def test_grundlast_messung_unsicher():
    D = hausdaten.bauen(cfg={"grundlast_quelle": "sensor.grundlast"})
    D.zustaende["sensor.grundlast"] = Zustand("unknown", {
        "qualitaet": "keine_leistung", "hinweis": "FRITZ meldet fast keine Leistung … PIN …"})
    alles = motor.analysieren(D)
    b = next(b for b in alles["befunde"] if b["id"] == "strom.grundlast_messung")
    assert b["stufe"] == "hinweis" and "PIN" in b["text"]
    assert not any(x["id"] in ("strom.grundlast_hoch", "strom.grundlast_gestiegen") for x in alles["befunde"])
    k = _kennzahl(alles, "grundlast")
    assert k and k["text"] == "unsicher"
    D.zustaende["sensor.grundlast"] = Zustand("unknown", {"qualitaet": "wenig_daten"})
    alles = motor.analysieren(D)
    assert "strom.grundlast_messung" not in ids(alles)


def test_glykol_und_grenze():
    from pebs_hausanalyse.analyse import wp_messung as M

    assert M.traeger_faktor("wasser", 30) == 1.0
    assert M.traeger_faktor(None, None) == 1.0
    assert M.traeger_faktor("propylenglykol", 30) == pytest.approx(0.96)
    assert M.traeger_faktor("ethylenglykol", 35) == pytest.approx(0.88)
    assert M.traeger_faktor("propylenglykol", 90) == pytest.approx(0.88)  # über 60 % begrenzt
    assert M.waermeleistung_kw(30.0, 45.0, 41.0) == pytest.approx(8.3)
    assert M.waermeleistung_kw(30.0, 45.0, None) is None
    assert M.volumen_l_min(1.8, "m³/h") == pytest.approx(30.0)
    assert M.leistung_kw(2.6, "kW") == 2.6 and M.leistung_kw(-1450.0, "W") == pytest.approx(-1.45)
    # bei −1 °C draußen und 45 °C Vorlauf sind ~3,5 das Höchste – 5,5 ist unmöglich
    assert 3.2 < M.cop_grenze(45, -1) < 3.8
    assert 4.6 < M.cop_grenze(35, 7) < 5.5
    assert M.cop_grenze(45, None) is None and M.cop_grenze(35, None, luft=False) > 4


def test_messung_netzabgleich_und_plausibilitaet():
    D = hausdaten.mit_messung(hausdaten.bauen())
    from pebs_hausanalyse.analyse import wp_messung as M

    erg = M.auswerten(D)
    a = erg["abgleich"]
    assert a["zaehler"]["faktor"] == pytest.approx(1.0, abs=0.05) and a["zaehler"]["r2"] > 0.8
    assert a["steuerung"]["faktor"] == pytest.approx(1 / hausdaten.STEUERUNG_FAKTOR, abs=0.04)
    assert M.bestaetigt(a, "zaehler") and M.widerlegt(a, "steuerung")
    e = erg["effizienz"]
    assert e["prozent_je_k"] == pytest.approx((math.exp(hausdaten.JE_KELVIN) - 1) * 100, abs=0.1) and e["mit_aussen"]
    assert sum(1 for s in e["stufen"] if s["relativ"] == 1.0) == 1
    # auf gleiche Außentemperatur umgerechnet: höherer Vorlauf → niedrigere Effizienz, etwa 2 % je K
    rel = [s["relativ"] for s in e["stufen"]]
    assert rel == sorted(rel, reverse=True) and e["aussen"] is not None
    b = erg["bilanz"]
    assert b["waerme_isg"] > 0 and b["strom_zaehler"] > 0 and b["grenze"] > 3
    j = erg["jetzt"]
    assert j["modus"] == "heizen" and j["basis"] == "steuerung"
    erwartet = hausdaten.cop_echt(hausdaten.JETZT) * hausdaten.WAERME_ZU_HOCH / hausdaten.STEUERUNG_FAKTOR
    assert j["cop"] == pytest.approx(erwartet, rel=0.01)

    ergebnis = motor.analysieren(D)
    wp = ergebnis["bereiche"]["waermepumpe"]
    befunde = {x["id"]: x for x in wp["befunde"]}
    plaus = befunde["waermepumpe.messung_plausibel"]
    assert plaus["stufe"] == "info" and plaus["titel"].startswith("Steuerung zeigt zu viel Strom")
    assert "Abgleich mit dem Netzzähler" in plaus["warum"] and "Netzzähler den Zähler bestätigt" in plaus["warum"]
    waerme = befunde["waermepumpe.waerme_zu_hoch"]
    assert waerme["stufe"] == "info" and "Propylenglykol 30 %" in waerme["warum"]
    assert waerme["werte"]["faktor_mindestens"] > 1.15
    keys = {k["key"] for k in wp["kennzahlen"]}
    assert {"cop_jetzt", "netz_abgleich", "effizienz_je_kelvin", "waerme_vergleich"} <= keys
    assert ergebnis["kpi"]["cop_jetzt"] == pytest.approx(erwartet, rel=0.01)
    assert ergebnis["kpi"]["effizienz_je_kelvin"] == pytest.approx(2.02, abs=0.1)
    assert wp["extra"]["cop_vorlauf"]["stufen"]
    vorlauf = befunde.get("waermepumpe.vorlauf_hoch")
    if vorlauf:
        assert "(aus euren Daten)" in vorlauf["kosten"] and "rund 2,0 % Effizienz" in vorlauf["warum"]
    # die Wärmemengen sind nachweislich zu hoch → beim Warmwasser wird mit dem höchstens möglichen Wert verglichen
    ww = next(k for k in wp["kennzahlen"] if k["key"] == "warmwasser")
    assert "laut Plausibilität höchstens" in ww["vergleich"]
    m2 = next(k for k in wp["kennzahlen"] if k["key"] == "heizwaerme_m2")
    assert "laut Plausibilität höchstens" in m2["vergleich"]


def test_messung_ohne_volumenstrom_bleibt_still():
    D = hausdaten.bauen()
    erg = motor.analysieren(D)
    keys = {k["key"] for k in erg["bereiche"]["waermepumpe"]["kennzahlen"]}
    assert not keys & {"cop_jetzt", "netz_abgleich", "effizienz_je_kelvin"}
    assert "waermepumpe.waerme_zu_hoch" not in ids(erg)
    assert next(b for b in erg["befunde"] if b["id"] == "waermepumpe.messung_plausibel")["stufe"] == "warnung"
