"""Wärmepumpe genauer gemessen: Wärme aus Durchfluss × Spreizung (mit Glykol), Abgleich der Strommessungen mit dem
Netzzähler, physikalische Grenze der Arbeitszahl und Effizienz je Kelvin Vorlauf.

Gerechnet wird mit den 5-Minuten-Mittelwerten der Langzeitstatistik und dem Verlauf von Verdichter, Warmwasser und
Abtauen. Leistungen kommen aus der Statistik in W (die Integration fordert sie so an), Volumenströme in L/min.
"""

from __future__ import annotations

import datetime as dt
import math
from bisect import bisect_right
from dataclasses import dataclass
from typing import Any

from .basis import Daten, de, quantil

SCHRITT = dt.timedelta(minutes=5)
TAGE = 8

# Volumetrische Wärmekapazität (Dichte × spezifische Wärme) von Wasser bei etwa 40 °C in kJ/(L·K)
WASSER_RHO_CP = 4.15
WAERMETRAEGER = ("wasser", "propylenglykol", "ethylenglykol")
TRAEGER_NAME = {"wasser": "Wasser", "propylenglykol": "Propylenglykol", "ethylenglykol": "Ethylenglykol"}
# Glykol-Wasser-Gemische: volumetrische Wärmekapazität relativ zu Wasser bei etwa 40 °C je Volumenanteil Glykol.
# Richtwerte nach ASHRAE-Tabellen und Herstellerdaten (Propylenglykol z. B. DOWFROST/Antifrogen L, Ethylenglykol
# z. B. Antifrogen N). Ethylenglykol senkt die Wärmekapazität stärker als Propylenglykol.
GLYKOL: dict[str, tuple[tuple[float, float], ...]] = {
    "propylenglykol": ((0, 1.0), (20, 0.975), (30, 0.96), (40, 0.935), (50, 0.91), (60, 0.88)),
    "ethylenglykol": ((0, 1.0), (20, 0.94), (30, 0.90), (40, 0.86), (50, 0.82), (60, 0.78)),
}
# Sehr gute Wärmepumpen erreichen gut die Hälfte der Carnot-Arbeitszahl (mit 3 K Abstand zum Vorlauf beim
# Verflüssigen und 6 K unter der Außenluft bzw. −3 °C bei Sole beim Verdampfen). Darüber ist ein Wert nicht plausibel.
ETA_MAX = 0.6
PLAUSIBEL_SPIELRAUM = 1.15

VOLUMEN_FAKTOR = {"l/min": 1.0, "m³/h": 1000 / 60, "m3/h": 1000 / 60, "l/h": 1 / 60, "l/s": 60.0, "gal/min": 3.785411784}
LEISTUNG_FAKTOR = {"w": 0.001, "kw": 1.0, "mw": 1000.0}


# ---------------------------------------------------------------- Wärmeträger und Einheiten


def traeger_faktor(art: str | None, anteil: float | None) -> float:
    """Wärmekapazität des Wärmeträgers relativ zu Wasser (1,0 bei Wasser)."""
    tabelle = GLYKOL.get(str(art or "wasser"))
    if not tabelle:
        return 1.0
    a = max(0.0, min(60.0, float(anteil) if anteil is not None else 30.0))
    for (x0, y0), (x1, y1) in zip(tabelle, tabelle[1:]):
        if a <= x1:
            return y0 + (y1 - y0) * (a - x0) / (x1 - x0)
    return tabelle[-1][1]


def traeger_text(art: str | None, anteil: float | None) -> str:
    if art in GLYKOL:
        return f"{TRAEGER_NAME[str(art)]} {de(float(anteil) if anteil is not None else 30.0, 0)} %"
    return "Wasser"


def waermeleistung_kw(volumen_l_min: float | None, vorlauf: float | None, ruecklauf: float | None, faktor: float = 1.0) -> float | None:
    """Wärmeleistung aus Volumenstrom und Spreizung: V̇ · ρ·c · (Vorlauf − Rücklauf)."""
    if volumen_l_min is None or vorlauf is None or ruecklauf is None:
        return None
    return volumen_l_min / 60.0 * WASSER_RHO_CP * faktor * (vorlauf - ruecklauf)


def volumen_l_min(wert: float | None, einheit: Any) -> float | None:
    if wert is None:
        return None
    return wert * VOLUMEN_FAKTOR.get(str(einheit or "L/min").strip().lower(), 1.0)


def leistung_kw(wert: float | None, einheit: Any) -> float | None:
    """Leistung eines Zustands in kW – ohne Einheit gilt W (wie bei den meisten Zählern)."""
    if wert is None:
        return None
    return wert * LEISTUNG_FAKTOR.get(str(einheit or "W").strip().lower(), 0.001)


def cop_grenze(vorlauf: float | None, aussen: float | None, luft: bool = True) -> float | None:
    """Höchste plausible Arbeitszahl bei diesem Vorlauf und dieser Außentemperatur (sehr gute Wärmepumpe)."""
    if vorlauf is None or (luft and aussen is None):
        return None
    warm = vorlauf + 3.0 + 273.15
    kalt = ((aussen if aussen is not None else 0.0) - 6.0 if luft else -3.0) + 273.15
    return ETA_MAX * warm / max(10.0, warm - kalt)


# ---------------------------------------------------------------- 5-Minuten-Raster


class _An:
    """Zeiten, in denen eine Entität „on“ war – schnell nach Anteilen je Zeitraum abfragbar."""

    def __init__(self, D: Daten, eid: str | None, start: dt.datetime) -> None:
        self.iv = [(v, b) for v, b, z, _ in D.segmente(eid, start) if (z or "").lower() == "on"] if eid else []
        self.starts = [v for v, _ in self.iv]

    def anteil(self, s: dt.datetime, e: dt.datetime) -> float:
        if not self.iv:
            return 0.0
        i = max(0, bisect_right(self.starts, s) - 1)
        gesamt = 0.0
        while i < len(self.iv) and self.iv[i][0] < e:
            v, b = self.iv[i]
            x, y = max(v, s), min(b, e)
            if y > x:
                gesamt += (y - x).total_seconds()
            i += 1
        return gesamt / (e - s).total_seconds()


@dataclass(slots=True)
class Slot:
    start: dt.datetime
    modus: str  # heizen | warmwasser | abtauen | aus | wechsel
    waerme_kw: float | None
    zaehler_kw: float | None
    steuerung_kw: float | None
    vorlauf: float | None
    spreizung: float | None
    aussen: float | None
    netz_kw: float | None
    pv_kw: float | None
    wallbox_kw: float | None
    soc: float | None
    ruhig: bool  # ohne Warmwasser und Abtauen kurz davor (Restwärme verfälscht die Spreizung)


def _mittel(D: Daten, eid: str | None, start: dt.datetime) -> dict[dt.datetime, float]:
    return {z.start: z.mittel for z in D.fuenfzeilen(eid, start) if z.mittel is not None} if eid else {}


def _summe_listen(D: Daten, eids: list[str], start: dt.datetime) -> dict[dt.datetime, float] | None:
    if not eids:
        return None
    reihen = [_mittel(D, e, start) for e in eids]
    zeiten = set().union(*(r.keys() for r in reihen))
    return {t: sum(r.get(t, 0.0) for r in reihen) for t in zeiten}


def slots(D: Daten, tage: int = TAGE) -> list[Slot]:
    """5-Minuten-Abschnitte der letzten Tage mit Betriebsart, Wärme- und Stromleistung (kW)."""
    volumen_eid = D.c("wp_volumenstrom")
    if not volumen_eid or not D.c("wp_vorlauf") or not D.c("wp_ruecklauf"):
        return []
    start = D.jetzt - dt.timedelta(days=tage)
    faktor = traeger_faktor(D.c("waermetraeger"), D.c("glykol_anteil"))
    volumen = _mittel(D, volumen_eid, start)
    if not volumen:
        return []
    vorlauf = _mittel(D, D.c("wp_vorlauf"), start)
    ruecklauf = _mittel(D, D.c("wp_ruecklauf"), start)
    zaehler = _mittel(D, D.c("wp_leistung"), start)
    steuerung = _mittel(D, D.c("wp_inverter"), start)
    aussen = _mittel(D, D.c("aussentemp"), start)
    netz = _mittel(D, D.c("netz_leistung"), start) if D.c("netz_leistung") else None
    pv = _summe_listen(D, D.liste("pv_leistung"), start)
    wallbox = _mittel(D, D.c("wallbox_leistung"), start) if D.c("wallbox_leistung") else None
    soc = _mittel(D, D.c("akku_soc"), start) if D.c("akku_soc") else None
    verdichter = _An(D, D.c("verdichter"), start - dt.timedelta(minutes=20))
    ww = _An(D, D.c("wp_ww_betrieb"), start - dt.timedelta(minutes=20))
    abt = _An(D, D.c("abtauen"), start - dt.timedelta(minutes=20))
    ergebnis: list[Slot] = []
    for t in sorted(volumen):
        e = t + SCHRITT
        a_v, a_ww, a_ab = verdichter.anteil(t, e), ww.anteil(t, e), abt.anteil(t, e)
        if a_ab > 0:
            modus = "abtauen"
        elif a_v < 0.01:
            modus = "aus"
        elif a_v > 0.99 and a_ww > 0.99:
            modus = "warmwasser"
        elif a_v > 0.99 and a_ww < 0.01:
            modus = "heizen"
        else:
            modus = "wechsel"
        ruhig = ww.anteil(t - dt.timedelta(minutes=15), t) == 0 and abt.anteil(t - dt.timedelta(minutes=10), t) == 0
        q = waermeleistung_kw(volumen[t], vorlauf.get(t), ruecklauf.get(t), faktor) if a_v > 0 else 0.0
        z = zaehler.get(t)
        s = steuerung.get(t)
        vl, rl = vorlauf.get(t), ruecklauf.get(t)
        ergebnis.append(Slot(
            start=t, modus=modus, waerme_kw=q,
            zaehler_kw=abs(z) / 1000 if z is not None else None,
            steuerung_kw=abs(s) / 1000 if s is not None else None,
            vorlauf=vl, spreizung=vl - rl if vl is not None and rl is not None else None, aussen=aussen.get(t),
            netz_kw=netz.get(t) / 1000 if netz and netz.get(t) is not None else None,
            pv_kw=pv.get(t, 0.0) / 1000 if pv is not None else None,
            wallbox_kw=wallbox.get(t) / 1000 if wallbox and wallbox.get(t) is not None else None,
            soc=soc.get(t) if soc else None,
            ruhig=ruhig,
        ))
    return ergebnis


# ---------------------------------------------------------------- Statistik-Hilfen


def _ols(xs: list[float], ys: list[float]) -> tuple[float, float, float, float] | None:
    """y = a + b·x → (a, b, r², Standardfehler von b)."""
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    if sxx <= 1e-12 or syy <= 1e-12:
        return None
    b = sxy / sxx
    a = my - b * mx
    ssr = sum((y - a - b * x) ** 2 for x, y in zip(xs, ys))
    se = math.sqrt(ssr / max(1, n - 2) / sxx)
    return a, b, sxy * sxy / (sxx * syy), se


def _ols2(rows: list[tuple[float, float, float]]) -> tuple[float, float, float, float, float] | None:
    """y = a + b·x1 + c·x2 → (a, b, c, r², Standardfehler von b)."""
    n = len(rows)
    if n < 5:
        return None
    m1 = sum(r[0] for r in rows) / n
    m2 = sum(r[1] for r in rows) / n
    my = sum(r[2] for r in rows) / n
    s11 = sum((r[0] - m1) ** 2 for r in rows)
    s22 = sum((r[1] - m2) ** 2 for r in rows)
    s12 = sum((r[0] - m1) * (r[1] - m2) for r in rows)
    s1y = sum((r[0] - m1) * (r[2] - my) for r in rows)
    s2y = sum((r[1] - m2) * (r[2] - my) for r in rows)
    syy = sum((r[2] - my) ** 2 for r in rows)
    det = s11 * s22 - s12 * s12
    if det <= 1e-12 or syy <= 1e-12:
        return None
    b = (s1y * s22 - s2y * s12) / det
    c = (s2y * s11 - s1y * s12) / det
    a = my - b * m1 - c * m2
    ssr = sum((r[2] - a - b * r[0] - c * r[1]) ** 2 for r in rows)
    se = math.sqrt(ssr / max(1, n - 3) * s22 / det)
    return a, b, c, 1 - ssr / syy, se


def _streuung(werte: list[float]) -> float:
    if len(werte) < 2:
        return 0.0
    m = sum(werte) / len(werte)
    return math.sqrt(sum((w - m) ** 2 for w in werte) / (len(werte) - 1))


# ---------------------------------------------------------------- Abgleich mit dem Netzzähler


def netz_abgleich(liste: list[Slot]) -> dict[str, Any] | None:
    """Folgt der Netzbezug der Wärmepumpe? Änderungen des Netzbezugs von 5 Minuten zu 5 Minuten gegen die Änderungen
    der Strommessungen der Wärmepumpe – nur ohne PV, ohne Autoladen und ohne Akku. Faktor ≈ 1: die Messung stimmt."""
    paare: list[tuple[float, float | None, float | None]] = []
    for a, b in zip(liste, liste[1:]):
        if b.start - a.start != SCHRITT:
            continue
        if any(s.netz_kw is None or s.netz_kw < 0.05 for s in (a, b)):
            continue  # ohne Netzbezug (z. B. Akku deckt alles) zeigt der Netzzähler die Wärmepumpe nicht
        if any(s.pv_kw is not None and s.pv_kw > 0.03 for s in (a, b)):
            continue
        if any(s.wallbox_kw is not None and s.wallbox_kw > 0.05 for s in (a, b)):
            continue
        if a.soc is not None and b.soc is not None and abs(b.soc - a.soc) >= 0.15:
            continue
        dz = b.zaehler_kw - a.zaehler_kw if a.zaehler_kw is not None and b.zaehler_kw is not None else None
        ds = b.steuerung_kw - a.steuerung_kw if a.steuerung_kw is not None and b.steuerung_kw is not None else None
        paare.append((b.netz_kw - a.netz_kw, dz, ds))  # type: ignore[operator]
    ergebnis: dict[str, Any] = {}
    for i, quelle in ((1, "zaehler"), (2, "steuerung")):
        xs = [p[i] for p in paare if p[i] is not None]
        ys = [p[0] for p in paare if p[i] is not None]
        if len(xs) < 48 or _streuung(xs) < 0.08:  # type: ignore[arg-type]
            continue
        r = _ols(xs, ys)  # type: ignore[arg-type]
        if r is None:
            continue
        ergebnis[quelle] = {"faktor": abs(r[1]), "r2": r[2], "n": len(xs)}
    return ergebnis or None


def bestaetigt(abgleich: dict[str, Any] | None, quelle: str) -> bool:
    e = (abgleich or {}).get(quelle)
    return bool(e) and e["r2"] >= 0.4 and 0.8 <= e["faktor"] <= 1.2


def widerlegt(abgleich: dict[str, Any] | None, quelle: str) -> bool:
    e = (abgleich or {}).get(quelle)
    return bool(e) and e["r2"] >= 0.4 and not 0.8 <= e["faktor"] <= 1.2


# ---------------------------------------------------------------- Bilanz und Plausibilität


def bilanz(D: Daten, liste: list[Slot], tage: int = 7) -> dict[str, Any] | None:
    """Wärme (Durchfluss × Spreizung und laut Steuerung) und Strom (Zähler, Steuerung) der letzten Tage."""
    ende = D.jetzt.replace(minute=0, second=0, microsecond=0)
    start = ende - dt.timedelta(days=tage)
    teil = [s for s in liste if start <= s.start < ende]
    soll = int((ende - start) / SCHRITT)
    if len(teil) < 0.7 * soll:
        return None
    w_fluss = sum((s.waerme_kw or 0.0) for s in teil) / 12
    zaehler = [s.zaehler_kw for s in teil if s.zaehler_kw is not None]
    steuerung = [s.steuerung_kw for s in teil if s.steuerung_kw is not None]
    s_zaehler = sum(zaehler) / 12 * len(teil) / len(zaehler) if len(zaehler) >= 0.7 * len(teil) else None
    s_steuerung = sum(steuerung) / 12 * len(teil) / len(steuerung) if len(steuerung) >= 0.7 * len(teil) else None
    w_isg = None
    eids = [e for e in (D.c("wp_waerme_heizen"), D.c("wp_waerme_ww")) if e]
    if eids:
        werte = [D.summe(e, start, ende) for e in eids]
        if all(w is not None for w in werte):
            w_isg = sum(werte)  # type: ignore[arg-type]
    # Grenze der Arbeitszahl, gewichtet mit der Wärme der Abschnitte mit laufendem Verdichter
    luft = bool(D.c("wp_luft", True))
    gew = [(s.waerme_kw, cop_grenze(s.vorlauf, s.aussen, luft)) for s in teil if s.modus in ("heizen", "warmwasser")
           and s.waerme_kw and s.waerme_kw > 0.3]
    gew = [(w, g) for w, g in gew if g is not None]
    grenze = sum(w * g for w, g in gew) / sum(w for w, _ in gew) if gew else None
    heizen = [s for s in teil if s.modus == "heizen"]
    vorlaeufe = [s.vorlauf for s in heizen if s.vorlauf is not None]
    spreizungen = [s.spreizung for s in heizen if s.ruhig and s.spreizung is not None]
    aussen = [s.aussen for s in teil if s.aussen is not None]
    return {
        "tage": tage, "start": start, "ende": ende,
        "waerme_fluss": w_fluss, "waerme_isg": w_isg, "strom_zaehler": s_zaehler, "strom_steuerung": s_steuerung,
        "grenze": grenze,
        "vorlauf": sum(vorlaeufe) / len(vorlaeufe) if vorlaeufe else None,
        "spreizung": sum(spreizungen) / len(spreizungen) if spreizungen else None,
        "aussen": sum(aussen) / len(aussen) if aussen else None,
        "heizstunden": len(heizen) / 12,
    }


# ---------------------------------------------------------------- Effizienz je Kelvin Vorlauf


def effizienz_je_kelvin(liste: list[Slot], strom: str) -> dict[str, Any] | None:
    """Wie stark die Arbeitszahl mit dem Vorlauf sinkt – aus den Heizabschnitten (ohne Abtauen, Warmwasser und die
    Minuten danach). Konstante Messfehler (Durchfluss, Glykol, Inverter) kürzen sich hier heraus."""
    punkte = []
    for s in liste:
        p = s.zaehler_kw if strom == "zaehler" else s.steuerung_kw
        if s.modus != "heizen" or not s.ruhig or s.vorlauf is None or s.aussen is None:
            continue
        if s.waerme_kw is None or s.waerme_kw < 0.5 or p is None or p < 0.2:
            continue
        punkte.append((s.vorlauf, s.aussen, s.waerme_kw / p, s.waerme_kw, p))
    if len(punkte) < 96:
        return None
    mitte = quantil([p[2] for p in punkte], 0.5) or 0.0
    punkte = [p for p in punkte if 0.5 * mitte <= p[2] <= 2.0 * mitte]
    vorlauf = [p[0] for p in punkte]
    aussen = [p[1] for p in punkte]
    if len(punkte) < 96 or (quantil(vorlauf, 0.9) or 0) - (quantil(vorlauf, 0.1) or 0) < 4.0:
        return None
    mit_aussen = (quantil(aussen, 0.9) or 0) - (quantil(aussen, 0.1) or 0) >= 2.0
    c = 0.0  # Einfluss der Außentemperatur auf ln(Arbeitszahl) je Kelvin
    if mit_aussen:
        r = _ols2([(p[0], p[1], math.log(p[2])) for p in punkte])
        if r is None:
            return None
        b, c, r2, se = r[1], r[2], r[3], r[4]
    else:
        r1 = _ols(vorlauf, [math.log(p[2]) for p in punkte])
        if r1 is None:
            return None
        b, r2, se = r1[1], r1[2], r1[3]
    prozent = (math.exp(-b) - 1) * 100  # so viel höher ist die Arbeitszahl je Kelvin weniger Vorlauf
    if b >= 0 or abs(b) < 2 * se or not 0.3 <= prozent <= 6.0:
        return None
    # Tabelle: Arbeitszahl je 5-K-Stufe Vorlauf (mit der Wärme gewichtet), relativ zur häufigsten Stufe – auf die
    # mittlere Außentemperatur umgerechnet, sonst stecken kältere Stunden (höherer Vorlauf) doppelt drin
    bezug_aussen = quantil(aussen, 0.5) or 0.0
    stufen: dict[int, list[float]] = {}
    for vl, ta, _, q, p in punkte:
        k = int(vl // 5 * 5)
        x = stufen.setdefault(k, [0, 0.0, 0.0])
        x[0] += 1
        x[1] += q * math.exp(-c * (ta - bezug_aussen))
        x[2] += p
    haeufig = max(stufen, key=lambda k: stufen[k][0])
    bezug = stufen[haeufig][1] / stufen[haeufig][2]
    tabelle = [{"von": k, "bis": k + 5, "stunden": round(n / 12, 1), "cop": round(q / p, 2), "relativ": round(q / p / bezug, 3)}
               for k, (n, q, p) in sorted(stufen.items()) if n >= 12]
    return {"prozent_je_k": prozent, "r2": r2, "n": len(punkte), "stunden": len(punkte) / 12, "mit_aussen": mit_aussen,
            "aussen": bezug_aussen if mit_aussen else None, "strom": strom, "stufen": tabelle}


# ---------------------------------------------------------------- Jetzt


def jetzt(D: Daten) -> dict[str, Any]:
    """Wärmeleistung und geschätzte Arbeitszahl im Moment."""
    faktor = traeger_faktor(D.c("waermetraeger"), D.c("glykol_anteil"))
    vs = D.c("wp_volumenstrom")
    an = D.an(D.c("verdichter")) if D.c("verdichter") else None
    abt = D.an(D.c("abtauen"))
    ww = D.an(D.c("wp_ww_betrieb"))
    v = volumen_l_min(D.wert(vs), D.attr(vs, "unit_of_measurement")) if vs else None
    q = waermeleistung_kw(v, D.wert(D.c("wp_vorlauf")), D.wert(D.c("wp_ruecklauf")), faktor) if an is not False else None
    ps = leistung_kw(D.wert(D.c("wp_inverter")), D.attr(D.c("wp_inverter"), "unit_of_measurement")) if D.c("wp_inverter") else None
    pz = leistung_kw(D.wert(D.c("wp_leistung")), D.attr(D.c("wp_leistung"), "unit_of_measurement")) if D.c("wp_leistung") else None
    pz = abs(pz) if pz is not None else None
    ps = abs(ps) if ps is not None else None
    basis = ps if ps is not None else pz
    cop = None
    if an and not abt and q is not None and q >= 0.3 and basis is not None and basis >= 0.2:
        cop = q / basis
    modus = "abtauen" if abt else "warmwasser" if ww and an else "heizen" if an else "aus"
    return {"waerme_kw": 0.0 if an is False else q, "cop": cop, "steuerung_kw": ps, "zaehler_kw": pz, "basis": "steuerung" if ps is not None else "zaehler",
            "volumen": v, "modus": modus, "faktor": faktor}


def auswerten(D: Daten) -> dict[str, Any]:
    """Alles zusammen für die Analyse der Wärmepumpe."""
    liste = slots(D)
    abgleich = netz_abgleich(liste) if liste else None
    if bestaetigt(abgleich, "zaehler") or (not bestaetigt(abgleich, "steuerung") and any(s.zaehler_kw for s in liste)):
        strom = "zaehler"
    else:
        strom = "steuerung"
    return {
        "aktiv": bool(liste),
        "jetzt": jetzt(D),
        "abgleich": abgleich,
        "bilanz": bilanz(D, liste) if liste else None,
        "effizienz": effizienz_je_kelvin(liste, strom) if liste else None,
        "strom": strom,
        "faktor": traeger_faktor(D.c("waermetraeger"), D.c("glykol_anteil")),
        "traeger": traeger_text(D.c("waermetraeger"), D.c("glykol_anteil")),
    }
