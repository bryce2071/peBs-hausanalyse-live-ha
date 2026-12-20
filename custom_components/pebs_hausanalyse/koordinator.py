"""Ablauf in Home Assistant: Daten holen, analysieren, Messung steuern, speichern, Entitäten aktualisieren."""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
from pathlib import Path
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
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

from . import datenquellen, verbund
from .analyse import messung, motor
from .analyse import verlauf as befund_verlauf
from .analyse.basis import Daten
from .analyse.energie import GERAETE_ARTEN, GERAETE_NAMEN, geraet_slug
from .auftraege import Rueckfragen
from .const import (
    ANALYSE_MINUTE,
    DATEI_ORDNER,
    DOMAIN,
    FELDER,
    GERAET,
    GERAETE_DATEN_FELDER,
    LIVE_MINUTEN,
    REPO,
    SIGNAL_GERAETE,
    SIGNAL_NEU,
    SIGNAL_TYPENSCHILD,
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
        # ausgeblendet: Befunde (bis wann) · geraete_aus: dauerhaft ausgeblendete weitere Geräte (Name, seit wann)
        self.zustand: dict[str, Any] = {"messung": messung.neu(), "ausgeblendet": {}, "antworten": {}, "geraete": {},
                                        "geraete_aus": {}}
        self._geladen = False
        self.ergebnis: dict[str, Any] = {}
        self._alle_befunde: list[dict[str, Any]] = []
        self.daten: dict[str, Any] = {}
        self.status: dict[str, Any] = {"zustand": "startet", "version": VERSION}
        self.letzte_meldung: str | None = None
        self._sperre = asyncio.Lock()
        self._abmelden: list[Any] = []
        self._fuehler_ids: frozenset[str] = frozenset()
        self._fuehler_ab: Any = None
        # Rückfragen an Claude (eigene Datei, beantwortet von der Claude-Aufgabe des peBs Assistenten)
        self.rueckfragen = Rueckfragen(self)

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

    async def async_laden(self) -> None:
        """Gespeicherten Zustand laden – vor den Plattformen, damit ausgeblendete Geräte gar nicht erst ein Bild bekommen."""
        if self._geladen:
            return
        self._geladen = True
        gespeichert = await self.speicher.async_load()
        if isinstance(gespeichert, dict):
            self.zustand.update(gespeichert)
        self.zustand["messung"] = messung.gueltig(self.zustand.get("messung"))
        self.befund_verlauf = befund_verlauf.gueltig(await self.verlauf_speicher.async_load())
        await self.rueckfragen.async_laden()

    async def async_start(self) -> None:
        await self.async_laden()
        # die Bilder der Typenschilder entstehen vor dem Start – jetzt ihren Stand übernehmen
        async_dispatcher_send(self.hass, SIGNAL_TYPENSCHILD, None)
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
        self.rueckfragen.async_start()

    @callback
    def async_stop(self) -> None:
        for abmelden in self._abmelden:
            abmelden()
        self._abmelden.clear()
        self.rueckfragen.async_stop()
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
        opt = self.wirksame_optionen()
        ids = datenquellen.zustands_ids(opt, c.get("geschwister", {}), c.get("fuehler"), c.get("lampen"))
        meta = {"spruenge": c.get("spruenge", {}), "ausgeblendet": dict(self.zustand.get("ausgeblendet") or {}),
                "antworten": dict(self.zustand.get("antworten") or {}), "geraete_daten": dict(self.zustand.get("geraete") or {}),
                "fuehler": list(c.get("fuehler") or []), "geraete_aus": self.ausgeblendete_geraete()}
        return Daten(
            jetzt=dt_util.now(),
            cfg=dict(opt),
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
                    self.daten = await datenquellen.alles_holen(self.hass, self.wirksame_optionen(), self.zustand.get("messung"))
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
        await self.rueckfragen.async_speichern()

    @property
    def alle_befunde(self) -> list[dict[str, Any]]:
        """Alle Befunde des letzten Laufs – auch ausgeblendete und die als geändert gemeldeten."""
        return self._alle_befunde or [b for bereich in (self.ergebnis.get("bereiche") or {}).values()
                                      for b in bereich.get("befunde") or []]

    async def async_einstellung(self, feld: str, wert: Any) -> None:
        """Eine Einstellung der Integration ändern (aus einem übernommenen Vorschlag von Claude). Der Wert ist schon
        geprüft und im gespeicherten Format; die Integration startet danach mit der neuen Einstellung neu."""
        if feld not in FELDER:
            raise ValueError(f"Unbekannte Einstellung „{feld}“.")
        optionen = {**dict(self.entry.options or {}), feld: wert}
        _LOGGER.info("Einstellung %s geändert (Vorschlag aus einer Rückfrage an Claude)", feld)
        self.hass.config_entries.async_update_entry(self.entry, options=optionen)

    def naechste_analyse(self) -> dt.datetime:
        jetzt = dt_util.now()
        naechste = jetzt.replace(minute=ANALYSE_MINUTE, second=0, microsecond=0)
        if naechste <= jetzt:
            naechste += dt.timedelta(hours=1)
        return naechste

    # ------------------------------------------------------------------ Messung

    async def async_messung(self, aktion: str) -> str:
        if not self.daten.get("stunden"):
            self.daten = await datenquellen.alles_holen(self.hass, self.wirksame_optionen(), self.zustand.get("messung"))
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

    # ------------------------------------------------------------------ Gerätedaten und Typenschild-Fotos

    def geraete_liste(self) -> list[tuple[str, str]]:
        """Geräte, zu denen sich Daten und ein Foto vom Typenschild eintragen lassen: (Schlüssel, Name) – ohne ausgeblendete."""
        opt = self.wirksame_optionen()
        liste = [(art, GERAETE_NAMEN[art]) for art in GERAETE_ARTEN if opt.get(art)]
        for eid in _als_liste(opt.get("weitere_geraete")):
            liste.append((eid, self._anzeigename(eid)))
        return liste

    # ------------------------------------------------------------------ Weitere Geräte dauerhaft ausblenden

    def wirksame_optionen(self) -> dict[str, Any]:
        """Die Optionen ohne die ausgeblendeten Geräte – nur damit wird geholt, ausgewertet und angezeigt."""
        aus = self.zustand.get("geraete_aus") or {}
        if not aus:
            return self.opt
        return {**self.opt, "weitere_geraete": [e for e in _als_liste(self.opt.get("weitere_geraete")) if e not in aus]}

    def ausgeblendete_geraete(self) -> list[dict[str, Any]]:
        """Ausgeblendete Geräte, die noch in den Optionen stehen – für die Liste in der Karte (zum Wieder-Einblenden)."""
        aus = self.zustand.get("geraete_aus") or {}
        liste = []
        for eid in _als_liste(self.opt.get("weitere_geraete")):
            if eid not in aus:
                continue
            v = aus.get(eid) or {}
            # gibt es die Entität nicht mehr, bleibt der Name vom Ausblenden
            bekannt = self.hass.states.get(eid) is not None or er.async_get(self.hass).async_get(eid) is not None
            name = self._anzeigename(eid) if bekannt or not v.get("name") else str(v["name"])
            liste.append({"key": eid, "name": name, "seit": v.get("seit")})
        return liste

    async def async_geraet_ausblenden(self, key: str, einblenden: bool = False) -> dict[str, Any]:
        """Ein weiteres Gerät für immer ausblenden – es wird nicht mehr geholt, ausgewertet und angezeigt, auch nicht,
        wenn die Erkennung es wieder vorschlägt – oder wieder einblenden. Gerätedaten und Foto bleiben gespeichert."""
        aus = dict(self.zustand.get("geraete_aus") or {})
        weitere = _als_liste(self.opt.get("weitere_geraete"))
        if einblenden:
            if key not in aus:
                raise ValueError(f"„{key}“ ist nicht ausgeblendet.")
            aus.pop(key)
        elif key in GERAETE_ARTEN:
            raise ValueError(f"{GERAETE_NAMEN[key]} lässt sich nicht ausblenden – welches Gerät das ist (oder keins), "
                             "stellst du in den Optionen der Integration ein.")
        elif key not in weitere:
            raise ValueError(f"„{key}“ ist kein weiteres Gerät der Hausanalyse – möglich sind: {', '.join(weitere) or 'keine'}.")
        elif key not in aus:
            aus[key] = {"name": self._anzeigename(key), "seit": dt_util.now().isoformat()}
        self.zustand["geraete_aus"] = aus
        self._speichern()
        async_dispatcher_send(self.hass, SIGNAL_GERAETE)
        # ein wieder eingeblendetes Gerät braucht seine Statistik – also alles neu holen
        await self.async_analysieren("Gerät eingeblendet" if einblenden else "Gerät ausgeblendet", voll=einblenden)
        return {"geraet": key, "ausgeblendet": not einblenden, "ausgeblendete": self.ausgeblendete_geraete()}

    def _anzeigename(self, eid: str) -> str:
        """Name einer Entität – auch direkt nach dem Start, wenn ihr Zustand noch fehlt (dann aus den Registries)."""
        s = self.hass.states.get(eid)
        if s and s.attributes.get("friendly_name"):
            return str(s.attributes["friendly_name"])
        eintrag = er.async_get(self.hass).async_get(eid)
        if eintrag:
            name = getattr(eintrag, "name", None) or getattr(eintrag, "original_name", None)
            if getattr(eintrag, "has_entity_name", False) and getattr(eintrag, "device_id", None):
                # Gerätename vorne wie in Home Assistant – außer er steht schon im eigenen Namen
                geraet = dr.async_get(self.hass).async_get(eintrag.device_id)
                gname = (geraet.name_by_user or geraet.name) if geraet else None
                if gname and not (name and str(name).startswith(str(gname))):
                    name = f"{gname} {name}" if name else gname
            if name:
                return str(name)
        return eid.split(".", 1)[-1].replace("_", " ")

    def typenschild_pfad(self, key: str) -> str:
        return self.hass.config.path(DATEI_ORDNER, f"typenschild_{geraet_slug(key)}.jpg")

    def _geraet_pruefen(self, key: str) -> None:
        if key not in dict(self.geraete_liste()):
            raise ValueError(f"Unbekanntes Gerät „{key}“ – möglich sind: {', '.join(k for k, _ in self.geraete_liste())}.")

    async def async_geraet_angaben(self, key: str, angaben: dict[str, Any], loeschen: bool = False) -> dict[str, Any]:
        """Daten vom Typenschild bzw. Energielabel eines Geräts speichern (nur die übergebenen Felder; leer = löschen)."""
        self._geraet_pruefen(key)
        alle = dict(self.zustand.get("geraete") or {})
        if loeschen:
            alle.pop(key, None)
            await self.hass.async_add_executor_job(_datei_loeschen, self.typenschild_pfad(key))
        else:
            g = dict(alle.get(key) or {})
            for feld in GERAETE_DATEN_FELDER:
                if feld not in angaben:
                    continue
                wert = angaben[feld]
                if feld in ("etikett_kwh", "baujahr"):
                    try:
                        zahl = float(str(wert).replace(",", ".")) if wert not in (None, "") else 0.0
                    except ValueError:
                        zahl = 0.0
                    if zahl > 0:
                        g[feld] = int(zahl) if feld == "baujahr" else round(zahl, 3)
                    else:
                        g.pop(feld, None)
                elif str(wert or "").strip():
                    g[feld] = str(wert).strip()[:500]
                else:
                    g.pop(feld, None)
            g["geaendert"] = dt_util.now().isoformat()
            alle[key] = g
        self.zustand["geraete"] = alle
        self._speichern()
        async_dispatcher_send(self.hass, SIGNAL_TYPENSCHILD, key)
        await self.async_analysieren("Gerätedaten", voll=False)
        return {"geraet": key, "angaben": alle.get(key)}

    async def async_typenschild_speichern(self, key: str, daten: bytes) -> dict[str, Any]:
        """Foto vom Typenschild speichern (JPEG, PNG oder WebP); es erscheint als Bild-Entität des Geräts."""
        self._geraet_pruefen(key)
        if daten[:3] == b"\xff\xd8\xff":
            typ = "image/jpeg"
        elif daten[:8] == b"\x89PNG\r\n\x1a\n":
            typ = "image/png"
        elif daten[:4] == b"RIFF" and daten[8:12] == b"WEBP":
            typ = "image/webp"
        else:
            raise ValueError("Das ist kein Foto (JPEG, PNG oder WebP).")
        await self.hass.async_add_executor_job(_datei_schreiben, self.typenschild_pfad(key), daten)
        alle = dict(self.zustand.get("geraete") or {})
        g = dict(alle.get(key) or {})
        g.update({"foto": dt_util.now().isoformat(), "foto_typ": typ})
        alle[key] = g
        self.zustand["geraete"] = alle
        self._speichern()
        async_dispatcher_send(self.hass, SIGNAL_TYPENSCHILD, key)
        await self.async_analysieren("Typenschild", voll=False)
        return {"geraet": key, "foto": g["foto"], "bytes": len(daten)}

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
        vorher = antworten.get(befund_id)
        titel = (self._befund(befund_id) or {}).get("titel") or (vorher or {}).get("titel") or ""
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
        self._verbund_melden(verbund.meldung(befund_id, antwort, vorher, titel))
        await self.async_analysieren(f"Antwort {antwort}", voll=False)
        return {"befund_id": befund_id, "antwort": antworten.get(befund_id)}

    def _verbund_melden(self, m: dict[str, Any] | None) -> None:
        """peBs-Verbund (ab 1.19.0): Antwort auf einen Befund an die Zentrale im peBs Assistenten – sie schließt
        Aufgaben und Claude-Fragen, die über „Weitergeben“ aus dem Befund entstanden sind."""
        if not m or not self.hass.services.has_service("pebs_assistent", "verbund_status"):
            return

        async def melden() -> None:
            try:
                async with asyncio.timeout(30):
                    await self.hass.services.async_call("pebs_assistent", "verbund_status",
                                                        {"herkunft": DOMAIN, **m}, blocking=True)
            except Exception as err:  # noqa: BLE001 – ohne Zentrale bleibt alles hier, wie es ist
                _LOGGER.debug("Hausanalyse: Meldung an den peBs-Verbund fehlgeschlagen: %s", err)

        self.hass.async_create_task(melden())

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


def _als_liste(wert: Any) -> list[str]:
    """Eine Option mit einer oder mehreren Entitäten als Liste."""
    if not wert:
        return []
    return [wert] if isinstance(wert, str) else [str(e) for e in wert if e]


def _datei_schreiben(pfad: str, daten: bytes) -> None:
    ziel = Path(pfad)
    ziel.parent.mkdir(parents=True, exist_ok=True)
    zwischen = ziel.with_suffix(".tmp")
    zwischen.write_bytes(daten)
    zwischen.replace(ziel)


def _datei_loeschen(pfad: str) -> None:
    Path(pfad).unlink(missing_ok=True)
