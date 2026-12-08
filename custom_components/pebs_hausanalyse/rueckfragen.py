"""Rückfragen an Claude (ohne Home Assistant): Zeitpunkte, Prüfung der Antworten, Zusammenhang für die Claude-Aufgabe.

Zu jedem Befund, zu einem Bereich (z. B. Wärmepumpe, Strom & Verbrauch, Heizkörper-Messung) oder allgemein lässt sich
eine Frage oder ein Auftrag an Claude stellen – sofort, in 1–48 Stunden, heute Mittag, heute Abend, morgen früh oder
mit dem nächsten geplanten Lauf. Beantwortet werden sie von der geplanten Claude-Aufgabe des peBs Assistenten
(``offene_auftraege`` → bei Bedarf ``daten_lesen`` → ``auftrag_speichern``). Eine Antwort kann Vorschläge enthalten
(Befund beantworten oder ausblenden, Gerätedaten eintragen, eine Einstellung der Integration ändern), die man in der
Karte mit einem Tipp übernimmt – Claude selbst schaltet und ändert nichts.
"""

from __future__ import annotations

import datetime as dt
import re
import secrets
from collections.abc import Callable
from typing import Any

from .const import FELDER, GERAETE_DATEN_FELDER

WANN = ("sofort", "stunden", "mittag", "abend", "morgen", "lauf")
OFFEN = ("geplant", "faellig", "laeuft")
FERTIG = ("beantwortet", "abgebrochen", "fehler")
BEZUG_ARTEN = ("befund", "bereich", "allgemein")
BEFUND_ANTWORTEN = ("gewollt", "geaendert", "notiz")
ANTWORT_TEXT = {"gewollt": "So gewollt", "geaendert": "Geändert", "notiz": "Notiz"}
VORSCHLAG_ARTEN = ("befund", "ausblenden", "geraet", "einstellung")
GERAET_FELD_TEXT = {"hersteller_modell": "Hersteller und Modell", "art": "Art", "klasse": "Effizienzklasse",
                    "baujahr": "Baujahr", "etikett_kwh": "Verbrauch laut Energielabel", "notiz": "Notiz"}
AUFLOESUNGEN = {"5min": "fuenf", "stunde": "stunden", "tag": "tage", "verlauf": "verlauf"}
STANDARD_ZEITRAUM = {"5min": dt.timedelta(hours=6), "stunde": dt.timedelta(hours=48), "tag": dt.timedelta(days=14),
                     "verlauf": dt.timedelta(hours=48)}
# Attribute, die bei Thermostaten und Reglern im Verlauf stehen dürfen (alles andere bleibt weg)
VERLAUF_ATTRIBUTE = ("temperature", "current_temperature", "hvac_action", "hvac_mode", "preset_mode", "valve_position")
WOCHENTAGE = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
HINWEIS = ("Sachliche Auskunft aus den Daten der Hausanalyse, mit Quellen – keine Beratung vor Ort durch Fachleute. "
           "Claude schaltet und ändert nichts selbst; Änderungen nur als Vorschlag, der in der Karte mit einem Tipp "
           "übernommen wird (oder nicht).")

_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){3,7}(?:[ ]?[A-Z0-9]{1,3})?\b")
_LANGE_ZIFFERN = re.compile(r"(?:\d[ -]?){15,}")
_URL = re.compile(r"^https://[^\s<>\"'`]{3,300}$")
_ENTITAET = re.compile(r"^[a-z_]+\.[a-z0-9_]+$")
_AUFGABE_ID = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
MAX_AUFGABEN_JE_AUFTRAG = 5


# ---------------------------------------------------------------- Grundbausteine

def text(wert: Any, laenge: int = 200) -> str:
    """Einzeilig, ohne Steuerzeichen, gekürzt."""
    s = re.sub(r"\s+", " ", str(wert if wert is not None else "")).strip()
    return s[:laenge].rstrip()


def mehrzeilig(wert: Any, laenge: int = 1500) -> str:
    """Absätze bleiben, Steuerzeichen und überzählige Leerzeilen fallen weg."""
    s = str(wert if wert is not None else "").replace("\r\n", "\n").replace("\r", "\n")
    s = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", s)
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r" *\n *", "\n", s)
    s = re.sub(r"\n{3,}", "\n\n", s).strip()
    return s[:laenge].rstrip()


def maskieren(t: str) -> str:
    """IBAN und lange Ziffernfolgen (Konto-, Kartennummern) unkenntlich machen."""
    t = _IBAN.sub("[IBAN]", t or "")
    return _LANGE_ZIFFERN.sub("[Nummer]", t)


def neue_id() -> str:
    return "h" + secrets.token_hex(5)


def iso(zeitpunkt: dt.datetime) -> str:
    return zeitpunkt.isoformat(timespec="seconds")


def zeit(wert: Any, tz: dt.tzinfo | None = None) -> dt.datetime | None:
    """ISO-Zeitpunkt lesen; ohne Zeitzone gilt ``tz``."""
    if isinstance(wert, dt.datetime):
        t = wert
    else:
        try:
            t = dt.datetime.fromisoformat(str(wert))
        except (TypeError, ValueError):
            return None
    return t if t.tzinfo or tz is None else t.replace(tzinfo=tz)


def zahl(wert: Any) -> float | None:
    if isinstance(wert, bool):
        return None
    if isinstance(wert, int | float):
        return float(wert)
    s = str(wert or "").strip().replace("€", "").replace(" ", "")
    if re.fullmatch(r"-?\d{1,3}(?:\.\d{3})+,\d+|-?\d+,\d+", s):
        s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def de_zahl(x: float, stellen: int = 2) -> str:
    """Zahl deutsch, ohne überflüssige Nullen: 0,55 · 1.234,5 · 24."""
    s = f"{x:,.{stellen}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    if "," in s:
        s = s.rstrip("0").rstrip(",")
    return s


def _wahrheit(wert: Any) -> bool | None:
    if isinstance(wert, bool):
        return wert
    s = str(wert if wert is not None else "").strip().lower()
    if s in ("1", "true", "ja", "yes", "on", "an", "wahr"):
        return True
    if s in ("0", "false", "nein", "no", "off", "aus", "falsch"):
        return False
    return None


def _leer(w: Any) -> bool:
    return w is None or w == "" or w == [] or w == {}


def klein(wert: Any, laenge: int = 600, liste: int = 40, tiefe: int = 0) -> Any:
    """Große Strukturen für die Claude-Aufgabe kürzen: lange Texte, lange Listen, tiefe Verschachtelung."""
    if wert is None or isinstance(wert, bool | int):
        return wert
    if isinstance(wert, float):
        return round(wert, 4)
    if isinstance(wert, str):
        return wert if len(wert) <= laenge else wert[: laenge - 1].rstrip() + "…"
    if isinstance(wert, dt.datetime | dt.date):
        return wert.isoformat()
    if tiefe >= 5:
        return "…"
    if isinstance(wert, dict):
        return {str(k): klein(v, laenge, liste, tiefe + 1) for k, v in list(wert.items())[:80]}
    if isinstance(wert, list | tuple):
        aus = [klein(v, laenge, liste, tiefe + 1) for v in list(wert)[:liste]]
        if len(wert) > liste:
            aus.append(f"… ({len(wert) - liste} weitere)")
        return aus
    return text(wert, laenge)


# ---------------------------------------------------------------- Zeitpunkte

def plan_liste(x: Any) -> list[str] | None:
    """Uhrzeiten der planmäßigen Läufe aus „06:33, 19:33“ – sortiert, ohne Doppelte; ungültig → None."""
    teile = x if isinstance(x, list) else re.split(r"[\s,;]+", str(x or "").strip())
    aus: list[str] = []
    for teil in teile:
        s = str(teil or "").strip()
        if not s:
            continue
        m = re.match(r"^(\d{1,2})[:.](\d{2})$", s)
        if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
            return None
        z = f"{int(m.group(1)):02d}:{m.group(2)}"
        if z not in aus:
            aus.append(z)
    return sorted(aus)


def naechster_lauf(plan: Any, jetzt: dt.datetime) -> dt.datetime | None:
    """Nächster geplanter Lauf aus den Uhrzeiten in der Zeitzone von ``jetzt``."""
    zeiten = plan_liste(plan) or []
    for tage in (0, 1):
        tag = jetzt.date() + dt.timedelta(days=tage)
        for z in zeiten:
            stunde, minute = (int(x) for x in z.split(":"))
            t = dt.datetime(tag.year, tag.month, tag.day, stunde, minute, tzinfo=jetzt.tzinfo)
            if t > jetzt:
                return t
    return None


def faellig_ab(wann: Any, stunden: Any, jetzt: dt.datetime, uhrzeiten: dict[str, str]
               ) -> tuple[str, dt.datetime | None, str]:
    """Zeitpunkt einer Rückfrage: (wann, fällig ab, Fehler). sofort → jetzt; stunden → in n Stunden (1–48);
    mittag/abend → heute zur Uhrzeit (Fehler, wenn vorbei); morgen → der nächste Morgen; lauf → None (mit dem nächsten
    geplanten Lauf, ohne eigenen Start)."""
    w = str(wann or "sofort").strip().lower()
    if w not in WANN:
        return w, None, f"Unbekannter Zeitpunkt „{w}“."
    if w == "sofort":
        return w, jetzt, ""
    if w == "lauf":
        return w, None, ""
    if w == "stunden":
        n = zahl(stunden)
        if n is None or not 0 < n <= 48:
            return w, None, "Bitte 1 bis 48 Stunden angeben."
        return w, jetzt + dt.timedelta(hours=n), ""
    stunde, minute = (int(x) for x in uhrzeiten[w].split(":"))
    tag = jetzt.date()
    t = dt.datetime(tag.year, tag.month, tag.day, stunde, minute, tzinfo=jetzt.tzinfo)
    if w == "morgen":
        return w, t if t > jetzt else t + dt.timedelta(days=1), ""
    if t <= jetzt:
        return w, None, (f"Heute {'Mittag' if w == 'mittag' else 'Abend'} ist schon vorbei – bitte einen anderen "
                         "Zeitpunkt wählen.")
    return w, t, ""


def zeit_text(t: dt.datetime | None, jetzt: dt.datetime) -> str:
    """„heute 19:33“, „morgen 07:00“ oder „09.12. 07:00“."""
    if t is None:
        return ""
    if t.tzinfo and jetzt.tzinfo:
        t = t.astimezone(jetzt.tzinfo)
    tage = (t.date() - jetzt.date()).days
    tag = "heute" if tage == 0 else "morgen" if tage == 1 else f"{t:%d.%m.}"
    return f"{tag} {t:%H:%M}"


def starts_stunde(starts: Any, jetzt: dt.datetime) -> list[str]:
    """Startzeitpunkte der letzten Stunde (ISO), älteste zuerst."""
    grenze = jetzt - dt.timedelta(hours=1)
    aus = []
    for s in starts or []:
        t = zeit(s, jetzt.tzinfo)
        if t is not None and t > grenze:
            aus.append(iso(t))
    return sorted(aus)


# ---------------------------------------------------------------- Rückfragen: Bezug, Zustand, Aufräumen

def bezug_aus(befund_id: Any, bereich: Any) -> dict[str, str]:
    """Worauf sich eine Rückfrage bezieht: Befund, Bereich (auch „messung“) oder allgemein."""
    b, k = text(befund_id, 200), text(bereich, 40)
    if b:
        return {"art": "befund", "id": b}
    if k:
        return {"art": "bereich", "id": k}
    return {"art": "allgemein", "id": ""}


def bezug_schluessel(bezug: dict[str, Any] | None) -> str:
    bezug = bezug or {}
    if bezug.get("art") not in ("befund", "bereich"):
        return "allgemein"
    return f"{bezug['art']}:{bezug.get('id') or ''}"


def befund_bereich(befund_id: Any) -> str:
    """Bereich eines Befunds – die Kennung beginnt immer mit ihm („strom.grundlast_hoch“)."""
    return str(befund_id or "").split(".", 1)[0]


def ist_faellig(a: dict[str, Any], jetzt: dt.datetime) -> bool:
    """Für die Claude-Aufgabe fällig: sofort, „mit dem nächsten Lauf“ oder der geplante Zeitpunkt ist erreicht."""
    if a.get("status") == "faellig":
        return True
    t = zeit(a.get("faellig"), jetzt.tzinfo)
    return a.get("status") == "geplant" and t is not None and t <= jetzt


def faellig_seit(a: dict[str, Any], jetzt: dt.datetime) -> dt.datetime:
    return zeit(a.get("faellig"), jetzt.tzinfo) or zeit(a.get("erstellt"), jetzt.tzinfo) or jetzt


def sofort_kandidaten(auftraege: list[dict[str, Any]], jetzt: dt.datetime, max_starts: int) -> list[dict[str, Any]]:
    """Fällige Rückfragen, für die Home Assistant die Aufgabe selbst startet („mit dem nächsten Lauf“ wartet)."""
    return [a for a in auftraege if a.get("wann") != "lauf" and ist_faellig(a, jetzt)
            and int(a.get("starts") or 0) < max_starts]


def termine_erreicht(auftraege: list[dict[str, Any]], jetzt: dt.datetime) -> bool:
    """Geplante Rückfragen, deren Zeitpunkt erreicht ist, als fällig markieren. True, wenn sich etwas geändert hat."""
    geaendert = False
    for a in auftraege:
        if a.get("status") == "geplant" and ist_faellig(a, jetzt):
            a["status"] = "faellig"
            geaendert = True
    return geaendert


def naechster_termin(auftraege: list[dict[str, Any]], jetzt: dt.datetime) -> dt.datetime | None:
    """Frühester künftiger Zeitpunkt einer geplanten Rückfrage."""
    zeiten = [t for a in auftraege if a.get("status") == "geplant"
              and (t := zeit(a.get("faellig"), jetzt.tzinfo)) is not None and t > jetzt]
    return min(zeiten, default=None)


def abgelaufene_freigeben(auftraege: list[dict[str, Any]], jetzt: dt.datetime, laeuft_s: float,
                          max_versuche: int) -> bool:
    """Abgeholte Rückfragen ohne Antwort wieder freigeben – nach ``max_versuche`` Abholungen gelten sie als
    gescheitert."""
    geaendert = False
    for a in auftraege:
        if a.get("status") != "laeuft":
            continue
        gestartet = zeit(a.get("gestartet"), jetzt.tzinfo)
        if gestartet is not None and (jetzt - gestartet).total_seconds() <= laeuft_s:
            continue
        if int(a.get("versuche") or 0) >= max_versuche:
            a.update(status="fehler", fehler="Claude hat die Rückfrage nicht beantwortet – bitte noch einmal stellen.",
                     beendet=iso(jetzt))
        else:
            a["status"] = "faellig"
        geaendert = True
    return geaendert


def aufraeumen(auftraege: list[dict[str, Any]], jetzt: dt.datetime, *, je_bezug: int, gesamt: int,
               tage: int) -> list[dict[str, Any]]:
    """Alte, erledigte Rückfragen entfernen: höchstens ``je_bezug`` je Befund/Bereich, ``gesamt`` insgesamt; gelesene
    Antworten nach ``tage`` Tagen. Offene Rückfragen bleiben immer."""
    grenze = jetzt - dt.timedelta(days=tage)
    behalten = []
    for a in auftraege:
        ende = zeit(a.get("beantwortet") or a.get("beendet") or a.get("erstellt"), jetzt.tzinfo)
        if a.get("status") in FERTIG and (a.get("gelesen") or a.get("status") != "beantwortet") and ende and \
                ende < grenze:
            continue
        behalten.append(a)
    zaehler_je: dict[str, int] = {}
    aus: list[dict[str, Any]] = []
    for a in reversed(behalten):  # die neuesten zuerst zählen
        k = bezug_schluessel(a.get("bezug"))
        zaehler_je[k] = zaehler_je.get(k, 0) + 1
        if a.get("status") in FERTIG and (zaehler_je[k] > je_bezug or len(aus) >= gesamt):
            continue
        aus.append(a)
    return list(reversed(aus))


def aufgabe_merken(a: dict[str, Any], kennung: Any, titel: Any, jetzt: dt.datetime) -> str:
    """Aufgabe aus peBs Familienaufgaben merken, die aus der Antwort angelegt wurde – die Karte zeigt dann den
    Sprunglink. Dieselbe Aufgabe nur einmal (Titel wird aktualisiert), höchstens die letzten fünf. Fehlertext oder ""."""
    k = str(kennung or "").strip()
    if not _AUFGABE_ID.match(k):
        return "Unbekannte Aufgabe."
    if a.get("status") != "beantwortet":
        return "Die Rückfrage ist noch nicht beantwortet."
    liste = [x for x in a.get("aufgaben") or [] if isinstance(x, dict) and x.get("id") != k]
    liste.append({"id": k, "titel": text(titel, 120) or "Aufgabe", "zeit": iso(jetzt)})
    a["aufgaben"] = liste[-MAX_AUFGABEN_JE_AUFTRAG:]
    return ""


def zaehler(auftraege: list[dict[str, Any]]) -> dict[str, int]:
    return {"offen": sum(1 for a in auftraege if a.get("status") in OFFEN),
            "neu": sum(1 for a in auftraege if a.get("status") == "beantwortet" and not a.get("gelesen"))}


def sofort_entscheiden(*, jetzt: dt.datetime, faellig_seit: list[dt.datetime], aktiv: bool,
                       gefeuert: dt.datetime | None, gemeldet: dt.datetime | None, wartet: int,
                       fehler_stand: dt.datetime | None, starts: list[str], laeuft_s: float, max_stunde: int,
                       fehler_pause_s: float, vorrang_s: float) -> tuple[bool, str]:
    """Soll Home Assistant die Claude-Aufgabe jetzt starten (lassen)? (ja/nein, Grund).

    - ohne_token: der peBs Assistent kann die Aufgabe nicht sofort starten → nächster geplanter Lauf
    - laeuft: ein von hier gestarteter Lauf hat sich noch nicht gemeldet (nach seiner Meldung wird neu geprüft)
    - assistent: der Assistent startet gerade selbst einen Lauf für neue Dokumente – der beantwortet die Rückfragen mit
    - fehler: der letzte Start ist fehlgeschlagen (Pause)
    - grenze: zu viele Starts in der letzten Stunde
    """
    if not faellig_seit:
        return False, ""
    if not aktiv:
        return False, "ohne_token"
    if gefeuert is not None and (gemeldet is None or gemeldet < gefeuert) and \
            (jetzt - gefeuert).total_seconds() < laeuft_s:
        return False, "laeuft"
    if wartet > 0 and (jetzt - min(faellig_seit)).total_seconds() < vorrang_s:
        return False, "assistent"
    if fehler_stand is not None and (jetzt - fehler_stand).total_seconds() < fehler_pause_s:
        return False, "fehler"
    if len(starts_stunde(starts, jetzt)) >= max_stunde:
        return False, "grenze"
    return True, ""


# ---------------------------------------------------------------- Vorschläge prüfen

def _entitaet_fehler(eid: str, domains: tuple[str, ...], da: Callable[[str], bool]) -> str:
    if not _ENTITAET.match(eid):
        return f"„{eid}“ ist keine Entität (Form domain.objekt)."
    if domains and eid.split(".", 1)[0] not in domains:
        return f"„{eid}“ passt nicht – erlaubt sind {', '.join(domains)}."
    if not da(eid):
        return f"„{eid}“ gibt es in Home Assistant nicht."
    return ""


def einstellung_pruefen(feld: str, wert: Any, entitaet_da: Callable[[str], bool]) -> tuple[Any, str]:
    """Neuer Wert für eine Einstellung der Integration: (Wert im gespeicherten Format, Fehler). Erlaubt sind nur die
    Felder aus den Optionen; Entitäten müssen in Home Assistant existieren und zur Art des Felds passen."""
    f = FELDER.get(feld)
    if f is None:
        return None, f"Feld „{feld}“ gibt es nicht – nur Schlüssel aus zuordnung bzw. einstellungen nehmen."
    if f.art == "zahl":
        n = zahl(wert)
        if n is None:
            return None, f"{feld}: Zahl erwartet."
        if (f.min is not None and n < f.min) or (f.max is not None and n > f.max):
            return None, f"{feld}: erlaubt sind {de_zahl(f.min or 0)} bis {de_zahl(f.max or 0)}."
        return (int(round(n)) if feld in ("personen", "baujahr") else round(n, 4)), ""
    if f.art == "bool":
        b = _wahrheit(wert)
        return (b, "") if b is not None else (None, f"{feld}: true oder false.")
    if f.art == "auswahl":
        s = str(wert or "").strip().lower()
        return (s, "") if s in f.optionen else (None, f"{feld}: erlaubt sind {', '.join(f.optionen)}.")
    if f.art == "text":
        return mehrzeilig(wert, 2000), ""
    if f.art == "entitaet":
        s = str(wert or "").strip().lower()
        if not s:
            return "", ""
        fehler = _entitaet_fehler(s, f.domain, entitaet_da)
        return (None, f"{feld}: {fehler}") if fehler else (s, "")
    liste = wert if isinstance(wert, list) else re.split(r"[\s,;]+", str(wert or ""))
    aus: list[str] = []
    for x in liste:
        s = str(x or "").strip().lower()
        if not s:
            continue
        fehler = _entitaet_fehler(s, f.domain, entitaet_da)
        if fehler:
            return None, f"{feld}: {fehler}"
        if s not in aus:
            aus.append(s)
    if len(aus) > 80:
        return None, f"{feld}: höchstens 80 Entitäten."
    return aus, ""


def _geraet_felder(roh: Any) -> tuple[dict[str, Any], list[str]]:
    if not isinstance(roh, dict):
        return {}, ["felder muss ein Objekt sein, z. B. {\"etikett_kwh\": 150}."]
    felder: dict[str, Any] = {}
    fehler: list[str] = []
    for k, w in roh.items():
        if k not in GERAETE_DATEN_FELDER:
            fehler.append(f"Feld „{k}“ ist nicht erlaubt – erlaubt: {', '.join(GERAETE_DATEN_FELDER)}.")
        elif k == "baujahr":
            n = zahl(w)
            if n is not None and 1900 <= n <= 2100:
                felder[k] = int(n)
            else:
                fehler.append(f"baujahr „{w}“ – eine Jahreszahl.")
        elif k == "etikett_kwh":
            n = zahl(w)
            if n is not None and 0 < n <= 10000:
                felder[k] = round(n, 3)
            else:
                fehler.append(f"etikett_kwh „{w}“ – eine Zahl über 0 (kWh laut Energielabel).")
        else:
            t = maskieren(text(w, 500 if k == "notiz" else 200))
            if t:
                felder[k] = t
    return felder, fehler


def _wert_text(feld: str, wert: Any, name: Callable[[str], str]) -> str:
    f = FELDER[feld]
    if f.art == "entitaet":
        return name(wert) if wert else "leer"
    if f.art == "entitaeten":
        return ", ".join(name(x) for x in wert or []) or "keine"
    if f.art == "bool":
        return "ja" if wert else "nein"
    if f.art == "zahl" and isinstance(wert, int | float) and not isinstance(wert, bool):
        return de_zahl(float(wert), 4) + (f" {f.einheit}" if f.einheit else "")
    return text(wert, 120) or "leer"


def vorschlag_text(v: dict[str, Any], *, befunde: dict[str, str], geraete: dict[str, str],
                   feld_namen: dict[str, str], alt: dict[str, Any], name: Callable[[str], str]) -> str:
    """Lesbarer Text eines Vorschlags für die Karte."""
    notiz = f" – {v['notiz']}" if v.get("notiz") else ""
    if v["art"] == "befund":
        return f"Befund „{befunde.get(v['befund'], v['befund'])}“: {ANTWORT_TEXT[v['antwort']]}{notiz}"
    if v["art"] == "ausblenden":
        return f"Befund „{befunde.get(v['befund'], v['befund'])}“ {v['tage']} Tage ausblenden{notiz}"
    if v["art"] == "geraet":
        werte = []
        for k, w in v["felder"].items():
            if k == "etikett_kwh":
                werte.append(f"{GERAET_FELD_TEXT[k]} → {de_zahl(float(w), 3)} kWh")
            else:
                werte.append(f"{GERAET_FELD_TEXT[k]} → {w}")
        return f"Gerätedaten „{geraete.get(v['geraet'], v['geraet'])}“: {', '.join(werte)}{notiz}"
    feld = v["feld"]
    titel = feld_namen.get(feld) or feld
    vorher = alt.get(feld)
    if FELDER[feld].art == "entitaeten":
        vorher_liste = [str(x) for x in (vorher if isinstance(vorher, list) else [vorher] if vorher else [])]
        dazu = [x for x in v["wert"] if x not in vorher_liste]
        weg = [x for x in vorher_liste if x not in v["wert"]]
        teile = ([f"+ {', '.join(name(x) for x in dazu)}"] if dazu else []) + \
            ([f"− {', '.join(name(x) for x in weg)}"] if weg else [])
        return f"Einstellung „{titel}“: {'; '.join(teile) or 'unverändert'}{notiz}"
    return f"Einstellung „{titel}“: {_wert_text(feld, vorher, name)} → {_wert_text(feld, v['wert'], name)}{notiz}"


def _gleich(feld: str, alt: Any, neu: Any) -> bool:
    if FELDER[feld].art == "entitaeten":
        return list(alt or []) == list(neu or [])
    if FELDER[feld].art == "zahl":
        a = zahl(alt)
        return a is not None and abs(a - float(neu)) < 1e-9
    return (alt if alt is not None else "") == neu


def antwort_pruefen(roh: Any, *, befunde: dict[str, str], geraete: dict[str, str],
                    entitaet_da: Callable[[str], bool], feld_namen: dict[str, str] | None = None,
                    alt: dict[str, Any] | None = None, name: Callable[[str], str] | None = None,
                    ) -> tuple[dict[str, Any], list[str]]:
    """Antwort der Claude-Aufgabe prüfen. befunde/geraete: Kennung → Titel der vorhandenen; alt: gespeicherte
    Einstellungen; entitaet_da: gibt es die Entität in Home Assistant?"""
    roh = roh if isinstance(roh, dict) else {}
    feld_namen = feld_namen or {}
    alt = alt or {}
    name = name or (lambda e: e)
    fehler: list[str] = []
    antwort = maskieren(mehrzeilig(roh.get("antwort"), 4000))
    if not antwort:
        fehler.append("antwort fehlt.")
    liste = roh.get("vorschlaege")
    if liste not in (None, "") and not isinstance(liste, list):
        fehler.append("vorschlaege muss eine Liste sein.")
    vorschlaege: list[dict[str, Any]] = []
    for i, v in enumerate((liste if isinstance(liste, list) else [])[:5]):
        wo = f"vorschlaege[{i}]"
        if not isinstance(v, dict):
            fehler.append(f"{wo}: Objekt erwartet.")
            continue
        art = str(v.get("art") or "").strip().lower()
        notiz = maskieren(text(v.get("notiz"), 300))
        if art in ("befund", "ausblenden"):
            bid = text(v.get("befund"), 200)
            if bid not in befunde:
                fehler.append(f"{wo}: unbekannter Befund „{bid}“ – nur Kennungen aus befunde nehmen.")
            elif art == "befund":
                antw = str(v.get("antwort") or "").strip().lower()
                if antw not in BEFUND_ANTWORTEN:
                    fehler.append(f"{wo}: antwort „{antw}“ – erlaubt: {', '.join(BEFUND_ANTWORTEN)}.")
                elif antw == "notiz" and not notiz:
                    fehler.append(f"{wo}: bei antwort „notiz“ fehlt der Text in notiz.")
                else:
                    vorschlaege.append({"art": "befund", "befund": bid, "antwort": antw, "notiz": notiz})
            else:
                tage = zahl(v.get("tage") if v.get("tage") not in (None, "") else 7)
                if tage is None or tage != int(tage) or not 1 <= tage <= 365:
                    fehler.append(f"{wo}: tage „{v.get('tage')}“ – ganze Zahl von 1 bis 365.")
                else:
                    vorschlaege.append({"art": "ausblenden", "befund": bid, "tage": int(tage), "notiz": notiz})
        elif art == "geraet":
            key = text(v.get("geraet"), 200)
            felder, f_fehler = _geraet_felder(v.get("felder"))
            if key not in geraete:
                fehler.append(f"{wo}: unbekanntes Gerät „{key}“ – nur Schlüssel aus geraete nehmen.")
            elif f_fehler:
                fehler.extend(f"{wo}: {x}" for x in f_fehler)
            elif not felder:
                fehler.append(f"{wo}: felder ist leer – was soll eingetragen werden?")
            else:
                vorschlaege.append({"art": "geraet", "geraet": key, "felder": felder, "notiz": notiz})
        elif art == "einstellung":
            feld = text(v.get("feld"), 60)
            wert, e_fehler = einstellung_pruefen(feld, v.get("wert"), entitaet_da)
            if e_fehler:
                fehler.append(f"{wo}: {e_fehler}")
            elif _gleich(feld, alt.get(feld), wert):
                fehler.append(f"{wo}: „{feld}“ hat schon diesen Wert.")
            else:
                vorschlaege.append({"art": "einstellung", "feld": feld, "wert": wert, "notiz": notiz})
        else:
            fehler.append(f"{wo}: art muss {', '.join(VORSCHLAG_ARTEN)} sein.")
    for v in vorschlaege:
        v["text"] = vorschlag_text(v, befunde=befunde, geraete=geraete, feld_namen=feld_namen, alt=alt, name=name)
        v["uebernommen"] = None
    quellen: list[dict[str, Any]] = []
    for q in (roh.get("quellen") if isinstance(roh.get("quellen"), list) else [])[:10]:
        if not isinstance(q, dict):
            continue
        titel = text(q.get("titel"), 120)
        url = str(q.get("url") or "").strip()
        eid = str(q.get("entitaet") or "").strip().lower()
        if url:
            if _URL.match(url):
                quellen.append({"titel": titel or url[:120], "url": url})
        elif eid and _ENTITAET.match(eid) and entitaet_da(eid):
            quellen.append({"titel": titel or name(eid), "entitaet": eid})
        elif titel:
            quellen.append({"titel": titel})
    return {"antwort": antwort, "vorschlaege": vorschlaege, "quellen": quellen}, fehler


# ---------------------------------------------------------------- Zusammenhang für die Claude-Aufgabe

_BEFUND_FELDER = ("id", "bereich", "stufe", "titel", "text", "kosten", "kosten_kurz", "warum", "tipp", "quelle",
                  "werte", "antwort")
_VERLAUF_FELDER = ("befund", "stufe", "titel", "text", "kosten_kurz", "seit", "bis", "ende", "antwort")
_MESSUNG_WEG = ("hilfe",)  # die feste Anleitung zum Koppeln braucht die Aufgabe nicht


def befund_kontext(b: dict[str, Any]) -> dict[str, Any]:
    return {f: klein(b[f]) for f in _BEFUND_FELDER if not _leer(b.get(f))}


def befund_kurz(b: dict[str, Any]) -> dict[str, Any]:
    k = {f: b.get(f) for f in ("id", "stufe", "titel", "kosten_kurz") if not _leer(b.get(f))}
    if (b.get("antwort") or {}).get("art"):
        k["antwort"] = b["antwort"]["art"]
    return k


def bereich_kontext(b: dict[str, Any]) -> dict[str, Any]:
    """Ein Bereich mit Kennzahlen, Befunden (kurz) und Zusatzdaten (gekürzt)."""
    k: dict[str, Any] = {"key": b.get("key"), "name": b.get("name"),
                         "status": b.get("status") if b.get("aktiv", True) else "inaktiv",
                         "zusammenfassung": b.get("zusammenfassung") or ""}
    k["kennzahlen"] = [{f: z.get(f) for f in ("key", "name", "text", "vergleich", "stufe") if not _leer(z.get(f))}
                       for z in b.get("kennzahlen") or []]
    k["befunde"] = [befund_kurz(x) for x in b.get("befunde") or []]
    extra = dict(b.get("extra") or {})
    if b.get("key") == "messung":
        extra.pop("ansicht", None)  # steht als „messung“ daneben
    if extra:
        k["extra"] = klein(extra, laenge=400, liste=30)
    return k


def bereich_kurz(b: dict[str, Any]) -> dict[str, Any]:
    return {"key": b.get("key"), "name": b.get("name"),
            "status": b.get("status") if b.get("aktiv", True) else "inaktiv",
            "zusammenfassung": b.get("zusammenfassung") or "",
            "kennzahlen": [f"{z.get('name')}: {z.get('text')}" for z in b.get("kennzahlen") or []][:16]}


def messung_kontext(ansicht: dict[str, Any] | None) -> dict[str, Any]:
    """Die Heizkörper-Messung (Phase, Plan, Messpunkte, Ergebnisse) ohne die feste Anleitung zum Koppeln."""
    a = {k: v for k, v in (ansicht or {}).items() if k not in _MESSUNG_WEG}
    return klein(a, laenge=2000, liste=40)


def uebersicht_kontext(ergebnis: dict[str, Any]) -> dict[str, Any]:
    """Für allgemeine Rückfragen: Stand aller Bereiche mit Kennzahlen und die wichtigsten Befunde."""
    bereiche = ergebnis.get("bereiche") or {}
    return {
        "status": ergebnis.get("status"), "zusammenfassung": ergebnis.get("zusammenfassung"),
        "anzahl": ergebnis.get("anzahl"),
        "bereiche": [bereich_kurz(b) for b in bereiche.values()],
        "befunde": [{**befund_kurz(b), "bereich": b.get("bereich")} for b in (ergebnis.get("befunde") or [])[:40]],
    }


def befunde_liste(ergebnis: dict[str, Any]) -> list[dict[str, Any]]:
    """Kennung, Titel und Stand aller angezeigten Befunde – für Vorschläge zu jeder Rückfrage."""
    return [{**befund_kurz(b), "bereich": b.get("bereich")}
            for bereich in (ergebnis.get("bereiche") or {}).values() for b in bereich.get("befunde") or []]


def befund_finden(befund_id: str, ergebnis: dict[str, Any], alle: list[dict[str, Any]]
                  ) -> tuple[dict[str, Any] | None, bool]:
    """(Befund, angezeigt): zuerst unter den angezeigten, sonst unter allen dieses Laufs (ausgeblendet, „geändert“)."""
    for bereich in (ergebnis.get("bereiche") or {}).values():
        for b in bereich.get("befunde") or []:
            if b.get("id") == befund_id:
                return b, True
    for b in alle or []:
        if b.get("id") == befund_id:
            return b, False
    return None, False


def verlauf_kurz(e: dict[str, Any]) -> dict[str, Any]:
    return {f: klein(e.get(f), laenge=500) for f in _VERLAUF_FELDER if not _leer(e.get(f))}


def bezug_titel(bezug: dict[str, Any], ergebnis: dict[str, Any], alle: list[dict[str, Any]],
                namen: dict[str, str]) -> str:
    """Titel zur Anzeige (Befund- bzw. Bereichsname); bleibt gespeichert, falls der Befund später wegfällt."""
    if bezug.get("art") == "befund":
        b, _ = befund_finden(str(bezug.get("id") or ""), ergebnis, alle)
        return text((b or {}).get("titel"), 160)
    if bezug.get("art") == "bereich":
        return text(namen.get(str(bezug.get("id") or "")), 160)
    return "Allgemeine Frage"


def frage_kontext(a: dict[str, Any], ergebnis: dict[str, Any], alle: list[dict[str, Any]],
                  verlauf: list[dict[str, Any]], auftraege: list[dict[str, Any]]) -> dict[str, Any]:
    """Eine fällige Rückfrage mit allem, was die Claude-Aufgabe zum Beantworten braucht. ``verlauf``: Einträge aus dem
    Verlauf der Befunde (die letzten 30 Tage)."""
    bezug = a.get("bezug") or {"art": "allgemein", "id": ""}
    bereiche = ergebnis.get("bereiche") or {}
    k: dict[str, Any] = {"auftrag": a["id"], "frage": a.get("text") or "", "erstellt": a.get("erstellt"),
                         "bezug": {"art": bezug.get("art"), "id": bezug.get("id") or "",
                                   "titel": bezug.get("titel") or ""}}
    art, bid = bezug.get("art"), str(bezug.get("id") or "")
    if art == "befund":
        b, angezeigt = befund_finden(bid, ergebnis, alle)
        if b is not None:
            k["befund"] = befund_kontext(b)
            if not angezeigt:
                k["befund"]["angezeigt"] = False
        else:
            k["hinweis"] = ("Dieser Befund besteht gerade nicht mehr (inzwischen erledigt oder geändert) – sein "
                            "Verlauf steht in befund_verlauf.")
        schluessel = befund_bereich(bid)
        if schluessel in bereiche:
            k["bereich"] = bereich_kontext(bereiche[schluessel])
        k["befund_verlauf"] = [verlauf_kurz(e) for e in verlauf if e.get("befund") == bid][:8]
        if schluessel == "messung":
            k["messung"] = messung_kontext(ergebnis.get("messung"))
    elif art == "bereich":
        if bid in bereiche:
            k["bereich"] = bereich_kontext(bereiche[bid])
        else:
            k["hinweis"] = "Diesen Bereich gibt es in der Analyse gerade nicht (nicht eingerichtet)."
        if bid == "messung":
            k["messung"] = messung_kontext(ergebnis.get("messung"))
        k["bereich_verlauf"] = [verlauf_kurz(e) for e in verlauf if e.get("bereich") == bid][:30]
    else:
        k["uebersicht"] = uebersicht_kontext(ergebnis)
    schluessel_bezug = bezug_schluessel(bezug)
    k["frueher"] = [{"frage": x.get("text"), "antwort": x.get("antwort"), "beantwortet": x.get("beantwortet")}
                    for x in auftraege if x is not a and x.get("status") == "beantwortet"
                    and bezug_schluessel(x.get("bezug")) == schluessel_bezug][-3:]
    return k


# ---------------------------------------------------------------- Messwerte für die Claude-Aufgabe

def _zeile_wert(z: Any, feld: str) -> float | None:
    w = getattr(z, feld, None)
    return None if w is None else float(w)


def daten_katalog(daten: dict[str, Any], opt: dict[str, Any], name: Callable[[str], str],
                  einheit: Callable[[str], str]) -> list[dict[str, Any]]:
    """Welche Entitäten ``daten_lesen`` kennt – mit Feld der Einstellungen, Einheit und den Zeiträumen je Auflösung."""
    felder_je: dict[str, list[str]] = {}
    for key, f in FELDER.items():
        wert = opt.get(key)
        if f.art == "entitaet" and wert:
            felder_je.setdefault(str(wert), []).append(key)
        elif f.art == "entitaeten":
            for eid in ([wert] if isinstance(wert, str) else list(wert or [])):
                felder_je.setdefault(str(eid), []).append(key)
    ids: set[str] = set()
    for quelle in AUFLOESUNGEN.values():
        ids |= {e for e, zeilen in (daten.get(quelle) or {}).items() if zeilen}
    katalog = []
    for eid in sorted(ids):
        eintrag: dict[str, Any] = {"entitaet": eid, "name": name(eid)}
        if felder_je.get(eid):
            eintrag["felder"] = felder_je[eid]
        stunden = (daten.get("stunden") or {}).get(eid) or []
        zaehler_art = any(getattr(z, "delta", None) is not None for z in stunden) or \
            any(getattr(z, "delta", None) is not None for z in (daten.get("tage") or {}).get(eid) or [])
        if eid in (daten.get("verlauf") or {}) and not stunden:
            eintrag["art"] = "zustand"
        else:
            eintrag["art"] = "zaehler" if zaehler_art else "messwert"
            if e := einheit(eid):
                eintrag["einheit"] = e
        for auf, quelle in AUFLOESUNGEN.items():
            zeilen = (daten.get(quelle) or {}).get(eid) or []
            if not zeilen:
                continue
            if quelle == "verlauf":
                eintrag[auf] = [iso(zeilen[0][0]), iso(zeilen[-1][0])]
            else:
                eintrag[auf] = [iso(zeilen[0].start), iso(zeilen[-1].start)]
        if "tag" not in eintrag and stunden:
            eintrag["tag"] = "aus den Stundenwerten"
        katalog.append(eintrag)
    return katalog


def tag_aus_stunden(zeilen: list[Any]) -> list[dict[str, Any]]:
    """Stundenwerte zu Tagen zusammenfassen (Ortszeit der Zeilen): Verbrauch summiert, Messwerte gemittelt."""
    tage: dict[dt.date, list[Any]] = {}
    for z in zeilen or []:
        tage.setdefault(z.start.date(), []).append(z)
    aus = []
    for tag in sorted(tage):
        gruppe = tage[tag]
        beginn = gruppe[0].start.replace(hour=0, minute=0, second=0, microsecond=0)
        deltas = [_zeile_wert(z, "delta") for z in gruppe if getattr(z, "delta", None) is not None]
        mittel = [_zeile_wert(z, "mittel") for z in gruppe if getattr(z, "mittel", None) is not None]
        mins = [_zeile_wert(z, "minimum") for z in gruppe if getattr(z, "minimum", None) is not None]
        maxs = [_zeile_wert(z, "maximum") for z in gruppe if getattr(z, "maximum", None) is not None]
        aus.append({"start": beginn, "delta": sum(deltas) if deltas else None,
                    "mittel": sum(mittel) / len(mittel) if mittel else None,
                    "minimum": min(mins) if mins else None, "maximum": max(maxs) if maxs else None,
                    "stunden": len(gruppe)})
    return aus


def _feld(z: Any, f: str) -> Any:
    return z.get(f) if isinstance(z, dict) else getattr(z, f, None)


def zeitraum(von: Any, bis: Any, aufloesung: str, jetzt: dt.datetime) -> tuple[dt.datetime, dt.datetime, str]:
    """(von, bis, Fehler) aus „JJJJ-MM-TT“ (Tagesbeginn, bei bis: Ende des Tages) oder ISO-Zeitpunkt."""
    tz = jetzt.tzinfo

    def lesen(wert: Any, ende: bool) -> dt.datetime | None:
        s = str(wert or "").strip()
        if not s:
            return None
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
            try:
                tag = dt.date.fromisoformat(s)
            except ValueError:
                return None
            t = dt.datetime(tag.year, tag.month, tag.day, tzinfo=tz)
            return t + dt.timedelta(days=1) if ende else t
        t = zeit(s, tz)
        return t.astimezone(tz) if t is not None else None

    b = lesen(bis, True) if bis not in (None, "") else jetzt
    if b is None:
        return jetzt, jetzt, f"bis „{bis}“ – Datum JJJJ-MM-TT oder Zeitpunkt JJJJ-MM-TTThh:mm."
    v = lesen(von, False) if von not in (None, "") else b - STANDARD_ZEITRAUM.get(aufloesung, dt.timedelta(days=2))
    if v is None:
        return jetzt, jetzt, f"von „{von}“ – Datum JJJJ-MM-TT oder Zeitpunkt JJJJ-MM-TTThh:mm."
    if v >= b:
        return v, b, "von muss vor bis liegen."
    return v, b, ""


def daten_lesen(daten: dict[str, Any], eid: str, aufloesung: str, von: dt.datetime, bis: dt.datetime,
                maximal: int) -> dict[str, Any]:
    """Zeilen einer Entität im Zeitraum: Zähler mit Verbrauch je Zeile und Summe, Messwerte mit Mittel/Min/Max,
    Zustände (Verlauf) mit jedem Wechsel. Zu viele Zeilen: die neuesten, ``gekuerzt``."""
    aus: dict[str, Any] = {"entitaet": eid, "aufloesung": aufloesung, "von": iso(von), "bis": iso(bis)}
    if aufloesung == "verlauf":
        punkte = (daten.get("verlauf") or {}).get(eid) or []
        zeilen: list[dict[str, Any]] = []
        vorher = None
        for t, zustand, attr in punkte:
            if t < von:
                vorher = (zustand, attr)
                continue
            if t >= bis:
                break
            zeilen.append({"zeit": iso(t), "zustand": zustand,
                           **{k: attr[k] for k in VERLAUF_ATTRIBUTE if attr and attr.get(k) is not None}})
        if vorher is not None:
            zustand, attr = vorher
            zeilen.insert(0, {"zeit": iso(von), "zustand": zustand, "schon_vorher": True,
                              **{k: attr[k] for k in VERLAUF_ATTRIBUTE if attr and attr.get(k) is not None}})
        aus["art"] = "zustand"
    else:
        quelle = (daten.get(AUFLOESUNGEN[aufloesung]) or {}).get(eid) or []
        if aufloesung == "tag" and not quelle:
            quelle = tag_aus_stunden((daten.get("stunden") or {}).get(eid) or [])
            aus["aus_stundenwerten"] = True
        auswahl = [z for z in quelle if von <= _feld(z, "start") < bis]
        zaehler_art = any(_feld(z, "delta") is not None for z in auswahl)
        zeilen = []
        for z in auswahl:
            zeile: dict[str, Any] = {"zeit": iso(_feld(z, "start"))}
            if zaehler_art:
                d = _feld(z, "delta")
                zeile["verbrauch"] = None if d is None else round(float(d), 4)
            else:
                for f, name in (("mittel", "mittel"), ("minimum", "min"), ("maximum", "max")):
                    w = _feld(z, f)
                    if w is not None:
                        zeile[name] = round(float(w), 3)
            if isinstance(z, dict) and z.get("stunden") and z["stunden"] < 24:
                zeile["stunden"] = z["stunden"]
            zeilen.append(zeile)
        aus["art"] = "zaehler" if zaehler_art else "messwert"
        if zaehler_art:
            aus["summe"] = round(sum(z["verbrauch"] for z in zeilen if z.get("verbrauch") is not None), 4)
        else:
            mittel = [z["mittel"] for z in zeilen if z.get("mittel") is not None]
            if mittel:
                aus["mittel"] = round(sum(mittel) / len(mittel), 3)
                aus["min"] = min(z.get("min", z["mittel"]) for z in zeilen if z.get("mittel") is not None)
                aus["max"] = max(z.get("max", z["mittel"]) for z in zeilen if z.get("mittel") is not None)
    aus["anzahl"] = len(zeilen)
    if len(zeilen) > maximal:
        zeilen = zeilen[-maximal:]
        aus["gekuerzt"] = True
        aus["hinweis"] = (f"Nur die neuesten {maximal} Zeilen – für einen längeren Zeitraum eine gröbere Auflösung "
                          "(z. B. tag) oder einen kürzeren Zeitraum wählen.")
    aus["zeilen"] = zeilen
    return aus
