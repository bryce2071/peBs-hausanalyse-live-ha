"""Haushaltsgeräte: Läufe von Waschmaschine, Trockner und Spülmaschine, Kühlschrank, weitere Geräte mit Messsteckdose."""

from __future__ import annotations

import datetime as dt
import math
from typing import Any

from . import vergleich as V
from .basis import Bereich, Daten, Zeile, aufzaehlung, de, mittel, prozent, zahl
from .energie import (
    GERAETE_NAMEN,
    bestes_fenster,
    geraet_slug,
    preis,
    stunden_des_tages,
    ueberschuss_je_stunde,
    ueberschuss_zeiten,
)
from .kosten import ct, euro, kurz

KEY = "geraete"

# Erkennung eines Laufs aus 5-Minuten-Werten: Schwelle je 5 min, erlaubte Pause, Mindestenergie
LAUF = {
    "waschmaschine": {"schwelle": 0.004, "pause_min": 20, "min_kwh": 0.15},
    "trockner": {"schwelle": 0.01, "pause_min": 15, "min_kwh": 0.3},
    "geschirrspueler": {"schwelle": 0.004, "pause_min": 50, "min_kwh": 0.25},
}
JE_WOCHE = {
    "waschmaschine": lambda p: V.waschgaenge_jahr(p) / 52,
    "trockner": lambda p: V.TROCKNER_JAHR / 52,
    "geschirrspueler": lambda p: V.SPUELGAENGE_JAHR / 52,
}
QUELLEN = {"waschmaschine": V.WASCH_QUELLE, "trockner": V.TROCKNER_QUELLE, "geschirrspueler": V.SPUEL_QUELLE}
# Gerätedaten: Einheit des Verbrauchs laut Energielabel und wie man ihn vom Label abliest
ETIKETT = {
    "kuehlschrank": ("kWh/Jahr", "Energieverbrauch in kWh/Jahr vom EU-Energielabel"),
    "waschmaschine": ("kWh je Lauf", "Eco 40-60: Label-Wert je 100 Zyklen ÷ 100 (altes Label: kWh/Jahr ÷ 220)"),
    "geschirrspueler": ("kWh je Lauf", "Eco: Label-Wert je 100 Zyklen ÷ 100 (altes Label: kWh/Jahr ÷ 280)"),
    "trockner": ("kWh je Lauf", "je Trocknung Baumwolle voll (altes Label: kWh/Jahr ÷ 160)"),
}
ETIKETT_WEITERE = ("kWh/Jahr", "nur falls auf Energielabel oder Datenblatt angegeben, z. B. bei Gefriertruhe oder Weinkühlschrank")
LAUF_TEXT = {
    "waschmaschine": ("Wäsche", "Der Strom geht fast nur ins Aufheizen: 60/90-°C-Wäschen und Kurzprogramme mit hoher Temperatur kosten viel.",
                      "Normal verschmutzte Wäsche mit 30–40 °C bzw. Eco 40–60 waschen.", "mdi:thermometer-water"),
    "geschirrspueler": ("Spülgang", "Auto-, Intensiv- und Kurzprogramme heizen stärker auf.",
                        "Eco-Programm wählen – es dauert länger, braucht aber am wenigsten.", "mdi:dishwasher-alert"),
    "trockner": ("Trocknung", "Entweder ist es ein Kondens-/Ablufttrockner oder das Flusensieb/der Wärmetauscher ist zugesetzt.",
                 "Flusensieb und Wärmetauscher reinigen; Wäsche vorher gut schleudern (1.400 U/min).", "mdi:tumble-dryer-alert"),
}
GERAETEDATEN_TIPP = ("Genauer wird der Vergleich mit dem eigenen Gerät: in der Karte unter Haushaltsgeräte → „Gerätedaten und "
                     "Typenschilder“ Hersteller, Modell und den Verbrauch laut Energielabel eintragen oder das Typenschild fotografieren.")

# Sonnenstrom: Ein Lauf gilt als verschiebbar, wenn der Überschuss in einem gleich langen Zeitfenster am selben oder
# nächsten Tag mindestens 80 % davon gedeckt hätte (Rest kurz aus dem Akku). Mit Sonnenstrom lief er, wenn mindestens die
# Hälfte seines Stroms in Stunden mit Einspeisung fiel.
DECKUNG = 0.8
MIT_SONNE = 0.5
UEBERSCHUSS_TAGE = 14


def _stunde(zeit: dt.datetime) -> dt.datetime:
    return zeit.replace(minute=0, second=0, microsecond=0)


def laeufe(zeilen: list[Zeile], schwelle: float, pause_min: float, min_kwh: float, schritt_min: int = 5) -> list[dict[str, Any]]:
    """Zusammenhängende Läufe eines Geräts aus Verbrauchswerten je Zeitschritt (mit dem Verbrauch je Stunde)."""
    gefunden: list[dict[str, Any]] = []
    aktuell: dict[str, Any] | None = None
    schritt = dt.timedelta(minutes=schritt_min)

    def buchen(z: Zeile, kwh: float) -> None:
        assert aktuell is not None
        aktuell["kwh"] += kwh
        stunde = _stunde(z.start)
        aktuell["je_stunde"][stunde] = aktuell["je_stunde"].get(stunde, 0.0) + kwh

    for z in zeilen:
        if z.delta is None:
            continue
        if z.delta >= schwelle:
            if aktuell and (z.start - aktuell["ende"]).total_seconds() <= pause_min * 60:
                aktuell["ende"] = z.start + schritt
            else:
                if aktuell:
                    gefunden.append(aktuell)
                aktuell = {"start": z.start, "ende": z.start + schritt, "kwh": 0.0, "je_stunde": {}}
            buchen(z, z.delta)
        elif aktuell and z.start < aktuell["ende"] + dt.timedelta(minutes=pause_min):
            buchen(z, max(0.0, z.delta))
    if aktuell:
        gefunden.append(aktuell)
    return [g for g in gefunden if g["kwh"] >= min_kwh]


def _mehr_je_lauf(kwh_je: float, sparsam: float, laeufe_jahr: float, preis_kwh: float, wort: str) -> str:
    """Kosten-Satz für „viel Strom je Lauf“: je Lauf jetzt und sparsam, Unterschied aufs Jahr."""
    return (f"je {wort} ≈ {euro(kwh_je * preis_kwh)}, sparsam ≈ {euro(sparsam * preis_kwh)} – bei rund {de(laeufe_jahr, 0)} im Jahr "
            f"≈ {euro((kwh_je - sparsam) * laeufe_jahr * preis_kwh)} mehr ({ct(preis_kwh)}).")


def _laeufe_geraet(D: Daten, art: str, eid: str, start: dt.datetime, ende: dt.datetime) -> list[dict[str, Any]]:
    p = LAUF[art]
    fuenf = D.fuenfzeilen(eid, start, ende)
    if len(fuenf) >= 12 * 24:
        return laeufe(fuenf, p["schwelle"], p["pause_min"], p["min_kwh"])
    stunden = D.stundenzeilen(eid, start, ende)
    return laeufe(stunden, p["schwelle"] * 6, 60, p["min_kwh"], schritt_min=60)


def _laeufe_zeitraum(D: Daten, art: str, eid: str, start: dt.datetime, ende: dt.datetime) -> list[dict[str, Any]]:
    """Läufe über mehr als 8 Tage: aus den 5-Minuten-Werten, soweit es sie gibt, davor aus den Stundenwerten.

    Aus Stundenwerten verschmelzen Läufe mit kurzer Pause leicht zu einem – die 5-Minuten-Werte trennen sie sauber.
    """
    fuenf = D.fuenf.get(eid) or []
    grenze = min(max(_stunde(fuenf[0].start) + dt.timedelta(hours=1), start), ende) if fuenf else ende
    gefunden: list[dict[str, Any]] = []
    if grenze > start:
        gefunden += _laeufe_geraet(D, art, eid, start, grenze)
    if ende > grenze:
        gefunden += _laeufe_geraet(D, art, eid, grenze, ende)
    return gefunden


def _sonnenstrom(D: Daten, B: Bereich, arten: dict[str, str]) -> None:
    """Liefen Geräte ohne Sonnenstrom, obwohl wirklich genug übrig war?

    Übrig ist nur, was ins Netz ging (siehe ``ueberschuss_je_stunde``) – im Winter brauchen Wärmepumpe, Akku und Haus den
    wenigen Sonnenstrom selbst, dann gibt es diesen Hinweis nicht. Für jeden Lauf außerhalb des Überschusses wird geprüft,
    ob ein gleich langes Zeitfenster am selben oder nächsten Tag ihn gedeckt hätte. Der Überschuss wird dabei verbraucht,
    damit dieselbe Kilowattstunde nicht für mehrere Läufe zählt.
    """
    ende = D.tagesbeginn(D.heute)
    tage = [D.heute - dt.timedelta(days=i) for i in range(UEBERSCHUSS_TAGE, 0, -1)]
    start = D.tagesbeginn(tage[0])
    ueber = ueberschuss_je_stunde(D, start, ende)
    if ueber is None:
        return
    stunden = {tag: stunden_des_tages(D, tag) for tag in tage}
    tage_mit = [tag for tag in tage if bestes_fenster(ueber, stunden[tag], 2)[0] >= 1.0]
    if len(tage_mit) < 3:
        return  # an zu wenigen Tagen war genug für einen Lauf übrig – z. B. im Winter

    alle = [(art, lauf) for art, eid in arten.items() if art in LAUF for lauf in _laeufe_zeitraum(D, art, eid, start, ende)]
    alle.sort(key=lambda x: x[1]["start"])
    rest = dict(ueber)  # was nach den verschobenen Läufen noch übrig ist
    zaehlung = {art: {"laeufe": 0, "sonne": 0, "verschiebbar": 0, "kwh": 0.0} for art in LAUF}
    for art, lauf in alle:
        z = zaehlung[art]
        z["laeufe"] += 1
        mit_sonne = sum(kwh for stunde, kwh in lauf["je_stunde"].items() if stunde in ueber)
        if mit_sonne >= MIT_SONNE * lauf["kwh"]:
            z["sonne"] += 1
            continue
        laenge = max(1, min(4, math.ceil((lauf["ende"] - lauf["start"]).total_seconds() / 3600 - 0.01)))
        tag = lauf["start"].astimezone(D.tz).date()
        beste: tuple[float, list[dt.datetime]] = (0.0, [])
        for kandidat in (tag, tag + dt.timedelta(days=1)):
            if kandidat in stunden:
                fenster = bestes_fenster(rest, stunden[kandidat], laenge)
                if fenster[0] > beste[0]:
                    beste = fenster
        if not beste[1] or beste[0] < DECKUNG * lauf["kwh"]:
            continue
        z["verschiebbar"] += 1
        z["kwh"] += lauf["kwh"] - mit_sonne
        noch = lauf["kwh"]
        for stunde in beste[1]:
            nimm = min(rest.get(stunde, 0.0), noch)
            if nimm > 0:
                rest[stunde] -= nimm
                noch -= nimm

    # „oft ohne Sonnenstrom“: mindestens jeder dritte Lauf hätte verschoben werden können – und mindestens so viele, wie
    # schon mit Sonne liefen (wer das meiste schon mittags laufen lässt, bekommt keinen Hinweis)
    auffaellig = {art: z for art, z in zaehlung.items()
                  if z["verschiebbar"] >= max(2, z["laeufe"] / 3) and z["verschiebbar"] >= z["sonne"]}
    anzahl = sum(z["verschiebbar"] for z in auffaellig.values())
    kwh = sum(z["kwh"] for z in auffaellig.values())
    if anzahl < 3 or kwh < 1.5:
        return
    p_bezug = preis(D, "strompreis", 0.35)
    p_einsp = preis(D, "einspeiseverguetung", 0.08)
    ersparnis = kwh * max(0.0, p_bezug - p_einsp)
    eingespeist = D.summe(D.c("netz_einspeisung"), start, ende) or sum(ueber.values())
    zeiten = ueberschuss_zeiten(D, ueber, tage_mit)
    wann = f"zwischen {zeiten[0]} und {zeiten[1]} Uhr" if zeiten else "mittags"
    teile = [f"{GERAETE_NAMEN[art]} ({z['verschiebbar']} von {z['laeufe']} Läufen)" for art, z in auffaellig.items()]
    B.neu(
        "ohne_sonne", "hinweis", "Geräte liefen ohne Sonnenstrom, obwohl genug übrig war",
        f"An {len(tage_mit)} der letzten {UEBERSCHUSS_TAGE} Tage war Sonnenstrom übrig ({de(eingespeist, 0)} kWh gingen ins Netz, "
        f"meist {wann}). Trotzdem liefen ohne Sonnenstrom, obwohl der Überschuss am selben oder nächsten Tag gereicht hätte: "
        f"{aufzaehlung(teile)}. Zusammen rund {de(kwh, 1)} kWh in zwei Wochen.",
        kosten=f"≈ {euro(ersparnis)} in zwei Wochen hätte der Sonnenstrom gespart ({de(kwh, 1)} kWh × ({ct(p_bezug)} − {ct(p_einsp)})).",
        kosten_kurz=kurz(ersparnis, "2 Wochen"),
        warum=f"Eingespeist bringt eine kWh {de(p_einsp * 100, 0)} ct, aus dem Netz kostet sie {de(p_bezug * 100, 0)} ct – und was "
        "abends aus dem Akku kommt, fehlt ihm in der Nacht. Gezählt sind nur Läufe, für die wirklich genug übrig war: Was "
        "Akku, Wärmepumpe oder Auto aufnehmen, ist nicht übrig. Im Winter kommt dieser Hinweis deshalb nicht.",
        tipp=f"Startzeitvorwahl nutzen: abends befüllen und an Tagen mit guter PV-Prognose so starten, dass das Gerät {wann} läuft.",
        werte={"tage_mit_ueberschuss": len(tage_mit), "eingespeist_kwh": round(eingespeist, 1), "verschiebbar_kwh": round(kwh, 2),
               "ersparnis_eur": round(ersparnis, 2), "laeufe": {art: dict(z) for art, z in auffaellig.items()}},
        symbol="mdi:weather-sunny-alert",
    )


def analysieren(D: Daten) -> Bereich:
    B = Bereich(KEY, "Haushaltsgeräte", "mdi:washing-machine")
    arten = {art: D.c(art) for art in ("kuehlschrank", "waschmaschine", "trockner", "geschirrspueler") if D.c(art)}
    weitere = D.liste("weitere_geraete")  # ohne die dauerhaft ausgeblendeten
    # ausgeblendete Geräte für die Karte (dort lassen sie sich wieder einblenden) – auch, wenn sonst nichts übrig ist
    if D.meta.get("geraete_aus"):
        B.extra["geraete_ausgeblendet"] = [dict(g) for g in D.meta["geraete_aus"]]
    if not arten and not weitere:
        B.aktiv = False
        B.zusammenfassung = "Keine Geräte mit Messsteckdose eingerichtet."
        return B
    personen = int(D.c("personen", 4) or 4)
    p_bezug = preis(D, "strompreis", 0.35)
    angaben = D.meta.get("geraete_daten") or {}

    def etikett(art: str) -> tuple[float | None, str]:
        """Verbrauch laut Energielabel und Hersteller/Modell aus den Gerätedaten."""
        a = angaben.get(art) or {}
        wert = zahl(a.get("etikett_kwh"))
        return (wert if wert and wert > 0 else None), str(a.get("hersteller_modell") or "")

    # Gerätedaten für die Karte (Eingabe und Foto vom Typenschild)
    liste = [(art, GERAETE_NAMEN[art]) for art in arten] + [(eid, D.name(eid)) for eid in weitere]
    B.extra["geraete_daten"] = [
        {"key": key, "name": name, "bild": f"image.hausanalyse_typenschild_{geraet_slug(key)}", "ausblendbar": key not in arten,
         "einheit": ETIKETT.get(key, ETIKETT_WEITERE)[0], "einheit_hilfe": ETIKETT.get(key, ETIKETT_WEITERE)[1],
         **{f: (angaben.get(key) or {}).get(f) for f in ("hersteller_modell", "art", "baujahr", "klasse", "etikett_kwh", "notiz",
                                                       "foto", "geaendert")}}
        for key, name in liste
    ]
    heute_s = D.tagesbeginn(D.heute)
    s7 = D.jetzt - dt.timedelta(days=7)
    s35 = D.tagesbeginn(D.heute - dt.timedelta(days=35))
    zusammenfassung = []

    for art, eid in arten.items():
        name = GERAETE_NAMEN[art]
        if art == "kuehlschrank":
            continue
        laeufe_7 = _laeufe_geraet(D, art, eid, s7, D.jetzt)
        laeufe_28 = _laeufe_geraet(D, art, eid, s35, heute_s - dt.timedelta(days=7))
        anzahl = len(laeufe_7)
        kwh_je = mittel(lauf["kwh"] for lauf in laeufe_7 + laeufe_28[-10:])
        ref_woche = JE_WOCHE[art](personen)
        e_kwh, modell = etikett(art)
        B.kennzahl(art, f"{name}: Läufe 7 Tage", anzahl, "", 0, symbol={
            "waschmaschine": "mdi:washing-machine", "trockner": "mdi:tumble-dryer", "geschirrspueler": "mdi:dishwasher"}[art],
            vergleich=f"Ø {de(kwh_je, 2)} kWh ≈ {euro((kwh_je or 0) * p_bezug)} je Lauf"
            + (f" · laut Etikett {de(e_kwh, 2)} kWh" if e_kwh else f" · ähnliche Haushalte ≈ {de(ref_woche, 1)}/Woche"))
        je_lauf = (kwh_je or 0.0) * p_bezug
        laeufe_jahr = (anzahl if anzahl else ref_woche) / 7 * 365
        B.kpi[f"{art}_woche"] = float(anzahl)
        laeuft = any(lauf["ende"] >= D.jetzt - dt.timedelta(minutes=10) for lauf in laeufe_7)
        if laeuft:
            zusammenfassung.append(f"{name} läuft")
        if anzahl >= ref_woche * 1.6 and anzahl >= ref_woche + 3:
            B.neu(
                f"{art}_haeufig", "info", f"{name} läuft öfter als bei ähnlichen Haushalten",
                f"{anzahl} Läufe in 7 Tagen – bei {personen} Personen üblich sind etwa {de(ref_woche, 1)}.",
                kosten=f"jeder Lauf ≈ {euro(je_lauf)}; {de(anzahl - ref_woche, 1)} Läufe mehr je Woche sind ≈ "
                f"{euro((anzahl - ref_woche) * 52 * je_lauf)} im Jahr ({ct(p_bezug)}).",
                kosten_kurz=kurz((anzahl - ref_woche) * 52 * je_lauf, "Jahr", vorzeichen=True),
                warum="Halb volle Ladungen kosten fast so viel Strom und Wasser wie volle.",
                tipp="Möglichst voll beladen; bei der Spülmaschine reicht oft das Eco-Programm einmal am Tag.",
                quelle=QUELLEN[art],
                symbol="mdi:counter",
            )
        if kwh_je is not None and len(laeufe_7 + laeufe_28) >= 3 and e_kwh:
            # mit Gerätedaten: gegen den Verbrauch laut Energielabel (Eco-Programm) des eigenen Geräts
            wort, warum, tipp, symbol = LAUF_TEXT[art]
            if kwh_je > e_kwh * 1.5 and kwh_je - e_kwh >= 0.2:
                B.neu(
                    f"{art}_energie", "hinweis", f"{name}: mehr Strom je {wort} als laut Etikett",
                    f"Im Mittel {de(kwh_je, 2)} kWh je {wort} – laut Energielabel ({modell or 'eigenes Gerät'}) im Eco-Programm "
                    f"{de(e_kwh, 2)} kWh, also {de(kwh_je / e_kwh, 1)}-mal so viel.",
                    kosten=_mehr_je_lauf(kwh_je, e_kwh, laeufe_jahr, p_bezug, wort).replace("sparsam", "laut Etikett"),
                    kosten_kurz=kurz((kwh_je - e_kwh) * laeufe_jahr * p_bezug, "Jahr", vorzeichen=True),
                    warum=warum, tipp=tipp, quelle=f"EU-Energielabel {modell}: {de(e_kwh, 2)} kWh je {wort} (Eco)".replace("  ", " "),
                    symbol=symbol)
        elif kwh_je is not None and len(laeufe_7 + laeufe_28) >= 3:
            if art == "waschmaschine" and kwh_je > V.KWH_JE_WAESCHE[1]:
                B.neu(
                    "waschmaschine_energie", "hinweis", "Waschmaschine: viel Strom je Wäsche",
                    f"Im Mittel {de(kwh_je, 2)} kWh je Waschgang – sparsame Maschinen brauchen im Eco-Programm rund 0,5 kWh.",
                    kosten=_mehr_je_lauf(kwh_je, V.KWH_JE_WAESCHE[0], laeufe_jahr, p_bezug, "Wäsche"),
                    kosten_kurz=kurz((kwh_je - V.KWH_JE_WAESCHE[0]) * laeufe_jahr * p_bezug, "Jahr", vorzeichen=True),
                    warum="Der Strom geht fast nur ins Aufheizen: 60/90-°C-Wäschen und Kurzprogramme mit hoher Temperatur kosten viel.",
                    tipp="Normal verschmutzte Wäsche mit 30–40 °C bzw. Eco 40–60 waschen. " + GERAETEDATEN_TIPP,
                    quelle=V.WASCH_QUELLE, symbol="mdi:thermometer-water")
            if art == "geschirrspueler" and kwh_je > V.KWH_JE_SPUELGANG[1]:
                B.neu(
                    "geschirrspueler_energie", "hinweis", "Spülmaschine: viel Strom je Spülgang",
                    f"Im Mittel {de(kwh_je, 2)} kWh je Spülgang – im Eco-Programm sind 0,6–1,0 kWh üblich.",
                    kosten=_mehr_je_lauf(kwh_je, 0.8, laeufe_jahr, p_bezug, "Spülgang"),
                    kosten_kurz=kurz((kwh_je - 0.8) * laeufe_jahr * p_bezug, "Jahr", vorzeichen=True),
                    warum="Auto-, Intensiv- und Kurzprogramme heizen stärker auf.",
                    tipp="Eco-Programm wählen – es dauert länger, braucht aber am wenigsten. " + GERAETEDATEN_TIPP,
                    quelle=V.SPUEL_QUELLE, symbol="mdi:dishwasher-alert")
            if art == "trockner" and kwh_je > V.KWH_JE_TROCKNUNG_WP[1] * 1.3:
                B.neu(
                    "trockner_energie", "hinweis", "Trockner: viel Strom je Trocknung",
                    f"Im Mittel {de(kwh_je, 2)} kWh je Trocknung – Wärmepumpentrockner brauchen etwa {de(V.KWH_JE_TROCKNUNG_WP[0], 1)}–"
                    f"{de(V.KWH_JE_TROCKNUNG_WP[1], 1)} kWh, Kondenstrockner um {de(V.KWH_JE_TROCKNUNG_KONDENS, 0)} kWh.",
                    kosten=_mehr_je_lauf(kwh_je, sum(V.KWH_JE_TROCKNUNG_WP) / 2, laeufe_jahr, p_bezug, "Trocknung"),
                    kosten_kurz=kurz((kwh_je - sum(V.KWH_JE_TROCKNUNG_WP) / 2) * laeufe_jahr * p_bezug, "Jahr", vorzeichen=True),
                    warum="Entweder ist es ein Kondens-/Ablufttrockner oder das Flusensieb/der Wärmetauscher ist zugesetzt.",
                    tipp="Flusensieb und Wärmetauscher reinigen; Wäsche vorher gut schleudern (1.400 U/min). " + GERAETEDATEN_TIPP,
                    quelle=V.TROCKNER_QUELLE, symbol="mdi:tumble-dryer-alert")

    # --- Sonnenstrom: nur ein Hinweis, wenn wirklich genug übrig war
    _sonnenstrom(D, B, arten)

    # --- Kühlschrank
    kuehl = arten.get("kuehlschrank")
    if kuehl:
        tage7 = [w for _, w in D.tagesreihe(kuehl, 7) if w is not None]
        tage_basis = [w for _, w in D.tagesreihe(kuehl, 28, bis=D.heute - dt.timedelta(days=8)) if w is not None]
        tag7 = mittel(tage7)
        basis = mittel(tage_basis)
        if tag7 is not None:
            jahr = tag7 * 365
            e_kwh, modell = etikett("kuehlschrank")
            geraet = modell or "eigenes Gerät"
            B.kennzahl("kuehlschrank", "Kühlschrank je Tag", tag7, "kWh", 2, symbol="mdi:fridge-outline",
                       vergleich=f"≈ {de(jahr, 0)} kWh ≈ {euro(jahr * p_bezug)} im Jahr · "
                       + (f"laut Etikett {de(e_kwh, 0)} kWh" if e_kwh else f"effiziente Kühl-Gefrier-Kombi ≈ {de(V.KUEHL_EFFIZIENT, 0)} kWh"))
            B.kpi["kuehlschrank_tag"] = tag7
            if e_kwh and jahr > e_kwh * 1.3 and jahr - e_kwh >= 50:
                # mit Gerätedaten: deutlich mehr als laut Energielabel → eher ein Problem als ein altes Gerät
                faktor = jahr / e_kwh
                B.neu(
                    "kuehlschrank_etikett", "warnung" if faktor >= 2 else "hinweis", "Kühlschrank braucht mehr als laut Etikett",
                    f"Hochgerechnet {de(jahr, 0)} kWh im Jahr – laut Energielabel ({geraet}) {de(e_kwh, 0)} kWh, also "
                    f"{de(faktor, 1)}-mal so viel.",
                    kosten=f"≈ {euro((jahr - e_kwh) * p_bezug)} im Jahr mehr als laut Etikett; insgesamt ≈ {euro(jahr * p_bezug)} "
                    f"({ct(p_bezug)}).",
                    kosten_kurz=kurz((jahr - e_kwh) * p_bezug, "Jahr", vorzeichen=True),
                    warum="Etwas mehr als auf dem Etikett ist normal – gemessen wird es bei festen Bedingungen ohne Türöffnen. "
                    f"{de(faktor, 1)}-mal so viel deutet aber auf ein Problem: undichte Türdichtung, vereistes Gefrierfach, zu kalt "
                    "eingestellt, verstaubter Wärmetauscher hinten, verdeckte Lüftungsgitter, sehr warmer Aufstellort – oder ein "
                    "Defekt, bei dem der Kompressor fast durchläuft. Auch ein zweites Gerät an derselben Messsteckdose kommt infrage.",
                    tipp="Türdichtung prüfen (Blatt Papier einklemmen – lässt es sich leicht herausziehen, ist sie undicht), abtauen, "
                    "7 °C bzw. −18 °C einstellen, Rückseite absaugen. Bleibt es so: Kundendienst – oder ein Neugerät, das sich bei "
                    "diesem Verbrauch schnell rechnet.",
                    quelle=f"EU-Energielabel {geraet}: {de(e_kwh, 0)} kWh/Jahr",
                    werte={"kwh_jahr": jahr, "etikett_kwh": e_kwh},
                    symbol="mdi:fridge-alert-outline",
                )
            elif e_kwh and jahr > V.KUEHL_ALT:
                # mit Gerätedaten: arbeitet wie angegeben, ist aber ein Stromfresser
                ersparnis = (jahr - V.KUEHL_EFFIZIENT) * p_bezug
                B.neu(
                    "kuehlschrank_hoch", "hinweis", "Kühlschrank braucht viel Strom – so viel wie laut Etikett",
                    f"Hochgerechnet {de(jahr, 0)} kWh im Jahr, laut Energielabel ({geraet}) {de(e_kwh, 0)} kWh: Das Gerät arbeitet "
                    f"wie angegeben, ist aber nicht sparsam. Eine effiziente Kühl-Gefrier-Kombination braucht rund "
                    f"{de(V.KUEHL_EFFIZIENT, 0)} kWh.",
                    kosten=f"≈ {euro(jahr * p_bezug)} im Jahr – ein effizientes Gerät ≈ {euro(V.KUEHL_EFFIZIENT * p_bezug)}, also "
                    f"≈ {euro(ersparnis)} mehr ({ct(p_bezug)}).",
                    kosten_kurz=kurz(ersparnis, "Jahr", vorzeichen=True),
                    warum="Ältere Geräte brauchen auch einwandfrei laufend ein Vielfaches heutiger Geräte.",
                    tipp="Ein effizientes Neugerät (neues Label Klasse A–C) rechnet sich bei dieser Ersparnis oft nach wenigen Jahren.",
                    quelle=f"EU-Energielabel {geraet}: {de(e_kwh, 0)} kWh/Jahr; {V.KUEHL_QUELLE}",
                    werte={"kwh_jahr": jahr, "etikett_kwh": e_kwh},
                    symbol="mdi:fridge-alert-outline",
                )
            elif not e_kwh and jahr > V.KUEHL_ALT:
                ersparnis = (jahr - V.KUEHL_EFFIZIENT) * p_bezug
                B.neu(
                    "kuehlschrank_hoch", "hinweis", "Kühlschrank braucht sehr viel Strom",
                    f"Hochgerechnet {de(jahr, 0)} kWh im Jahr. Eine effiziente Kühl-Gefrier-Kombination braucht rund "
                    f"{de(V.KUEHL_EFFIZIENT, 0)} kWh, selbst ein Altgerät von 2002 bis etwa {de(V.KUEHL_ALT, 0)} kWh.",
                    kosten=f"≈ {euro(jahr * p_bezug)} im Jahr – ein effizientes Gerät ≈ {euro(V.KUEHL_EFFIZIENT * p_bezug)}, also "
                    f"≈ {euro(ersparnis)} mehr ({ct(p_bezug)}).",
                    kosten_kurz=kurz(ersparnis, "Jahr", vorzeichen=True),
                    warum="Mögliche Gründe: altes Gerät, undichte Türdichtung (Blatt Papier einklemmen – lässt es sich leicht "
                    "herausziehen, ist sie undicht), vereistes Gefrierfach, zu kalt eingestellt (7 °C bzw. −18 °C reichen), verdeckte "
                    "Lüftungsgitter, warmer Aufstellort – oder an der Messsteckdose hängt noch ein zweites Gerät.",
                    tipp="Erst Dichtung, Einstellung und Eis prüfen; ist das Gerät alt, rechnet sich ein effizientes Neugerät oft "
                    "nach wenigen Jahren. " + GERAETEDATEN_TIPP,
                    quelle=V.KUEHL_QUELLE,
                    werte={"kwh_jahr": jahr},
                    symbol="mdi:fridge-alert-outline",
                )
            if basis is not None and tag7 > basis * 1.2 and tag7 - basis >= 0.2:
                B.neu(
                    "kuehlschrank_mehr", "hinweis", "Kühlschrank braucht seit Kurzem mehr",
                    f"In den letzten 7 Tagen {de(tag7, 2)} kWh am Tag, in den Wochen davor {de(basis, 2)} kWh "
                    f"({prozent(tag7 / basis - 1, vorzeichen=True)}).",
                    kosten=f"bleibt es so, ≈ {euro((tag7 - basis) * 365 * p_bezug)} mehr im Jahr ({ct(p_bezug)}).",
                    kosten_kurz=kurz((tag7 - basis) * 365 * p_bezug, "Jahr", vorzeichen=True),
                    warum="Typisch: Tür öfter/länger offen oder nicht richtig zu, viel warmes Einkaufsgut, Eis im Gefrierfach, "
                    "wärmerer Raum oder Thermostat verstellt.",
                    tipp="Türdichtung und Einstellung prüfen, Gefrierfach abtauen.",
                    symbol="mdi:fridge-alert",
                )
        letzte = D.fuenfzeilen(kuehl, D.jetzt - dt.timedelta(hours=6))
        durchgehend = 0
        for z in reversed(letzte):
            if z.delta is not None and z.delta >= 0.0035:
                durchgehend += 5
            else:
                break
        if durchgehend >= 180:
            laufend = mittel(z.delta for z in letzte[-durchgehend // 5:] if z.delta is not None) or 0.0  # kWh je 5 Minuten
            tag_dauer = laufend * 12 * 24
            mehr_tag = tag_dauer - (tag7 or 0.0)
            B.neu(
                "kuehlschrank_dauerlauf", "warnung" if durchgehend >= 360 else "hinweis", "Kühlschrank läuft ununterbrochen",
                f"Der Kompressor läuft seit etwa {durchgehend // 60} Stunden ohne Pause.",
                kosten=f"läuft er so weiter, ≈ {euro(tag_dauer * p_bezug)} am Tag" + (
                    f" statt sonst ≈ {euro(tag7 * p_bezug)} – also ≈ {euro(mehr_tag * p_bezug)} mehr" if tag7 else "")
                + f" ({de(laufend * 12 * 1000, 0)} W Dauerlauf, {ct(p_bezug)}).",
                kosten_kurz=kurz(mehr_tag * p_bezug, "Tag", vorzeichen=True) if tag7 else kurz(tag_dauer * p_bezug, "Tag"),
                warum="Normal sind Pausen alle 20–60 Minuten. Dauerlauf heißt meist: Tür offen, Dichtung defekt, stark vereist oder Defekt.",
                tipp="Tür und Dichtung prüfen. Läuft er weiter durch, Gerät abtauen bzw. Kundendienst.",
                symbol="mdi:fridge-alert",
            )

    # --- Weitere Geräte: plötzlich mehr?
    for eid in weitere:
        jetzt7 = mittel(w for _, w in D.tagesreihe(eid, 7))
        vorher = mittel(w for _, w in D.tagesreihe(eid, 28, bis=D.heute - dt.timedelta(days=8)))
        if jetzt7 is None:
            continue
        e_kwh, modell = etikett(eid)
        jahr = jetzt7 * 365
        B.kennzahl(f"weitere_{eid}", D.name(eid), jetzt7, "kWh/Tag", 2, symbol="mdi:power-socket-de",
                   vergleich=f"≈ {euro(jahr * p_bezug)} im Jahr" + (f" · vorher {de(vorher, 2)} kWh/Tag" if vorher is not None else "")
                   + (f" · laut Etikett {de(e_kwh, 0)} kWh/Jahr" if e_kwh else ""))
        if e_kwh and jahr > e_kwh * 1.3 and jahr - e_kwh >= 50:
            B.neu(
                f"etikett_{eid}", "hinweis", f"{D.name(eid)} braucht mehr als laut Etikett",
                f"Hochgerechnet {de(jahr, 0)} kWh im Jahr – laut Energielabel ({modell or 'eigenes Gerät'}) {de(e_kwh, 0)} kWh, "
                f"also {de(jahr / e_kwh, 1)}-mal so viel.",
                kosten=f"≈ {euro((jahr - e_kwh) * p_bezug)} im Jahr mehr als laut Etikett; insgesamt ≈ {euro(jahr * p_bezug)} "
                f"({ct(p_bezug)}).",
                kosten_kurz=kurz((jahr - e_kwh) * p_bezug, "Jahr", vorzeichen=True),
                warum="Etwas mehr als auf dem Etikett ist normal (gemessen unter festen Bedingungen). Deutlich mehr heißt: anders "
                "eingestellt, ungünstiger Aufstellort, ein Defekt – oder an der Messsteckdose hängt noch etwas anderes.",
                tipp="Einstellung und Aufstellort prüfen und schauen, was sonst noch an der Messsteckdose hängt.",
                quelle=f"Energielabel {modell}: {de(e_kwh, 0)} kWh/Jahr".replace("  ", " "),
                werte={"kwh_jahr": jahr, "etikett_kwh": e_kwh},
                symbol="mdi:flash-alert",
            )
        if vorher is not None and jetzt7 > vorher * 1.3 and jetzt7 - vorher >= 0.3:
            B.neu(
                f"mehr_{eid}", "hinweis", f"{D.name(eid)} braucht mehr als sonst",
                f"Zuletzt {de(jetzt7, 2)} kWh am Tag, in den Wochen davor {de(vorher, 2)} kWh.",
                kosten=f"bleibt es so, ≈ {euro((jetzt7 - vorher) * 365 * p_bezug)} mehr im Jahr – insgesamt ≈ "
                f"{euro(jetzt7 * 365 * p_bezug)} ({ct(p_bezug)}).",
                kosten_kurz=kurz((jetzt7 - vorher) * 365 * p_bezug, "Jahr", vorzeichen=True),
                warum="Ein Gerät, das plötzlich mehr braucht, läuft länger, steht auf einer anderen Stufe oder hat ein Problem.",
                symbol="mdi:trending-up",
            )
        elif vorher is not None and vorher >= 0.3 and jetzt7 < vorher * 0.3:
            B.neu(
                f"weniger_{eid}", "info", f"{D.name(eid)} braucht kaum noch Strom",
                f"Zuletzt {de(jetzt7, 2)} kWh am Tag, vorher {de(vorher, 2)} kWh – ausgeschaltet oder saisonal?",
                kosten=f"spart ≈ {euro((vorher - jetzt7) * 365 * p_bezug)} im Jahr gegenüber vorher ({ct(p_bezug)}).",
                kosten_kurz=kurz((jetzt7 - vorher) * 365 * p_bezug, "Jahr", vorzeichen=True),
                symbol="mdi:trending-down",
            )
    B.zusammenfassung = " · ".join(zusammenfassung) or "keine Großgeräte aktiv"
    return B
