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
    for t in ("climate.h2", "climate.h4", "climate.h5", "climate.h7"):
        D.zustaende[t] = Zustand("heat", {"temperature": 21.0, "current_temperature": 21.0, "friendly_name": t[-2:].upper()})
    return D


def test_plan_mit_sieben_thermostaten():
    D = _sieben_thermostate()
    plan = messung.plan_erstellen(D)
    assert [r["art"] for r in plan] == ["ist", "ohne", "kurve"]
    zweite = {z["heizkoerper"]: z for z in plan[1]["zuordnung"]}
    assert set(zweite) == {"Bad", "Corinnas Zimmer", "Saras Zimmer", "Flur/Eingang", "Kellerraum", "Gäste-WC"}
    assert zweite["Kellerraum"]["thermostat"] == "climate.h1"  # Keller-Thermostat bleibt im Keller
    assert zweite["Bad"]["fuehler"] == "sensor.tl_bad"
    assert zweite["Corinnas Zimmer"]["fuehler"] and zweite["Saras Zimmer"]["fuehler"]
    assert zweite["Gäste-WC"]["fuehler"] is None  # WC bekommt als Letztes einen Fühler
    assert plan[2]["heizkurve"] == {"entity_id": "number.heizkurve", "alt": 0.75, "neu": 0.7}
    # Kellerflur ist „aus“ → wird nicht gemessen
    assert all("Keller" not in z["heizkoerper"] or z["heizkoerper"] == "Kellerraum" for z in plan[1]["zuordnung"])


def test_messung_ablauf_komplett():
    D = _sieben_thermostate()
    z = messung.neu()
    z, akt, _ = messung.schritt(D, z, "starten")
    assert z["phase"] == "vorbereitung" and not akt
    z, akt, _ = messung.schritt(D, z, "weiter")
    assert z["phase"] == "runde" and z["runde"] == 1
    arten = [a["art"] for a in akt]
    assert arten.count("schalter") == 2 and arten.count("solltemp") == 7
    assert z["gesichert"]["schalter"] == {"switch.ts_wz": "on", "switch.ts_emma": "on"}
    assert z["gesichert"]["heizkurve"] == {"entity_id": "number.heizkurve", "wert": 0.75}

    # Durchsetzen: Thermostat mit falschem Soll wird zurückgestellt, eingeschaltete Regler wieder aus
    akt = messung.durchsetzen(D, z)
    assert {"art": "solltemp", "entity_id": "climate.h6", "wert": 21.0} in akt
    assert {"art": "schalter", "entity_id": "switch.ts_wz", "an": False} in akt

    # Runde 1 zurückdatieren (80 h, kalt genug) → automatisch zum Umbau
    z["runden"][0]["start"] = (D.jetzt - dt.timedelta(hours=80)).isoformat()
    z, akt, meldung = messung.auto(D, z)
    assert z["phase"] == "umbau" and "fertig" in meldung
    assert z["runden"][0]["ergebnis"]
    ansicht = messung.ansicht(D, z)
    assert "Thermostate umsetzen" in ansicht["anleitung"] and "Kellerraum" in ansicht["anleitung"]
    assert ansicht["knoepfe"] == ["weiter", "zurueck", "abbrechen"]

    z, akt, _ = messung.schritt(D, z, "weiter")
    assert z["phase"] == "runde" and z["runde"] == 2
    z["runden"][1]["start"] = (D.jetzt - dt.timedelta(hours=75)).isoformat()
    z, akt, _ = messung.auto(D, z)
    assert z["phase"] == "umbau"
    ansicht = messung.ansicht(D, z)
    assert "zurück" in ansicht["anleitung"] and "0,70" in ansicht["anleitung"]

    z, akt, _ = messung.schritt(D, z, "weiter")
    assert {"art": "zahl", "entity_id": "number.heizkurve", "wert": 0.7} in akt
    z["runden"][2]["start"] = (D.jetzt - dt.timedelta(hours=75)).isoformat()
    z, akt, _ = messung.auto(D, z)
    assert z["phase"] == "fertig"
    assert {"art": "wiederherstellen"} in akt
    wieder = messung.wiederherstellen_aktionen(z)
    assert {"art": "zahl", "entity_id": "number.heizkurve", "wert": 0.75} in wieder
    assert {"art": "schalter", "entity_id": "switch.ts_wz", "an": True} in wieder
    ges = z["zusammenfassung"]
    assert ges["heizkoerper"] and ges["heizkurve"]
    ansicht = messung.ansicht(D, z)
    assert ansicht["phase"] == "fertig" and ansicht["knoepfe"] == ["starten"]


def test_messung_bewertung_urteile():
    D = _sieben_thermostate()
    z = messung.neu()
    z, _, _ = messung.schritt(D, z, "starten")
    z, _, _ = messung.schritt(D, z, "weiter")
    runde = z["runden"][0]
    runde["start"] = (D.jetzt - dt.timedelta(hours=80)).isoformat()
    ergebnisse = {e["thermostat"]: e for e in messung.bewerten(D, z, runde)}
    # Emma: Raum 21,2 °C, Ziel (gemessen am Thermostat-Soll 28 °C im Verlauf) → nicht erreicht, Heizkörper kaum wärmer → kalt
    assert ergebnisse["climate.h6"]["urteil"] in ("kalt", "zu_schwach")
    # Partyraum: 21,5 °C bei Soll 21 °C → passt
    assert ergebnisse["climate.h1"]["urteil"] == "passt"
    # Thermostate ohne Verlauf/Fühlerdaten → zu wenig Daten
    assert ergebnisse["climate.h5"]["urteil"] == "zu_wenig_daten"


def test_abbrechen_stellt_zurueck():
    D = _sieben_thermostate()
    z, _, _ = messung.schritt(D, messung.neu(), "starten")
    z, _, _ = messung.schritt(D, z, "weiter")
    z, akt, _ = messung.schritt(D, z, "abbrechen")
    assert z["phase"] == "abgebrochen" and akt == [{"art": "wiederherstellen"}]
    assert messung.ansicht(D, z)["knoepfe"] == ["starten"]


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
