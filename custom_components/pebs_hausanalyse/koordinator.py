"""Ablauf in Home Assistant: Daten holen, analysieren, Messung steuern, speichern, Entitäten aktualisieren."""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_change,
    async_track_time_interval,
)
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import datenquellen
from .analyse import messung, motor
from .analyse import verlauf as befund_verlauf
from .analyse.basis import Daten
from .const import (
    ANALYSE_MINUTE,
    DOMAIN,
    GERAET,
    LIVE_MINUTEN,
    REPO,
    SIGNAL_NEU,
    SPEICHER_VERSION,
    STANDARD,
    START_VERZOEGERUNG_S,
    VERSION,
)

_LOGGER = logging.getLogger(__name__)


class Hausanalyse:
    """Hält Zustand und Ergebnis der Integration und führt die Läufe aus."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.opt: dict[str, Any] = {**STANDARD, **(entry.data or {}), **(entry.options or {})}
        self.speicher: Store[dict[str, Any]] = Store(hass, SPEICHER_VERSION, f"{DOMAIN}.{entry.entry_id}")
        # Verlauf der Befunde mit allen Texten – eigene Datei, weil er mit der Zeit groß wird
        self.verlauf_speicher: Store[dict[str, Any]] = Store(hass, SPEICHER_VERSION, f"{DOMAIN}.{entry.entry_id}.verlauf")
        self.befund_verlauf: dict[str, Any] = befund_verlauf.neu()
        self.zustand: dict[str, Any] = {"messung": messung.neu(), "ausgeblendet": {}, "antworten": {}}
        self.ergebnis: dict[str, Any] = {}
        self._alle_befunde: list[dict[str, Any]] = []
        self.daten: dict[str, Any] = {}
        self.status: dict[str, Any] = {"zustand": "startet", "version": VERSION}
        self.letzte_meldung: str | None = None
        self._sperre = asyncio.Lock()
        self._abmelden: list[Any] = []
        self._fuehler_ids: frozenset[str] = frozenset()
        self._fuehler_ab: Any = None

    # ------------------------------------------------------------------ Start und Stopp

    def geraet_info(self) -> DeviceInfo:
        return DeviceInfo(
            identifiers={(DOMAIN, "hausanalyse")},
            name=GERAET,
            manufacturer="peBs",
            model="Analyse von Wärmepumpe, Heizung, PV, Wallbox und Geräten",
            sw_version=VERSION,
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=REPO,
        )

    async def async_start(self) -> None:
        gespeichert = await self.speicher.async_load()
        if isinstance(gespeichert, dict):
            self.zustand.update(gespeichert)
        self.zustand["messung"] = messung.gueltig(self.zustand.get("messung"))
        self.befund_verlauf = befund_verlauf.gueltig(await self.verlauf_speicher.async_load())
        if self.zustand.get("test_temperatur"):
            self.opt["test_temperatur"] = self.zustand["test_temperatur"]
        self.daten.setdefault("fuehler", datenquellen.fuehler_suchen(self.hass, self.opt))
        ereignis = getattr(er, "EVENT_ENTITY_REGISTRY_UPDATED", None)
        if ereignis:
            self._abmelden.append(self.hass.bus.async_listen(ereignis, self._registry_geaendert))
        self._fuehler_abo()
        self._abmelden.append(
            async_track_time_change(self.hass, self._stuendlich, minute=ANALYSE_MINUTE, second=0)
        )
        self._abmelden.append(
            async_track_time_interval(self.hass, self._live, dt.timedelta(minutes=LIVE_MINUTEN), name=f"{DOMAIN} live")
        )
        self._abmelden.append(async_call_later(self.hass, START_VERZOEGERUNG_S, self._erster_lauf))

    @callback
    def async_stop(self) -> None:
        for abmelden in self._abmelden:
            abmelden()
        self._abmelden.clear()
        if self._fuehler_ab:
            self._fuehler_ab()
            self._fuehler_ab = None

    # ------------------------------------------------------------------ Anlegefühler beim Zuordnen live beobachten

    @callback
    def _fuehler_abo(self) -> None:
        """Beim Zuordnen auf alle Anlegefühler hören – der angewärmte wird sofort erkannt."""
        z = self.zustand.get("messung") or {}
        soll = frozenset(self.daten.get("fuehler") or []) if z.get("phase") == "zuordnung" else frozenset()
        if soll == self._fuehler_ids:
            return
        if self._fuehler_ab:
            self._fuehler_ab()
            self._fuehler_ab = None
        self._fuehler_ids = soll
        if soll:
            self._fuehler_ab = async_track_state_change_event(self.hass, list(soll), self._fuehler_geaendert)

    @callback
    def _fuehler_geaendert(self, event: Event) -> None:
        neu = event.data.get("new_state")
        if neu is None:
            return
        try:
            wert = float(neu.state)
        except (TypeError, ValueError):
            return
        z, meldung = messung.fuehler_wert(self.zustand.get("messung") or messung.neu(), neu.entity_id, wert, dt_util.now().isoformat())
        self.zustand["messung"] = z
        if meldung:
            self.letzte_meldung = meldung
            self._speichern()
            self._fuehler_abo()
            self.hass.async_create_task(self.async_analysieren("Fühler erkannt", voll=False))

    @callback
    def _registry_geaendert(self, event: Event) -> None:
        """Neu gekoppelte Fühler sofort mitnehmen (sonst erst beim nächsten Lauf)."""
        if event.data.get("action") not in ("create", "update"):
            return
        fuehler = datenquellen.fuehler_suchen(self.hass, self.opt)
        if fuehler != self.daten.get("fuehler"):
            self.daten["fuehler"] = fuehler
            self._fuehler_abo()
            if self.daten.get("stunden"):
                # Karte gleich aktualisieren („Gefunden: n“, Plan an die Zahl der Fühler anpassen)
                self.hass.async_create_task(self.async_analysieren("Fühler gekoppelt", voll=False))

    async def _erster_lauf(self, _now: Any = None) -> None:
        await self.async_analysieren("Start", voll=True)

    async def _stuendlich(self, _now: Any = None) -> None:
        await self.async_analysieren("stündlich", voll=True)

    async def _live(self, _now: Any = None) -> None:
        if not self.daten.get("stunden"):
            return
        self.daten["fuehler"] = datenquellen.fuehler_suchen(self.hass, self.opt)
        self._fuehler_abo()
        await self.async_analysieren("live", voll=False)

    # ------------------------------------------------------------------ Analyse

    def _daten(self) -> Daten:
        c = self.daten
        ids = datenquellen.zustands_ids(self.opt, c.get("geschwister", {}), c.get("fuehler"), c.get("lampen"))
        meta = {"spruenge": c.get("spruenge", {}), "ausgeblendet": dict(self.zustand.get("ausgeblendet") or {}),
                "antworten": dict(self.zustand.get("antworten") or {}), "fuehler": list(c.get("fuehler") or [])}
        return Daten(
            jetzt=dt_util.now(),
            cfg=dict(self.opt),
            zustaende=datenquellen.zustaende(self.hass, ids),
            stunden=c.get("stunden", {}),
            tage=c.get("tage", {}),
            fuenf=c.get("fuenf", {}),
            verlauf=c.get("verlauf", {}),
            vorhersage=c.get("vorhersage", []),
            bereiche=c.get("bereiche", {}),
            etagen=c.get("etagen", {}),
            geschwister=c.get("geschwister", {}),
            lampen=c.get("lampen", {}),
            messung=self.zustand.get("messung") or messung.neu(),
            meta=meta,
        )

    async def async_analysieren(self, grund: str, voll: bool = True) -> dict[str, Any]:
        async with self._sperre:
            start = dt_util.utcnow()
            try:
                if voll or not self.daten.get("stunden"):
                    self.daten = await datenquellen.alles_holen(self.hass, self.opt, self.zustand.get("messung"))
                    self._fuehler_abo()
                D = self._daten()
                # Messung: stündlich Zwischenergebnis/Weiterschalten, alle 5 Minuten Solltemperaturen halten
                z = self.zustand.get("messung") or messung.neu()
                z, meldung_plan = messung.anpassen(D, z)
                if meldung_plan:
                    self.zustand["messung"] = z
                    self.letzte_meldung = meldung_plan
                    self._speichern()
                    self._fuehler_abo()
                if voll:
                    neu_z, aktionen, meldung = await self.hass.async_add_executor_job(messung.auto, D, z)
                    if aktionen or neu_z is not z:
                        await self._aktionen(aktionen, neu_z)
                    self.zustand["messung"] = neu_z
                    if meldung:
                        self.letzte_meldung = meldung
                    self._speichern()
                else:
                    await self._aktionen(messung.durchsetzen(D, z), z)
                D.messung = self.zustand["messung"]
                ergebnis = await self.hass.async_add_executor_job(motor.analysieren, D)
                self._alle_befunde = ergebnis.pop("_alle", None) or []
                erledigt = ergebnis.pop("_antworten_erledigt", None) or []
                self.ergebnis = ergebnis
                if erledigt:
                    antworten = dict(self.zustand.get("antworten") or {})
                    for bid in erledigt:
                        antworten.pop(bid, None)
                    self.zustand["antworten"] = antworten
                    self._speichern()
                self._verlauf_fortschreiben(voll)
                dauer = (dt_util.utcnow() - start).total_seconds()
                if voll:
                    self.status = {
                        "zustand": "ok",
                        "version": VERSION,
                        "letzte_analyse": dt_util.now().isoformat(),
                        "dauer_s": round(dauer, 1),
                        "grund": grund,
                        "statistiken": len(self.daten.get("stunden", {})),
                        "verlaeufe": len(self.daten.get("verlauf", {})),
                    }
                else:
                    self.status["letzte_aktualisierung"] = dt_util.now().isoformat()
            except Exception as err:  # noqa: BLE001
                _LOGGER.exception("Hausanalyse (%s) fehlgeschlagen", grund)
                self.status = {**self.status, "zustand": "fehler", "fehler": f"{type(err).__name__}: {err}"}
            async_dispatcher_send(self.hass, SIGNAL_NEU)
            return self.ergebnis

    # ------------------------------------------------------------------ Verlauf der Befunde

    def _verlauf_fortschreiben(self, voll: bool) -> None:
        """Alle Befunde dieses Laufs in den Verlauf (auch ausgeblendete); gespeichert wird bei neuen/beendeten Einträgen
        und stündlich."""
        befunde = self._alle_befunde or [b for bereich in (self.ergebnis.get("bereiche") or {}).values()
                                         for b in bereich.get("befunde") or []]
        if befund_verlauf.fortschreiben(self.befund_verlauf, befunde, dt_util.now()) or voll:
            self.verlauf_speicher.async_delay_save(lambda: self.befund_verlauf, 30)

    def verlauf(self, tage: float = 14, bereich: str | None = None, nur_beendet: bool = False) -> dict[str, Any]:
        """Gespeicherte Befunde der letzten Tage (für den Dienst und die Karte)."""
        eintraege = befund_verlauf.abfragen(self.befund_verlauf, dt_util.now(), tage, bereich or None, nur_beendet)
        alle = self.befund_verlauf.get("eintraege") or []
        return {"eintraege": eintraege, "anzahl": len(eintraege), "gespeichert": len(alle),
                "aeltester": min((e["seit"] for e in alle), default=None, key=lambda s: dt_util.parse_datetime(s) or dt_util.now())}

    async def async_speichern(self) -> None:
        """Beim Entladen sofort speichern (sonst gingen die letzten Sekunden verloren)."""
        await self.verlauf_speicher.async_save(self.befund_verlauf)
        await self.speicher.async_save(dict(self.zustand))

    def naechste_analyse(self) -> dt.datetime:
        jetzt = dt_util.now()
        naechste = jetzt.replace(minute=ANALYSE_MINUTE, second=0, microsecond=0)
        if naechste <= jetzt:
            naechste += dt.timedelta(hours=1)
        return naechste

    # ------------------------------------------------------------------ Messung

    async def async_messung(self, aktion: str) -> str:
        if not self.daten.get("stunden"):
            self.daten = await datenquellen.alles_holen(self.hass, self.opt, self.zustand.get("messung"))
        self.daten["fuehler"] = datenquellen.fuehler_suchen(self.hass, self.opt)
        D = self._daten()
        z = self.zustand.get("messung") or messung.neu()
        neu_z, aktionen, meldung = await self.hass.async_add_executor_job(messung.schritt, D, z, aktion)
        await self._aktionen(aktionen, neu_z)
        self.zustand["messung"] = neu_z
        self.letzte_meldung = meldung
        self._speichern()
        self._fuehler_abo()
        await self.async_analysieren(f"Messung {aktion}", voll=False)
        return meldung

    async def async_messtemperatur(self, wert: float) -> None:
        """Mess-Solltemperatur: darauf stehen die Thermostate der gemessenen Heizkörper (Ventile offen)."""
        self.opt["test_temperatur"] = wert
        z = self.zustand.get("messung") or messung.neu()
        if z.get("phase") in messung.LAUFEND:
            z["testtemp"] = wert
        self.zustand["test_temperatur"] = wert
        self._speichern()
        await self.async_analysieren("Mess-Solltemperatur", voll=False)

    async def _aktionen(self, aktionen: list[dict[str, Any]], z: dict[str, Any]) -> None:
        for a in aktionen:
            if a["art"] == "wiederherstellen":
                await self._aktionen(messung.wiederherstellen_aktionen(z), z)
                continue
            try:
                await self._aktion(a)
            except (HomeAssistantError, ValueError) as err:
                _LOGGER.warning("Messung: %s fehlgeschlagen: %s", a, err)

    async def _aktion(self, a: dict[str, Any]) -> None:
        eid = a["entity_id"]
        if self.hass.states.get(eid) is None:
            return
        domain = eid.split(".", 1)[0]
        if a["art"] == "solltemp":
            await self.hass.services.async_call("climate", "set_temperature", {"entity_id": eid, "temperature": a["wert"]}, blocking=True)
        elif a["art"] == "aus":
            await self.hass.services.async_call("climate", "set_hvac_mode", {"entity_id": eid, "hvac_mode": "off"}, blocking=True)
        elif a["art"] == "schalter":
            dienst = "turn_on" if a["an"] else "turn_off"
            await self.hass.services.async_call(domain if domain in ("switch", "input_boolean") else "homeassistant", dienst,
                                                {"entity_id": eid}, blocking=True)
        elif a["art"] == "zahl":
            await self.hass.services.async_call(domain if domain in ("number", "input_number") else "number", "set_value",
                                                {"entity_id": eid, "value": a["wert"]}, blocking=True)
        _LOGGER.info("Messung: %s → %s", eid, a)

    # ------------------------------------------------------------------ Befunde beantworten und ausblenden

    def _befund(self, befund_id: str) -> dict[str, Any] | None:
        for b in self._alle_befunde:
            if b.get("id") == befund_id:
                return b
        for bereich in (self.ergebnis.get("bereiche") or {}).values():
            for b in bereich.get("befunde") or []:
                if b.get("id") == befund_id:
                    return b
        return None

    async def async_beantworten(self, befund_id: str, antwort: str, notiz: str | None = None) -> dict[str, Any]:
        """Antwort auf einen Befund: gewollt, geaendert, notiz (nur Text) oder zuruecksetzen."""
        antworten = dict(self.zustand.get("antworten") or {})
        if antwort == "zuruecksetzen":
            antworten.pop(befund_id, None)
        else:
            befund = self._befund(befund_id) or {}
            alt = antworten.get(befund_id) or {}
            jetzt = dt_util.now()
            antworten[befund_id] = {
                "art": antwort if antwort != "notiz" else (alt.get("art") or "notiz"),
                "notiz": str(notiz or "").strip()[:1000],
                "zeit": jetzt.isoformat(),
                "tag": jetzt.date().isoformat(),
                "titel": befund.get("titel") or alt.get("titel") or "",
                "text": befund.get("text") or alt.get("text") or "",
            }
        self.zustand["antworten"] = antworten
        self._speichern()
        await self.async_analysieren(f"Antwort {antwort}", voll=False)
        return {"befund_id": befund_id, "antwort": antworten.get(befund_id)}

    async def async_ausblenden(self, befund_id: str, tage: float) -> None:
        aus = dict(self.zustand.get("ausgeblendet") or {})
        if tage <= 0:
            aus.pop(befund_id, None)
        else:
            aus[befund_id] = (dt_util.now() + dt.timedelta(days=tage)).isoformat()
        jetzt = dt_util.now()
        self.zustand["ausgeblendet"] = {k: v for k, v in aus.items() if (dt_util.parse_datetime(v) or jetzt) > jetzt}
        self._speichern()
        await self.async_analysieren("ausblenden", voll=False)

    @callback
    def _speichern(self) -> None:
        self.speicher.async_delay_save(lambda: dict(self.zustand), 10)
