"""Vorschläge für die Einrichtung: Energie-Einstellungen von Home Assistant und typische Entitäten erkennen.

Die Vorschläge sind ein Startpunkt – alles lässt sich danach in den Optionen anpassen.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

_LOGGER = logging.getLogger(__name__)

TRV_PLATTFORMEN = {"fritzbox", "zha", "mqtt", "tado", "homematicip_cloud", "homematic", "shelly", "netatmo", "tuya",
                   "matter", "bosch_shc", "eq3btsmart", "switchbot", "sonoff", "fritzbox_callmonitor", "deconz", "zwave_js"}
KEIN_RAUMFUEHLER = ("cpu", "laufwerk", "festplatte", "battery", "akku", "aqua", "pool", "wp_", "pv_", "nas", "synology",
                    "wattpilot", "mg_", "handy", "tablet", "ulanzi", "speicher", "thermosmart", "ema_1h", "slope", "ziel",
                    "eco", "komfort", "nachste", "gefuhlte", "hitze", "windchill", "blueconnect", "inkbird", "evcc",
                    "draussen", "aussen", "outdoor", "wetter", "weather", "forecast", "temperatur_heute")
KEINE_LAMPE = ("aqua", "sunriser", "indicator", "matrix", "ulanzi", "aquarium", "display")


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
            v.setdefault("wp_strom_ww" if "wasser" in name else "wp_strom_heizen", eid)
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

    def setzen(key: str, eid: str) -> None:
        v.setdefault(key, eid)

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
            if klasse == "window" or (klasse == "opening" and "fenster" in name) or (klasse == "door" and "terrass" in name):
                if "offenes_fenster" not in eid and "fallig" not in eid:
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
            if eid.endswith("_produced_heating") and "today" not in eid:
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
            elif "battery_health" in eid:
                setzen("auto_gesundheit", eid)
            elif "prognose_heute" in eid or eid.endswith("energy_production_today") or eid.endswith("forecast_today"):
                setzen("pv_prognose_heute", eid)
            elif "prognose_morgen" in eid or eid.endswith("energy_production_tomorrow") or eid.endswith("forecast_tomorrow"):
                setzen("pv_prognose_morgen", eid)
            elif klasse == "temperature" and eintrag and (eintrag.area_id or eintrag.device_id) \
                    and not any(w in name for w in KEIN_RAUMFUEHLER) and str(a.get("unit_of_measurement")) == "°C":
                geraet_mit_thermostat = False
                if eintrag.device_id:
                    geraet_mit_thermostat = any(
                        e.domain == "climate" for e in er.async_entries_for_device(ereg, eintrag.device_id)
                    )
                if not geraet_mit_thermostat:
                    anhaengen("raumfuehler", eid)
    return v
