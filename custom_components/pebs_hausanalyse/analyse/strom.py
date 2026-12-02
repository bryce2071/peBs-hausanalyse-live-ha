"""Strom im ganzen Haus: Tagesverbrauch und Vergleich, Treiber von Mehrverbrauch, Haushaltsstrom, Grundlast, Bilanz."""

from __future__ import annotations

import datetime as dt

from . import vergleich as V
from .basis import Bereich, Daten, aufzaehlung, de, median_oder_none, mittel, prozent
from .energie import (
    GERAETE_NAMEN,
    geraete_ids,
    gesamtverbrauch,
    haushalt,
    preis,
    summe_ids,
    tag_gesamt,
    typisch_bis_jetzt,
    wallbox,
    wp_isg_ids,
    wp_strom,
    wp_strom_ids,
)

KEY = "strom"


def _tag(D: Daten, tag: dt.date) -> tuple[dt.datetime, dt.datetime]:
    s = D.tagesbeginn(tag)
    return s, s + dt.timedelta(days=1)


def _treiber(D: Daten, tag: dt.date, vergleichstage: list[dt.date]) -> list[tuple[str, float, str]]:
    """Welche Verbraucher haben an ``tag`` mehr gebraucht als an den Vergleichstagen (Median)?"""
    teile: list[tuple[str, list[str]]] = []
    if wp_strom_ids(D):
        teile.append(("Wärmepumpe", wp_strom_ids(D)))
    if D.c("wallbox_energie"):
        teile.append(("Wallbox", [D.c("wallbox_energie")]))
    for art, eid in geraete_ids(D).items():
        teile.append((GERAETE_NAMEN[art], [eid]))
    ergebnis = []
    for name, ids in teile:
        s, e = _tag(D, tag)
        heute_w = summe_ids(D, ids, s, e)
        vergleich = median_oder_none(summe_ids(D, ids, *_tag(D, t)) for t in vergleichstage)
        if heute_w is None or vergleich is None:
            continue
        diff = heute_w - vergleich
        grund = ""
        if name == "Wärmepumpe" and D.c("aussentemp"):
            t_tag = D.tag_mittel(D.c("aussentemp"), tag)
            t_vgl = median_oder_none(D.tag_mittel(D.c("aussentemp"), t) for t in vergleichstage)
            if t_tag is not None and t_vgl is not None and abs(t_tag - t_vgl) >= 1.0:
                grund = f"draußen Ø {de(t_tag)} °C statt {de(t_vgl)} °C"
        if name == "Wallbox" and heute_w > 1:
            grund = f"Auto mit {de(heute_w)} kWh geladen"
        ergebnis.append((name, diff, grund))
    gesamt_tag = tag_gesamt(D, tag)
    gesamt_vgl = median_oder_none(tag_gesamt(D, t) for t in vergleichstage)
    if gesamt_tag is not None and gesamt_vgl is not None:
        rest = (gesamt_tag - gesamt_vgl) - sum(d for _, d, _ in ergebnis)
        ergebnis.append(("Übrige Geräte", rest, ""))
    ergebnis.sort(key=lambda x: -x[1])
    return ergebnis


def analysieren(D: Daten) -> Bereich:
    B = Bereich(KEY, "Strom & Verbrauch", "mdi:home-lightning-bolt")
    if not D.c("netz_bezug"):
        B.aktiv = False
        B.zusammenfassung = "Netzbezug ist nicht eingerichtet."
        return B

    heute_start = D.tagesbeginn(D.heute)
    heute = gesamtverbrauch(D, heute_start, D.jetzt)
    typisch_jetzt = typisch_bis_jetzt(D)
    gestern = D.gestern()
    vortage = [gestern - dt.timedelta(days=i) for i in range(1, 15)]
    v_gestern = tag_gesamt(D, gestern)
    v_typisch = median_oder_none(tag_gesamt(D, t) for t in vortage)

    B.kennzahl("heute", "Verbrauch heute", heute, "kWh", symbol="mdi:lightning-bolt",
               vergleich=f"üblich bis jetzt {de(typisch_jetzt)} kWh" if typisch_jetzt is not None else None)
    B.kennzahl("gestern", "Verbrauch gestern", v_gestern, "kWh", symbol="mdi:calendar-today",
               vergleich=f"üblich {de(v_typisch)} kWh" if v_typisch is not None else None)
    B.kpi["verbrauch_heute"] = heute
    B.kpi["verbrauch_gestern"] = v_gestern

    # Kosten heute
    bezug_heute = D.summe(D.c("netz_bezug"), heute_start, D.jetzt, abdeckung=0.5)
    einsp_heute = D.summe(D.c("netz_einspeisung"), heute_start, D.jetzt, abdeckung=0.5) or 0.0
    p_bezug = preis(D, "strompreis", 0.35)
    p_einsp = preis(D, "einspeiseverguetung", 0.08)
    if bezug_heute is not None:
        kosten = bezug_heute * p_bezug - einsp_heute * p_einsp
        B.kennzahl("kosten_heute", "Stromkosten heute", kosten, "€", 2, symbol="mdi:currency-eur",
                   vergleich=f"{de(bezug_heute)} kWh Netz zu {de(p_bezug * 100, 1)} ct")
        B.kpi["kosten_heute"] = kosten

    # --- Gestern auffällig?
    if v_gestern is not None and v_typisch is not None and v_typisch > 2:
        diff = v_gestern - v_typisch
        rel = diff / v_typisch
        if rel >= 0.25 and diff >= 5:
            treiber = [t for t in _treiber(D, gestern, vortage) if t[1] >= 0.5]
            teile = [f"{n} +{de(d)} kWh" + (f" ({g})" if g else "") for n, d, g in treiber[:4]]
            B.neu(
                "gestern_hoch", "hinweis", f"Gestern {prozent(rel, vorzeichen=True)} Strom",
                f"Gestern wurden {de(v_gestern)} kWh verbraucht, üblich sind {de(v_typisch)} kWh (Median der 14 Tage davor).",
                warum=("Mehr gebraucht haben: " + aufzaehlung(teile) + ".") if teile else "Kein einzelner Verbraucher sticht heraus.",
                tipp="Ist der Mehrverbrauch erklärbar (kalter Tag, Auto geladen, Wäschetag), ist alles gut. Sonst lohnt ein Blick auf die genannten Geräte.",
                werte={"gestern": v_gestern, "ueblich": v_typisch},
                symbol="mdi:trending-up",
            )
        elif rel <= -0.3 and diff <= -5:
            B.neu(
                "gestern_niedrig", "info", f"Gestern {prozent(-rel)} weniger Strom",
                f"Gestern {de(v_gestern)} kWh statt üblicher {de(v_typisch)} kWh.",
                warum="Milderes Wetter, Abwesenheit oder das Auto wurde nicht geladen.",
                symbol="mdi:trending-down",
            )

    # --- Heute läuft es aus dem Ruder?
    if heute is not None and typisch_jetzt is not None and typisch_jetzt > 1:
        diff = heute - typisch_jetzt
        if diff >= 4 and diff / typisch_jetzt >= 0.4:
            jetzt_teile = []
            wp_w = abs(D.wert(D.c("wp_leistung")) or 0)
            if wp_w > 300:
                jetzt_teile.append(f"Wärmepumpe {de(wp_w / 1000, 1)} kW")
            wb = D.wert(D.c("wallbox_leistung"))
            if wb is not None:
                wb_w = wb * 1000 if wb < 50 else wb
                if wb_w > 500:
                    jetzt_teile.append(f"Wallbox {de(wb_w / 1000, 1)} kW")
            B.neu(
                "heute_hoch", "info", "Heute bisher deutlich mehr Strom",
                f"Seit Mitternacht {de(heute)} kWh, an den letzten 14 Tagen bis zu dieser Uhrzeit üblich {de(typisch_jetzt)} kWh.",
                warum=("Gerade läuft: " + aufzaehlung(jetzt_teile) + ".") if jetzt_teile else "",
                symbol="mdi:chart-line",
            )

    # --- Haushaltsstrom (ohne WP und Wallbox) vs. Stromspiegel
    hh_tage = []
    for i in range(1, 31):
        s, e = _tag(D, D.heute - dt.timedelta(days=i))
        hh_tage.append(haushalt(D, s, e))
    hh_mittel = mittel(hh_tage)
    personen = int(D.c("personen", 4) or 4)
    if hh_mittel is not None and len([x for x in hh_tage if x is not None]) >= 7:
        jahr = hh_mittel * 365
        ref = V.stromspiegel(personen)
        B.kennzahl("haushalt_jahr", "Haushaltsstrom aufs Jahr", jahr, "kWh", 0, symbol="mdi:home-outline",
                   vergleich=f"ähnliche Haushalte Ø {de(ref, 0)} kWh")
        B.kpi["haushaltsstrom_jahr"] = jahr
        if jahr < 0:
            pass
        elif jahr > ref * 1.3:
            B.neu(
                "haushalt_hoch", "hinweis", "Haushaltsstrom über dem Durchschnitt",
                f"Ohne Wärmepumpe und Wallbox braucht ihr hochgerechnet {de(jahr, 0)} kWh im Jahr. "
                f"{personen}-Personen-Haushalte im Einfamilienhaus brauchen im Schnitt {de(ref, 0)} kWh.",
                warum="Typische Ursachen: alte Kühlgeräte, Geräte im Dauerbetrieb (Server, Aquarium, Pumpen), viel Trocknen.",
                tipp="Die Liste der Haushaltsgeräte und die Grundlast zeigen, wo es herkommt.",
                quelle=V.STROMSPIEGEL_QUELLE,
                symbol="mdi:scale-unbalanced",
            )
        else:
            lage = ("unter dem Durchschnitt" if jahr < ref * 0.9 else "im Durchschnitt" if jahr <= ref * 1.1
                    else "etwas über dem Durchschnitt")
            B.neu(
                "haushalt_vergleich", "info",
                "Haushaltsstrom " + lage,
                f"Ohne Wärmepumpe und Wallbox hochgerechnet {de(jahr, 0)} kWh/Jahr – ähnliche Haushalte ({personen} Personen, Einfamilienhaus) Ø {de(ref, 0)} kWh.",
                quelle=V.STROMSPIEGEL_QUELLE,
                symbol="mdi:scale-balance",
            )

    # --- Grundlast: nachts 1–5 Uhr, ohne WP und Wallbox
    def nacht_minimum(tag: dt.date) -> float | None:
        s = D.tagesbeginn(tag)
        werte = []
        for h in range(1, 5):
            a = s + dt.timedelta(hours=h)
            werte.append(haushalt(D, a, a + dt.timedelta(hours=1)))
        werte = [w for w in werte if w is not None and w >= 0]
        return min(werte) * 1000 if werte else None

    jetzt_nacht = median_oder_none(nacht_minimum(D.heute - dt.timedelta(days=i)) for i in range(0, 7))
    frueher = median_oder_none(nacht_minimum(D.heute - dt.timedelta(days=i)) for i in range(7, 29))
    if jetzt_nacht is not None:
        kwh_jahr = jetzt_nacht * 8.76
        B.kennzahl("grundlast", "Grundlast nachts", jetzt_nacht, "W", 0, symbol="mdi:power-plug-outline",
                   vergleich=f"≈ {de(kwh_jahr, 0)} kWh/Jahr" + (f", vorher {de(frueher, 0)} W" if frueher else ""))
        B.kpi["grundlast"] = jetzt_nacht
        if frueher is not None and jetzt_nacht > frueher * 1.3 and jetzt_nacht - frueher >= 40:
            mehr = jetzt_nacht - frueher
            B.neu(
                "grundlast_gestiegen", "hinweis", "Grundlast ist gestiegen",
                f"Nachts laufen jetzt dauerhaft rund {de(jetzt_nacht, 0)} W, in den Wochen davor {de(frueher, 0)} W.",
                warum=f"{de(mehr, 0)} W mehr rund um die Uhr sind ≈ {de(mehr * 8.76, 0)} kWh bzw. {de(mehr * 8.76 * p_bezug, 0)} € im Jahr. "
                "Meist ist ein Gerät dazugekommen oder hängt fest (Heizlüfter, Pumpe, Ladegerät, Rechner).",
                tipp="Nachts schauen, welche Steckdosen/Geräte Leistung zeigen; Messsteckdosen helfen.",
                symbol="mdi:sleep",
            )
        elif jetzt_nacht >= 250:
            B.neu(
                "grundlast_hoch", "info", "Grundlast eher hoch",
                f"Nachts laufen dauerhaft rund {de(jetzt_nacht, 0)} W (≈ {de(kwh_jahr, 0)} kWh/Jahr).",
                warum="Dauerverbraucher wie NAS, Aquarium, Router, Kühlgeräte und Standby summieren sich.",
                tipp="Geräte, die nachts nicht gebraucht werden, mit Zeitschaltung oder Steckerleiste abschalten.",
                symbol="mdi:power-sleep",
            )

    teile_z = []
    if heute is not None:
        teile_z.append(f"heute {de(heute)} kWh" + (f" (üblich bis jetzt {de(typisch_jetzt)})" if typisch_jetzt is not None else ""))
    if v_gestern is not None:
        teile_z.append(f"gestern {de(v_gestern)} kWh")
    netz_kw = D.wert(D.c("netz_leistung"))
    if netz_kw is not None:
        teile_z.append(("Bezug " if netz_kw > 0 else "Einspeisung ") + de(abs(netz_kw) if abs(netz_kw) < 100 else abs(netz_kw) / 1000, 1) + " kW")
    B.zusammenfassung = " · ".join(teile_z)

    # --- Bilanz: passen Unterzähler und Gesamtverbrauch zusammen?
    s7 = D.tagesbeginn(D.heute - dt.timedelta(days=7))
    e7 = D.tagesbeginn(D.heute)
    gesamt7 = gesamtverbrauch(D, s7, e7)
    if gesamt7 and gesamt7 > 10:
        teile = {"Wärmepumpe": wp_strom(D, s7, e7), "Wallbox": wallbox(D, s7, e7)}
        for art, eid in geraete_ids(D).items():
            teile[GERAETE_NAMEN[art]] = D.summe(eid, s7, e7)
        summe_teile = sum(v for v in teile.values() if v)
        isg = summe_ids(D, wp_isg_ids(D), s7, e7)
        B.extra["bilanz_7_tage"] = {"gesamt": gesamt7, **{k: v for k, v in teile.items() if v is not None}}
        if summe_teile > gesamt7 * 1.03 + 2:
            B.neu(
                "bilanz", "warnung", "Messwerte passen nicht zusammen",
                f"Die einzeln gemessenen Verbraucher ergeben in 7 Tagen {de(summe_teile)} kWh – mehr als das ganze Haus "
                f"laut Netz, PV und Akku verbraucht hat ({de(gesamt7)} kWh).",
                warum="Ein Zähler misst zu viel oder doppelt (z. B. Wallbox auch im Hauszähler einer Unterverteilung) – "
                "oder Netz/PV/Akku sind unvollständig eingetragen.",
                tipp="Energie-Einstellungen von Home Assistant und die Zuordnung in dieser Integration prüfen.",
                werte={"gesamt": gesamt7, **{k: v for k, v in teile.items() if v is not None}},
                symbol="mdi:scale-unbalanced",
            )
        elif D.c("wp_strom_messung") and isg is not None and gesamt7 > 0:
            rest_mit_isg = gesamt7 - isg - (teile.get("Wallbox") or 0) - sum(
                v or 0 for k, v in teile.items() if k not in ("Wärmepumpe", "Wallbox")
            )
            B.extra["rest_mit_isg"] = rest_mit_isg
    return B
