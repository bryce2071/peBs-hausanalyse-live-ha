"""peBs Hausanalyse Live – stündliche Analyse von Wärmepumpe, Heizkörpern, PV, Akku, Wallbox, E-Auto und Geräten.

Holt jede Stunde die Langzeitstatistik und den Verlauf aus Home Assistant, vergleicht mit den eigenen Vortagen
(wetterbereinigt) und mit Durchschnittswerten ähnlicher Haushalte, und meldet Befunde mit Begründung und Tipp.
Alle 5 Minuten werden die aktuellen Zustände neu bewertet (z. B. Fenster offen, Raum zu kalt). Dazu kommt eine
geführte Heizkörper-Messung mit den vorhandenen Thermostaten.

Zu Befunden, Bereichen oder allgemein lassen sich Rückfragen an Claude stellen (``auftrag``); beantwortet werden sie
von der geplanten Claude-Aufgabe des peBs Assistenten (``offene_auftraege`` → ``daten_lesen`` → ``auftrag_speichern``).
"""

from __future__ import annotations

import hashlib
from http import HTTPStatus
from pathlib import Path
from typing import Any

import voluptuous as vol
from homeassistant.components import frontend
from homeassistant.components.http import KEY_HASS, HomeAssistantView, StaticPathConfig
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
    AUFTRAG_AKTIONEN,
    DIENST_ANALYSIEREN,
    DIENST_ANTWORT,
    DIENST_AUFTRAG,
    DIENST_AUFTRAG_SPEICHERN,
    DIENST_AUSBLENDEN,
    DIENST_DATEN_LESEN,
    DIENST_ERGEBNIS,
    DIENST_GERAET,
    DIENST_GERAET_AUSBLENDEN,
    DIENST_MESSUNG,
    DIENST_OFFENE_AUFTRAEGE,
    DIENST_RUECKFRAGEN,
    DIENST_VERLAUF,
    DOMAIN,
    KARTE_DATEI,
    KARTE_URL,
    MESSUNG_AKTIONEN,
    STATIC_URL,
    TYPENSCHILD_MAX_BYTES,
    TYPENSCHILD_URL,
)
from .koordinator import Hausanalyse

PLATFORMS = [Platform.SENSOR, Platform.BUTTON, Platform.NUMBER, Platform.IMAGE]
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
SCHEMA_GERAET = vol.Schema(
    {
        vol.Required("geraet"): cv.string,
        vol.Optional("hersteller_modell"): cv.string,
        vol.Optional("art"): cv.string,
        vol.Optional("baujahr"): vol.All(vol.Coerce(float), vol.Range(min=0, max=2100)),
        vol.Optional("klasse"): cv.string,
        vol.Optional("etikett_kwh"): vol.All(vol.Coerce(float), vol.Range(min=0, max=10000)),
        vol.Optional("notiz"): cv.string,
        vol.Optional("loeschen", default=False): cv.boolean,
    }
)
SCHEMA_GERAET_AUSBLENDEN = vol.Schema(
    {vol.Required("geraet"): cv.string, vol.Optional("einblenden", default=False): cv.boolean}
)
SCHEMA_VERLAUF = vol.Schema(
    {
        vol.Optional("tage", default=14): vol.All(vol.Coerce(float), vol.Range(min=0.1, max=400)),
        vol.Optional("bereich"): cv.string,
        vol.Optional("nur_beendet", default=False): cv.boolean,
    }
)
# Rückfragen an Claude: Karte (auftrag, rueckfragen) und Claude-Aufgabe (offene_auftraege, daten_lesen, auftrag_speichern)
SCHEMA_AUFTRAG = vol.Schema({
    vol.Optional("aktion", default="neu"): vol.In(AUFTRAG_AKTIONEN),
    vol.Optional("befund_id"): cv.string, vol.Optional("bereich"): cv.string, vol.Optional("text"): cv.string,
    vol.Optional("wann", default="sofort"): cv.string,
    vol.Optional("stunden"): vol.All(vol.Coerce(float), vol.Range(min=0, max=48)),
    vol.Optional("auftrag"): cv.string, vol.Optional("vorschlag"): vol.Coerce(int),
    vol.Optional("aufgabe_id"): cv.string, vol.Optional("aufgabe_titel"): cv.string,
})
SCHEMA_OFFENE_AUFTRAEGE = vol.Schema({
    vol.Optional("max"): vol.All(vol.Coerce(int), vol.Range(min=1, max=5)),
    vol.Optional("nur_anzahl", default=False): cv.boolean,
})
# Antworten der Claude-Aufgabe prüft die Integration selbst (verschachtelte Vorschläge, verständliche Fehler)
SCHEMA_AUFTRAG_SPEICHERN = vol.Schema({
    vol.Required("auftrag"): cv.string, vol.Optional("antwort"): vol.Any(None, str),
    vol.Optional("vorschlaege"): vol.Any(None, list), vol.Optional("quellen"): vol.Any(None, list),
}, extra=vol.REMOVE_EXTRA)
SCHEMA_DATEN_LESEN = vol.Schema({
    vol.Optional("entitaet"): cv.string, vol.Optional("feld"): cv.string, vol.Optional("aufloesung"): cv.string,
    vol.Optional("von"): cv.string, vol.Optional("bis"): cv.string,
    vol.Optional("max"): vol.All(vol.Coerce(int), vol.Range(min=1, max=1000)),
})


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

    async def _geraet(call: ServiceCall) -> ServiceResponse:
        daten = {k: v for k, v in call.data.items() if k not in ("geraet", "loeschen")}
        try:
            return await _analyse(hass).async_geraet_angaben(call.data["geraet"], daten, bool(call.data.get("loeschen")))
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err

    async def _geraet_ausblenden(call: ServiceCall) -> ServiceResponse:
        try:
            return await _analyse(hass).async_geraet_ausblenden(call.data["geraet"], bool(call.data.get("einblenden")))
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err

    async def _verlauf(call: ServiceCall) -> ServiceResponse:
        return _analyse(hass).verlauf(call.data.get("tage", 14), call.data.get("bereich"), bool(call.data.get("nur_beendet")))

    async def _auftrag(call: ServiceCall) -> ServiceResponse:
        return await _analyse(hass).rueckfragen.async_auftrag(dict(call.data))

    async def _rueckfragen(call: ServiceCall) -> ServiceResponse:
        return _analyse(hass).rueckfragen.anzeige()

    async def _offene_auftraege(call: ServiceCall) -> ServiceResponse:
        return await _analyse(hass).rueckfragen.async_offene(dict(call.data))

    async def _auftrag_speichern(call: ServiceCall) -> ServiceResponse:
        return _analyse(hass).rueckfragen.async_antwort_speichern(dict(call.data))

    async def _daten_lesen(call: ServiceCall) -> ServiceResponse:
        return _analyse(hass).rueckfragen.daten_lesen(dict(call.data))

    hass.services.async_register(DOMAIN, DIENST_ANALYSIEREN, _analysieren, supports_response=SupportsResponse.OPTIONAL)
    hass.services.async_register(DOMAIN, DIENST_MESSUNG, _messung, schema=SCHEMA_MESSUNG, supports_response=SupportsResponse.OPTIONAL)
    hass.services.async_register(DOMAIN, DIENST_AUSBLENDEN, _ausblenden, schema=SCHEMA_AUSBLENDEN)
    hass.services.async_register(DOMAIN, DIENST_ERGEBNIS, _ergebnis, supports_response=SupportsResponse.ONLY)
    hass.services.async_register(DOMAIN, DIENST_VERLAUF, _verlauf, schema=SCHEMA_VERLAUF, supports_response=SupportsResponse.ONLY)
    hass.services.async_register(DOMAIN, DIENST_ANTWORT, _beantworten, schema=SCHEMA_ANTWORT,
                                 supports_response=SupportsResponse.OPTIONAL)
    hass.services.async_register(DOMAIN, DIENST_GERAET, _geraet, schema=SCHEMA_GERAET, supports_response=SupportsResponse.OPTIONAL)
    hass.services.async_register(DOMAIN, DIENST_GERAET_AUSBLENDEN, _geraet_ausblenden, schema=SCHEMA_GERAET_AUSBLENDEN,
                                 supports_response=SupportsResponse.OPTIONAL)
    hass.services.async_register(DOMAIN, DIENST_AUFTRAG, _auftrag, schema=SCHEMA_AUFTRAG,
                                 supports_response=SupportsResponse.OPTIONAL)
    hass.services.async_register(DOMAIN, DIENST_RUECKFRAGEN, _rueckfragen, supports_response=SupportsResponse.ONLY)
    hass.services.async_register(DOMAIN, DIENST_OFFENE_AUFTRAEGE, _offene_auftraege, schema=SCHEMA_OFFENE_AUFTRAEGE,
                                 supports_response=SupportsResponse.ONLY)
    hass.services.async_register(DOMAIN, DIENST_AUFTRAG_SPEICHERN, _auftrag_speichern, schema=SCHEMA_AUFTRAG_SPEICHERN,
                                 supports_response=SupportsResponse.OPTIONAL)
    hass.services.async_register(DOMAIN, DIENST_DATEN_LESEN, _daten_lesen, schema=SCHEMA_DATEN_LESEN,
                                 supports_response=SupportsResponse.ONLY)
    hass.http.register_view(TypenschildAnsicht())
    return True


async def async_setup_entry(hass: HomeAssistant, entry: HausanalyseConfigEntry) -> bool:
    analyse = Hausanalyse(hass, entry)
    entry.runtime_data = analyse
    # gespeicherten Zustand vor den Plattformen laden: ausgeblendete Geräte bekommen dann gar kein Bild
    await analyse.async_laden()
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


class TypenschildAnsicht(HomeAssistantView):
    """Nimmt das Foto vom Typenschild entgegen (POST, Bild im Rumpf) – die Karte verkleinert es vorher."""

    url = TYPENSCHILD_URL
    name = "api:pebs_hausanalyse:typenschild"
    requires_auth = True

    async def post(self, request: Any, geraet: str) -> Any:
        hass: HomeAssistant = request.app[KEY_HASS]
        try:
            analyse = _analyse(hass)
        except ServiceValidationError as err:
            return self.json_message(str(err), HTTPStatus.SERVICE_UNAVAILABLE)
        if (request.content_length or 0) > TYPENSCHILD_MAX_BYTES:
            return self.json_message("Das Foto ist zu groß (höchstens 15 MB).", HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
        daten = await request.read()
        if len(daten) > TYPENSCHILD_MAX_BYTES:
            return self.json_message("Das Foto ist zu groß (höchstens 15 MB).", HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
        try:
            ergebnis = await analyse.async_typenschild_speichern(geraet, daten)
        except ValueError as err:
            return self.json_message(str(err), HTTPStatus.BAD_REQUEST)
        return self.json(ergebnis)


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
