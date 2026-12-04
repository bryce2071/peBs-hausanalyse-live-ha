"""peBs Hausanalyse Live – stündliche Analyse von Wärmepumpe, Heizkörpern, PV, Akku, Wallbox, E-Auto und Geräten.

Holt jede Stunde die Langzeitstatistik und den Verlauf aus Home Assistant, vergleicht mit den eigenen Vortagen
(wetterbereinigt) und mit Durchschnittswerten ähnlicher Haushalte, und meldet Befunde mit Begründung und Tipp.
Alle 5 Minuten werden die aktuellen Zustände neu bewertet (z. B. Fenster offen, Raum zu kalt). Dazu kommt eine
geführte Heizkörper-Messung mit den vorhandenen Thermostaten.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import voluptuous as vol
from homeassistant.components import frontend
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import Platform
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import (
    ANTWORTEN,
    DIENST_ANALYSIEREN,
    DIENST_ANTWORT,
    DIENST_AUSBLENDEN,
    DIENST_ERGEBNIS,
    DIENST_MESSUNG,
    DIENST_VERLAUF,
    DOMAIN,
    KARTE_DATEI,
    KARTE_URL,
    MESSUNG_AKTIONEN,
    STATIC_URL,
)
from .koordinator import Hausanalyse

PLATFORMS = [Platform.SENSOR, Platform.BUTTON, Platform.NUMBER]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type HausanalyseConfigEntry = ConfigEntry[Hausanalyse]

SCHEMA_MESSUNG = vol.Schema({vol.Required("aktion"): vol.In(MESSUNG_AKTIONEN)})
SCHEMA_AUSBLENDEN = vol.Schema(
    {vol.Required("befund_id"): cv.string, vol.Optional("tage", default=7): vol.All(vol.Coerce(float), vol.Range(min=0, max=365))}
)
SCHEMA_ANTWORT = vol.Schema(
    {
        vol.Required("befund_id"): cv.string,
        vol.Required("antwort"): vol.In(ANTWORTEN),
        vol.Optional("notiz", default=""): cv.string,
    }
)
SCHEMA_VERLAUF = vol.Schema(
    {
        vol.Optional("tage", default=14): vol.All(vol.Coerce(float), vol.Range(min=0.1, max=400)),
        vol.Optional("bereich"): cv.string,
        vol.Optional("nur_beendet", default=False): cv.boolean,
    }
)


def _analyse(hass: HomeAssistant) -> Hausanalyse:
    for eintrag in hass.config_entries.async_entries(DOMAIN):
        if eintrag.state is ConfigEntryState.LOADED:
            return eintrag.runtime_data
    raise ServiceValidationError("peBs Hausanalyse Live ist nicht eingerichtet oder noch nicht geladen.")


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    async def _analysieren(call: ServiceCall) -> ServiceResponse:
        e = await _analyse(hass).async_analysieren("Dienst", voll=True)
        return {"status": e.get("status"), "zusammenfassung": e.get("zusammenfassung"), "anzahl": e.get("anzahl")}

    async def _messung(call: ServiceCall) -> ServiceResponse:
        meldung = await _analyse(hass).async_messung(call.data["aktion"])
        return {"meldung": meldung}

    async def _ausblenden(call: ServiceCall) -> None:
        await _analyse(hass).async_ausblenden(call.data["befund_id"], call.data.get("tage", 7))

    async def _ergebnis(call: ServiceCall) -> ServiceResponse:
        a = _analyse(hass)
        return {"status": a.status, "ergebnis": a.ergebnis}

    async def _beantworten(call: ServiceCall) -> ServiceResponse:
        return await _analyse(hass).async_beantworten(call.data["befund_id"], call.data["antwort"], call.data.get("notiz"))

    async def _verlauf(call: ServiceCall) -> ServiceResponse:
        return _analyse(hass).verlauf(call.data.get("tage", 14), call.data.get("bereich"), bool(call.data.get("nur_beendet")))

    hass.services.async_register(DOMAIN, DIENST_ANALYSIEREN, _analysieren, supports_response=SupportsResponse.OPTIONAL)
    hass.services.async_register(DOMAIN, DIENST_MESSUNG, _messung, schema=SCHEMA_MESSUNG, supports_response=SupportsResponse.OPTIONAL)
    hass.services.async_register(DOMAIN, DIENST_AUSBLENDEN, _ausblenden, schema=SCHEMA_AUSBLENDEN)
    hass.services.async_register(DOMAIN, DIENST_ERGEBNIS, _ergebnis, supports_response=SupportsResponse.ONLY)
    hass.services.async_register(DOMAIN, DIENST_VERLAUF, _verlauf, schema=SCHEMA_VERLAUF, supports_response=SupportsResponse.ONLY)
    hass.services.async_register(DOMAIN, DIENST_ANTWORT, _beantworten, schema=SCHEMA_ANTWORT,
                                 supports_response=SupportsResponse.OPTIONAL)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: HausanalyseConfigEntry) -> bool:
    analyse = Hausanalyse(hass, entry)
    entry.runtime_data = analyse
    entry.async_on_unload(analyse.async_stop)
    await _karte_anmelden(hass)
    entry.async_on_unload(lambda: _karte_abmelden(hass))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await analyse.async_start()
    entry.async_on_unload(entry.add_update_listener(_optionen_geaendert))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: HausanalyseConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    await entry.runtime_data.async_speichern()
    return ok


async def _optionen_geaendert(hass: HomeAssistant, entry: HausanalyseConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


def _pruefsumme(datei: Path) -> str:
    return hashlib.sha1(datei.read_bytes()).hexdigest()[:10]


async def _karte_anmelden(hass: HomeAssistant) -> None:
    """Karte „hausanalyse-karte“ ausliefern und auf allen Dashboards laden (Adresse mit Prüfsumme gegen alte Caches)."""
    merker = hass.data.setdefault(DOMAIN, {})
    ordner = Path(__file__).parent / "frontend"
    if not merker.get("statisch"):
        await hass.http.async_register_static_paths([StaticPathConfig(STATIC_URL, str(ordner), True)])
        merker["statisch"] = True
    if not merker.get("karte"):
        stempel = await hass.async_add_executor_job(_pruefsumme, ordner / KARTE_DATEI)
        url = f"{KARTE_URL}?v={stempel}"
        frontend.add_extra_js_url(hass, url)
        merker["karte"] = url


def _karte_abmelden(hass: HomeAssistant) -> None:
    url = hass.data.setdefault(DOMAIN, {}).pop("karte", None)
    if url:
        frontend.remove_extra_js_url(hass, url)
