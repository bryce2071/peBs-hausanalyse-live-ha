"""Rückfragen an Claude in Home Assistant: Speicher, Dienste, Zeitpunkte und Sofort-Start über den peBs Assistenten.

Ablauf
1. Karte → Dienst ``auftrag``: Frage oder Auftrag zu einem Befund, einem Bereich (auch zur Heizkörper-Messung) oder
   allgemein – sofort, in 1–48 Stunden, heute Mittag/Abend, morgen früh oder mit dem nächsten geplanten Lauf.
2. Beantwortet wird sie von der geplanten Claude-Aufgabe des peBs Assistenten (dieselbe, die dort die Dokumente
   auswertet): ``offene_auftraege`` → bei Bedarf ``daten_lesen`` (Zähler, Messwerte, Zustände der Hausanalyse) →
   ``auftrag_speichern``.
3. Sofort: Nach einer kurzen Sammelpause bittet Home Assistant den Assistenten, die Aufgabe zu starten
   (``pebs_assistent.claude_starten`` – dort Token, Sammelpause, Stundengrenze und Start nach einem laufenden Lauf;
   vor dem Start fragt er mit ``offene_auftraege``/``nur_anzahl`` nach, ob noch etwas offen ist). Ohne Token kommt die
   Rückfrage beim nächsten geplanten Lauf dran.
4. Die Antwort steht in der Karte beim Befund bzw. Bereich und oben unter „Rückfragen an Claude“; Vorschläge (Befund
   beantworten oder ausblenden, Gerätedaten, Einstellung) übernimmt man mit einem Tipp – Claude selbst ändert nichts.
   Die Antwort lässt sich kopieren, teilen oder als Aufgabe in peBs Familienaufgaben anlegen (Sprunglink).
"""

from __future__ import annotations

import datetime as dt
import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import (
    async_call_later,
    async_track_point_in_time,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import rueckfragen
from .analyse import verlauf as befund_verlauf
from .analyse.motor import NAMEN
from .const import (
    ABSCHNITTE,
    ASSISTENT_DOMAIN,
    ASSISTENT_SENSOR,
    ASSISTENT_STARTEN,
    ASSISTENT_STATUS,
    AUFTRAEGE_AUFHEBEN_TAGE,
    AUFTRAG_LAEUFT_S,
    AUFTRAG_STUNDEN,
    AUFTRAG_UHRZEITEN,
    DATEN_MAX_ZEILEN,
    DOMAIN,
    MAX_AUFTRAEGE,
    MAX_AUFTRAEGE_JE_ABRUF,
    MAX_AUFTRAEGE_JE_BEZUG,
    MAX_AUFTRAG_VERSUCHE,
    MAX_SOFORT_JE_AUFTRAG,
    RUECKFRAGEN_TAKT_S,
    SIGNAL_RUECKFRAGEN,
    SOFORT_FEHLER_PAUSE_S,
    SOFORT_LAEUFT_S,
    SOFORT_MAX_STUNDE,
    SOFORT_NACH_LAUF_S,
    SOFORT_PAUSE_S,
    SOFORT_VORRANG_S,
    SPEICHER_VERSION,
)
from .rueckfragen import iso, text, zeit

if TYPE_CHECKING:
    from .koordinator import Hausanalyse

_LOGGER = logging.getLogger(__name__)
START_PRUEFEN_S = 60  # nach dem Start von Home Assistant einmal nachsehen, ob etwas offen ist
# Einheiten der Langzeitstatistik, so wie die Hausanalyse sie holt (datenquellen.EINHEITEN)
STATISTIK_EINHEIT = {"energy": "kWh", "temperature": "°C", "power": "W", "volume_flow_rate": "L/min"}
AUFLOESUNG_ALIAS = {"stunden": "stunde", "h": "stunde", "hour": "stunde", "tage": "tag", "day": "tag",
                    "5": "5min", "5minuten": "5min", "5-minuten": "5min", "fuenf": "5min", "minuten": "5min",
                    "zustand": "verlauf", "zustaende": "verlauf"}
BEZUG_ORT = {"befund": "beim Befund", "bereich": "am Ende des Bereichs"}


def _wahr(wert: Any) -> bool:
    return wert is True or str(wert).strip().lower() in ("1", "true", "ja", "yes", "on")


def feld_namen_laden() -> dict[str, str]:
    """Namen der Einstellungsfelder aus den Übersetzungen (eine Quelle für Optionen und Vorschläge)."""
    try:
        daten = json.loads((Path(__file__).parent / "translations" / "de.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    namen: dict[str, str] = {}
    for schritt in ((daten.get("options") or {}).get("step") or {}).values():
        namen.update({k: str(v) for k, v in (schritt.get("data") or {}).items()})
    return namen


class Rueckfragen:
    """Rückfragen an Claude: gespeichert in einer eigenen Datei (``<domain>.<eintrag>.rueckfragen``)."""

    def __init__(self, a: Hausanalyse) -> None:
        self.a = a
        self.hass: HomeAssistant = a.hass
        self.speicher: Store[dict[str, Any]] = Store(self.hass, SPEICHER_VERSION,
                                                     f"{DOMAIN}.{a.entry.entry_id}.rueckfragen")
        self.daten: dict[str, Any] = {"auftraege": [], "sofort": {}}
        self.stand: str | None = None
        self.feld_namen: dict[str, str] = {}
        self._abmelden: list[Callable[[], None]] = []
        self._pause: Callable[[], None] | None = None
        self._termin: Callable[[], None] | None = None
        self._termin_zeit: dt.datetime | None = None
        self._pruefen_laeuft = False
        self._stopp = False

    @property
    def liste(self) -> list[dict[str, Any]]:
        return self.daten["auftraege"]

    @property
    def sofort(self) -> dict[str, Any]:
        return self.daten["sofort"]

    # ------------------------------------------------------------ Lebenszyklus

    async def async_laden(self) -> None:
        gespeichert = await self.speicher.async_load()
        if isinstance(gespeichert, dict):
            self.daten["auftraege"] = [x for x in gespeichert.get("auftraege") or []
                                       if isinstance(x, dict) and x.get("id")]
            self.daten["sofort"] = dict(gespeichert.get("sofort") or {})
        self.stand = iso(dt_util.now())  # offene Karten laden nach einem Neustart einmal neu
        self.feld_namen = await self.hass.async_add_executor_job(feld_namen_laden)

    async def async_speichern(self) -> None:
        await self.speicher.async_save(self._speicherdaten())

    def _speicherdaten(self) -> dict[str, Any]:
        return {"auftraege": self.liste, "sofort": self.sofort}

    @callback
    def async_start(self) -> None:
        self._stopp = False
        self._abmelden.append(async_track_time_interval(self.hass, self._takt,
                                                        dt.timedelta(seconds=RUECKFRAGEN_TAKT_S)))
        self._abmelden.append(async_track_state_change_event(self.hass, [ASSISTENT_SENSOR], self._assistent_neu))
        self._abmelden.append(async_call_later(self.hass, START_PRUEFEN_S, self._takt))
        self._termin_planen()

    @callback
    def async_stop(self) -> None:
        self._stopp = True
        for abmelden in self._abmelden:
            abmelden()
        self._abmelden.clear()
        if self._pause is not None:
            self._pause()
            self._pause = None
        if self._termin is not None:
            self._termin()
            self._termin = None
        self._termin_zeit = None

    @callback
    def _geaendert(self, *, stand: bool = True) -> None:
        """Speichern (verzögert) und den Status-Sensor neu schreiben; ``stand`` lässt die Karte die Rückfragen neu
        laden."""
        if stand:
            self.stand = iso(dt_util.now())
        self.speicher.async_delay_save(self._speicherdaten, 2)
        async_dispatcher_send(self.hass, SIGNAL_RUECKFRAGEN)

    def _aufraeumen(self, jetzt: dt.datetime) -> bool:
        vorher = len(self.liste)
        self.daten["auftraege"] = rueckfragen.aufraeumen(self.liste, jetzt, je_bezug=MAX_AUFTRAEGE_JE_BEZUG,
                                                         gesamt=MAX_AUFTRAEGE, tage=AUFTRAEGE_AUFHEBEN_TAGE)
        return len(self.liste) != vorher

    async def _takt(self, _jetzt: Any = None) -> None:
        """Alle 5 Minuten: liegengebliebene Rückfragen freigeben, erreichte Zeitpunkte, aufräumen, ggf. starten."""
        if self._stopp:
            return
        jetzt = dt_util.now()
        geaendert = rueckfragen.abgelaufene_freigeben(self.liste, jetzt, AUFTRAG_LAEUFT_S, MAX_AUFTRAG_VERSUCHE)
        geaendert = rueckfragen.termine_erreicht(self.liste, jetzt) or geaendert
        geaendert = self._aufraeumen(jetzt) or geaendert
        if geaendert:
            self._geaendert()
        self._termin_planen()
        await self._sofort_pruefen()

    @callback
    def _assistent_neu(self, event: Event) -> None:
        """Der peBs Assistent hat einen Lauf gemeldet oder den Sofort-Start ein-/ausgeschaltet: offene Rückfragen
        (z. B. während des Laufs gestellt) kurz danach starten."""
        alt, neu = event.data.get("old_state"), event.data.get("new_state")

        def wert(zustand: Any, schluessel: str) -> Any:
            return zustand.attributes.get(schluessel) if zustand is not None else None

        if any(wert(alt, k) != wert(neu, k) for k in ("letzte_auswertung", "sofort_start")):
            self._pause_planen(SOFORT_NACH_LAUF_S)

    @callback
    def _pause_planen(self, sekunden: float) -> None:
        if self._stopp or self._pause is not None:
            return
        self._pause = async_call_later(self.hass, sekunden, self._pause_ende)

    async def _pause_ende(self, _jetzt: Any = None) -> None:
        self._pause = None
        await self._sofort_pruefen()

    @callback
    def _termin_planen(self) -> None:
        """Zum Zeitpunkt der nächsten geplanten Rückfrage (z. B. „heute Abend“) genau dann prüfen."""
        if self._stopp:
            return
        t = rueckfragen.naechster_termin(self.liste, dt_util.now())
        if t == self._termin_zeit and (t is None or self._termin is not None):
            return
        if self._termin is not None:
            self._termin()
            self._termin = None
        self._termin_zeit = t
        if t is not None:
            self._termin = async_track_point_in_time(self.hass, self._termin_erreicht, t)

    async def _termin_erreicht(self, _jetzt: Any = None) -> None:
        self._termin = None
        self._termin_zeit = None
        if rueckfragen.termine_erreicht(self.liste, dt_util.now()):
            self._geaendert()
        self._termin_planen()
        self._pause_planen(5)

    # ------------------------------------------------------------ peBs Assistent

    def _plan(self) -> list[str]:
        """Uhrzeiten der geplanten Läufe aus den Einstellungen des peBs Assistenten."""
        for eintrag in self.hass.config_entries.async_entries(ASSISTENT_DOMAIN):
            plan = rueckfragen.plan_liste((eintrag.options or {}).get("plan"))
            if plan:
                return plan
        return []

    def assistent(self) -> dict[str, Any]:
        """Stand des peBs Assistenten: da, Sofort-Start möglich, nächster geplanter Lauf, letzte Meldung."""
        jetzt = dt_util.now()
        da = self.hass.services.has_service(ASSISTENT_DOMAIN, ASSISTENT_STARTEN)
        zustand = self.hass.states.get(ASSISTENT_SENSOR)
        attr = dict(zustand.attributes) if zustand is not None else {}
        plan = self._plan()
        lauf = rueckfragen.naechster_lauf(plan, jetzt) if plan else None
        if lauf is None:
            t = zeit(attr.get("naechster_lauf"), jetzt.tzinfo)
            lauf = t if t is not None and t > jetzt else None
        try:
            wartet = int(attr.get("wartet_auf_auswertung") or 0)
        except (TypeError, ValueError):
            wartet = 0
        return {
            "da": da, "aktiv": da and attr.get("sofort_start") is True, "fehler": text(attr.get("sofort_fehler"), 300),
            "letzte_auswertung": str(attr.get("letzte_auswertung") or ""), "wartet": wartet,
            "naechster_lauf": iso(lauf) if lauf else "", "plan": plan,
        }

    async def _sofort_pruefen(self) -> None:
        if self._stopp or self._pruefen_laeuft:
            return
        self._pruefen_laeuft = True
        try:
            await self._sofort_pruefen_jetzt()
        finally:
            self._pruefen_laeuft = False

    async def _sofort_pruefen_jetzt(self) -> None:
        jetzt = dt_util.now()
        if rueckfragen.termine_erreicht(self.liste, jetzt):
            self._geaendert()
        kandidaten = rueckfragen.sofort_kandidaten(self.liste, jetzt, MAX_SOFORT_JE_AUFTRAG)
        if not kandidaten:
            return
        st = self.assistent()
        if not st["da"]:
            return  # ohne peBs Assistent (oder zu alt): die Rückfragen warten auf den nächsten geplanten Lauf
        tz = jetzt.tzinfo
        gefeuert = zeit(self.sofort.get("gefeuert"), tz)
        if self.hass.services.has_service(ASSISTENT_DOMAIN, ASSISTENT_STATUS):
            stand = await self._assistent_status()
            if stand.get("ok"):
                if DOMAIN in (stand.get("wartet") or {}):
                    return  # die Bitte wartet schon beim Assistenten (Sammelpause oder bis der laufende Lauf fertig ist)
                letzter = zeit(stand.get("letzter_start"), tz)
                if stand.get("laeuft") and gefeuert is not None and letzter is not None and letzter >= gefeuert:
                    return  # der Lauf für diese Rückfragen ist unterwegs – nach seiner Meldung wird neu geprüft
                st["aktiv"] = bool(stand.get("aktiv"))
        # Sammelpause, Start nach einem laufenden Lauf und Vorrang neuer Dokumente regelt der Assistent selbst
        feuern, grund = rueckfragen.sofort_entscheiden(
            jetzt=jetzt, faellig_seit=[rueckfragen.faellig_seit(a, jetzt) for a in kandidaten], aktiv=st["aktiv"],
            gefeuert=None, gemeldet=None, wartet=0, fehler_stand=zeit(self.sofort.get("fehler_stand"), tz),
            starts=self.sofort.get("starts") or [], laeuft_s=SOFORT_LAEUFT_S, max_stunde=SOFORT_MAX_STUNDE,
            fehler_pause_s=SOFORT_FEHLER_PAUSE_S, vorrang_s=SOFORT_VORRANG_S)
        if not feuern:
            if grund == "grenze":
                self.sofort.update(fehler=f"Schon {SOFORT_MAX_STUNDE} Sofort-Starts in der letzten Stunde – die "
                                          "Rückfragen kommen beim nächsten Lauf dran.", fehler_stand=iso(jetzt))
                self._geaendert()
            return
        antwort = await self._starten([a["id"] for a in kandidaten])
        starts = rueckfragen.starts_stunde(self.sofort.get("starts"), jetzt)
        if antwort.get("ok") and antwort.get("start") == "aus":
            return  # kein Token im Assistenten – die Rückfragen kommen beim nächsten geplanten Lauf dran
        if antwort.get("ok"):
            starts.append(iso(jetzt))
            self.sofort.update(gefeuert=iso(jetzt), starts=starts, fehler="", fehler_stand="")
            for a in kandidaten:
                a["starts"] = int(a.get("starts") or 0) + 1
            _LOGGER.info("Claude-Aufgabe für %s Rückfrage(n) zur Hausanalyse angefragt", len(kandidaten))
        else:
            self.sofort.update(starts=starts, fehler=text(antwort.get("fehler") or "Start fehlgeschlagen.", 300),
                               fehler_stand=iso(jetzt))
            _LOGGER.warning("Sofort-Start der Claude-Aufgabe fehlgeschlagen: %s", self.sofort["fehler"])
        self._geaendert()

    async def _starten(self, ids: list[str]) -> dict[str, Any]:
        """Den peBs Assistenten bitten, die Claude-Aufgabe zu starten (claude_starten). Der Token bleibt dort."""
        try:
            erg = await self.hass.services.async_call(ASSISTENT_DOMAIN, ASSISTENT_STARTEN,
                                                      {"quelle": DOMAIN, "ids": ids[:12]}, blocking=True,
                                                      return_response=True)
        except Exception as err:  # noqa: BLE001 – Fehler des Assistenten nur weitergeben
            return {"ok": False, "fehler": f"peBs Assistent: {err}"}
        return erg if isinstance(erg, dict) else {"ok": False, "fehler": "peBs Assistent: keine Antwort."}

    async def _assistent_status(self) -> dict[str, Any]:
        """Stand beim Assistenten (claude_status): Sofort-Start möglich, Lauf unterwegs, wartende Start-Bitten."""
        try:
            erg = await self.hass.services.async_call(ASSISTENT_DOMAIN, ASSISTENT_STATUS, {}, blocking=True,
                                                      return_response=True)
        except Exception:  # noqa: BLE001 – dann ohne diesen Stand entscheiden
            return {}
        return erg if isinstance(erg, dict) else {}

    # ------------------------------------------------------------ Hilfen

    def _finden(self, kennung: Any) -> dict[str, Any] | None:
        k = str(kennung or "").strip()
        return next((x for x in self.liste if x.get("id") == k), None) if k else None

    def _bereich_namen(self) -> dict[str, str]:
        namen = {k: v[0] for k, v in NAMEN.items()}
        for k, b in (self.a.ergebnis.get("bereiche") or {}).items():
            if b.get("name"):
                namen[k] = str(b["name"])
        return namen

    def _name(self, eid: str) -> str:
        s = self.hass.states.get(eid)
        return str(s.attributes.get("friendly_name") or eid) if s is not None else eid

    def _einheit(self, eid: str) -> str:
        s = self.hass.states.get(eid)
        if s is None:
            return ""
        return STATISTIK_EINHEIT.get(str(s.attributes.get("device_class") or "")) or \
            str(s.attributes.get("unit_of_measurement") or "")

    def _entitaet_da(self, eid: str) -> bool:
        if self.hass.states.get(eid) is not None:
            return True
        try:
            return er.async_get(self.hass).async_get(eid) is not None
        except Exception:  # noqa: BLE001
            return False

    def _entitaet_info(self, eid: str) -> dict[str, Any]:
        s = self.hass.states.get(eid)
        if s is None:
            return {"entitaet": eid, "da": self._entitaet_da(eid), "zustand": "fehlt"}
        einheit = s.attributes.get("unit_of_measurement")
        info: dict[str, Any] = {"entitaet": eid, "name": self._name(eid),
                                "zustand": f"{s.state} {einheit}" if einheit else s.state}
        if s.attributes.get("device_class"):
            info["device_class"] = s.attributes["device_class"]
        if s.attributes.get("state_class"):
            info["state_class"] = s.attributes["state_class"]
        return info

    def _befunde_titel(self) -> dict[str, str]:
        titel = {b["id"]: text(b.get("titel"), 160) for b in self.a.alle_befunde if b.get("id")}
        for bereich in (self.a.ergebnis.get("bereiche") or {}).values():
            for b in bereich.get("befunde") or []:
                titel.setdefault(b["id"], text(b.get("titel"), 160))
        return titel

    def _einstellungen(self, opt: dict[str, Any]) -> dict[str, Any]:
        """Alle Einstellungen der Integration mit Namen, Art, Wert und – bei Entitäten – deren Stand jetzt."""
        aus: dict[str, Any] = {}
        for abschnitt, felder in ABSCHNITTE.items():
            for f in felder:
                wert = opt.get(f.key)
                e: dict[str, Any] = {"name": self.feld_namen.get(f.key, f.key), "abschnitt": abschnitt, "art": f.art,
                                     "wert": wert}
                if f.einheit:
                    e["einheit"] = f.einheit
                if f.art == "zahl":
                    e["bereich"] = [f.min, f.max]
                if f.optionen:
                    e["optionen"] = list(f.optionen)
                if f.domain:
                    e["domains"] = list(f.domain)
                if f.art in ("entitaet", "entitaeten") and wert:
                    liste = [wert] if isinstance(wert, str) else [str(x) for x in wert]
                    e["entitaeten"] = [self._entitaet_info(x) for x in liste[:40]]
                aus[f.key] = e
        return aus

    # ------------------------------------------------------------ Karte

    def hinweis(self, a: dict[str, Any]) -> str:
        """Was mit der neuen Rückfrage passiert – als Meldung in der Karte."""
        jetzt = dt_util.now()
        st = self.assistent()
        ort = BEZUG_ORT.get((a.get("bezug") or {}).get("art"), "oben unter „Rückfragen an Claude“")
        if not st["da"]:
            return ("Gespeichert. Beantwortet wird die Rückfrage von der Claude-Aufgabe des peBs Assistenten – der ist "
                    "in Home Assistant gerade nicht eingerichtet oder nicht geladen.")
        lauf = zeit(st["naechster_lauf"], jetzt.tzinfo)
        zeitpunkt = zeit(a.get("faellig"), jetzt.tzinfo)
        if a["wann"] != "sofort" and zeitpunkt is not None and st["plan"]:
            lauf = rueckfragen.naechster_lauf(st["plan"], max(zeitpunkt, jetzt)) or lauf
        beim_lauf = f"beim nächsten geplanten Lauf ({rueckfragen.zeit_text(lauf, jetzt)})" if lauf else \
            "beim nächsten geplanten Lauf"
        if a["wann"] == "lauf":
            return f"Claude beantwortet die Frage {beim_lauf} – die Antwort erscheint {ort}."
        if not st["aktiv"]:
            if a["wann"] != "sofort" and zeitpunkt is not None:
                beim_lauf = (f"beim ersten geplanten Lauf ab {rueckfragen.zeit_text(zeitpunkt, jetzt)}"
                             + (f" ({rueckfragen.zeit_text(lauf, jetzt)})" if lauf else ""))
            return f"Ohne Sofort-Start (Token im peBs Assistenten) beantwortet Claude die Frage {beim_lauf}."
        if a["wann"] == "sofort":
            return f"Claude kümmert sich gleich darum – die Antwort erscheint {ort}."
        return f"Geplant für {rueckfragen.zeit_text(zeitpunkt, jetzt)} – die Antwort erscheint {ort}."

    async def async_auftrag(self, daten: dict[str, Any]) -> dict[str, Any]:
        """Karte: Rückfrage stellen (aktion neu) oder eine vorhandene abbrechen, entfernen, als gelesen markieren,
        einen Vorschlag daraus übernehmen oder die daraus angelegte Aufgabe (peBs Familienaufgaben) merken."""
        aktion = str(daten.get("aktion") or "neu").strip().lower()
        jetzt = dt_util.now()
        if aktion == "neu":
            return self._neu(daten, jetzt)
        a = self._finden(daten.get("auftrag"))
        if a is None:
            raise ServiceValidationError("Unbekannte Rückfrage.")
        if aktion == "abbrechen":
            if a.get("status") not in rueckfragen.OFFEN:
                raise ServiceValidationError("Die Rückfrage ist schon erledigt.")
            a.update(status="abgebrochen", beendet=iso(jetzt))
        elif aktion == "entfernen":
            self.daten["auftraege"] = [x for x in self.liste if x is not a]
        elif aktion == "gelesen":
            if not a.get("gelesen"):
                a["gelesen"] = iso(jetzt)
                self._geaendert(stand=False)
            return {"ok": True}
        elif aktion == "uebernehmen":
            return await self._uebernehmen(a, daten.get("vorschlag"), jetzt)
        elif aktion == "aufgabe":
            fehler = rueckfragen.aufgabe_merken(a, daten.get("aufgabe_id"), daten.get("aufgabe_titel"), jetzt)
            if fehler:
                raise ServiceValidationError(fehler)
            self._geaendert()
            return {"ok": True}
        else:
            raise ServiceValidationError(f"Unbekannte Aktion „{aktion}“.")
        self._geaendert()
        self._termin_planen()
        return {"ok": True}

    def _neu(self, daten: dict[str, Any], jetzt: dt.datetime) -> dict[str, Any]:
        erg = self.a.ergebnis or {}
        namen = self._bereich_namen()
        bezug = rueckfragen.bezug_aus(daten.get("befund_id"), daten.get("bereich"))
        if bezug["art"] == "bereich":
            if bezug["id"] not in namen:
                raise ServiceValidationError("Unbekannter Bereich.")
            bezug["titel"] = namen[bezug["id"]]
        elif bezug["art"] == "befund":
            if not erg.get("bereiche"):
                raise ServiceValidationError("Die Analyse läuft gerade – bitte gleich noch einmal senden.")
            bezug["titel"] = rueckfragen.bezug_titel(bezug, erg, self.a.alle_befunde, namen)
            if not bezug["titel"]:  # ein Befund, der nur noch im Verlauf steht
                frueher = next((e for e in reversed(self.a.befund_verlauf.get("eintraege") or [])
                                if e.get("befund") == bezug["id"]), None)
                bezug["titel"] = text((frueher or {}).get("titel"), 160)
            if not bezug["titel"]:
                raise ServiceValidationError("Unbekannter Befund.")
        else:
            bezug["titel"] = "Allgemeine Frage"
        frage = rueckfragen.mehrzeilig(daten.get("text"), 1000)
        if not frage:
            raise ServiceValidationError("Bitte eine Frage oder einen Auftrag eingeben.")
        wann, zeitpunkt, fehler = rueckfragen.faellig_ab(daten.get("wann"), daten.get("stunden"), jetzt,
                                                        AUFTRAG_UHRZEITEN)
        if fehler:
            raise ServiceValidationError(fehler)
        a: dict[str, Any] = {
            "id": rueckfragen.neue_id(), "bezug": bezug, "text": frage, "wann": wann,
            "faellig": iso(zeitpunkt) if zeitpunkt else "",
            "status": "faellig" if wann in ("sofort", "lauf") else "geplant", "erstellt": iso(jetzt),
            "starts": 0, "versuche": 0,
        }
        self.liste.append(a)
        self._aufraeumen(jetzt)
        self._geaendert()
        self._termin_planen()
        if wann == "sofort":
            self._pause_planen(SOFORT_PAUSE_S)
        return {"ok": True, "auftrag": a["id"], "hinweis": self.hinweis(a)}

    async def _uebernehmen(self, a: dict[str, Any], nr_roh: Any, jetzt: dt.datetime) -> dict[str, Any]:
        vorschlaege = a.get("vorschlaege") or []
        try:
            nr = int(nr_roh)
        except (TypeError, ValueError):
            nr = -1
        if not 0 <= nr < len(vorschlaege):
            raise ServiceValidationError("Unbekannter Vorschlag.")
        v = vorschlaege[nr]
        if v.get("uebernommen"):
            raise ServiceValidationError("Der Vorschlag ist schon übernommen.")
        hinweis = "Übernommen."
        if v["art"] in ("befund", "ausblenden"):
            if v["befund"] not in self._befunde_titel():
                raise ServiceValidationError("Diesen Befund gibt es inzwischen nicht mehr.")
            if v["art"] == "befund":
                await self.a.async_beantworten(v["befund"], v["antwort"], v.get("notiz") or None)
            else:
                await self.a.async_ausblenden(v["befund"], float(v["tage"]))
        elif v["art"] == "geraet":
            if v["geraet"] not in dict(self.a.geraete_liste()):
                raise ServiceValidationError("Dieses Gerät gibt es in der Hausanalyse nicht mehr.")
            await self.a.async_geraet_angaben(v["geraet"], dict(v.get("felder") or {}))
        elif v["art"] == "einstellung":
            wert, fehler = rueckfragen.einstellung_pruefen(v["feld"], v["wert"], self._entitaet_da)
            if fehler:
                raise ServiceValidationError(fehler)
            # vor dem Neustart der Integration (neue Einstellung) sicher speichern
            v["uebernommen"] = iso(jetzt)
            a["gelesen"] = a.get("gelesen") or iso(jetzt)
            self._geaendert()
            await self.async_speichern()
            await self.a.async_einstellung(v["feld"], wert)
            return {"ok": True, "hinweis": "Übernommen – die Hausanalyse startet dafür neu und analysiert in etwa "
                                           "zwei Minuten mit der neuen Einstellung."}
        else:
            raise ServiceValidationError("Unbekannte Art von Vorschlag.")
        v["uebernommen"] = iso(jetzt)
        a["gelesen"] = a.get("gelesen") or iso(jetzt)
        self._geaendert()
        return {"ok": True, "hinweis": hinweis}

    def anzeige(self) -> dict[str, Any]:
        """Alles für die Karte (Antwort des Dienstes ``rueckfragen``)."""
        return {
            "auftraege": [dict(a) for a in self.liste],
            "assistent": self.assistent(),
            "uhrzeiten": dict(AUFTRAG_UHRZEITEN),
            "stunden": list(AUFTRAG_STUNDEN),
            "sofort": {k: self.sofort.get(k) or "" for k in ("gefeuert", "fehler", "fehler_stand")},
            "zaehler": rueckfragen.zaehler(self.liste),
            "stand": self.stand,
        }

    # ------------------------------------------------------------ Claude-Aufgabe

    async def async_offene(self, daten: dict[str, Any]) -> dict[str, Any]:
        """Fällige Rückfragen mit Befund, Bereich, Verlauf, Einstellungen und den Messwerten, die ``daten_lesen``
        liefern kann. Die abgeholten gelten als „in Arbeit“; ohne Antwort sind sie nach einer Stunde wieder fällig. Mit
        ``nur_anzahl`` nur die Zahl – ohne etwas zu verändern."""
        jetzt = dt_util.now()
        faellig = sorted((a for a in self.liste if rueckfragen.ist_faellig(a, jetzt)),
                         key=lambda a: rueckfragen.faellig_seit(a, jetzt))
        if _wahr(daten.get("nur_anzahl")):
            return {"anzahl_offen": len(faellig)}
        try:
            maximal = max(1, min(5, int(daten.get("max") or MAX_AUFTRAEGE_JE_ABRUF)))
        except (TypeError, ValueError):
            maximal = MAX_AUFTRAEGE_JE_ABRUF
        erg = self.a.ergebnis or {}
        antwort: dict[str, Any] = {
            "heute": jetzt.date().isoformat(), "jetzt": iso(jetzt),
            "wochentag": rueckfragen.WOCHENTAGE[jetzt.weekday()], "anzahl_offen": len(faellig),
            "hinweis": rueckfragen.HINWEIS, "auftraege": [], "fehler": [],
        }
        if not faellig:
            return antwort
        if not erg.get("bereiche"):
            antwort["fehler"].append("Die Analyse läuft gerade (z. B. nach einem Neustart) – bitte in ein paar "
                                     "Minuten noch einmal holen.")
            return antwort
        opt = self.a.wirksame_optionen()
        antwort["stand"] = {"letzte_analyse": self.a.status.get("letzte_analyse"), "status": erg.get("status"),
                            "zusammenfassung": erg.get("zusammenfassung")}
        antwort["bereiche"] = [{"key": k, "name": b.get("name"),
                                "status": b.get("status") if b.get("aktiv", True) else "inaktiv"}
                               for k, b in (erg.get("bereiche") or {}).items()]
        antwort["befunde"] = rueckfragen.befunde_liste(erg)
        geraete_daten = self.a.zustand.get("geraete") or {}
        antwort["geraete"] = [{"key": k, "name": n, "angaben": geraete_daten.get(k) or {}}
                              for k, n in self.a.geraete_liste()]
        antwort["einstellungen"] = self._einstellungen(opt)
        antwort["daten"] = rueckfragen.daten_katalog(self.a.daten, opt, self._name, self._einheit)
        verlauf = befund_verlauf.abfragen(self.a.befund_verlauf, jetzt, 30)
        for a in faellig[:maximal]:
            antwort["auftraege"].append(rueckfragen.frage_kontext(a, erg, self.a.alle_befunde, verlauf, self.liste))
            a.update(status="laeuft", gestartet=iso(jetzt), versuche=int(a.get("versuche") or 0) + 1)
        self._geaendert()
        return antwort

    @callback
    def async_antwort_speichern(self, daten: dict[str, Any]) -> dict[str, Any]:
        """Antwort der Claude-Aufgabe auf eine Rückfrage speichern (mit Vorschlägen und Quellen)."""
        a = self._finden(daten.get("auftrag") or daten.get("id"))
        if a is None:
            return {"ok": False, "fehler": "Unbekannte Rückfrage – die Kennung h… aus offene_auftraege nehmen."}
        if a.get("status") == "abgebrochen":
            return {"ok": False, "fehler": "Die Rückfrage wurde inzwischen abgebrochen."}
        sauber, fehler = rueckfragen.antwort_pruefen(
            daten, befunde=self._befunde_titel(), geraete=dict(self.a.geraete_liste()), entitaet_da=self._entitaet_da,
            feld_namen=self.feld_namen, alt=dict(self.a.opt), name=self._name)
        if fehler:
            return {"ok": False, "fehler": " ".join(fehler)}
        a.update(sauber, status="beantwortet", beantwortet=iso(dt_util.now()), gelesen=None, fehler="")
        self._geaendert()
        self._termin_planen()
        return {"ok": True}

    def daten_lesen(self, daten: dict[str, Any]) -> dict[str, Any]:
        """Zähler, Messwerte und Zustände, die die Hausanalyse geholt hat – nur lesen."""
        eid = str(daten.get("entitaet") or "").strip().lower()
        feld = str(daten.get("feld") or "").strip()
        opt = self.a.wirksame_optionen()
        if not eid and feld:
            wert = opt.get(feld)
            if isinstance(wert, list):
                if len(wert) != 1:
                    return {"ok": False, "fehler": f"„{feld}“ hat {len(wert)} Entitäten – bitte entitaet angeben: "
                                                   f"{', '.join(wert) or 'keine'}."}
                wert = wert[0]
            eid = str(wert or "").strip().lower()
            if not eid:
                return {"ok": False, "fehler": f"Für „{feld}“ ist keine Entität eingestellt."}
        if not eid:
            return {"ok": False, "fehler": "entitaet (oder feld) angeben – siehe daten in offene_auftraege."}
        roh = str(daten.get("aufloesung") or "stunde").strip().lower()
        aufloesung = AUFLOESUNG_ALIAS.get(roh, roh)
        if aufloesung not in rueckfragen.AUFLOESUNGEN:
            return {"ok": False, "fehler": f"aufloesung „{roh}“ – erlaubt: {', '.join(rueckfragen.AUFLOESUNGEN)}."}
        vorhanden = [auf for auf, quelle in rueckfragen.AUFLOESUNGEN.items()
                     if (self.a.daten.get(quelle) or {}).get(eid)]
        if not vorhanden:
            return {"ok": False, "fehler": f"Zu „{eid}“ hat die Hausanalyse keine Werte – eine Entität aus daten in "
                                           "offene_auftraege nehmen (dort steht auch, welche Auflösung es gibt)."}
        if "stunde" in vorhanden and "tag" not in vorhanden:
            vorhanden.append("tag")  # Tage rechnet daten_lesen aus den Stundenwerten
        jetzt = dt_util.now()
        von, bis, fehler = rueckfragen.zeitraum(daten.get("von"), daten.get("bis"), aufloesung, jetzt)
        if fehler:
            return {"ok": False, "fehler": fehler}
        try:
            maximal = max(1, min(DATEN_MAX_ZEILEN, int(daten.get("max") or 500)))
        except (TypeError, ValueError):
            maximal = 500
        erg = rueckfragen.daten_lesen(self.a.daten, eid, aufloesung, von, bis, maximal)
        erg.update(ok=True, name=self._name(eid))
        if erg.get("art") != "zustand" and (einheit := self._einheit(eid)):
            erg["einheit"] = einheit
        if not erg["zeilen"]:
            erg["hinweis"] = (f"Keine Werte in diesem Zeitraum mit Auflösung „{aufloesung}“ – vorhanden: "
                              f"{', '.join(vorhanden)}.")
        return erg
