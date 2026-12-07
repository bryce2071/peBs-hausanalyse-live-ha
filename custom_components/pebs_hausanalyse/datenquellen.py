"""Daten aus Home Assistant holen: Langzeitstatistik, Verlauf, Zustände, Räume/Etagen, Thermostat-Geschwister, Wetter."""

from __future__ import annotations

import datetime as dt
import logging
from functools import partial
from typing import Any

from homeassistant.components.recorder import get_instance, history
from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import floor_registry as fr
from homeassistant.util import dt as dt_util

from .analyse.basis import Punkt, Zeile, Zustand
from .const import FUENF_TAGE, HISTORIE_TAGE, SPRUNG_GRENZE, TAGE_JAHR

_LOGGER = logging.getLogger(__name__)

EINHEITEN = {"energy": "kWh", "temperature": "°C", "power": "W", "volume_flow_rate": "L/min"}
TYPEN = {"sum", "state", "mean", "min", "max"}
PERIODE_DAUER = {"5minute": dt.timedelta(minutes=5), "hour": dt.timedelta(hours=1), "day": dt.timedelta(days=1)}

ZAEHLER = ("netz_bezug", "netz_einspeisung", "akku_laden", "akku_entladen", "wp_waerme_heizen", "wp_waerme_ww",
           "wp_strom_heizen", "wp_strom_ww", "wp_strom_messung", "wallbox_energie", "kuehlschrank", "waschmaschine",
           "trockner", "geschirrspueler")
ZAEHLER_LISTEN = ("pv_energie", "weitere_geraete")
MESSWERTE = ("aussentemp", "hk_vorlauf_soll", "hk_vorlauf_ist", "wp_vorlauf", "wp_ruecklauf", "ww_temp", "akku_soc",
             "pv_prognose_heute", "auto_km", "wallbox_leistung", "netz_leistung", "wp_leistung")
MESSWERT_LISTEN = ("pv_leistung",)
# Zähler mit anderer Größenordnung als kWh: Sprunggrenze je Stunde/Tag entsprechend weiter (Kilometerstand)
GRENZ_FAKTOR = {"auto_km": 10.0}
TAGESWERTE = ("aussentemp", "wp_waerme_heizen", "wp_waerme_ww", "wp_strom_heizen", "wp_strom_ww", "wp_strom_messung")
FUENF = ("kuehlschrank", "waschmaschine", "trockner", "geschirrspueler", "hk_vorlauf_soll", "hk_vorlauf_ist", "wp_vorlauf",
         "wp_ruecklauf", "wp_volumenstrom", "wp_inverter", "wp_leistung", "netz_leistung", "wallbox_leistung", "akku_soc",
         "aussentemp")
FUENF_LISTEN = ("pv_leistung",)  # Durchfluss × Spreizung und Abgleich der WP-Strommessungen mit dem Netzzähler
# Anlegefühler für die Heizkörper-Messung, die die Integration selbst findet (Gerätemodell)
FUEHLER_MODELLE = ("SNZB-02LD",)
VERLAUF_WP = ("verdichter", "abtauen", "wp_ww_betrieb", "wp_sperre")


def _ids(opt: dict[str, Any], keys: tuple[str, ...]) -> list[str]:
    return [opt[k] for k in keys if opt.get(k)]


def _listen(opt: dict[str, Any], keys: tuple[str, ...]) -> list[str]:
    ergebnis: list[str] = []
    for k in keys:
        wert = opt.get(k) or []
        ergebnis += [wert] if isinstance(wert, str) else [str(x) for x in wert if x]
    return ergebnis


def _zeit(wert: Any) -> dt.datetime:
    if isinstance(wert, (int, float)):
        return dt.datetime.fromtimestamp(wert, tz=dt.UTC)
    if isinstance(wert, dt.datetime):
        return wert if wert.tzinfo else wert.replace(tzinfo=dt.UTC)
    return dt_util.parse_datetime(str(wert)) or dt_util.utcnow()


def zeilen_aus_statistik(
    roh: list[dict[str, Any]], periode: str, tz: dt.tzinfo, start: dt.datetime, faktor: float = 1.0
) -> tuple[list[Zeile], int]:
    """Statistikzeilen → Zeilen mit bereinigtem Delta. Liefert (Zeilen, Anzahl verworfener Sprünge)."""
    zeilen: list[Zeile] = []
    spruenge = 0
    vorher_summe: float | None = None
    vorher_start: dt.datetime | None = None
    tief = 0  # wie oft in Folge der Zähler unter dem letzten gültigen Stand lag
    dauer = PERIODE_DAUER[periode]
    grenze = SPRUNG_GRENZE[periode] * faktor
    for r in sorted(roh, key=lambda x: _zeit(x["start"])):
        beginn = _zeit(r["start"]).astimezone(tz)
        summe = r.get("sum")
        delta = None
        if summe is not None and vorher_summe is not None:
            schritte = max(1, round((beginn - vorher_start).total_seconds() / dauer.total_seconds())) if vorher_start else 1
            d = summe - vorher_summe
            if d < -0.001:
                # kurzer Ausreißer nach unten (z. B. 0): alten Stand behalten; bleibt er unten, gilt der neue Stand
                spruenge += 1
                tief += 1
                if tief >= 3:
                    vorher_summe, vorher_start, tief = summe, beginn, 0
            elif d > grenze * schritte:
                spruenge += 1
                vorher_summe, vorher_start, tief = summe, beginn, 0
            else:
                delta = max(0.0, d)
                vorher_summe, vorher_start, tief = summe, beginn, 0
        elif summe is not None:
            vorher_summe, vorher_start = summe, beginn
        if beginn < start:
            continue
        mittel, minimum, maximum = r.get("mean"), r.get("min"), r.get("max")
        stand = r.get("state")
        if mittel is None and stand is not None and summe is None:
            mittel = minimum = maximum = stand
        elif maximum is None and stand is not None:
            maximum = stand
        zeilen.append(Zeile(start=beginn, delta=delta, mittel=mittel, minimum=minimum, maximum=maximum, stand=stand))
    return zeilen, spruenge


async def statistik(
    hass: HomeAssistant, ids: list[str], start: dt.datetime, ende: dt.datetime, periode: str,
    faktoren: dict[str, float] | None = None,
) -> tuple[dict[str, list[Zeile]], dict[str, int]]:
    ids = sorted({i for i in ids if i})
    if not ids:
        return {}, {}
    vorlauf = PERIODE_DAUER[periode]
    try:
        roh = await get_instance(hass).async_add_executor_job(
            statistics_during_period, hass, start - vorlauf, ende, set(ids), periode, EINHEITEN, TYPEN
        )
    except Exception:  # noqa: BLE001
        _LOGGER.exception("Statistik (%s) für %s nicht lesbar", periode, ids)
        return {}, {}
    tz = dt_util.get_default_time_zone()
    ergebnis: dict[str, list[Zeile]] = {}
    spruenge: dict[str, int] = {}
    for eid, zeilen in (roh or {}).items():
        ergebnis[eid], n = zeilen_aus_statistik(list(zeilen), periode, tz, start, (faktoren or {}).get(eid, 1.0))
        if n:
            spruenge[eid] = n
    return ergebnis, spruenge


async def verlauf(hass: HomeAssistant, ids: list[str], start: dt.datetime, ende: dt.datetime, attribute: bool = False) -> dict[str, list[Punkt]]:
    ids = sorted({i.lower() for i in ids if i})
    if not ids:
        return {}
    try:
        roh = await get_instance(hass).async_add_executor_job(
            partial(
                history.get_significant_states, hass, start, ende, ids,
                include_start_time_state=True, significant_changes_only=False, minimal_response=False, no_attributes=not attribute,
            )
        )
    except Exception:  # noqa: BLE001
        _LOGGER.exception("Verlauf für %s nicht lesbar", ids)
        return {}
    tz = dt_util.get_default_time_zone()
    ergebnis: dict[str, list[Punkt]] = {}
    for eid, zustaende in (roh or {}).items():
        punkte: list[Punkt] = []
        for s in zustaende:
            if isinstance(s, dict):
                zeit = _zeit(s.get("last_changed") or s.get("lu") or start)
                zust, attr = s.get("state"), s.get("attributes")
            else:
                zeit, zust, attr = s.last_changed, s.state, (dict(s.attributes) if attribute else None)
            zeit = max(zeit, start).astimezone(tz)
            if punkte and punkte[-1][1] == zust and not attribute:
                continue
            punkte.append((zeit, zust, attr))
        ergebnis[eid] = punkte
    return ergebnis


def fuehler_suchen(hass: HomeAssistant, opt: dict[str, Any]) -> list[str]:
    """Anlegefühler: die in der Einstellung gewählten und alle Temperatursensoren von Geräten des Modells SNZB-02LD."""
    ids = [e for e in _listen(opt, ("messfuehler",))]
    ereg = er.async_get(hass)
    dreg = dr.async_get(hass)
    for eintrag in list(getattr(ereg, "entities", {}).values()):
        if eintrag.domain != "sensor" or eintrag.disabled_by or not eintrag.device_id:
            continue
        if (eintrag.device_class or eintrag.original_device_class) != "temperature":
            continue
        geraet = dreg.async_get(eintrag.device_id)
        modell = f"{getattr(geraet, 'model', '') or ''} {getattr(geraet, 'model_id', '') or ''}".upper()
        if any(m in modell for m in FUEHLER_MODELLE) and eintrag.entity_id not in ids:
            ids.append(eintrag.entity_id)
    return ids


def struktur(hass: HomeAssistant, entitaeten: list[str], thermostate: list[str]) -> tuple[dict[str, str], dict[str, int], dict[str, dict[str, str]]]:
    """Bereich (Raum) je Entität, Etage je Bereich und die Geschwister-Entitäten der Thermostate."""
    ereg = er.async_get(hass)
    dreg = dr.async_get(hass)
    areg = ar.async_get(hass)
    freg = fr.async_get(hass)
    bereiche: dict[str, str] = {}
    for eid in set(entitaeten) | set(thermostate):
        eintrag = ereg.async_get(eid)
        area_id = eintrag.area_id if eintrag else None
        if eintrag and not area_id and eintrag.device_id:
            geraet = dreg.async_get(eintrag.device_id)
            area_id = geraet.area_id if geraet else None
        if area_id and (bereich := areg.async_get_area(area_id)):
            bereiche[eid] = bereich.name
    etagen: dict[str, int] = {}
    for bereich in areg.async_list_areas():
        level = None
        if bereich.floor_id and (etage := freg.async_get_floor(bereich.floor_id)):
            level = etage.level
        if level is not None:
            etagen[bereich.name] = int(level)
    geschwister: dict[str, dict[str, str]] = {}
    for trv in thermostate:
        eintrag = ereg.async_get(trv)
        if not eintrag or not eintrag.device_id:
            continue
        g: dict[str, str] = {}
        for e in er.async_entries_for_device(ereg, eintrag.device_id):
            if e.disabled_by or e.entity_id == trv:
                continue
            eid = e.entity_id
            schluessel = f"{e.unique_id or ''} {e.translation_key or ''} {eid}".lower()
            klasse = e.device_class or e.original_device_class
            if e.domain == "sensor":
                if "comfort" in schluessel or "komfort" in schluessel:
                    g.setdefault("komfort", eid)
                elif "eco" in schluessel:
                    g.setdefault("eco", eid)
                elif "nextchange" in schluessel or "nachste" in schluessel or "scheduled" in schluessel:
                    continue
                elif klasse == "battery" and e.platform != "battery_notes":
                    g.setdefault("batterie", eid)
                elif klasse == "temperature":
                    g.setdefault("temp", eid)
            elif e.domain == "binary_sensor" and ("window" in schluessel or "fenster" in schluessel):
                g.setdefault("fenster", eid)
        geschwister[trv] = g
    return bereiche, etagen, geschwister


def lampen_messung(hass: HomeAssistant, lichter: list[str]) -> dict[str, dict[str, str]]:
    """Leistungs- und Energiesensor je Lampe: am selben Gerät (z. B. von Powercalc oder einem Dimmer mit Messung),
    sonst nach Namen (sensor.<lampe>_power / _energy)."""
    ereg = er.async_get(hass)
    ergebnis: dict[str, dict[str, str]] = {}
    for lampe in lichter:
        g: dict[str, str] = {}
        eintrag = ereg.async_get(lampe)
        if eintrag and eintrag.device_id:
            kandidaten = [e for e in er.async_entries_for_device(ereg, eintrag.device_id)
                          if e.domain == "sensor" and not e.disabled_by]
            # Powercalc zuerst – dessen Werte gehören sicher zur Lampe
            kandidaten.sort(key=lambda e: e.platform != "powercalc")
            for e in kandidaten:
                klasse = e.device_class or e.original_device_class
                if klasse == "power":
                    g.setdefault("leistung", e.entity_id)
                elif klasse == "energy":
                    g.setdefault("energie", e.entity_id)
        objekt = lampe.split(".", 1)[-1]
        for art, endung in (("leistung", "power"), ("energie", "energy")):
            if art not in g and hass.states.get(f"sensor.{objekt}_{endung}") is not None:
                g[art] = f"sensor.{objekt}_{endung}"
        if g:
            ergebnis[lampe] = g
    return ergebnis


async def wetter(hass: HomeAssistant, eid: str | None) -> list[dict[str, Any]]:
    if not eid or not hass.states.get(eid):
        return []
    try:
        antwort = await hass.services.async_call(
            "weather", "get_forecasts", {"entity_id": eid, "type": "daily"}, blocking=True, return_response=True
        )
    except Exception:  # noqa: BLE001
        _LOGGER.debug("Wettervorhersage von %s nicht verfügbar", eid, exc_info=True)
        return []
    return list(((antwort or {}).get(eid) or {}).get("forecast") or [])


def zustaende(hass: HomeAssistant, ids: list[str]) -> dict[str, Zustand]:
    ergebnis: dict[str, Zustand] = {}
    for eid in set(ids):
        s = hass.states.get(eid)
        if s is not None:
            ergebnis[eid] = Zustand(s.state, dict(s.attributes), s.last_changed)
    return ergebnis


def alle_entitaeten(opt: dict[str, Any]) -> list[str]:
    """Alle Entitäten aus den Einstellungen (für Zustände)."""
    from .const import FELDER  # noqa: PLC0415

    ids: list[str] = []
    for key, f in FELDER.items():
        if f.art == "entitaet" and opt.get(key):
            ids.append(opt[key])
        elif f.art == "entitaeten":
            ids += _listen(opt, (key,))
    return ids


async def alles_holen(hass: HomeAssistant, opt: dict[str, Any], messung: dict[str, Any] | None) -> dict[str, Any]:
    """Der stündliche Datenabruf: Statistik (Stunde, Tag, 5 Minuten) und Verlauf."""
    jetzt = dt_util.now()
    thermostate = _listen(opt, ("thermostate",))
    bereiche, etagen, geschwister = struktur(hass, alle_entitaeten(opt), thermostate)
    trv_fuehler = [g["temp"] for g in geschwister.values() if g.get("temp")]
    lampen = lampen_messung(hass, _listen(opt, ("lichter",)))

    # Energiesensoren der Lampen nur, wo es keinen Leistungssensor gibt (Powercalc-Zähler springen beim Neustart gern)
    zaehler = (_ids(opt, ZAEHLER) + _listen(opt, ZAEHLER_LISTEN)
               + [g["energie"] for g in lampen.values() if g.get("energie") and not g.get("leistung")])
    mess = (_ids(opt, MESSWERTE) + _listen(opt, MESSWERT_LISTEN) + _listen(opt, ("raumfuehler",)) + trv_fuehler
            + [g["leistung"] for g in lampen.values() if g.get("leistung")])
    faktoren = {opt[k]: f for k, f in GRENZ_FAKTOR.items() if opt.get(k)}
    stunden, spruenge = await statistik(
        hass, zaehler + mess, jetzt - dt.timedelta(days=HISTORIE_TAGE), jetzt, "hour", faktoren
    )
    tage, spruenge_tag = await statistik(hass, _ids(opt, TAGESWERTE), jetzt - dt.timedelta(days=TAGE_JAHR), jetzt, "day")
    fuehler = fuehler_suchen(hass, opt)
    zugeordnet = [p["fuehler"] for r in (messung or {}).get("runden") or [] for p in r.get("positionen") or [] if p.get("fuehler")]
    fuenf_ids = list(dict.fromkeys(_ids(opt, FUENF) + _listen(opt, FUENF_LISTEN) + fuehler + zugeordnet))
    fuenf, _ = await statistik(hass, fuenf_ids, jetzt - dt.timedelta(days=FUENF_TAGE), jetzt, "5minute")
    for eid, n in spruenge_tag.items():
        spruenge[eid] = max(spruenge.get(eid, 0), n)

    verl: dict[str, list[Punkt]] = {}
    verl.update(await verlauf(hass, _ids(opt, VERLAUF_WP), jetzt - dt.timedelta(days=9), jetzt))
    verl.update(await verlauf(hass, _listen(opt, ("lichter",)), jetzt - dt.timedelta(days=16), jetzt))
    verl.update(await verlauf(hass, _listen(opt, ("fenster",)), jetzt - dt.timedelta(days=HISTORIE_TAGE), jetzt))
    verl.update(await verlauf(hass, thermostate + _listen(opt, ("raumregler",)), jetzt - dt.timedelta(days=4), jetzt, attribute=True))
    vorhersage = await wetter(hass, opt.get("wetter"))
    return {
        "zeit": jetzt,
        "stunden": stunden,
        "tage": tage,
        "fuenf": fuenf,
        "verlauf": verl,
        "bereiche": bereiche,
        "etagen": etagen,
        "geschwister": geschwister,
        "lampen": lampen,
        "vorhersage": vorhersage,
        "spruenge": spruenge,
        "fuehler": fuehler,
    }


def zustands_ids(opt: dict[str, Any], geschwister: dict[str, dict[str, str]], fuehler: list[str] | None = None,
                 lampen: dict[str, dict[str, str]] | None = None) -> list[str]:
    ids = [*alle_entitaeten(opt), "sun.sun", *(fuehler or [])]
    for g in [*geschwister.values(), *(lampen or {}).values()]:
        ids += list(g.values())
    return ids
