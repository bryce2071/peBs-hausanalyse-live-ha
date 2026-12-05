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
    ladestunden,
    ladetage,
    preis,
    stunden_leistung,
    summe_ids,
    tag_gesamt,
    typisch_bis_jetzt,
    wallbox,
    wp_isg_ids,
    wp_strom,
    wp_strom_ids,
)
from .kosten import NUR_AUSWERTUNG, ct, euro, kurz, tag_netzkosten, typische_netzkosten_bis_jetzt

KEY = "strom"


def _tag(D: Daten, tag: dt.date) -> tuple[dt.datetime, dt.datetime]:
    s = D.tagesbeginn(tag)
    return s, s + dt.timedelta(days=1)


def wallbox_gegen_netz(D: Daten) -> dict[str, float] | None:
    """Zieht die Wallbox mehr, als der Netzzähler fürs ganze Haus zeigt (ohne PV, Akku leer)? Dann misst einer falsch.

    Liefert Mittelwerte der auffälligen Ladestunden der letzten 7 Tage oder None.
    """
    wb_id, netz_id = D.c("wallbox_leistung"), D.c("netz_leistung")
    if not wb_id or not netz_id:
        return None
    s7 = D.tagesbeginn(D.heute - dt.timedelta(days=7))
    wb = stunden_leistung(D, wb_id, s7, D.jetzt)
    netz = stunden_leistung(D, netz_id, s7, D.jetzt)
    pv: dict[dt.datetime, float] = {}
    for eid in D.liste("pv_leistung"):
        for t, w in stunden_leistung(D, eid, s7, D.jetzt).items():
            pv[t] = pv.get(t, 0.0) + max(0.0, w)
    akku: dict[dt.datetime, float] = {}
    if D.c("akku_entladen"):
        for z in D.stundenzeilen(D.c("akku_entladen"), s7, D.jetzt):
            if z.delta is not None:
                akku[z.start] = z.delta * 1000  # kWh in einer Stunde ≈ mittlere W
    wp = stunden_leistung(D, D.c("wp_leistung"), s7, D.jetzt)
    laden = [(t, w) for t, w in wb.items() if w >= 2000 and t in netz]
    if len(laden) < 2:
        return None
    auffaellig = []
    for t, w in laden:
        verfuegbar = netz[t] + pv.get(t, 0.0) + akku.get(t, 0.0)
        if w > verfuegbar * 1.05 + 300:
            auffaellig.append((t, w, netz[t], verfuegbar, abs(wp.get(t, 0.0))))
    if len(auffaellig) < 2 or len(auffaellig) < 0.5 * len(laden):
        return None
    wb_m = mittel([a[1] for a in auffaellig]) or 0.0
    netz_m = mittel([a[2] for a in auffaellig]) or 0.0
    wp_m = mittel([a[4] for a in auffaellig]) or 0.0
    # sichtbarer Anteil der Wallbox: was der Zähler über WP und ~300 W Grundlast hinaus zeigt
    sichtbar = max(0.0, min(1.0, (mittel([a[3] for a in auffaellig]) - wp_m - 300) / wb_m)) if wb_m else 0.0
    return {"stunden": len(auffaellig), "ladestunden": len(laden), "wallbox_w": wb_m, "netz_w": netz_m,
            "wp_w": wp_m, "sichtbar": sichtbar}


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

    # Kosten heute und gestern (Netzbezug × Strompreis − Einspeisung × Vergütung)
    bezug_heute = D.summe(D.c("netz_bezug"), heute_start, D.jetzt, abdeckung=0.5)
    einsp_heute = D.summe(D.c("netz_einspeisung"), heute_start, D.jetzt, abdeckung=0.5) or 0.0
    p_bezug = preis(D, "strompreis", 0.35)
    p_einsp = preis(D, "einspeiseverguetung", 0.08)
    kosten_typisch_jetzt = typische_netzkosten_bis_jetzt(D)
    kosten_heute = None
    if bezug_heute is not None:
        kosten_heute = bezug_heute * p_bezug - einsp_heute * p_einsp
        B.kennzahl("kosten_heute", "Stromkosten heute", kosten_heute, "€", 2, text=euro(kosten_heute, genau=True), symbol="mdi:currency-eur",
                   vergleich=f"{de(bezug_heute)} kWh Netz zu {ct(p_bezug)}"
                   + (f" · üblich bis jetzt {euro(kosten_typisch_jetzt, genau=True)}" if kosten_typisch_jetzt is not None else ""))
        B.kpi["kosten_heute"] = kosten_heute
    kosten_gestern = tag_netzkosten(D, gestern)
    kosten_typisch = median_oder_none(tag_netzkosten(D, t) for t in vortage)
    if kosten_gestern is not None:
        B.kennzahl("kosten_gestern", "Stromkosten gestern", kosten_gestern, "€", 2, text=euro(kosten_gestern, genau=True), symbol="mdi:cash",
                   vergleich=f"üblich {euro(kosten_typisch, genau=True)} · Einspeisung abgezogen" if kosten_typisch is not None
                   else "Einspeisung abgezogen")
        B.kpi["kosten_gestern"] = kosten_gestern

    def kosten_vergleich(ist: float | None, ueblich: float | None, kwh_diff: float, wann: str) -> tuple[str, str]:
        """Kosten-Satz und Kurzform für „mehr/weniger Strom als üblich“: aus dem Netzzähler, sonst kWh × Strompreis."""
        if ist is not None and ueblich is not None:
            diff = ist - ueblich
            return (f"{wann} {euro(ist, genau=True)} fürs Netz (Einspeisung abgezogen), üblich {euro(ueblich, genau=True)} – also "
                    f"{euro(abs(diff), genau=True)} {'mehr' if diff >= 0 else 'weniger'}.", kurz(diff, vorzeichen=True))
        diff = kwh_diff * p_bezug
        return (f"{euro(abs(diff))} {'mehr' if diff >= 0 else 'weniger'} ({de(abs(kwh_diff))} kWh × {ct(p_bezug)}).",
                kurz(diff, vorzeichen=True))

    # --- Gestern auffällig?
    if v_gestern is not None and v_typisch is not None and v_typisch > 2:
        diff = v_gestern - v_typisch
        rel = diff / v_typisch
        if rel >= 0.25 and diff >= 5:
            treiber = [t for t in _treiber(D, gestern, vortage) if t[1] >= 0.5]
            teile = [f"{n} +{de(d)} kWh ({euro(d * p_bezug, vorzeichen=True)}" + (f"; {g})" if g else ")") for n, d, g in treiber[:4]]
            kosten_text, kosten_k = kosten_vergleich(kosten_gestern, kosten_typisch, diff, "gestern")
            B.neu(
                "gestern_hoch", "hinweis", f"Gestern {prozent(rel, vorzeichen=True)} Strom",
                f"Gestern wurden {de(v_gestern)} kWh verbraucht, üblich sind {de(v_typisch)} kWh (Median der 14 Tage davor).",
                kosten=kosten_text,
                kosten_kurz=kosten_k,
                warum=("Mehr gebraucht haben: " + aufzaehlung(teile) + ".") if teile else "Kein einzelner Verbraucher sticht heraus.",
                tipp="Ist der Mehrverbrauch erklärbar (kalter Tag, Auto geladen, Wäschetag), ist alles gut. Sonst lohnt ein Blick auf die genannten Geräte.",
                werte={"gestern": v_gestern, "ueblich": v_typisch},
                symbol="mdi:trending-up",
            )
        elif rel <= -0.3 and diff <= -5:
            kosten_text, kosten_k = kosten_vergleich(kosten_gestern, kosten_typisch, diff, "gestern")
            B.neu(
                "gestern_niedrig", "info", f"Gestern {prozent(-rel)} weniger Strom",
                f"Gestern {de(v_gestern)} kWh statt üblicher {de(v_typisch)} kWh.",
                kosten=kosten_text,
                kosten_kurz=kosten_k,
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
            kosten_text, kosten_k = kosten_vergleich(kosten_heute, kosten_typisch_jetzt, diff, "bisher")
            B.neu(
                "heute_hoch", "info", "Heute bisher deutlich mehr Strom",
                f"Seit Mitternacht {de(heute)} kWh, an den letzten 14 Tagen bis zu dieser Uhrzeit üblich {de(typisch_jetzt)} kWh.",
                kosten=kosten_text,
                kosten_kurz=kosten_k,
                warum=("Gerade läuft: " + aufzaehlung(jetzt_teile) + ".") if jetzt_teile else "",
                symbol="mdi:chart-line",
            )

    # --- Wallbox gegen Netzzähler: sieht der Hauszähler das Laden vollständig?
    unsicher = D.meta.setdefault("unsicher", set())
    wn = wallbox_gegen_netz(D)
    if wn:
        unsicher.add("netz")
        B.neu(
            "wallbox_netz", "warnung", "Netzzähler sieht weniger, als die Wallbox lädt",
            f"In {wn['stunden']} Ladestunden der letzten 7 Tage lud die Wallbox im Mittel mit {de(wn['wallbox_w'] / 1000, 1)} kW, "
            f"der Netzzähler zeigte fürs ganze Haus aber nur {de(wn['netz_w'] / 1000, 1)} kW – ohne Sonne und mit leerem Akku.",
            kosten=NUR_AUSWERTUNG + ". Nur die Auswertungen (auch die Stromkosten hier) fallen zu niedrig aus.",
            warum="Das geht physikalisch nicht, wenn beide richtig messen und die Wallbox hinter dem Netzzähler hängt. "
            f"Der Hauszähler sieht nur rund {prozent(wn['sichtbar'])} der Ladeleistung. Dann rechnen Energie-Dashboard, Autarkie, "
            "das Überschussladen von evcc und diese Analyse mit zu wenig Hausverbrauch – an Ladetagen fehlen schnell 20 kWh und mehr.",
            tipp="Vom Elektriker prüfen lassen, ob alle drei Phasen (Wallbox und Haus) durch den Fronius Smart Meter laufen und dessen "
            "Anschlüsse bzw. Stromwandler zur richtigen Phase gehören. Gegenprobe: Zählerstand des Netzbetreiber-Zählers eine Woche lang "
            "mit dem Netzbezug in Home Assistant vergleichen.",
            werte={k: round(v, 3) if isinstance(v, float) else v for k, v in wn.items()},
            symbol="mdi:meter-electric-outline",
        )

    # --- Haushaltsstrom (ohne WP und Wallbox) vs. Stromspiegel – nur Tage ohne Autoladen
    tage30 = [D.heute - dt.timedelta(days=i) for i in range(1, 31)]
    lade = ladetage(D, tage30)
    ohne = [t for t in tage30 if t not in lade]
    basis_tage = ohne if len(ohne) >= 5 else tage30
    hh_tage = [haushalt(D, *_tag(D, t)) for t in basis_tage]
    hh_mittel = mittel(hh_tage)
    personen = int(D.c("personen", 4) or 4)
    if hh_mittel is not None and len([x for x in hh_tage if x is not None]) >= 5:
        jahr = hh_mittel * 365
        ref = V.stromspiegel(personen)
        basis_text = f" (aus {len(basis_tage)} Tagen ohne Autoladen)" if basis_tage is ohne and lade else ""
        unsicher_text = ""
        if "wp_strom" in unsicher or "netz" in unsicher:
            welche = [t for k, t in (("wp_strom", "Wärmepumpen-Strom"), ("netz", "Netzzähler")) if k in unsicher]
            unsicher_text = (f" Vorsicht: Die Messung von {aufzaehlung(welche)} ist unstimmig (siehe dort) – der Wert ist deshalb unsicher.")
        B.kennzahl("haushalt_jahr", "Haushaltsstrom aufs Jahr", jahr, "kWh", 0, symbol="mdi:home-outline",
                   vergleich=f"≈ {euro(jahr * p_bezug)} · ähnliche Haushalte Ø {de(ref, 0)} kWh" + (" · unsicher" if unsicher_text else ""))
        hh_kosten = (f"≈ {euro(jahr * p_bezug)} im Jahr, ähnliche Haushalte ≈ {euro(ref * p_bezug)} – zum Strompreis gerechnet "
                     f"({ct(p_bezug)}); was die PV deckt, kostet tatsächlich weniger.")
        B.kpi["haushaltsstrom_jahr"] = jahr
        if jahr < 0:
            pass
        elif unsicher_text:
            B.neu(
                "haushalt_vergleich", "info", "Haushaltsstrom: Vergleich noch unsicher",
                f"Ohne Wärmepumpe und Wallbox hochgerechnet {de(jahr, 0)} kWh/Jahr{basis_text} – ähnliche Haushalte "
                f"({personen} Personen, Einfamilienhaus) Ø {de(ref, 0)} kWh.{unsicher_text}",
                kosten=hh_kosten,
                kosten_kurz=kurz(jahr * p_bezug, "Jahr"),
                quelle=V.STROMSPIEGEL_QUELLE,
                symbol="mdi:scale-balance",
            )
        elif jahr > ref * 1.3:
            B.neu(
                "haushalt_hoch", "hinweis", "Haushaltsstrom über dem Durchschnitt",
                f"Ohne Wärmepumpe und Wallbox braucht ihr hochgerechnet {de(jahr, 0)} kWh im Jahr{basis_text}. "
                f"{personen}-Personen-Haushalte im Einfamilienhaus brauchen im Schnitt {de(ref, 0)} kWh.",
                kosten=f"≈ {euro(jahr * p_bezug)} im Jahr, ähnliche Haushalte ≈ {euro(ref * p_bezug)} – also ≈ "
                f"{euro((jahr - ref) * p_bezug)} mehr ({ct(p_bezug)}; was die PV deckt, kostet tatsächlich weniger).",
                kosten_kurz=kurz((jahr - ref) * p_bezug, "Jahr", vorzeichen=True),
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
                f"Ohne Wärmepumpe und Wallbox hochgerechnet {de(jahr, 0)} kWh/Jahr{basis_text} – ähnliche Haushalte ({personen} Personen, Einfamilienhaus) Ø {de(ref, 0)} kWh.",
                kosten=hh_kosten,
                kosten_kurz=kurz(jahr * p_bezug, "Jahr"),
                quelle=V.STROMSPIEGEL_QUELLE,
                symbol="mdi:scale-balance",
            )

    # --- Grundlast: geprüfter Wert aus peBs Grundlast – sonst eigene Rechnung nachts 1–5 Uhr ohne WP und Wallbox
    if D.c("grundlast_quelle"):
        grundlast_aus_integration(D, B, D.c("grundlast_quelle"), p_bezug)
    else:
        def nacht_minimum(tag: dt.date) -> float | None:
            s = D.tagesbeginn(tag)
            laden = ladestunden(D, s, s + dt.timedelta(hours=6)) or set()
            werte = []
            for h in range(1, 5):
                a = s + dt.timedelta(hours=h)
                if a in laden:
                    continue  # Ladezähler buchen oft erst am Ende – die Stunde wäre verfälscht
                werte.append(haushalt(D, a, a + dt.timedelta(hours=1)))
            werte = [w for w in werte if w is not None and w >= 0]
            return min(werte) * 1000 if werte else None

        jetzt_nacht = median_oder_none(nacht_minimum(D.heute - dt.timedelta(days=i)) for i in range(0, 7))
        frueher = median_oder_none(nacht_minimum(D.heute - dt.timedelta(days=i)) for i in range(7, 29))
        if jetzt_nacht is not None:
            grundlast_befunde(B, jetzt_nacht, frueher, p_bezug)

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
                kosten=NUR_AUSWERTUNG + ".",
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


def grundlast_befunde(B: Bereich, wert: float, frueher: float | None, p_bezug: float, bekannt: str = "") -> None:
    """Kennzahl „Grundlast nachts“ und die Befunde „gestiegen“ bzw. „eher hoch“."""
    kwh_jahr = wert * 8.76
    B.kennzahl("grundlast", "Grundlast nachts", wert, "W", 0, symbol="mdi:power-plug-outline",
               vergleich=f"≈ {de(kwh_jahr, 0)} kWh ≈ {euro(kwh_jahr * p_bezug)} im Jahr" + (f", vorher {de(frueher, 0)} W" if frueher else ""))
    B.kpi["grundlast"] = wert
    if frueher is not None and wert > frueher * 1.3 and wert - frueher >= 40:
        mehr = wert - frueher
        B.neu(
            "grundlast_gestiegen", "hinweis", "Grundlast ist gestiegen",
            f"Nachts laufen jetzt dauerhaft rund {de(wert, 0)} W, in den Wochen davor {de(frueher, 0)} W.",
            kosten=f"{de(mehr, 0)} W mehr rund um die Uhr sind ≈ {de(mehr * 8.76, 0)} kWh bzw. ≈ {euro(mehr * 8.76 * p_bezug)} "
            f"mehr im Jahr ({ct(p_bezug)}); die ganze Grundlast kostet ≈ {euro(kwh_jahr * p_bezug)} im Jahr.",
            kosten_kurz=kurz(mehr * 8.76 * p_bezug, "Jahr", vorzeichen=True),
            warum="Meist ist ein Gerät dazugekommen oder hängt fest (Heizlüfter, Pumpe, Ladegerät, Rechner)." + bekannt,
            tipp="Nachts schauen, welche Steckdosen/Geräte Leistung zeigen; Messsteckdosen helfen.",
            symbol="mdi:sleep",
        )
    elif wert >= 250:
        B.neu(
            "grundlast_hoch", "info", "Grundlast eher hoch",
            f"Nachts laufen dauerhaft rund {de(wert, 0)} W (≈ {de(kwh_jahr, 0)} kWh/Jahr).",
            kosten=f"≈ {euro(kwh_jahr * p_bezug)} im Jahr, wenn alles aus dem Netz kommt ({ct(p_bezug)}) – tagsüber deckt die PV "
            f"einen Teil. Jede 10 W weniger sparen ≈ {euro(10 * 8.76 * p_bezug)} im Jahr.",
            kosten_kurz=kurz(kwh_jahr * p_bezug, "Jahr"),
            warum="Dauerverbraucher wie NAS, Aquarium, Router, Kühlgeräte und Standby summieren sich." + bekannt,
            tipp="Geräte, die nachts nicht gebraucht werden, mit Zeitschaltung oder Steckerleiste abschalten.",
            symbol="mdi:power-sleep",
        )


UNSICHER = ("unplausibel", "keine_leistung", "keine_daten")


def grundlast_aus_integration(D: Daten, B: Bereich, eid: str, p_bezug: float) -> None:
    """Grundlast aus peBs Grundlast: deren Wert ist gegen den offiziellen Zähler geprüft. Ohne Wert sagen, warum."""
    wert = D.wert(eid)
    qualitaet = str(D.attr(eid, "qualitaet") or "")
    hinweis_text = str(D.attr(eid, "hinweis") or "")
    if wert is not None:
        vorher = D.attr(eid, "vorher_w")
        bekannt = D.attr(eid, "bekannte_geraete") or {}
        teile = [f"{name} {de(w, 0)} W" for name, w in sorted(bekannt.items(), key=lambda x: -(x[1] or 0)) if w is not None]
        unbekannt = D.attr(eid, "unbekannt_w")
        bekannt_text = ""
        if teile:
            bekannt_text = f" Einzeln gemessen: {aufzaehlung(teile)}"
            bekannt_text += f"; unbekannt bleiben ≈ {de(unbekannt, 0)} W." if unbekannt is not None else "."
        grundlast_befunde(B, wert, float(vorher) if isinstance(vorher, (int, float)) else None, p_bezug, bekannt_text)
        return
    if qualitaet in UNSICHER:
        B.kennzahl("grundlast", "Grundlast nachts", None, "W", 0, text="unsicher", symbol="mdi:power-plug-outline",
                   vergleich="Messquelle nicht plausibel")
        B.kpi["grundlast"] = None
        B.neu(
            "grundlast_messung", "hinweis", "Grundlast: Messung unsicher",
            hinweis_text or "peBs Grundlast kann die Grundlast gerade nicht zuverlässig messen.",
            kosten=NUR_AUSWERTUNG + ".",
            warum="peBs Grundlast prüft jede Messquelle gegen den offiziellen Zähler. Misst sie falsch, zeigt sie lieber keinen Wert als einen falschen.",
            tipp="Am offiziellen Zähler die PIN eingeben („PIN oFF“, „InF on“) oder die Stromwandler vom Elektriker prüfen lassen – danach erscheint der Wert von selbst.",
            symbol="mdi:alert-decagram-outline",
        )
    else:
        B.kennzahl("grundlast", "Grundlast nachts", None, "W", 0, text="–", symbol="mdi:power-plug-outline",
                   vergleich="noch zu wenig ruhige Nächte" if qualitaet == "wenig_daten" else "noch keine Auswertung")

