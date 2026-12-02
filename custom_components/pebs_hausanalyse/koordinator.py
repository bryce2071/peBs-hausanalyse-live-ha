"""Ablauf in Home Assistant: Daten holen, analysieren, Messung steuern, speichern, Entitäten aktualisieren."""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import (
    async_call_later,
    async_track_time_change,
    async_track_time_interval,
)
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import datenquellen
from .analyse import messung, motor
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
        self.zustand: dict[str, Any] = {"messung": messung.neu(), "ausgeblendet": {}}
        self.ergebnis: dict[str, Any] = {}
        self.daten: dict[str, Any] = {}
        self.status: dict[str, Any] = {"zustand": "startet", "version": VERSION}
        self.letzte_meldung: str | None = None
        self._sperre = asyncio.Lock()
        self._abmelden: list[Any] = []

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
        if not isinstance(self.zustand.get("messung"), dict):
            self.zustand["messung"] = messung.neu()
        if self.zustand.get("messtemperatur"):
            self.opt["messtemperatur"] = self.zustand["messtemperatur"]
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

    async def _erster_lauf(self, _now: Any = None) -> None:
        await self.async_analysieren("Start", voll=True)

    async def _stuendlich(self, _now: Any = None) -> None:
        await self.async_analysieren("stündlich", voll=True)

    async def _live(self, _now: Any = None) -> None:
        if not self.daten:
            return
        await self.async_analysieren("live", voll=False)

    # ------------------------------------------------------------------ Analyse

    def _daten(self) -> Daten:
        c = self.daten
        ids = datenquellen.zustands_ids(self.opt, c.get("geschwister", {}))
        meta = {"spruenge": c.get("spruenge", {}), "ausgeblendet": dict(self.zustand.get("ausgeblendet") or {})}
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
            messung=self.zustand.get("messung") or messung.neu(),
            meta=meta,
        )

    async def async_analysieren(self, grund: str, voll: bool = True) -> dict[str, Any]:
        async with self._sperre:
            start = dt_util.utcnow()
            try:
                if voll or not self.daten:
                    self.daten = await datenquellen.alles_holen(self.hass, self.opt, self.zustand.get("messung"))
                D = self._daten()
                # Messung: stündlich Zwischenergebnis/Weiterschalten, alle 5 Minuten Solltemperaturen halten
                z = self.zustand.get("messung") or messung.neu()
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
                self.ergebnis = await self.hass.async_add_executor_job(motor.analysieren, D)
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

    def naechste_analyse(self) -> dt.datetime:
        jetzt = dt_util.now()
        naechste = jetzt.replace(minute=ANALYSE_MINUTE, second=0, microsecond=0)
        if naechste <= jetzt:
            naechste += dt.timedelta(hours=1)
        return naechste

    # ------------------------------------------------------------------ Messung

    async def async_messung(self, aktion: str) -> str:
        if not self.daten:
            self.daten = await datenquellen.alles_holen(self.hass, self.opt, self.zustand.get("messung"))
        D = self._daten()
        z = self.zustand.get("messung") or messung.neu()
        neu_z, aktionen, meldung = await self.hass.async_add_executor_job(messung.schritt, D, z, aktion)
        await self._aktionen(aktionen, neu_z)
        self.zustand["messung"] = neu_z
        self.letzte_meldung = meldung
        self._speichern()
        await self.async_analysieren(f"Messung {aktion}", voll=aktion in ("weiter", "starten"))
        return meldung

    async def async_messtemperatur(self, wert: float) -> None:
        self.opt["messtemperatur"] = wert
        z = self.zustand.get("messung") or messung.neu()
        if z.get("phase") in ("vorbereitung", "runde", "umbau"):
            z["messtemp"] = wert
        self.zustand["messtemperatur"] = wert
        self._speichern()
        await self.async_analysieren("Messtemperatur", voll=False)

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
        elif a["art"] == "schalter":
            dienst = "turn_on" if a["an"] else "turn_off"
            await self.hass.services.async_call(domain if domain in ("switch", "input_boolean") else "homeassistant", dienst,
                                                {"entity_id": eid}, blocking=True)
        elif a["art"] == "zahl":
            await self.hass.services.async_call(domain if domain in ("number", "input_number") else "number", "set_value",
                                                {"entity_id": eid, "value": a["wert"]}, blocking=True)
        _LOGGER.info("Messung: %s → %s", eid, a)

    # ------------------------------------------------------------------ Befunde ausblenden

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
