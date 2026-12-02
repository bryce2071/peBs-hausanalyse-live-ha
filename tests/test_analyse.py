"""Tests der Analyse mit synthetischen Hausdaten (ohne Home Assistant)."""

from __future__ import annotations

import datetime as dt

import hausdaten
import pytest
from pebs_hausanalyse.analyse import basis, geraete, messung, motor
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
        "heizung.ziel_hoch_Emmas Zimmer",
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
    # Emmas Ziel von 26 °C ist unrealistisch hoch → kein „zu kalt“, sondern „Ziel gewollt?“ mit dem Ist-Wert
    assert "heizung.kalt_Emmas Zimmer" not in gefunden
    emma = next(b for b in erg["befunde"] if b["id"] == "heizung.ziel_hoch_Emmas Zimmer")
    assert emma["stufe"] == "hinweis" and "Erreicht werden gerade" in emma["text"]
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


def _sieben_thermostate():
    D = hausdaten.bauen(cfg={
        "thermostate": ["climate.h1", "climate.h2", "climate.h3", "climate.h4", "climate.h5", "climate.h6", "climate.h7"],
        "raumfuehler": ["sensor.tl_wz", "sensor.tl_bad", "sensor.tl_dg", "sensor.tl_emma", "sensor.tl_party"],
    })
    D.bereiche.update({"climate.h2": "DG-Pit", "climate.h4": "Wohnzimmer", "climate.h5": "Küche", "climate.h7": "Wohnzimmer",
                       "sensor.tl_bad": "Bad", "sensor.tl_dg": "DG-Pit"})
    namen = {"climate.h2": "H2 DG-Pit", "climate.h4": "H4 TV", "climate.h5": "H5 Küche", "climate.h7": "H7 Esstisch links"}
    for t, name in namen.items():
        D.zustaende[t] = Zustand("heat", {"temperature": 21.0, "current_temperature": 21.0, "friendly_name": name})
    return D


def test_heizkoerper_namen_ohne_codes():
    D = _sieben_thermostate()
    namen = {h["trv"]: h["name"] for h in messung.heizkoerper_liste(D) if h.get("trv")}
    assert namen["climate.h3"] == "Wohnzimmer – Esstisch rechts"
    assert namen["climate.h4"] == "Wohnzimmer – TV"
    assert namen["climate.h2"] == "DG-Pit"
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
    D.bereiche["switch.ts_emma"] = "Emmas Zimmer"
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
    assert {"Bad", "Corinnas Zimmer", "Saras Zimmer", "Kellerraum", "Gäste-WC"} <= gemessen
    assert all(len({p["hk"] for p in r["positionen"] if p["seite"] != "LUFT"}) <= 3 for r in rund)
    # ein Fühler misst die Raumluft in einem Raum ohne Raumfühler
    luft = [p for r in rund for p in r["positionen"] if p["seite"] == "LUFT"]
    assert luft and all(p["hk"] in ("Corinnas Zimmer", "Saras Zimmer", "Kellerraum", "Gäste-WC") for p in luft)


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
    assert "switch.ts_emma" not in {a["entity_id"] for a in akt}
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
