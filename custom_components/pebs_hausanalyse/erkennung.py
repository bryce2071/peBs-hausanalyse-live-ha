"""Vorschläge für die Einrichtung: Energie-Einstellungen von Home Assistant und typische Entitäten erkennen.

Die Vorschläge sind ein Startpunkt – alles lässt sich danach in den Optionen anpassen.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

_LOGGER = logging.getLogger(__name__)

TRV_PLATTFORMEN = {"fritzbox", "zha", "mqtt", "tado", "homematicip_cloud", "homematic", "shelly", "netatmo", "tuya",
                   "matter", "bosch_shc", "eq3btsmart", "switchbot", "sonoff", "fritzbox_callmonitor", "deconz", "zwave_js"}
KEIN_RAUMFUEHLER = ("cpu", "laufwerk", "festplatte", "battery", "akku", "aqua", "pool", "wp_", "pv_", "nas", "synology",
                    "wattpilot", "mg_", "handy", "tablet", "ulanzi", "speicher", "thermosmart", "ema_1h", "slope", "ziel",
                    "eco", "komfort", "nachste", "gefuhlte", "hitze", "windchill", "blueconnect", "inkbird", "evcc",
                    "draussen", "aussen", "outdoor", "wetter", "weather", "forecast", "temperatur_heute")
KEINE_LAMPE = ("aqua", "sunriser", "indicator", "matrix", "ulanzi", "aquarium", "display")
FENSTER_WOERTER = ("fenster", "window", "terrass", "balkon", "schiebet")
KEIN_FENSTER = ("schrank", "ks-tür", "ks-tur", "ks_tur", "briefkasten", "tankstelle", "kühl", "kuhl", "gefrier",
                "kofferraum", "motorhaube", "sonnendach", "offenes_fenster", "fallig", "fällig")
OEFFNUNG_KLASSEN = ("window", "door", "opening")
FAHRZEUG_PLATTFORMEN = {"mg_saic", "tesla_custom", "tessie", "teslemetry", "bmw_connected_drive", "volkswagencarnet",
                        "volkswagen_we_connect_id", "mercedes_me", "renault", "kia_uvo", "hyundai_kia_connect",
                        "skodaconnect", "myskoda", "audiconnect", "smartcar", "polestar_api", "fordpass", "subaru",
                        "nissan_leaf", "volvo", "evcc_intg", "abrp"}
KEIN_AUTO = ("handy", "phone", "tablet", "watch", "pixel", "galaxy", "iphone", "ipad")
ZAEHLER_PLATTFORMEN = {"shelly", "tasmota", "esphome", "mqtt", "zha", "tuya", "tuya_local", "fritzbox", "powercalc",
                       "meross_lan", "sonoff", "homewizard", "smartthings", "matter"}
WP_NAME = re.compile(r"(\bwp\b|wärmepumpe|waermepumpe|warmepumpe)")
RAUM_MIN, RAUM_MAX = 5.0, 32.0
ANLEGEFUEHLER = ("SNZB-02LD",)


def _energie_vorschlaege(prefs: dict[str, Any] | None) -> dict[str, Any]:
    v: dict[str, Any] = {}
    if not prefs:
        return v
    for q in prefs.get("energy_sources") or []:
        art = q.get("type")
        if art == "grid":
            bezug = q.get("stat_energy_from") or next((f.get("stat_energy_from") for f in q.get("flow_from") or []), None)
            einsp = q.get("stat_energy_to") or next((f.get("stat_energy_to") for f in q.get("flow_to") or []), None)
            if bezug:
                v.setdefault("netz_bezug", bezug)
            if einsp:
                v.setdefault("netz_einspeisung", einsp)
        elif art == "solar" and q.get("stat_energy_from"):
            v.setdefault("pv_energie", []).append(q["stat_energy_from"])
        elif art == "battery":
            if q.get("stat_energy_to"):
                v.setdefault("akku_laden", q["stat_energy_to"])
            if q.get("stat_energy_from"):
                v.setdefault("akku_entladen", q["stat_energy_from"])
            if q.get("stat_soc"):
                v.setdefault("akku_soc", q["stat_soc"])
    for g in prefs.get("device_consumption") or []:
        name = str(g.get("name") or "").lower()
        eid = g.get("stat_consumption")
        if not eid:
            continue
        if "trockner" in name:
            v.setdefault("trockner", eid)
        elif "kühl" in name or "kuehl" in name or "gefrier" in name:
            v.setdefault("kuehlschrank", eid)
        elif "spül" in name or "spuel" in name or "geschirr" in name:
            v.setdefault("geschirrspueler", eid)
        elif "wasch" in name:
            v.setdefault("waschmaschine", eid)
        elif "wallbox" in name or "e-auto" in name or "auto" in name:
            v.setdefault("wallbox_energie", eid)
        elif "wärmepumpe" in name or "waermepumpe" in name or re.search(r"\bwp\b", name):
            # ein eigener Zähler im Energie-Dashboard ist eine echte Messung, keine Angabe der WP-Steuerung
            v.setdefault("wp_strom_messung", eid)
        else:
            v.setdefault("weitere_geraete", []).append(eid)
    return v


async def vorschlaege(hass: HomeAssistant) -> dict[str, Any]:
    prefs = None
    try:
        from homeassistant.components.energy.data import (
            async_get_manager,  # noqa: PLC0415
        )

        prefs = (await async_get_manager(hass)).data
    except Exception:  # noqa: BLE001
        _LOGGER.debug("Energie-Einstellungen nicht lesbar", exc_info=True)
    v = _energie_vorschlaege(dict(prefs) if prefs else None)
    ereg = er.async_get(hass)
    dreg = dr.async_get(hass)
    wp_zaehler: list[tuple[float, str]] = []
    wp_leistung: list[tuple[int, float, str]] = []

    def setzen(key: str, eid: str) -> None:
        v.setdefault(key, eid)

    def bereich(eintrag: Any) -> str | None:
        """Raum der Entität – direkt oder über ihr Gerät."""
        if eintrag is None:
            return None
        if getattr(eintrag, "area_id", None):
            return eintrag.area_id
        if getattr(eintrag, "device_id", None) and (geraet := dreg.async_get(eintrag.device_id)):
            return getattr(geraet, "area_id", None)
        return None

    def anlegefuehler(eintrag: Any) -> bool:
        if eintrag is None or not getattr(eintrag, "device_id", None):
            return False
        geraet = dreg.async_get(eintrag.device_id)
        modell = f"{getattr(geraet, 'model', '') or ''} {getattr(geraet, 'model_id', '') or ''}".upper()
        return any(m in modell for m in ANLEGEFUEHLER)

    def zahl(wert: Any) -> float | None:
        try:
            return float(wert)
        except (TypeError, ValueError):
            return None

    def anhaengen(key: str, eid: str) -> None:
        liste = v.setdefault(key, [])
        if eid not in liste:
            liste.append(eid)

    for s in hass.states.async_all():
        eid = s.entity_id
        domain = eid.split(".", 1)[0]
        a = s.attributes
        name = f"{eid} {a.get('friendly_name', '')}".lower()
        klasse = a.get("device_class")
        eintrag = ereg.async_get(eid)
        if domain == "climate":
            if "trv_setpoint" in a or "learning_confidence" in a:
                anhaengen("raumregler", eid)
            elif eintrag and eintrag.platform in TRV_PLATTFORMEN and a.get("current_temperature") is not None \
                    and not any(w in name for w in ("wp", "heat_circuit", "heizkreis", "klima", "aqua", "mg_")):
                anhaengen("thermostate", eid)
        elif domain == "switch" and "aktive_steuerung" in eid:
            anhaengen("regler_schalter", eid)
        elif domain == "weather":
            setzen("wetter", eid)
        elif domain == "person":
            anhaengen("personen_entitaeten", eid)
        elif domain == "binary_sensor":
            if klasse in OEFFNUNG_KLASSEN:
                # nur Fenster/Terrassentüren im Haus: mit Raum, nicht vom Auto, keine Schranktüren
                if (klasse == "window" or any(w in name for w in FENSTER_WOERTER)) \
                        and not any(w in name for w in KEIN_FENSTER) and bereich(eintrag) \
                        and getattr(eintrag, "platform", None) not in FAHRZEUG_PLATTFORMEN:
                    anhaengen("fenster", eid)
            elif eid.endswith("_compressor") or "verdichter" in eid:
                setzen("verdichter", eid)
            elif "defrost" in eid or "abtau" in eid:
                setzen("abtauen", eid)
            elif eid.endswith("_is_heating_boiler") or "warmwasserbereitung" in eid:
                setzen("wp_ww_betrieb", eid)
            elif eid.endswith("_power_off") or "evu" in name or "sperrzeit" in name:
                setzen("wp_sperre", eid)
            elif eid.startswith("binary_sensor.wp_") and eid.endswith("error_status"):
                setzen("wp_fehler", eid)
        elif domain == "number" and ("heating_curve" in eid or "heizkurve" in name):
            setzen("heizkurve", eid)
        elif domain == "light":
            if not a.get("entity_id") and not any(w in name for w in KEINE_LAMPE):
                anhaengen("lichter", eid)
        elif domain == "sensor":
            if getattr(eintrag, "platform", None) == "pebs_grundlast" and getattr(eintrag, "unique_id", "") == "pebs_grundlast_wert":
                setzen("grundlast_quelle", eid)  # Grundlast aus der Integration peBs Grundlast
            elif klasse == "temperature" and anlegefuehler(eintrag):
                anhaengen("messfuehler", eid)  # Anlegefühler für die Heizkörper-Messung – kein Raumfühler
            elif eid.endswith("_produced_heating") and "today" not in eid:
                setzen("wp_waerme_heizen", eid)
            elif eid.endswith("_produced_water_heating"):
                setzen("wp_waerme_ww", eid)
            elif eid.endswith("_consumed_heating"):
                setzen("wp_strom_heizen", eid)
            elif eid.endswith("_consumed_water_heating"):
                setzen("wp_strom_ww", eid)
            elif eid.endswith("_outdoor_temperature"):
                setzen("aussentemp", eid)
            elif eid.endswith("_actual_temperature_hk_1"):
                setzen("hk_vorlauf_ist", eid)
            elif eid.endswith("_target_temperature_hk_1"):
                setzen("hk_vorlauf_soll", eid)
            elif re.search(r"_flow_temperature_wp\d$", eid):
                setzen("wp_vorlauf", eid)
            elif eid.endswith("_return_temperature"):
                setzen("wp_ruecklauf", eid)
            elif eid.endswith("_actual_temperature_water"):
                setzen("ww_temp", eid)
            elif eid.endswith("_target_temperature_water"):
                setzen("ww_soll", eid)
            elif eid.endswith("_active_error"):
                setzen("wp_fehlertext", eid)
            elif re.search(r"_volume_stream_wp\d$", eid):
                setzen("wp_volumenstrom", eid)
            elif klasse == "power" and getattr(eintrag, "platform", None) == "stiebel_eltron_isg" and "inverter" in name:
                setzen("wp_inverter", eid)  # Leistung laut Steuerung – kein Zähler
            elif re.search(r"evcc_.*_vehicle_soc$", eid):
                setzen("auto_soc", eid)
            elif re.search(r"evcc_.*_vehicle_odometer$", eid):
                setzen("auto_km", eid)
            elif re.search(r"evcc_.*_charge_power$", eid):
                setzen("wallbox_leistung", eid)
            elif re.search(r"evcc_.*_effective_limit_soc$", eid):
                setzen("auto_ladegrenze", eid)
            elif eid == "sensor.evcc_stat30_solar_percentage":
                setzen("solaranteil", eid)
            elif klasse == "distance" and a.get("state_class") == "total_increasing" \
                    and any(w in name for w in ("mileage", "odometer", "kilometerstand", "km-stand", "km_stand")) \
                    and not any(w in name for w in ("since", "seit", "trip", "range", "reichweite")):
                v["auto_km"] = eid  # Kilometerstand vom Auto selbst ist aktueller als der von evcc
            elif "battery_health" in eid or "batteriegesundheit" in name or "akkugesundheit" in name:
                if getattr(eintrag, "platform", None) != "mobile_app" and not any(w in name for w in KEIN_AUTO):
                    setzen("auto_gesundheit", eid)
            elif klasse == "energy" and WP_NAME.search(str(a.get("friendly_name", "")).lower()) \
                    and getattr(eintrag, "platform", None) in ZAEHLER_PLATTFORMEN and (z := zahl(s.state)) is not None:
                wp_zaehler.append((z, eid))
            elif klasse == "power" and WP_NAME.search(str(a.get("friendly_name", "")).lower()) \
                    and getattr(eintrag, "platform", None) in ZAEHLER_PLATTFORMEN:
                wp_leistung.append((0 if "total" in eid else 1, -abs(zahl(s.state) or 0), eid))
            elif klasse == "power" and ("smartmeter" in name or "smart_meter" in name) \
                    and ("wirkleistung" in name or "power_real" in eid) and not re.search(r"(phase|_l[123]\b|_l[123]_)", name):
                setzen("netz_leistung", eid)
            elif klasse == "power" and re.search(r"(power_photovoltaics|pv_leistung|pv_power)", eid) and "pv_leistung" not in v:
                v["pv_leistung"] = [eid]
            elif getattr(eintrag, "platform", None) == "fronius" and (eid.endswith("_fehlermeldung") or eid.endswith("_error_message")):
                anhaengen("wechselrichter_fehler", eid)
            elif "prognose_heute" in eid or eid.endswith("energy_production_today") or eid.endswith("forecast_today"):
                setzen("pv_prognose_heute", eid)
            elif "prognose_morgen" in eid or eid.endswith("energy_production_tomorrow") or eid.endswith("forecast_tomorrow"):
                setzen("pv_prognose_morgen", eid)
            elif klasse == "temperature" and eintrag and bereich(eintrag) \
                    and not any(w in name for w in KEIN_RAUMFUEHLER) and str(a.get("unit_of_measurement")) == "°C" \
                    and ((t := zahl(s.state)) is None or RAUM_MIN <= t <= RAUM_MAX):
                geraet_mit_thermostat = False
                if eintrag.device_id:
                    geraet_mit_thermostat = any(
                        e.domain == "climate" for e in er.async_entries_for_device(ereg, eintrag.device_id)
                    )
                if not geraet_mit_thermostat:
                    anhaengen("raumfuehler", eid)
    if wp_zaehler and "wp_strom_messung" not in v:
        # bei verdreht eingebauten Zangen zählt der „Einspeise“-Zähler den Verbrauch: der größere Zähler gewinnt
        v["wp_strom_messung"] = max(wp_zaehler)[1]
    if wp_leistung:
        v.setdefault("wp_leistung", min(wp_leistung)[2])
    return v
