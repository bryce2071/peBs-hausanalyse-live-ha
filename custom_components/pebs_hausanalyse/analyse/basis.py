"""Grundlagen der Analyse: Datenmodell, Befunde, Statistik- und Zeit-Hilfen.

Dieses Paket kommt ohne Home Assistant aus. Die Integration füllt ``Daten`` mit Zuständen, Langzeitstatistiken
(Stunde, Tag, 5 Minuten) und dem Verlauf; die Module unter ``analyse`` rechnen daraus Kennzahlen und Befunde.
So lässt sich alles mit Testdaten prüfen.
"""

from __future__ import annotations

import datetime as dt
from bisect import bisect_left
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from statistics import median
from typing import Any

# ---------------------------------------------------------------- Stufen

STUFEN = ("ok", "info", "hinweis", "warnung", "alarm")
RANG = {s: i for i, s in enumerate(STUFEN)}
STUFE_TEXT = {
    "ok": "Alles in Ordnung",
    "info": "Zur Info",
    "hinweis": "Verbesserung möglich",
    "warnung": "Bitte prüfen",
    "alarm": "Störung",
}

UNGUELTIG = {"unknown", "unavailable", "none", "", "nan"}


def hoechste(stufen: Iterable[str], minimum: str = "ok") -> str:
    beste = minimum
    for s in stufen:
        if RANG.get(s, 0) > RANG[beste]:
            beste = s
    return beste


# ---------------------------------------------------------------- Zahlen und Texte


def zahl(wert: Any) -> float | None:
    """Wert als Zahl (None bei unbekannt/nicht verfügbar/kaputt)."""
    if wert is None or isinstance(wert, bool):
        return None
    if isinstance(wert, (int, float)):
        return None if math.isnan(wert) or math.isinf(wert) else float(wert)
    s = str(wert).strip()
    if s.lower() in UNGUELTIG:
        return None
    try:
        x = float(s.replace(",", "."))
    except ValueError:
        return None
    return None if math.isnan(x) or math.isinf(x) else x


def de(wert: float | None, nachkomma: int = 1, einheit: str = "") -> str:
    """Zahl deutsch formatiert: 1.234,5 kWh."""
    if wert is None:
        return "–"
    s = f"{wert:,.{nachkomma}f}".replace(",", "_").replace(".", ",").replace("_", ".")
    if nachkomma and "," in s:
        pass
    return f"{s} {einheit}".strip() if einheit else s


def prozent(wert: float | None, nachkomma: int = 0, vorzeichen: bool = False) -> str:
    if wert is None:
        return "–"
    s = de(wert * 100, nachkomma)
    if vorzeichen and wert > 0:
        s = "+" + s
    return f"{s} %"


def dauer_text(sekunden: float | None) -> str:
    if sekunden is None:
        return "–"
    minuten = int(round(sekunden / 60))
    if minuten < 60:
        return f"{minuten} min"
    stunden, rest = divmod(minuten, 60)
    if stunden < 48:
        return f"{stunden} h {rest:02d} min" if rest else f"{stunden} h"
    return f"{de(sekunden / 86400, 1)} Tage"


def aufzaehlung(teile: Sequence[str]) -> str:
    teile = [t for t in teile if t]
    if not teile:
        return ""
    if len(teile) == 1:
        return teile[0]
    return ", ".join(teile[:-1]) + " und " + teile[-1]


def mittel(werte: Iterable[float | None]) -> float | None:
    w = [x for x in werte if x is not None]
    return sum(w) / len(w) if w else None


def median_oder_none(werte: Iterable[float | None]) -> float | None:
    w = [x for x in werte if x is not None]
    return float(median(w)) if w else None


def quantil(werte: Iterable[float | None], q: float) -> float | None:
    w = sorted(x for x in werte if x is not None)
    if not w:
        return None
    pos = (len(w) - 1) * q
    unten = math.floor(pos)
    oben = math.ceil(pos)
    if unten == oben:
        return w[unten]
    return w[unten] + (w[oben] - w[unten]) * (pos - unten)


def regression(punkte: Sequence[tuple[float, float]]) -> tuple[float, float, float] | None:
    """Lineare Regression y = a + b·x → (a, b, r²) oder None bei zu wenig Punkten/Streuung."""
    if len(punkte) < 5:
        return None
    n = len(punkte)
    sx = sum(p[0] for p in punkte)
    sy = sum(p[1] for p in punkte)
    mx, my = sx / n, sy / n
    sxx = sum((p[0] - mx) ** 2 for p in punkte)
    syy = sum((p[1] - my) ** 2 for p in punkte)
    sxy = sum((p[0] - mx) * (p[1] - my) for p in punkte)
    if sxx <= 1e-9:
        return None
    b = sxy / sxx
    a = my - b * mx
    r2 = (sxy * sxy) / (sxx * syy) if syy > 1e-12 else 0.0
    return a, b, r2


def gradtage(tagesmittel: float | None, innen: float = 20.0, grenze: float = 15.0) -> float | None:
    """Gradtagzahl G20/15 eines Tages (VDI 3807): 20 − Tagesmittel, nur an Heiztagen (< 15 °C)."""
    if tagesmittel is None:
        return None
    return max(0.0, innen - tagesmittel) if tagesmittel < grenze else 0.0


# ---------------------------------------------------------------- Datenmodell


@dataclass(slots=True)
class Zeile:
    """Eine Zeile Langzeitstatistik (Stunde, Tag oder 5 Minuten).

    ``delta`` ist bei Zählern (Energie) der bereinigte Verbrauch im Zeitraum, ``mittel``/``minimum``/``maximum``
    bei Messwerten (Temperatur, Leistung, Ladestand).
    """

    start: dt.datetime
    delta: float | None = None
    mittel: float | None = None
    minimum: float | None = None
    maximum: float | None = None
    stand: float | None = None


@dataclass(slots=True)
class Zustand:
    zustand: str | None
    attr: dict[str, Any] = field(default_factory=dict)
    geaendert: dt.datetime | None = None


Punkt = tuple[dt.datetime, str, dict[str, Any] | None]


@dataclass
class Befund:
    """Ein Befund: Was ist los (text), was kostet es (kosten), warum, was tun (tipp).

    ``kosten`` ist der ganze Satz zu den Kosten, ``kosten_kurz`` der Betrag für die Titelzeile (z. B. „≈ 29 €/Jahr“).
    ``antwort`` ist die Antwort des Nutzers darauf (gewollt, geändert, Notiz) – gesetzt vom Motor.
    """

    id: str
    bereich: str
    stufe: str
    titel: str
    text: str
    warum: str = ""
    tipp: str = ""
    quelle: str = ""
    werte: dict[str, Any] = field(default_factory=dict)
    symbol: str = ""
    kosten: str = ""
    kosten_kurz: str = ""
    antwort: dict[str, Any] | None = None

    def als_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "bereich": self.bereich,
            "stufe": self.stufe,
            "titel": self.titel,
            "text": self.text,
            "kosten": self.kosten,
            "kosten_kurz": self.kosten_kurz,
            "warum": self.warum,
            "tipp": self.tipp,
            "quelle": self.quelle,
            "werte": self.werte,
            "symbol": self.symbol,
            "antwort": self.antwort,
        }


@dataclass
class Bereich:
    key: str
    name: str
    symbol: str
    kennzahlen: list[dict[str, Any]] = field(default_factory=list)
    befunde: list[Befund] = field(default_factory=list)
    zusammenfassung: str = ""
    kpi: dict[str, float | None] = field(default_factory=dict)
    aktiv: bool = True
    extra: dict[str, Any] = field(default_factory=dict)

    def kennzahl(
        self,
        key: str,
        name: str,
        wert: float | str | None,
        einheit: str = "",
        nachkomma: int = 1,
        text: str | None = None,
        symbol: str | None = None,
        vergleich: str | None = None,
        stufe: str | None = None,
    ) -> None:
        if isinstance(wert, (int, float)) and not isinstance(wert, bool):
            anzeige = text or de(float(wert), nachkomma, einheit)
            roh: Any = round(float(wert), 3)
        else:
            anzeige = text or (str(wert) if wert not in (None, "") else "–")
            roh = wert
        self.kennzahlen.append(
            {
                "key": key,
                "name": name,
                "wert": roh,
                "einheit": einheit,
                "text": anzeige,
                "symbol": symbol or "",
                "vergleich": vergleich or "",
                "stufe": stufe or "",
            }
        )

    def neu(self, id: str, stufe: str, titel: str, text: str, **weitere: Any) -> Befund:
        b = Befund(id=f"{self.key}.{id}", bereich=self.key, stufe=stufe, titel=titel, text=text, **weitere)
        self.befunde.append(b)
        return b

    @property
    def status(self) -> str:
        return hoechste((b.stufe for b in self.befunde if b.stufe != "info"), "ok")

    def als_dict(self) -> dict[str, Any]:
        befunde = sorted(self.befunde, key=lambda b: (-RANG.get(b.stufe, 0), b.titel))
        return {
            "key": self.key,
            "name": self.name,
            "symbol": self.symbol,
            "aktiv": self.aktiv,
            "status": self.status,
            "zusammenfassung": self.zusammenfassung,
            "kennzahlen": self.kennzahlen,
            "befunde": [b.als_dict() for b in befunde],
            "kpi": self.kpi,
            **({"extra": self.extra} if self.extra else {}),
        }


@dataclass
class Daten:
    """Alles, was eine Analyse braucht – von der Integration gefüllt, in Tests von Hand."""

    jetzt: dt.datetime
    cfg: dict[str, Any] = field(default_factory=dict)
    zustaende: dict[str, Zustand] = field(default_factory=dict)
    stunden: dict[str, list[Zeile]] = field(default_factory=dict)
    tage: dict[str, list[Zeile]] = field(default_factory=dict)
    fuenf: dict[str, list[Zeile]] = field(default_factory=dict)
    verlauf: dict[str, list[Punkt]] = field(default_factory=dict)
    vorhersage: list[dict[str, Any]] = field(default_factory=list)
    bereiche: dict[str, str] = field(default_factory=dict)  # entity_id → Bereich (Raum)
    etagen: dict[str, int] = field(default_factory=dict)  # Bereich → Etage (-1 Keller, 0 EG …)
    geschwister: dict[str, dict[str, str]] = field(default_factory=dict)  # Thermostat → {"temp", "komfort", …}
    lampen: dict[str, dict[str, str]] = field(default_factory=dict)  # Lampe → {"leistung", "energie"} am selben Gerät
    messung: dict[str, Any] = field(default_factory=dict)
    meta: dict[str, Any] = field(default_factory=dict)  # z. B. Zählersprünge je Entität
    _index: dict[tuple[int, str], list[dt.datetime]] = field(default_factory=dict, repr=False, compare=False)

    def _ausschnitt(self, quelle: dict[str, list[Zeile]], eid: str, start: dt.datetime, ende: dt.datetime) -> list[Zeile]:
        """Zeilen eines Zeitraums – per binärer Suche, denn die Analyse fragt dieselben Reihen tausendfach ab."""
        zeilen = quelle.get(eid) or []
        if not zeilen:
            return []
        schluessel = (id(quelle), eid)
        idx = self._index.get(schluessel)
        if idx is None or len(idx) != len(zeilen) or idx[0] is not zeilen[0].start or idx[-1] is not zeilen[-1].start:
            idx = [z.start for z in zeilen]
            if any(idx[i] > idx[i + 1] for i in range(len(idx) - 1)):
                return [z for z in zeilen if start <= z.start < ende]
            self._index[schluessel] = idx
        return zeilen[bisect_left(idx, start):bisect_left(idx, ende)]

    # ------------------------------------------------------------ Zeit

    @property
    def tz(self) -> dt.tzinfo:
        return self.jetzt.tzinfo or dt.UTC

    @property
    def heute(self) -> dt.date:
        return self.jetzt.date()

    def tagesbeginn(self, tag: dt.date) -> dt.datetime:
        return dt.datetime.combine(tag, dt.time(0), tzinfo=self.tz)

    def gestern(self) -> dt.date:
        return self.heute - dt.timedelta(days=1)

    # ------------------------------------------------------------ Konfiguration

    def c(self, key: str, standard: Any = None) -> Any:
        wert = self.cfg.get(key)
        return standard if wert in (None, "", []) else wert

    def liste(self, key: str) -> list[str]:
        wert = self.cfg.get(key)
        if not wert:
            return []
        if isinstance(wert, str):
            return [wert]
        return [str(x) for x in wert if x]

    # ------------------------------------------------------------ Zustände

    def zustand(self, eid: str | None) -> str | None:
        if not eid:
            return None
        z = self.zustaende.get(eid)
        return z.zustand if z else None

    def wert(self, eid: str | None) -> float | None:
        return zahl(self.zustand(eid))

    def attr(self, eid: str | None, key: str) -> Any:
        if not eid:
            return None
        z = self.zustaende.get(eid)
        return z.attr.get(key) if z else None

    def seit(self, eid: str | None) -> dt.datetime | None:
        z = self.zustaende.get(eid) if eid else None
        return z.geaendert if z else None

    def verfuegbar(self, eid: str | None) -> bool:
        s = self.zustand(eid)
        return s is not None and s.lower() not in UNGUELTIG

    def name(self, eid: str | None) -> str:
        if not eid:
            return "?"
        n = self.attr(eid, "friendly_name")
        return str(n) if n else eid.split(".", 1)[-1].replace("_", " ")

    def an(self, eid: str | None) -> bool:
        return (self.zustand(eid) or "").lower() in ("on", "open", "heat", "true", "home")

    # ------------------------------------------------------------ Statistik

    def summe(self, eid: str | None, start: dt.datetime, ende: dt.datetime, abdeckung: float = 0.75) -> float | None:
        """Summe der Stunden-Deltas eines Zählers im Zeitraum (None, wenn zu wenige Stunden Daten haben)."""
        if not eid:
            return None
        if not self.stunden.get(eid):
            return None
        gesamt = 0.0
        mit = 0
        soll = 0
        for z in self._ausschnitt(self.stunden, eid, start, ende):
            soll += 1
            if z.delta is not None:
                gesamt += z.delta
                mit += 1
        stunden_im_zeitraum = max(1, int(round((min(ende, self.jetzt) - start).total_seconds() / 3600)))
        if mit == 0 or mit < abdeckung * min(stunden_im_zeitraum, max(soll, 1)):
            return None
        return gesamt

    def summe_mehrere(self, eids: Iterable[str], start: dt.datetime, ende: dt.datetime) -> float | None:
        werte = [self.summe(e, start, ende) for e in eids if e]
        werte = [w for w in werte if w is not None]
        return sum(werte) if werte else None

    def tag_summe(self, eid: str | None, tag: dt.date) -> float | None:
        if not eid:
            return None
        start = self.tagesbeginn(tag)
        ende = start + dt.timedelta(days=1)
        if eid in self.stunden and self.stunden[eid] and self.stunden[eid][0].start <= start:
            return self.summe(eid, start, ende)
        for z in self.tage.get(eid, []):
            if z.start.astimezone(self.tz).date() == tag:
                return z.delta
        return self.summe(eid, start, ende)

    def heute_bisher(self, eid: str | None) -> float | None:
        return self.summe(eid, self.tagesbeginn(self.heute), self.jetzt, abdeckung=0.5) if eid else None

    def mittelwert(self, eid: str | None, start: dt.datetime, ende: dt.datetime) -> float | None:
        if not eid:
            return None
        return mittel(z.mittel for z in self._ausschnitt(self.stunden, eid, start, ende))

    def tag_mittel(self, eid: str | None, tag: dt.date) -> float | None:
        if not eid:
            return None
        start = self.tagesbeginn(tag)
        ende = start + dt.timedelta(days=1)
        werte = [z.mittel for z in self._ausschnitt(self.stunden, eid, start, ende) if z.mittel is not None]
        if len(werte) >= 12:
            return sum(werte) / len(werte)
        for z in self.tage.get(eid, []):
            if z.start.astimezone(self.tz).date() == tag:
                return z.mittel
        return sum(werte) / len(werte) if werte else None

    def tag_maximum(self, eid: str | None, tag: dt.date) -> float | None:
        if not eid:
            return None
        start = self.tagesbeginn(tag)
        ende = start + dt.timedelta(days=1)
        werte = [z.maximum for z in self._ausschnitt(self.stunden, eid, start, ende) if z.maximum is not None]
        if werte:
            return max(werte)
        for z in self.tage.get(eid, []):
            if z.start.astimezone(self.tz).date() == tag:
                return z.maximum
        return None

    def tagesreihe(self, eid: str | None, tage: int, art: str = "summe", bis: dt.date | None = None) -> list[tuple[dt.date, float | None]]:
        """Werte der letzten ``tage`` abgeschlossenen Tage (älteste zuerst), standardmäßig bis gestern."""
        ende = bis or self.gestern()
        reihe = []
        for i in range(tage - 1, -1, -1):
            tag = ende - dt.timedelta(days=i)
            if art == "summe":
                reihe.append((tag, self.tag_summe(eid, tag)))
            elif art == "max":
                reihe.append((tag, self.tag_maximum(eid, tag)))
            else:
                reihe.append((tag, self.tag_mittel(eid, tag)))
        return reihe

    def stundenzeilen(self, eid: str | None, start: dt.datetime, ende: dt.datetime | None = None) -> list[Zeile]:
        if not eid:
            return []
        ende = ende or self.jetzt + dt.timedelta(hours=1)
        return self._ausschnitt(self.stunden, eid, start, ende)

    def fuenfzeilen(self, eid: str | None, start: dt.datetime, ende: dt.datetime | None = None) -> list[Zeile]:
        if not eid:
            return []
        ende = ende or self.jetzt + dt.timedelta(minutes=5)
        return self._ausschnitt(self.fuenf, eid, start, ende)

    # ------------------------------------------------------------ Verlauf

    def segmente(self, eid: str | None, start: dt.datetime, ende: dt.datetime | None = None) -> list[tuple[dt.datetime, dt.datetime, str, dict[str, Any] | None]]:
        """Verlauf als Abschnitte (von, bis, Zustand, Attribute) innerhalb [start, ende)."""
        if not eid:
            return []
        ende = ende or self.jetzt
        punkte = self.verlauf.get(eid) or []
        if not punkte:
            z = self.zustaende.get(eid)
            if z and z.zustand is not None:
                return [(max(start, z.geaendert or start), ende, z.zustand, z.attr)]
            return []
        ergebnis = []
        for i, (zeit, zust, attr) in enumerate(punkte):
            bis = punkte[i + 1][0] if i + 1 < len(punkte) else ende
            von = max(zeit, start)
            bis = min(bis, ende)
            if bis > von:
                ergebnis.append((von, bis, zust, attr))
        return ergebnis

    def dauer(self, eid: str | None, start: dt.datetime, ende: dt.datetime | None = None, werte: Iterable[str] = ("on",)) -> float:
        wset = {w.lower() for w in werte}
        return sum((b - v).total_seconds() for v, b, z, _ in self.segmente(eid, start, ende) if (z or "").lower() in wset)

    def einschaltungen(self, eid: str | None, start: dt.datetime, ende: dt.datetime | None = None, werte: Iterable[str] = ("on",), luecke_s: float = 0) -> list[tuple[dt.datetime, dt.datetime]]:
        """Abschnitte, in denen die Entität an war (benachbarte Abschnitte mit kleiner Lücke zusammengefasst)."""
        wset = {w.lower() for w in werte}
        laeufe: list[list[dt.datetime]] = []
        for v, b, z, _ in self.segmente(eid, start, ende):
            if (z or "").lower() not in wset:
                continue
            if laeufe and (v - laeufe[-1][1]).total_seconds() <= luecke_s:
                laeufe[-1][1] = b
            else:
                laeufe.append([v, b])
        return [(a, b) for a, b in laeufe]

    def attr_reihe(self, eid: str | None, key: str, start: dt.datetime, ende: dt.datetime | None = None) -> list[tuple[dt.datetime, dt.datetime, float | None]]:
        return [(v, b, zahl((a or {}).get(key))) for v, b, _, a in self.segmente(eid, start, ende)]

    def zustand_reihe(self, eid: str | None, start: dt.datetime, ende: dt.datetime | None = None) -> list[tuple[dt.datetime, dt.datetime, float | None]]:
        return [(v, b, zahl(z)) for v, b, z, _ in self.segmente(eid, start, ende)]


def wert_um(reihe: Sequence[tuple[dt.datetime, dt.datetime, float | None]], zeit: dt.datetime) -> float | None:
    for v, b, w in reihe:
        if v <= zeit < b:
            return w
    return None


def raster(start: dt.datetime, ende: dt.datetime, schritt_min: int = 10) -> list[dt.datetime]:
    zeiten = []
    t = start
    schritt = dt.timedelta(minutes=schritt_min)
    while t < ende:
        zeiten.append(t)
        t += schritt
    return zeiten
