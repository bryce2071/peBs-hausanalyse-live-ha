"""Einrichtung, Optionen, Datenaufbereitung, Ablauf und Entitäten mit Home-Assistant-Attrappen."""

from __future__ import annotations

import datetime as dt
import importlib.util
import sys

import ha_attrappe
import hausdaten
import pytest
from pebs_hausanalyse import config_flow, datenquellen, koordinator, sensor
from pebs_hausanalyse.analyse import messung
from pebs_hausanalyse.const import ABSCHNITTE, FELDER, KENNZAHLEN

UTC = dt.UTC


def _hass_mit_haus() -> tuple[ha_attrappe.FakeHass, object]:
    hass = ha_attrappe.FakeHass()
    D = hausdaten.bauen()
    for eid, z in D.zustaende.items():
        hass.states.setzen(eid, z.zustand, dict(z.attr), z.geaendert)
    return hass, D


def _init_modul():
    """Die __init__.py der Integration (wird in den Tests sonst nicht geladen, das Paket ist nur ein Namensraum)."""
    if "pebs_hausanalyse._init_test" in sys.modules:
        return sys.modules["pebs_hausanalyse._init_test"]
    pfad = hausdaten.__file__.replace("tests/hausdaten.py", "custom_components/pebs_hausanalyse/__init__.py")
    spec = importlib.util.spec_from_file_location("pebs_hausanalyse._init_test", pfad)
    modul = importlib.util.module_from_spec(spec)
    modul.__package__ = "pebs_hausanalyse"
    sys.modules[spec.name] = modul
    spec.loader.exec_module(modul)
    return modul


def test_alle_module_laden():
    assert _init_modul().PLATFORMS
    import pebs_hausanalyse.button  # noqa: F401
    import pebs_hausanalyse.diagnostics  # noqa: F401
    import pebs_hausanalyse.image  # noqa: F401
    import pebs_hausanalyse.number  # noqa: F401


async def test_einrichtung_erkennt_entitaeten():
    hass = ha_attrappe.FakeHass()
    for eid, attr in {
        "sensor.wp_produced_heating": {"device_class": "energy"},
        "sensor.wp_consumed_water_heating": {"device_class": "energy"},
        "sensor.wp_outdoor_temperature": {"device_class": "temperature"},
        "binary_sensor.wp_compressor": {},
        "number.wp_heating_curve_rise_hk1": {},
        "switch.wohnzimmer_ts_aktive_steuerung": {},
        "climate.ts_wz": {"trv_setpoint": 22.0},
        "weather.forecast_home": {},
        "person.pia": {},
        "person.emily": {},
        "light.esstisch": {"friendly_name": "Esstisch"},
        "light.gruppe": {"entity_id": ["light.a", "light.b"]},
        "light.aqua_sunriser_1": {},
        "binary_sensor.k9": {"device_class": "window"},
        "sensor.evcc_fronius_wattpilot_vehicle_soc": {},
        "sensor.wp_volume_stream_wp1": {"device_class": "volume_flow_rate"},
        "sensor.geraeteraum_wp_inverter_aufnahmeleistung": {"device_class": "power", "friendly_name": "WP Inverter Aufnahmeleistung"},
    }.items():
        hass.states.setzen(eid, "1", attr)
    from types import SimpleNamespace as NS

    hass.registry = {"binary_sensor.k9": NS(platform="zha", area_id="emilys_zimmer", device_id=None, domain="binary_sensor"),
                     "sensor.geraeteraum_wp_inverter_aufnahmeleistung": NS(platform="stiebel_eltron_isg", area_id=None, device_id=None,
                                                                         domain="sensor")}
    flow = config_flow.HausanalyseConfigFlow()
    flow.hass = hass
    form = await flow.async_step_user()
    assert form["type"] == "form" and form["data_schema"].felder == ["wohnflaeche", "personen", "baujahr"]
    erg = await flow.async_step_user({"wohnflaeche": 181, "personen": 4, "baujahr": 1993})
    o = erg["options"]
    assert o["wohnflaeche"] == 181 and o["personen"] == 4 and o["baujahr"] == 1993
    assert o["wp_waerme_heizen"] == "sensor.wp_produced_heating"
    assert o["wp_strom_ww"] == "sensor.wp_consumed_water_heating"
    assert o["aussentemp"] == "sensor.wp_outdoor_temperature"
    assert o["verdichter"] == "binary_sensor.wp_compressor"
    assert o["heizkurve"] == "number.wp_heating_curve_rise_hk1"
    assert o["regler_schalter"] == ["switch.wohnzimmer_ts_aktive_steuerung"]
    assert o["raumregler"] == ["climate.ts_wz"]
    assert o["lichter"] == ["light.esstisch"]
    assert o["fenster"] == ["binary_sensor.k9"]
    assert sorted(o["personen_entitaeten"]) == ["person.emily", "person.pia"]
    assert o["auto_soc"] == "sensor.evcc_fronius_wattpilot_vehicle_soc"
    assert o["test_temperatur"] == 24.0 and o["test_raum"] == "Wohnzimmer"
    assert o["wp_volumenstrom"] == "sensor.wp_volume_stream_wp1"
    assert o["wp_inverter"] == "sensor.geraeteraum_wp_inverter_aufnahmeleistung"
    assert o["waermetraeger"] == "wasser" and o["glykol_anteil"] == 30


async def test_optionen_abschnitte():
    eintrag = ha_attrappe.ConfigEntry(options={"wohnflaeche": 181.0, "thermostate": ["climate.h1"], "heizkoerper_ohne": "Bad"})
    flow = config_flow.HausanalyseOptionsFlow()
    flow.hass = ha_attrappe.FakeHass()
    flow.config_entry = eintrag
    menu = await flow.async_step_init()
    assert menu["menu_options"] == [*ABSCHNITTE, "erkennen"]
    form = await flow.async_step_heizung()
    assert form["data_schema"].felder == [f.key for f in ABSCHNITTE["heizung"]]
    erg = await flow.async_step_heizung({"thermostate": ["climate.h1", "climate.h2"], "heizkoerper_ohne": " Bad\nWC | EG "})
    assert erg["data"]["thermostate"] == ["climate.h1", "climate.h2"]
    assert erg["data"]["heizkoerper_ohne"] == "Bad\nWC | EG"
    assert erg["data"]["raumfuehler"] == [] and erg["data"]["wohnflaeche"] == 181.0
    erg = await flow.async_step_haus({"wohnflaeche": 181, "personen": 4.0})
    assert erg["data"]["personen"] == 4 and isinstance(erg["data"]["personen"], int)
    assert all(k in FELDER for k in erg["data"])


async def test_alle_formulare_bauen():
    """Jede Maske muss sich mit gültiger Selektor-Konfiguration aufbauen lassen (Einrichtung + alle Abschnitte)."""
    flow = config_flow.HausanalyseConfigFlow()
    flow.hass = ha_attrappe.FakeHass()
    form = await flow.async_step_user()
    assert form["type"] == "form" and form["data_schema"].felder == ["wohnflaeche", "personen", "baujahr"]
    optionen = config_flow.HausanalyseOptionsFlow()
    optionen.hass = ha_attrappe.FakeHass()
    optionen.config_entry = ha_attrappe.ConfigEntry(options={})
    for name in ABSCHNITTE:
        form = await getattr(optionen, f"async_step_{name}")()
        assert form["data_schema"].felder == [f.key for f in ABSCHNITTE[name]]
    for f in FELDER.values():
        config_flow._selektor(f)
    # Auswahlfeld: nur bekannte Werte, sonst der Standard
    felder = ABSCHNITTE["waermepumpe"]
    assert config_flow.bereinigen(felder, {"waermetraeger": "propylenglykol", "glykol_anteil": 35}, {})["waermetraeger"] == "propylenglykol"
    assert config_flow.bereinigen(felder, {"waermetraeger": "sole?"}, {})["waermetraeger"] == "wasser"


async def test_erkennung_trennt_haus_und_auto():
    """Autofenster, Schranktüren, NAS-Temperatur und Handy-Akku dürfen nicht als Haus-Entitäten erkannt werden."""
    from types import SimpleNamespace as NS

    hass = ha_attrappe.FakeHass()
    hass.registry = {}
    hass.geraete = {"nas": NS(area_id="geraeteraum")}

    def dazu(eid: str, zustand: str, attr: dict, platform: str = "zha", area: str | None = "wohnzimmer", device: str | None = None) -> None:
        hass.states.setzen(eid, zustand, attr)
        hass.registry[eid] = NS(platform=platform, area_id=area, device_id=device, domain=eid.split(".")[0])

    dazu("binary_sensor.k3", "off", {"device_class": "opening", "friendly_name": "K3 WZ Terrassentür Opening"})
    dazu("binary_sensor.k1", "off", {"device_class": "opening", "friendly_name": "K1 Partyraum Fenster"})
    dazu("binary_sensor.k7", "off", {"device_class": "opening", "friendly_name": "K7 DG-Pia KS-Tür rechts Öffnung"})
    dazu("binary_sensor.mg_zs_ev_window_front_left", "off", {"device_class": "window"}, platform="mg_saic", area=None)
    dazu("binary_sensor.tankstelle_status", "on", {"device_class": "opening", "friendly_name": "Tankstelle Fenster"}, area=None)
    dazu("sensor.b_home_temperatur", "44", {"device_class": "temperature", "unit_of_measurement": "°C"},
         platform="synology_dsm", area=None, device="nas")
    dazu("sensor.tl3_bad_temperatur", "19.6", {"device_class": "temperature", "unit_of_measurement": "°C"}, area="bad")
    dazu("sensor.handycora_battery_health", "90", {}, platform="mobile_app", area=None)
    dazu("sensor.auto_mg_zs_ev_battery_health_estimated", "92", {}, platform="template", area=None)
    dazu("sensor.evcc_fronius_wattpilot_vehicle_odometer", "77957", {"state_class": "measurement"}, platform="evcc_intg")
    dazu("sensor.mg_zs_ev_mileage", "78040", {"device_class": "distance", "state_class": "total_increasing",
                                              "friendly_name": "KM-Stand"}, platform="mg_saic", area=None)
    dazu("sensor.shellypro3em_total_active_energy", "103.2", {"device_class": "energy", "friendly_name": "WP Strom Bezug kWh"},
         platform="shelly")
    dazu("sensor.shellypro3em_total_active_returned_energy", "4559.2",
         {"device_class": "energy", "friendly_name": "WP Strom Einspeisung kWh"}, platform="shelly")
    dazu("sensor.shellypro3em_phase_a_active_power", "-170", {"device_class": "power", "friendly_name": "WP Strom Phase A W"},
         platform="shelly")
    dazu("sensor.shellypro3em_total_active_power", "-516", {"device_class": "power", "friendly_name": "WP Strom Power W"},
         platform="shelly")
    dazu("sensor.pv_smartmeter_wirkleistung", "1.8", {"device_class": "power", "friendly_name": "PVSM Wirkleistung (kW)"},
         platform="fronius")
    dazu("sensor.pv_gen24_fehlermeldung", "ok", {"device_class": "enum"}, platform="fronius")
    v = await __import__("pebs_hausanalyse.erkennung", fromlist=["x"]).vorschlaege(hass)
    assert sorted(v["fenster"]) == ["binary_sensor.k1", "binary_sensor.k3"]
    assert v["raumfuehler"] == ["sensor.tl3_bad_temperatur"]
    assert v["auto_gesundheit"] == "sensor.auto_mg_zs_ev_battery_health_estimated"
    assert v["auto_km"] == "sensor.mg_zs_ev_mileage"
    assert v["wp_strom_messung"] == "sensor.shellypro3em_total_active_returned_energy"
    assert v["wp_leistung"] == "sensor.shellypro3em_total_active_power"
    assert v["netz_leistung"] == "sensor.pv_smartmeter_wirkleistung"
    assert v["wechselrichter_fehler"] == ["sensor.pv_gen24_fehlermeldung"]


def test_statistik_zeilen_und_spruenge():
    t0 = dt.datetime(2026, 12, 1, 0, tzinfo=UTC)
    roh = []
    summe = 100.0
    for i in range(8):
        if i == 4:
            wert = 0.0  # Steuerung meldet kurz 0
        else:
            summe += 1.5
            wert = summe
        roh.append({"start": (t0 + dt.timedelta(hours=i)).timestamp(), "sum": wert, "state": wert})
    zeilen, spruenge = datenquellen.zeilen_aus_statistik(roh, "hour", ha_attrappe.ZEITZONE, t0 + dt.timedelta(hours=1))
    assert len(zeilen) == 7  # die erste Stunde dient nur als Ausgangswert
    assert [z.delta for z in zeilen[:3]] == [1.5, 1.5, 1.5]
    # der Ausreißer zählt als Sprung, danach geht es mit dem alten Stand weiter (kein Verbrauch geht verloren)
    assert zeilen[3].delta is None and zeilen[4].delta == pytest.approx(1.5) and spruenge == 1
    # bleibt ein Zähler dauerhaft unten (Zählertausch), gilt nach 3 Stunden der neue Stand
    roh2 = [{"start": (t0 + dt.timedelta(hours=i)).timestamp(), "sum": v} for i, v in enumerate([500, 501, 2, 3, 4, 5, 6])]
    z2, n2 = datenquellen.zeilen_aus_statistik(roh2, "hour", ha_attrappe.ZEITZONE, t0)
    assert [z.delta for z in z2] == [None, 1.0, None, None, None, 1.0, 1.0] and n2 == 3
    assert zeilen[0].start.tzinfo is not None
    roh_temp = [{"start": t0.timestamp(), "mean": 4.2, "min": 3.0, "max": 5.0}]
    z, _ = datenquellen.zeilen_aus_statistik(roh_temp, "hour", ha_attrappe.ZEITZONE, t0)
    assert z[0].mittel == 4.2 and z[0].delta is None


def _fuehler_koppeln(hass, anzahl=3):
    """Anlegefühler wie nach dem Koppeln per ZHA: Temperatursensor eines SNZB-02LD-Geräts."""
    from types import SimpleNamespace as NS

    hass.registry = getattr(hass, "registry", {})
    hass.geraete = getattr(hass, "geraete", {})
    ids = []
    for i in range(1, anzahl + 1):
        eid = f"sensor.sonoff_snzb_02ld_temperatur_{i}"
        hass.geraete[f"snzb{i}"] = NS(model="SNZB-02LD", model_id=None, area_id=None)
        hass.registry[eid] = NS(entity_id=eid, domain="sensor", disabled_by=None, device_id=f"snzb{i}", device_class=None,
                                original_device_class="temperature", platform="zha", area_id=None)
        hass.states.setzen(eid, "20.0", {"unit_of_measurement": "°C", "friendly_name": f"SONOFF SNZB-02LD {i}"})
        ids.append(eid)
    return ids


async def _aufgaben(hass):
    import asyncio

    while hass.aufgaben:
        aufgaben, hass.aufgaben = hass.aufgaben, []
        await asyncio.gather(*aufgaben)


async def test_ablauf_mit_messung(monkeypatch):
    hass, D = _hass_mit_haus()
    fuehler = _fuehler_koppeln(hass)
    bereiche = {**D.bereiche, "switch.ts_wz": "Wohnzimmer", "switch.ts_emily": "Emilys Zimmer"}
    cache = {
        "stunden": D.stunden, "tage": D.tage, "fuenf": D.fuenf, "verlauf": D.verlauf, "bereiche": bereiche,
        "etagen": D.etagen, "geschwister": D.geschwister, "vorhersage": [], "spruenge": {"sensor.wp_waerme_h": 3},
        "fuehler": list(fuehler),
    }

    async def holen(*_a, **_k):
        return dict(cache)

    monkeypatch.setattr(datenquellen, "alles_holen", holen)
    eintrag = ha_attrappe.ConfigEntry(options=dict(hausdaten.CFG))
    a = koordinator.Hausanalyse(hass, eintrag)
    await a.async_start()
    assert a.daten["fuehler"] == fuehler  # gefunden über das Gerätemodell
    erg = await a.async_analysieren("Test")
    assert a.status["zustand"] == "ok", a.status
    assert erg["status"] == "warnung"
    ids = {b["id"] for b in erg["befunde"]}
    assert "waermepumpe.zaehlerspruenge" in ids

    # Entitäten
    eintrag.runtime_data = a
    status = sensor.StatusSensor(a)
    assert status.native_value == "warnung"
    attr = status.extra_state_attributes
    assert attr["bereiche"] and attr["wichtigste"] and attr["zusammenfassung"]
    # Schildchen je Stufe in der Karte: zusammen ergeben sie die Zahlen der Zusammenfassung oben
    summe = {s: sum(b["stufen"].get(s, 0) for b in attr["bereiche"]) for s in ("alarm", "warnung", "hinweis")}
    assert summe == {s: attr["anzahl"][s] for s in summe} and summe["warnung"] >= 1
    assert all(set(b["stufen"]) <= set(summe) and all(n > 0 for n in b["stufen"].values()) for b in attr["bereiche"])
    assert sensor.stufen_zahlen([{"stufe": "warnung"}, {"stufe": "warnung"}, {"stufe": "info"}, {"stufe": "ok"}]) == {"warnung": 2}
    wp = sensor.BereichSensor(a, "waermepumpe")
    assert wp.native_value == "warnung" and wp.extra_state_attributes["kennzahlen"]
    kz = sensor.KennzahlSensor(a, "cop_7_tage")
    assert kz.native_value == pytest.approx(3.9, abs=0.2)
    assert all(sensor.KennzahlSensor(a, k).native_value is None or isinstance(sensor.KennzahlSensor(a, k).native_value, float) for k in KENNZAHLEN)
    m = sensor.MessungSensor(a)
    assert m.native_value == "aus" and m.extra_state_attributes["knoepfe"][0]["aktion"] == "starten"
    assert m.extra_state_attributes["fuehler_gefunden"] == 3

    # Messung starten → Fühler zuordnen: der angewärmte Fühler wird live erkannt
    await a.async_messung("starten")
    assert a.zustand["messung"]["phase"] == "zuordnung"
    assert sensor.MessungSensor(a).native_value == "zuordnung"
    for eid in fuehler:
        ha_attrappe.zustand_melden(hass, eid, "20.1")
        ha_attrappe.zustand_melden(hass, eid, "25.3")
        await _aufgaben(hass)
    z = a.zustand["messung"]
    assert z["phase"] == "bereit", z
    assert [p["fuehler"] for p in z["runden"][0]["positionen"]] == fuehler
    assert "Erkannt" in a.letzte_meldung and "Alle Messstellen" in a.letzte_meldung
    # nach dem Zuordnen hört die Integration nicht mehr auf die Fühler (nur noch auf den peBs Assistenten)
    assert not [ids for ids, _ in ha_attrappe.ZUSTANDS_HOERER if set(ids) & set(fuehler)]

    # Messung starten: Wohnzimmer-Thermostat auf 24 °C, Wohnzimmer-Regler aus – Emily bleibt unberührt
    hass.services.aufrufe.clear()
    await a.async_messung("weiter")
    aufrufe = hass.services.aufrufe
    assert ("switch", "turn_off", {"entity_id": "switch.ts_wz"}) in aufrufe
    assert ("climate", "set_temperature", {"entity_id": "climate.h3", "temperature": 24.0}) in aufrufe
    assert not any(c[2].get("entity_id") in ("switch.ts_emily", "climate.h6") for c in aufrufe)
    assert a.zustand["messung"]["phase"] == "messen"
    assert sensor.MessungSensor(a).native_value == "messen"

    # Live-Lauf: jemand stellt H3 zurück auf 21 °C → wird wieder auf 24 °C gesetzt
    hass.states.daten["climate.h3"].attributes = {**hass.states.daten["climate.h3"].attributes, "temperature": 21.0}
    hass.services.aufrufe.clear()
    await a.async_analysieren("live", voll=False)
    assert ("climate", "set_temperature", {"entity_id": "climate.h3", "temperature": 24.0}) in hass.services.aufrufe

    # Abbrechen stellt alles zurück
    hass.services.aufrufe.clear()
    await a.async_messung("abbrechen")
    aufrufe = hass.services.aufrufe
    assert ("switch", "turn_on", {"entity_id": "switch.ts_wz"}) in aufrufe
    assert ("climate", "set_temperature", {"entity_id": "climate.h3", "temperature": 22.0}) in aufrufe
    assert a.zustand["messung"]["phase"] == "abgebrochen"

    # Befund ausblenden
    await a.async_ausblenden("geraete.kuehlschrank_hoch", 7)
    assert "geraete.kuehlschrank_hoch" not in {b["id"] for b in a.ergebnis["befunde"]}
    await a.async_ausblenden("geraete.kuehlschrank_hoch", 0)
    assert "geraete.kuehlschrank_hoch" in {b["id"] for b in a.ergebnis["befunde"]}

    # Befund beantworten: gewollt mit Grund → grün, mit Antwort; zurücknehmen → wieder wie vorher
    gemeldet: list[dict] = []
    hass.services.fremd_anmelden("pebs_assistent", "verbund_status", lambda d: gemeldet.append(d) or {"ok": True})
    antwort = await a.async_beantworten("heizung.komfort_an_climate.h3", "gewollt", "  Ventile bewusst offen  ")
    assert antwort["antwort"]["notiz"] == "Ventile bewusst offen" and antwort["antwort"]["titel"].startswith("H3")
    b = next(x for x in a.ergebnis["befunde"] if x["id"] == "heizung.komfort_an_climate.h3")
    assert b["stufe"] == "ok" and b["antwort"]["art"] == "gewollt"
    assert "heizung.ventile_offen" in {x["id"] for x in a.ergebnis["befunde"]}
    await a.async_beantworten("heizung.komfort_an_climate.h3", "zuruecksetzen")
    b = next(x for x in a.ergebnis["befunde"] if x["id"] == "heizung.komfort_an_climate.h3")
    assert b["stufe"] == "info" and b["antwort"] is None
    # peBs-Verbund (ab 1.19.0): Antworten gehen mit dem Schlüssel aus „Weitergeben“ an die Zentrale
    for t in list(hass.aufgaben):
        await t
    from custom_components.pebs_hausanalyse import verbund
    assert [m["status"] for m in gemeldet] == ["erledigt", "offen"]
    assert gemeldet[0]["herkunft"] == "pebs_hausanalyse" and gemeldet[0]["id"] == "befund:heizung.komfort_an_climate.h3"
    assert gemeldet[0]["schluessel"] == verbund.befund_schluessel("heizung.komfort_an_climate.h3")
    assert verbund.wg_schluessel("peBs Kontoauszüge", "hinweis:neu:777e94a5") == "w1hgpxyn"
    assert verbund.meldung("x", "notiz", None, "") is None and verbund.meldung("x", "zuruecksetzen", None, "") is None
    assert "antworten" in ha_attrappe.Store.gespeichert[f"pebs_hausanalyse.{eintrag.entry_id}"]

    # Verlauf: alle Befunde mit Texten gespeichert und abrufbar
    v = a.verlauf(tage=14)
    assert v["anzahl"] >= 10 and v["gespeichert"] >= v["anzahl"]
    e = next(x for x in v["eintraege"] if x["befund"] == "geraete.kuehlschrank_hoch")
    assert e["kosten"] and e["warum"] and e["tipp"] and e["seit"]
    assert ha_attrappe.Store.gespeichert[f"pebs_hausanalyse.{eintrag.entry_id}.verlauf"]["eintraege"]
    await a.async_speichern()


async def test_mess_solltemperatur_aendern(monkeypatch):
    hass, D = _hass_mit_haus()
    fuehler = _fuehler_koppeln(hass, 2)

    async def holen(*_a, **_k):
        return {"stunden": D.stunden, "tage": D.tage, "fuenf": D.fuenf, "verlauf": D.verlauf, "bereiche": D.bereiche,
                "etagen": D.etagen, "geschwister": D.geschwister, "vorhersage": [], "spruenge": {}, "fuehler": fuehler}

    monkeypatch.setattr(datenquellen, "alles_holen", holen)
    a = koordinator.Hausanalyse(hass, ha_attrappe.ConfigEntry(options=dict(hausdaten.CFG), entry_id="e2"))
    await a.async_start()
    await a.async_messung("starten")
    await a.async_messtemperatur(23.0)
    assert a.zustand["messung"]["testtemp"] == 23.0
    for eid in fuehler:
        ha_attrappe.zustand_melden(hass, eid, "27.0")
    await _aufgaben(hass)
    hass.services.aufrufe.clear()
    await a.async_messung("weiter")
    assert ("climate", "set_temperature", {"entity_id": "climate.h3", "temperature": 23.0}) in hass.services.aufrufe
    assert messung.ansicht(a._daten(), a.zustand["messung"])["messtemperatur"] == 23.0


class _Anfrage:
    """Wie eine aiohttp-Anfrage: Bild im Rumpf."""

    def __init__(self, hass, daten: bytes) -> None:
        self.app = {"hass": hass}
        self.content_length = len(daten)
        self._daten = daten

    async def read(self) -> bytes:
        return self._daten


async def test_geraetedaten_und_typenschild(monkeypatch):
    from types import SimpleNamespace as NS

    from pebs_hausanalyse import image

    hass, D = _hass_mit_haus()

    async def holen(*_a, **_k):
        return {"stunden": D.stunden, "tage": D.tage, "fuenf": D.fuenf, "verlauf": D.verlauf, "bereiche": D.bereiche,
                "etagen": D.etagen, "geschwister": D.geschwister, "vorhersage": [], "spruenge": {}, "fuehler": []}

    monkeypatch.setattr(datenquellen, "alles_holen", holen)
    eintrag = ha_attrappe.ConfigEntry(options=dict(hausdaten.CFG), entry_id="e3")
    a = koordinator.Hausanalyse(hass, eintrag)
    eintrag.runtime_data = a
    await a.async_start()
    await a.async_analysieren("Test")
    assert {k for k, _ in a.geraete_liste()} == {"kuehlschrank", "waschmaschine", "trockner", "geschirrspueler", "sensor.nas"}
    # Name eines weiteren Geräts ohne Anzeigenamen im Zustand (z. B. gleich nach dem Start): aus den Registries
    hass.registry = {"sensor.nas": NS(name=None, original_name="Energie", has_entity_name=True, device_id="d1")}
    hass.geraete = {"d1": NS(name="Synology NAS", name_by_user=None)}
    assert dict(a.geraete_liste())["sensor.nas"] == "Synology NAS Energie"
    hass.registry["sensor.nas"].name = "Verbrauch kWh"  # eigener Name: der Gerätename steht trotzdem davor
    assert dict(a.geraete_liste())["sensor.nas"] == "Synology NAS Verbrauch kWh"
    hass.registry["sensor.nas"].name = "Synology NAS Strom"
    assert dict(a.geraete_liste())["sensor.nas"] == "Synology NAS Strom"
    hass.registry = {}
    assert dict(a.geraete_liste())["sensor.nas"] == "nas"

    # Daten vom Typenschild: Komma als Dezimalzeichen, Leerzeichen weg; der Vergleich nutzt sie sofort
    erg = await a.async_geraet_angaben("kuehlschrank", {"hersteller_modell": "  Bosch KGV36VL32 ", "etikett_kwh": "300,5",
                                                        "baujahr": 2008.0, "klasse": "A+"})
    assert erg["angaben"]["hersteller_modell"] == "Bosch KGV36VL32"
    assert erg["angaben"]["etikett_kwh"] == 300.5 and erg["angaben"]["baujahr"] == 2008 and erg["angaben"]["klasse"] == "A+"
    befunde = {b["id"]: b for b in a.ergebnis["befunde"]}
    assert "geraete.kuehlschrank_etikett" in befunde and "Bosch KGV36VL32" in befunde["geraete.kuehlschrank_etikett"]["text"]
    # nur die übergebenen Felder ändern sich; leer bzw. 0 löscht
    erg = await a.async_geraet_angaben("kuehlschrank", {"klasse": "", "etikett_kwh": 0})
    assert "klasse" not in erg["angaben"] and "etikett_kwh" not in erg["angaben"]
    assert erg["angaben"]["baujahr"] == 2008 and erg["angaben"]["hersteller_modell"] == "Bosch KGV36VL32"
    with pytest.raises(ValueError):
        await a.async_geraet_angaben("fernseher", {"art": "Fernseher"})

    # Foto vom Typenschild: als Datei gespeichert, über die Bild-Entität abrufbar
    jpeg = b"\xff\xd8\xff\xe0" + b"\0" * 64
    bild = image.Typenschild(hass, a, "kuehlschrank", "Kühlschrank")
    assert bild.entity_id == "image.hausanalyse_typenschild_kuehlschrank" and bild._attr_image_last_updated is None
    assert await bild.async_image() is None
    erg = await a.async_typenschild_speichern("kuehlschrank", jpeg)
    assert erg["bytes"] == len(jpeg) and a.zustand["geraete"]["kuehlschrank"]["foto_typ"] == "image/jpeg"
    bild._typenschild("kuehlschrank")
    assert bild._attr_image_last_updated is not None and await bild.async_image() == jpeg
    with pytest.raises(ValueError):
        await a.async_typenschild_speichern("kuehlschrank", b"GIF89a" + b"\0" * 10)
    assert image.Typenschild(hass, a, "sensor.nas", "NAS").entity_id == "image.hausanalyse_typenschild_nas"
    # die Karte bekommt die Daten mit dem Bereich
    liste = {g["key"]: g for g in a.ergebnis["bereiche"]["geraete"]["extra"]["geraete_daten"]}
    assert liste["kuehlschrank"]["foto"] and liste["kuehlschrank"]["bild"] == "image.hausanalyse_typenschild_kuehlschrank"

    # Hochladen über die Ansicht der Integration und Eintragen über den Dienst
    init = _init_modul()
    hass.config_entries = NS(async_entries=lambda domain: [eintrag])
    await init.async_setup(hass, {})
    ansicht = next(v for v in hass.http.ansichten if isinstance(v, init.TypenschildAnsicht))
    antwort = await ansicht.post(_Anfrage(hass, jpeg), "waschmaschine")
    assert antwort["status"] == 200 and antwort["json"]["geraet"] == "waschmaschine"
    assert (await ansicht.post(_Anfrage(hass, b"kein Bild"), "waschmaschine"))["status"] == 400
    assert (await ansicht.post(_Anfrage(hass, jpeg), "fernseher"))["status"] == 400
    dienst = hass.services.registriert[("pebs_hausanalyse", "geraet_angaben")]
    erg = await dienst(NS(data={"geraet": "waschmaschine", "hersteller_modell": "Miele WCA030", "etikett_kwh": 0.49, "loeschen": False}))
    assert erg["angaben"]["etikett_kwh"] == 0.49 and erg["angaben"]["foto"]
    with pytest.raises(ha_attrappe.ServiceValidationError):
        await dienst(NS(data={"geraet": "fernseher", "loeschen": False}))

    # Löschen entfernt Daten und Foto; alles landet im Speicher
    await a.async_geraet_angaben("kuehlschrank", {}, loeschen=True)
    assert "kuehlschrank" not in a.zustand["geraete"] and await bild.async_image() is None
    assert "waschmaschine" in ha_attrappe.Store.gespeichert["pebs_hausanalyse.e3"]["geraete"]


async def test_geraete_dauerhaft_ausblenden(monkeypatch):
    """Ein unsinniges weiteres Gerät für immer ausblenden: weg aus Analyse, Karte und Bildern – bleibt so nach dem
    Neustart – und lässt sich wieder einblenden."""
    from types import SimpleNamespace as NS

    from pebs_hausanalyse import image
    from pebs_hausanalyse.const import SIGNAL_GERAETE

    hass, D = _hass_mit_haus()
    geholt = []

    async def holen(_hass, opt, *_a, **_k):
        geholt.append(list(opt.get("weitere_geraete") or []))
        return {"stunden": D.stunden, "tage": D.tage, "fuenf": D.fuenf, "verlauf": D.verlauf, "bereiche": D.bereiche,
                "etagen": D.etagen, "geschwister": D.geschwister, "vorhersage": [], "spruenge": {}, "fuehler": []}

    monkeypatch.setattr(datenquellen, "alles_holen", holen)
    optionen = {**hausdaten.CFG, "weitere_geraete": ["sensor.nas", "sensor.smart_plug_2302_energy"]}
    hass.states.setzen("sensor.smart_plug_2302_energy", "1.5", {"friendly_name": "smart plug 2302 energy"})
    nas = hass.states.get("sensor.nas")
    hass.states.setzen("sensor.nas", nas.state, {**nas.attributes, "friendly_name": "S Nas kWh"}, nas.last_changed)

    def bild(slug, eintrag_id="e4", domain="image"):
        return NS(entity_id=f"{domain}.hausanalyse_typenschild_{slug}", domain=domain, unique_id=f"pebs_hausanalyse_typenschild_{slug}",
                  config_entry_id=eintrag_id, disabled_by=None, device_id=None)

    # Bilder aus früheren Läufen; „alt“ gehört zu keinem eingestellten Gerät mehr, der Sensor ist keins
    hass.registry = {b.entity_id: b for b in (bild("kuehlschrank"), bild("nas"), bild("alt"), bild("x", "andere"),
                                              NS(entity_id="sensor.hausanalyse_status", domain="sensor", disabled_by=None,
                                                 device_id=None, unique_id="pebs_hausanalyse_status", config_entry_id="e4"))}
    eintrag = ha_attrappe.ConfigEntry(options=optionen, entry_id="e4")
    a = koordinator.Hausanalyse(hass, eintrag)
    eintrag.runtime_data = a
    await a.async_laden()
    angelegt = []
    await image.async_setup_entry(hass, eintrag, angelegt.extend)
    assert {b.key for b in angelegt} == {"kuehlschrank", "waschmaschine", "trockner", "geschirrspueler", "sensor.nas",
                                         "sensor.smart_plug_2302_energy"}
    assert "image.hausanalyse_typenschild_alt" not in hass.registry  # verwaist: entfernt
    assert {"image.hausanalyse_typenschild_x", "sensor.hausanalyse_status", "image.hausanalyse_typenschild_nas"} <= set(hass.registry)
    await a.async_start()
    await a.async_analysieren("Test")
    kz = {k["key"] for k in a.ergebnis["bereiche"]["geraete"]["kennzahlen"]}
    assert "weitere_sensor.nas" in kz
    daten = {g["key"]: g for g in a.ergebnis["bereiche"]["geraete"]["extra"]["geraete_daten"]}
    assert daten["sensor.smart_plug_2302_energy"]["ausblendbar"] and not daten["kuehlschrank"]["ausblendbar"]
    assert "geraete_ausgeblendet" not in a.ergebnis["bereiche"]["geraete"]["extra"]

    # über den Dienst ausblenden (wie die Karte)
    init = _init_modul()
    hass.config_entries = NS(async_entries=lambda domain: [eintrag])
    await init.async_setup(hass, {})
    dienst = hass.services.registriert[("pebs_hausanalyse", "geraet_ausblenden")]
    erg = await dienst(NS(data={"geraet": "sensor.nas", "einblenden": False}))
    assert erg["ausgeblendet"] is True and [g["key"] for g in erg["ausgeblendete"]] == ["sensor.nas"]
    assert erg["ausgeblendete"][0]["name"] == a._anzeigename("sensor.nas") and erg["ausgeblendete"][0]["seit"]
    assert "sensor.nas" not in dict(a.geraete_liste())
    assert a.wirksame_optionen()["weitere_geraete"] == ["sensor.smart_plug_2302_energy"]
    assert a.opt["weitere_geraete"] == ["sensor.nas", "sensor.smart_plug_2302_energy"]  # Optionen bleiben unverändert
    bereich = a.ergebnis["bereiche"]["geraete"]
    assert "weitere_sensor.nas" not in {k["key"] for k in bereich["kennzahlen"]}
    assert "sensor.nas" not in {g["key"] for g in bereich["extra"]["geraete_daten"]}
    assert [g["key"] for g in bereich["extra"]["geraete_ausgeblendet"]] == ["sensor.nas"]
    assert not any("sensor.nas" in b["id"] for b in a.ergebnis["befunde"])
    assert "image.hausanalyse_typenschild_nas" not in hass.registry  # Bild entfernt
    # nochmal ausblenden schadet nicht; die vier Hauptgeräte und Unbekanntes gehen nicht
    await dienst(NS(data={"geraet": "sensor.nas", "einblenden": False}))
    for falsch in ({"geraet": "kuehlschrank"}, {"geraet": "sensor.unbekannt"}, {"geraet": "sensor.smart_plug_2302_energy", "einblenden": True}):
        with pytest.raises(ha_attrappe.ServiceValidationError):
            await dienst(NS(data={"einblenden": False, **falsch}))
    # eine volle Analyse holt das ausgeblendete Gerät gar nicht erst
    await a.async_analysieren("Test", voll=True)
    assert geholt[-1] == ["sensor.smart_plug_2302_energy"]

    # für immer: nach dem Neustart weiter ausgeblendet, das Bild entsteht nicht neu
    await a.async_speichern()
    assert "sensor.nas" in ha_attrappe.Store.gespeichert["pebs_hausanalyse.e4"]["geraete_aus"]
    for abmelden in eintrag.beim_entladen:
        abmelden()
    eintrag2 = ha_attrappe.ConfigEntry(options=optionen, entry_id="e4")
    a2 = koordinator.Hausanalyse(hass, eintrag2)
    eintrag2.runtime_data = a2
    hass.config_entries = NS(async_entries=lambda domain: [eintrag2])
    await a2.async_laden()
    angelegt2 = []
    await image.async_setup_entry(hass, eintrag2, angelegt2.extend)
    assert "sensor.nas" not in {b.key for b in angelegt2} and "sensor.nas" not in dict(a2.geraete_liste())
    assert [g["key"] for g in a2.ausgeblendete_geraete()] == ["sensor.nas"]
    # gibt es die Entität nicht mehr, bleibt der Name vom Ausblenden
    gemerkt = a2.zustand["geraete_aus"]["sensor.nas"]["name"]
    assert gemerkt == "S Nas kWh"
    zustand_nas = hass.states.daten.pop("sensor.nas")
    assert a2.ausgeblendete_geraete()[0]["name"] == gemerkt
    hass.states.daten["sensor.nas"] = zustand_nas
    # steht es nicht mehr in den Optionen, taucht es auch nicht in der Liste zum Einblenden auf
    a2.opt = {**a2.opt, "weitere_geraete": ["sensor.smart_plug_2302_energy"]}
    assert a2.ausgeblendete_geraete() == []
    a2.opt = {**a2.opt, "weitere_geraete": optionen["weitere_geraete"]}

    # wieder einblenden: Bild und Auswertung sind zurück, die Statistik wird neu geholt
    await a2.async_start()
    erg = await hass.services.registriert[("pebs_hausanalyse", "geraet_ausblenden")](NS(data={"geraet": "sensor.nas", "einblenden": True}))
    assert erg["ausgeblendet"] is False and erg["ausgeblendete"] == []
    assert "sensor.nas" in dict(a2.geraete_liste()) and "sensor.nas" in {b.key for b in angelegt2}
    assert geholt[-1] == ["sensor.nas", "sensor.smart_plug_2302_energy"]
    assert "weitere_sensor.nas" in {k["key"] for k in a2.ergebnis["bereiche"]["geraete"]["kennzahlen"]}
    assert "geraete_ausgeblendet" not in a2.ergebnis["bereiche"]["geraete"]["extra"]
    assert [s for s, _ in ha_attrappe.SIGNAL_HOERER].count(SIGNAL_GERAETE) == 1
    for abmelden in eintrag2.beim_entladen:
        abmelden()
    assert SIGNAL_GERAETE not in [s for s, _ in ha_attrappe.SIGNAL_HOERER]


async def test_rueckfragen_dienste_status_und_einstellung(monkeypatch):
    """Rückfragen an Claude in der Integration: Dienste, Stand am Status-Sensor, Speicher, Vorschlag „Einstellung“."""
    from types import SimpleNamespace as NS

    hass, D = _hass_mit_haus()
    cache = {"stunden": D.stunden, "tage": D.tage, "fuenf": D.fuenf, "verlauf": D.verlauf, "bereiche": D.bereiche,
             "etagen": D.etagen, "geschwister": D.geschwister, "vorhersage": [], "spruenge": {}, "fuehler": []}

    async def holen(*_a, **_k):
        return dict(cache)

    monkeypatch.setattr(datenquellen, "alles_holen", holen)
    eintrag = ha_attrappe.ConfigEntry(options=dict(hausdaten.CFG), entry_id="e_rf")
    a = koordinator.Hausanalyse(hass, eintrag)
    eintrag.runtime_data = a
    neue_optionen = []

    def aktualisieren(e, options=None, **_k):
        e.options = dict(options)
        neue_optionen.append(dict(options))

    hass.config_entries = NS(async_entries=lambda domain: [eintrag], async_update_entry=aktualisieren)
    await a.async_start()
    await a.async_analysieren("Test")
    await _init_modul().async_setup(hass, {})
    dienst = {name: hass.services.registriert[("pebs_hausanalyse", name)]
              for name in ("auftrag", "rueckfragen", "offene_auftraege", "auftrag_speichern", "daten_lesen")}

    befund = a.ergebnis["befunde"][0]
    erg = await dienst["auftrag"](NS(data={"befund_id": befund["id"], "text": "Warum?", "wann": "lauf"}))
    assert erg["ok"] and erg["auftrag"].startswith("h")
    attr = sensor.StatusSensor(a).extra_state_attributes
    assert attr["rueckfragen_offen"] == 1 and attr["rueckfragen_neu"] == 0 and attr["rueckfragen_stand"]
    assert {"rueckfragen_stand", "rueckfragen_offen", "rueckfragen_neu"} <= sensor.StatusSensor._unrecorded_attributes
    anzeige = await dienst["rueckfragen"](NS(data={}))
    assert anzeige["auftraege"][0]["bezug"] == {"art": "befund", "id": befund["id"], "titel": befund["titel"]}
    assert anzeige["assistent"]["da"] is False  # ohne peBs Assistent: nur mit dem geplanten Lauf

    offen = await dienst["offene_auftraege"](NS(data={"max": 3}))
    assert offen["auftraege"][0]["befund"]["id"] == befund["id"]
    assert offen["einstellungen"]["netz_bezug"]["wert"] == "sensor.bezug"
    zaehler = next(e for e in offen["daten"] if e["entitaet"] == "sensor.bezug")
    assert zaehler["art"] == "zaehler" and "netz_bezug" in zaehler["felder"]
    tage = await dienst["daten_lesen"](NS(data={"feld": "netz_bezug", "aufloesung": "tag"}))
    assert tage["ok"] and tage["zeilen"] and tage["summe"] > 0

    erg = await dienst["auftrag_speichern"](NS(data={"auftrag": offen["auftraege"][0]["auftrag"], "antwort": "Darum.",
                                                     "vorschlaege": [{"art": "einstellung", "feld": "strompreis", "wert": 0.41}]}))
    assert erg == {"ok": True}
    assert sensor.StatusSensor(a).extra_state_attributes["rueckfragen_neu"] == 1
    erg = await dienst["auftrag"](NS(data={"aktion": "uebernehmen", "auftrag": offen["auftraege"][0]["auftrag"], "vorschlag": 0}))
    assert erg["ok"] and neue_optionen[-1]["strompreis"] == 0.41 and neue_optionen[-1]["netz_bezug"] == "sensor.bezug"
    with pytest.raises(ValueError):
        await a.async_einstellung("geheim", 1)
    await a.async_speichern()
    gespeichert = ha_attrappe.Store.gespeichert["pebs_hausanalyse.e_rf.rueckfragen"]
    assert gespeichert["auftraege"][0]["vorschlaege"][0]["uebernommen"]
    a.async_stop()
