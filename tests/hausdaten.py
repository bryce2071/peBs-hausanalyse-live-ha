"""Synthetische Daten eines Beispielhauses: Wärmepumpe, 3 Thermostate, PV mit zwei Wechselrichtern, Akku,
Wallbox mit E-Auto, Kühlschrank, Waschmaschine, Trockner, Spülmaschine, Lampen und Fenster.

Die Werte sind so gewählt, dass bestimmte Befunde ausgelöst werden (z. B. Kühlschrank braucht sehr viel, Emily hat
26 °C als Ziel, die zwei Strommessungen der Wärmepumpe passen nicht zusammen).
"""

from __future__ import annotations

import datetime as dt
import math
from zoneinfo import ZoneInfo

from pebs_hausanalyse.analyse.basis import Daten, Zeile, Zustand

TZ = ZoneInfo("Europe/Berlin")
JETZT = dt.datetime(2026, 12, 2, 18, 47, tzinfo=TZ)

CFG = {
    "wohnflaeche": 181, "personen": 4, "baujahr": 1993,
    "netz_bezug": "sensor.bezug", "netz_einspeisung": "sensor.einspeisung",
    "pv_energie": ["sensor.pv_gen24", "sensor.pv_primo"], "pv_leistung": ["sensor.pv_kw"],
    "akku_laden": "sensor.akku_rein", "akku_entladen": "sensor.akku_raus", "akku_soc": "sensor.akku_soc", "akku_kapazitaet": 13824,
    "pv_prognose_heute": "sensor.pv_prognose", "wechselrichter_fehler": ["sensor.wr_fehler"],
    "wp_waerme_heizen": "sensor.wp_waerme_h", "wp_waerme_ww": "sensor.wp_waerme_ww",
    "wp_strom_heizen": "sensor.wp_strom_h", "wp_strom_ww": "sensor.wp_strom_ww", "wp_strom_messung": "sensor.wp_zaehler",
    "wp_leistung": "sensor.wp_leistung", "aussentemp": "sensor.aussen",
    "hk_vorlauf_ist": "sensor.hk_ist", "hk_vorlauf_soll": "sensor.hk_soll", "wp_vorlauf": "sensor.wp_vl", "wp_ruecklauf": "sensor.wp_rl",
    "ww_temp": "sensor.ww", "ww_soll": "sensor.ww_soll", "verdichter": "binary_sensor.verdichter", "abtauen": "binary_sensor.abtauen",
    "wp_ww_betrieb": "binary_sensor.ww_betrieb", "wp_fehler": "binary_sensor.wp_fehler", "wp_sperre": "binary_sensor.sperre",
    "heizkurve": "number.heizkurve", "wp_luft": True,
    "thermostate": ["climate.h1", "climate.h3", "climate.h6"],
    "raumfuehler": ["sensor.tl_wz", "sensor.tl_emily", "sensor.tl_party"],
    "raumregler": ["climate.ts_wz", "climate.ts_emily"],
    "regler_schalter": ["switch.ts_wz", "switch.ts_emily"],
    "fenster": ["binary_sensor.k9_emily", "binary_sensor.k1_party"],
    "heizkoerper_ohne": "Bad\nCoras Zimmer\nSannes Zimmer\nFlur/Eingang\nKellerraum | KG\nGäste-WC | EG\nFlur im Keller | KG | aus",
    "messtemperatur": 21.0,
    "wallbox_energie": "sensor.wallbox", "wallbox_leistung": "sensor.wallbox_kw", "auto_name": "MG ZS EV",
    "auto_soc": "sensor.auto_soc", "auto_km": "sensor.auto_km", "auto_ladegrenze": "sensor.auto_grenze",
    "kuehlschrank": "sensor.kuehl", "waschmaschine": "sensor.wasch", "trockner": "sensor.trockner",
    "geschirrspueler": "sensor.spuel", "weitere_geraete": ["sensor.nas"],
    "lichter": ["light.esstisch", "light.stehlampe"], "personen_entitaeten": ["person.pia", "person.emily"],
    "strompreis": 0.35, "einspeiseverguetung": 0.08,
}

BEREICHE = {
    "climate.h1": "Partyraum", "climate.h3": "Wohnzimmer", "climate.h6": "Emilys Zimmer",
    "climate.ts_wz": "Wohnzimmer", "climate.ts_emily": "Emilys Zimmer",
    "sensor.tl_wz": "Wohnzimmer", "sensor.tl_emily": "Emilys Zimmer", "sensor.tl_party": "Partyraum",
    "binary_sensor.k9_emily": "Emilys Zimmer", "binary_sensor.k1_party": "Partyraum",
}
ETAGEN = {"Partyraum": -1, "Werkstatt": -1, "Geräteraum": -1, "Eingang": 0, "Küche": 0, "Wohnzimmer": 0, "Bad": 1,
          "Coras Zimmer": 1, "Emilys Zimmer": 1, "Sannes Zimmer": 1, "DG-Pia": 2}
GESCHWISTER = {
    "climate.h1": {"temp": "sensor.h1_temp", "komfort": "sensor.h1_komfort", "batterie": "sensor.h1_batt"},
    "climate.h3": {"temp": "sensor.h3_temp", "komfort": "sensor.h3_komfort", "batterie": "sensor.h3_batt"},
    "climate.h6": {"temp": "sensor.h6_temp", "komfort": "sensor.h6_komfort", "batterie": "sensor.h6_batt"},
}


def aussen(t: dt.datetime) -> float:
    tage = (JETZT - t).total_seconds() / 86400
    return 4.0 + 3.0 * math.sin(2 * math.pi * (t.hour - 9) / 24) + 2.0 * math.sin(tage / 5)


def bauen(**aenderungen) -> Daten:
    cfg = dict(CFG)
    cfg.update(aenderungen.pop("cfg", {}))
    D = Daten(jetzt=JETZT, cfg=cfg, bereiche=dict(BEREICHE), etagen=dict(ETAGEN), geschwister=dict(GESCHWISTER))
    start = (JETZT - dt.timedelta(days=36)).replace(minute=0, second=0, microsecond=0)
    stunden: dict[str, list[Zeile]] = {}

    def add(eid: str, zeit: dt.datetime, **w):
        stunden.setdefault(eid, []).append(Zeile(start=zeit, **w))

    akku = 5.0
    km = 77000.0
    t = start
    while t < JETZT.replace(minute=0, second=0, microsecond=0):
        h = t.hour
        ta = aussen(t)
        kd_h = max(0.0, 20 - ta) / 24 if ta < 15 else 0.0
        waerme_h = kd_h * 6.0
        waerme_ww = 2.5 if h in (6, 18) else 0.0
        cop = 3.6 + 0.08 * ta
        strom_isg_h = waerme_h / cop
        strom_isg_ww = waerme_ww / 2.8
        strom_mess = (strom_isg_h + strom_isg_ww) * 0.6
        haushalt = 0.22 + (0.5 if 17 <= h <= 21 else 0.0)
        kuehl = 0.085
        wasch = 0.5 if (t.day % 2 == 0 and h in (10, 11)) else 0.0
        spuel = 0.55 if h in (20, 21) else 0.0
        trockner = 1.0 if (t.weekday() in (1, 5) and h in (12, 13)) else 0.0
        nas = 0.03
        wallbox = 7.0 if (t.weekday() in (0, 3) and 1 <= h <= 3) else 0.0
        pv1 = max(0.0, 2.2 * math.sin(math.pi * (h - 8) / 8)) if 8 <= h <= 16 else 0.0
        pv2 = pv1 * 0.12
        verbrauch = strom_mess + haushalt + kuehl + wasch + spuel + trockner + nas + wallbox
        rest = verbrauch - pv1 - pv2
        rein = raus = 0.0
        if rest < 0:
            rein = min(-rest, max(0.0, 13.8 - akku), 3.0)
            akku += rein
            rest += rein
        elif h >= 17 or h < 7:
            raus = min(rest, akku, 2.5)
            akku -= raus
            rest -= raus
        bezug = max(0.0, rest)
        einsp = max(0.0, -rest)
        prognose = 14.6
        km += 1.5 if 7 <= h <= 18 else 0.0
        for eid, v in (("sensor.wp_waerme_h", waerme_h), ("sensor.wp_waerme_ww", waerme_ww), ("sensor.wp_strom_h", strom_isg_h),
                       ("sensor.wp_strom_ww", strom_isg_ww), ("sensor.wp_zaehler", strom_mess), ("sensor.bezug", bezug),
                       ("sensor.einspeisung", einsp), ("sensor.pv_gen24", pv1), ("sensor.pv_primo", pv2),
                       ("sensor.akku_rein", rein), ("sensor.akku_raus", raus), ("sensor.wallbox", wallbox),
                       ("sensor.kuehl", kuehl), ("sensor.wasch", wasch), ("sensor.spuel", spuel), ("sensor.trockner", trockner),
                       ("sensor.nas", nas)):
            add(eid, t, delta=v)
        add("sensor.aussen", t, mittel=ta, minimum=ta - 0.5, maximum=ta + 0.5)
        add("sensor.pv_prognose", t, mittel=prognose)
        add("sensor.akku_soc", t, mittel=akku / 13.8 * 100, minimum=akku / 13.8 * 100)
        add("sensor.auto_km", t, mittel=km, maximum=km)
        soll = 34.0 - 0.75 * ta * 0.8
        add("sensor.hk_soll", t, mittel=soll)
        add("sensor.hk_ist", t, mittel=soll + 1)
        add("sensor.tl_wz", t, mittel=22.6)
        add("sensor.tl_emily", t, mittel=21.2)
        add("sensor.tl_party", t, mittel=21.5)
        add("sensor.h1_temp", t, mittel=23.5)
        add("sensor.h3_temp", t, mittel=23.0)
        add("sensor.h6_temp", t, mittel=21.6)
        add("sensor.ww", t, mittel=43.0, maximum=46.0)
        t += dt.timedelta(hours=1)
    D.stunden = stunden

    # Tageswerte (400 Tage) für Saison/Jahr: nur Außentemperatur und WP-Zähler
    tage: dict[str, list[Zeile]] = {}
    for i in range(400, 0, -1):
        tag = (JETZT - dt.timedelta(days=i)).date()
        s = dt.datetime.combine(tag, dt.time(0), tzinfo=TZ)
        ta = 10 + 9 * math.sin(2 * math.pi * (tag.timetuple().tm_yday - 110) / 365)
        kd = max(0.0, 20 - ta) if ta < 15 else 0.0
        tage.setdefault("sensor.aussen", []).append(Zeile(start=s, mittel=ta))
        tage.setdefault("sensor.wp_waerme_h", []).append(Zeile(start=s, delta=kd * 6.0))
        tage.setdefault("sensor.wp_waerme_ww", []).append(Zeile(start=s, delta=5.0))
        tage.setdefault("sensor.wp_strom_h", []).append(Zeile(start=s, delta=kd * 6.0 / (3.6 + 0.08 * ta)))
        tage.setdefault("sensor.wp_strom_ww", []).append(Zeile(start=s, delta=5.0 / 2.8))
        tage.setdefault("sensor.wp_zaehler", []).append(Zeile(start=s, delta=(kd * 6.0 / (3.6 + 0.08 * ta) + 5 / 2.8) * 0.6))
    D.tage = tage

    # 5-Minuten-Werte (8 Tage): Kühlschrank mit Dauerlauf in den letzten 4 h, Geräte, WP-Temperaturen
    fuenf: dict[str, list[Zeile]] = {}
    t = (JETZT - dt.timedelta(days=8)).replace(minute=0, second=0, microsecond=0)
    while t < JETZT - dt.timedelta(minutes=5):
        h = t.hour
        laeuft = (t.minute // 20) % 2 == 0 or t >= JETZT - dt.timedelta(hours=4)
        fuenf.setdefault("sensor.kuehl", []).append(Zeile(start=t, delta=0.0083 if laeuft else 0.0004))
        wasch = 0.04 if (t.day % 2 == 0 and h in (10, 11)) else 0.0
        fuenf.setdefault("sensor.wasch", []).append(Zeile(start=t, delta=wasch))
        spuel = 0.05 if (h == 20 and t.minute < 40) or (h == 21 and 20 <= t.minute < 50) else 0.0002
        fuenf.setdefault("sensor.spuel", []).append(Zeile(start=t, delta=spuel))
        trock = 0.09 if (t.weekday() in (1, 5) and h in (12, 13)) else 0.0
        fuenf.setdefault("sensor.trockner", []).append(Zeile(start=t, delta=trock))
        ta = aussen(t)
        soll = 34.0 - 0.75 * ta * 0.8
        fuenf.setdefault("sensor.hk_soll", []).append(Zeile(start=t, mittel=soll))
        fuenf.setdefault("sensor.wp_vl", []).append(Zeile(start=t, mittel=soll + 7))
        fuenf.setdefault("sensor.wp_rl", []).append(Zeile(start=t, mittel=soll + 4))
        t += dt.timedelta(minutes=5)
    D.fuenf = fuenf

    # Verlauf: Verdichter (40 min an, 20 min aus), Lampen, Fenster, Thermostat-Sollwerte
    verlauf: dict[str, list] = {}
    t = JETZT - dt.timedelta(days=9)
    zust = "off"
    while t < JETZT:
        zust = "on" if zust == "off" else "off"
        verlauf.setdefault("binary_sensor.verdichter", []).append((t, zust, None))
        t += dt.timedelta(minutes=40 if zust == "on" else 20)
    for i in range(15, -1, -1):
        tag = (JETZT - dt.timedelta(days=i)).date()
        s = dt.datetime.combine(tag, dt.time(0), tzinfo=TZ)
        verlauf.setdefault("light.esstisch", []).extend([(s, "off", None), (s + dt.timedelta(hours=17), "on", None),
                                                          (s + dt.timedelta(hours=23, minutes=30), "off", None)])
    verlauf["light.esstisch"] = [p for p in verlauf["light.esstisch"] if p[0] <= JETZT]
    verlauf["light.stehlampe"] = [(JETZT - dt.timedelta(days=16), "off", None), (JETZT - dt.timedelta(hours=30), "on", None)]
    g = dt.datetime.combine(JETZT.date() - dt.timedelta(days=1), dt.time(9), tzinfo=TZ)
    verlauf["binary_sensor.k9_emily"] = [(JETZT - dt.timedelta(days=36), "off", None), (g, "on", None), (g + dt.timedelta(hours=3), "off", None)]
    for trv, soll in (("climate.h1", 21.0), ("climate.h3", 22.0), ("climate.h6", 28.0)):
        verlauf[trv] = [(JETZT - dt.timedelta(days=10), "heat", {"temperature": soll, "current_temperature": 22.0})]
    verlauf["climate.ts_wz"] = [(JETZT - dt.timedelta(days=10), "heat", {"temperature": 21.5})]
    verlauf["climate.ts_emily"] = [(JETZT - dt.timedelta(days=10), "heat", {"temperature": 26.0})]
    D.verlauf = verlauf

    seit = JETZT - dt.timedelta(hours=3)
    z = {
        "sensor.wp_leistung": ("-1069.7", {"unit_of_measurement": "W"}),
        "binary_sensor.verdichter": ("on", {}),
        "binary_sensor.wp_fehler": ("off", {}),
        "binary_sensor.sperre": ("off", {}),
        "binary_sensor.abtauen": ("off", {}),
        "binary_sensor.ww_betrieb": ("off", {}),
        "sensor.aussen": ("3.6", {}),
        "sensor.hk_ist": ("36.9", {}),
        "sensor.hk_soll": ("34.4", {}),
        "number.heizkurve": ("0.75", {}),
        "sensor.ww_soll": ("41", {}),
        "climate.h1": ("heat", {"temperature": 22.0, "current_temperature": 23.5, "friendly_name": "H1 Keller"}),
        "climate.h3": ("heat", {"temperature": 22.0, "current_temperature": 23.0, "friendly_name": "H3 Esstisch rechts"}),
        "climate.h6": ("heat", {"temperature": 28.0, "current_temperature": 21.5, "friendly_name": "H6 Emily"}),
        "climate.ts_wz": ("heat", {"temperature": 21.5, "current_temperature": 22.5, "trv_setpoint": 22.0, "friendly_name": "WZ TS"}),
        "climate.ts_emily": ("heat", {"temperature": 26.0, "current_temperature": 21.2, "trv_setpoint": 28.0, "friendly_name": "Emily TS"}),
        "switch.ts_wz": ("on", {"friendly_name": "WZ TS Aktive Steuerung"}),
        "switch.ts_emily": ("on", {"friendly_name": "Emily TS Aktive Steuerung"}),
        "sensor.tl_wz": ("22.47", {"friendly_name": "TL2 WZ Temperatur"}),
        "sensor.tl_emily": ("21.27", {"friendly_name": "TL11 Emily Temperatur"}),
        "sensor.tl_party": ("21.6", {"friendly_name": "TL12 Partyraum Temperatur"}),
        "sensor.h1_temp": ("23.5", {}), "sensor.h3_temp": ("23.0", {}), "sensor.h6_temp": ("21.5", {}),
        "sensor.h1_komfort": ("21.0", {}), "sensor.h3_komfort": ("127.0", {}), "sensor.h6_komfort": ("127.0", {}),
        "sensor.h1_batt": ("80", {}), "sensor.h3_batt": ("15", {}), "sensor.h6_batt": ("60", {}),
        "binary_sensor.k9_emily": ("off", {"friendly_name": "K9 Emily Fenster"}),
        "binary_sensor.k1_party": ("unavailable", {"friendly_name": "K1 Partyraum Fenster"}),
        "light.esstisch": ("on", {"friendly_name": "Esstisch"}),
        "light.stehlampe": ("on", {"friendly_name": "Stehlampe zur Küche"}),
        "person.pia": ("home", {"friendly_name": "Pia"}),
        "person.emily": ("unknown", {"friendly_name": "Emily"}),
        "sensor.pv_kw": ("0.004", {"unit_of_measurement": "kW"}),
        "sensor.pv_prognose": ("14.6", {}),
        "sensor.wr_fehler": ("no_error", {}),
        "sensor.akku_soc": ("24.3", {}),
        "sensor.auto_soc": ("84.6", {}),
        "sensor.auto_grenze": ("100", {}),
        "sensor.wallbox_kw": ("0.0", {}),
        "sensor.bezug": ("11593", {}), "sensor.einspeisung": ("13469", {}),
        "sensor.wp_waerme_h": ("36956", {}), "sensor.wp_strom_h": ("9084", {}), "sensor.wp_zaehler": ("4558", {}),
        "sensor.wallbox": ("571", {}), "sensor.kuehl": ("1.5", {}), "sensor.wasch": ("0.01", {}),
        "sensor.spuel": ("0.003", {}), "sensor.trockner": ("0.0", {}), "sensor.nas": ("12", {}),
    }
    for eid, (s, a) in z.items():
        geaendert = seit
        if eid == "light.stehlampe":
            geaendert = JETZT - dt.timedelta(hours=30)
        if eid == "light.esstisch":
            geaendert = JETZT.replace(hour=17, minute=0)
        D.zustaende[eid] = Zustand(s, a, geaendert)
    for key, wert in aenderungen.items():
        setattr(D, key, wert)
    return D


# ---------------------------------------------------------------- Wärmepumpe genauer gemessen (ab 1.8.0)
# Echte Leistung der WP (kW) beim Heizen; der Zähler (Shelly, Zangen verdreht) misst sie, die Steuerung meldet das
# 1,9-Fache (Scheinleistung), der Netzzähler sieht sie plus Haushalt. Die Wärme aus Durchfluss × Spreizung ist um den
# Faktor 1,7 zu hoch; die echte Arbeitszahl sinkt um 2 % je Kelvin Vorlauf.
STEUERUNG_FAKTOR = 1.9
WAERME_ZU_HOCH = 1.7
JE_KELVIN = 0.02


def wp_leistung_echt(t: dt.datetime) -> float:
    return 1.2 + 0.5 * math.sin(t.timestamp() / 1500)


def vorlauf_wp(t: dt.datetime) -> float:
    return 44.0 + 5.0 * math.sin(2 * math.pi * (t.hour * 60 + t.minute) / 1440)


def cop_echt(t: dt.datetime) -> float:
    return 3.0 * math.exp(-JE_KELVIN * (vorlauf_wp(t) - 44.0)) * math.exp(0.03 * (aussen(t) - 4.0))


def mit_messung(D: Daten, glykol: float = 0.96) -> Daten:
    """Volumenstrom, Inverter-Leistung, Netzleistung und PV im 5-Minuten-Raster ergänzen (Glykol 30 % Propylenglykol)."""
    D.cfg.update({"wp_volumenstrom": "sensor.wp_vs", "wp_inverter": "sensor.wp_inv", "netz_leistung": "sensor.netz",
                  "waermetraeger": "propylenglykol", "glykol_anteil": 30})
    an = [(v, b) for v, b, z, _ in D.segmente("binary_sensor.verdichter", JETZT - dt.timedelta(days=9)) if z == "on"]

    def anteil(s: dt.datetime) -> float:
        e = s + dt.timedelta(minutes=5)
        return sum(max(0.0, (min(b, e) - max(v, s)).total_seconds()) for v, b in an) / 300

    for eid in ("sensor.wp_vl", "sensor.wp_rl"):
        D.fuenf[eid] = []
    t = (JETZT - dt.timedelta(days=8)).replace(minute=0, second=0, microsecond=0)
    while t < JETZT - dt.timedelta(minutes=5):
        a = anteil(t)
        p = wp_leistung_echt(t) * a + 0.03 * (1 - a)
        q = cop_echt(t) * wp_leistung_echt(t) * WAERME_ZU_HOCH * a
        vl = vorlauf_wp(t)
        spreizung = q / (30.0 / 60 * 4.15 * glykol) if a else 0.0
        pv = max(0.0, 2200 * math.sin(math.pi * (t.hour + t.minute / 60 - 8) / 8)) if 8 <= t.hour < 16 else 0.0
        wallbox = 7000.0 if (t.weekday() in (0, 3) and 1 <= t.hour <= 3) else 0.0
        haushalt = 350 + 120 * math.sin(t.timestamp() / 2100)
        for eid, w in (("sensor.wp_vs", 30.0 if a else 0.0), ("sensor.wp_vl", vl), ("sensor.wp_rl", vl - spreizung),
                       ("sensor.wp_leistung", -p * 1000), ("sensor.wp_inv", wp_leistung_echt(t) * a * STEUERUNG_FAKTOR * 1000),
                       ("sensor.netz", haushalt + p * 1000 + wallbox - pv), ("sensor.pv_kw", pv), ("sensor.wallbox_kw", wallbox),
                       ("sensor.aussen", aussen(t))):
            D.fuenf.setdefault(eid, []).append(Zeile(start=t, mittel=w))
        t += dt.timedelta(minutes=5)
    vl = vorlauf_wp(JETZT)
    q = cop_echt(JETZT) * wp_leistung_echt(JETZT) * WAERME_ZU_HOCH
    D.zustaende["sensor.wp_vs"] = Zustand("30.0", {"unit_of_measurement": "L/min"}, JETZT)
    D.zustaende["sensor.wp_vl"] = Zustand(str(round(vl, 2)), {"unit_of_measurement": "°C"}, JETZT)
    D.zustaende["sensor.wp_rl"] = Zustand(str(round(vl - q / (30.0 / 60 * 4.15 * glykol), 3)), {"unit_of_measurement": "°C"}, JETZT)
    D.zustaende["sensor.wp_inv"] = Zustand(str(round(wp_leistung_echt(JETZT) * STEUERUNG_FAKTOR, 3)), {"unit_of_measurement": "kW"}, JETZT)
    return D
