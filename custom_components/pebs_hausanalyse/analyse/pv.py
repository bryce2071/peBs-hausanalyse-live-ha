"""PV und Akku: Erzeugung gegen Prognose, Wechselrichter einzeln, Eigenverbrauch, Autarkie, Akku-Wirkungsgrad."""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable

from .basis import Bereich, Daten, aufzaehlung, de, median_oder_none, prozent, zahl
from .energie import bestes_fenster, gesamtverbrauch, pv_ids, pv_jetzt_kw, stunden_des_tages, ueberschuss_je_stunde, ueberschuss_zeiten
from .kosten import KEINE, ct, euro, kurz, strom_wert, strompreis, verguetung

KEY = "pv"
OK_WERTE = {"no_error", "no error", "0", "ok", "running", "none", "kein fehler", "normal", "keine", ""}
# Zustände, die bei wenig Licht normal sind (Fronius: 306 „Power low“, 307 „DC low“, Standby/Nachtbetrieb)
WENIG_LICHT = ("too_little_dc_power", "too little dc power", "dc_low", "dc low", "power_low", "power low", "standby",
               "sleep", "night", "nacht", "startup", "starting", "zu wenig dc", "dc-spannung zu gering")


def _prognose_des_tages(D: Daten, tag: dt.date) -> float | None:
    """Prognose eines vergangenen Tages: Wert am Vormittag (9–10 Uhr) aus der Stundenstatistik."""
    eid = D.c("pv_prognose_heute")
    if not eid:
        return None
    start = D.tagesbeginn(tag)
    for stunde in (9, 10, 8, 11, 12):
        for z in D.stundenzeilen(eid, start + dt.timedelta(hours=stunde), start + dt.timedelta(hours=stunde + 1)):
            if z.mittel is not None and z.mittel > 0:
                return z.mittel
    return None


def _uebrig_bei_aehnlicher_sonne(D: Daten, prognose: float, pv_tag: Callable[[dt.date], float | None]) -> tuple[float, str] | None:
    """Wie viel an den letzten Tagen mit ähnlich viel Sonne wirklich übrig war: (kWh, Uhrzeit) – oder None.

    Ähnlich heißt 80–125 % der heutigen Prognose: Tage mit viel mehr Sonne sagen wenig über heute. None, wenn an den
    meisten dieser Tage nicht genug für einen Gerätelauf ins Netz ging (im Winter nehmen Wärmepumpe und Akku auch an
    sonnigen Tagen alles auf), wenn es keine vergleichbaren Tage gab oder wenn ein Einspeisezähler fehlt.
    """
    ueber = ueberschuss_je_stunde(D, D.tagesbeginn(D.heute - dt.timedelta(days=30)), D.tagesbeginn(D.heute))
    if ueber is None:
        return None
    aehnlich: list[tuple[dt.date, float, bool]] = []
    for i in range(1, 31):
        tag = D.heute - dt.timedelta(days=i)
        pv = pv_tag(tag)
        if pv is None or not 0.8 * prognose <= pv <= 1.25 * prognose:
            continue
        stunden = stunden_des_tages(D, tag)
        aehnlich.append((tag, sum(ueber.get(h, 0.0) for h in stunden), bestes_fenster(ueber, stunden, 2)[0] >= 1.0))
    genug = [a for a in aehnlich if a[2]]
    if not aehnlich or len(genug) * 2 < len(aehnlich):
        return None
    zeiten = ueberschuss_zeiten(D, ueber, [a[0] for a in genug])
    wann = f"zwischen {zeiten[0]} und {zeiten[1]} Uhr" if zeiten else "mittags"
    return median_oder_none(a[1] for a in aehnlich) or 0.0, wann


def analysieren(D: Daten) -> Bereich:
    B = Bereich(KEY, "PV & Akku", "mdi:solar-power-variant")
    ids = pv_ids(D)
    if not ids:
        B.aktiv = False
        B.zusammenfassung = "Keine PV-Anlage eingerichtet."
        return B
    heute_s = D.tagesbeginn(D.heute)
    gestern = D.gestern()
    g_s, g_e = D.tagesbeginn(gestern), heute_s
    p, verg = strompreis(D), verguetung(D)

    def pv_tag(tag: dt.date) -> float | None:
        werte = [D.tag_summe(e, tag) for e in ids]
        werte = [w for w in werte if w is not None]
        return sum(werte) if werte else None

    pv_heute = sum(D.summe(e, heute_s, D.jetzt, abdeckung=0.3) or 0.0 for e in ids)
    prognose = D.wert(D.c("pv_prognose_heute"))
    einsp_heute = D.summe(D.c("netz_einspeisung"), heute_s, D.jetzt, abdeckung=0.3) or 0.0
    wert_heute = max(0.0, pv_heute - einsp_heute) * p + min(einsp_heute, pv_heute) * verg
    B.kennzahl("pv_heute", "PV heute", pv_heute, "kWh", symbol="mdi:solar-power",
               vergleich=(f"Prognose {de(prognose)} kWh · " if prognose is not None else "") + f"≈ {euro(wert_heute)} wert")
    B.kpi["pv_heute"] = pv_heute
    morgen = D.wert(D.c("pv_prognose_morgen"))
    if morgen is not None:
        B.kennzahl("prognose_morgen", "Prognose morgen", morgen, "kWh", symbol="mdi:weather-partly-cloudy")

    # --- Erzeugung gegen Prognose
    trefferquoten = []
    for i in range(1, 15):
        tag = D.heute - dt.timedelta(days=i)
        ist, prog = pv_tag(tag), _prognose_des_tages(D, tag)
        if ist is not None and prog and prog >= 2:
            trefferquoten.append(ist / prog)
    quote = median_oder_none(trefferquoten)
    if quote is not None:
        B.kennzahl("treffer", "Ist / Prognose (14 Tage)", quote * 100, "%", 0, symbol="mdi:bullseye-arrow")
        B.kpi["prognose_treffer"] = quote * 100
    ist_g, prog_g = pv_tag(gestern), _prognose_des_tages(D, gestern)
    if ist_g is not None and prog_g and prog_g >= 5 and ist_g < 0.6 * prog_g:
        gruende = []
        if quote is not None and quote < 0.8:
            gruende.append(f"die Prognose liegt auch sonst oft zu hoch (im Mittel trifft sie {prozent(quote)})")
        t = D.tag_mittel(D.c("aussentemp"), gestern)
        if t is not None and t <= 1:
            gruende.append("Schnee oder Reif auf den Modulen ist möglich")
        wert_kwh = strom_wert(D, g_s, g_e)
        fehlt = prog_g - ist_g
        B.neu(
            "unter_prognose", "hinweis", "PV gestern deutlich unter Prognose",
            f"Gestern kamen {de(ist_g)} kWh, vorhergesagt waren {de(prog_g)} kWh ({prozent(ist_g / prog_g)}).",
            kosten=f"die {de(fehlt)} kWh weniger als vorhergesagt wären ≈ {euro(fehlt * wert_kwh)} wert gewesen ({ct(wert_kwh)}: selbst "
            "genutzt spart Sonnenstrom den Strompreis, eingespeist bringt er die Vergütung).",
            kosten_kurz=kurz(fehlt * wert_kwh),
            warum=("Mögliche Gründe: " + aufzaehlung(gruende + ["Wolken anders als vorhergesagt", "Verschattung", "Störung am Wechselrichter"]) + "."),
            tipp="Passiert das öfter, Wechselrichter-Meldungen und die Werte der einzelnen Modulflächen in Solarweb prüfen.",
            symbol="mdi:solar-power-variant-outline",
        )

    # --- Wechselrichter einzeln: fällt einer im Verhältnis ab?
    if len(ids) >= 2:
        def anteil(tag: dt.date) -> float | None:
            w = [D.tag_summe(e, tag) for e in ids]
            if any(x is None for x in w) or sum(w) < 2:  # type: ignore[arg-type]
                return None
            return w[1] / sum(w)  # type: ignore[arg-type]
        frueher = median_oder_none(anteil(D.heute - dt.timedelta(days=i)) for i in range(2, 31))
        jetzt = anteil(gestern)
        w_g = [D.tag_summe(eid, gestern) or 0.0 for eid in ids]
        wert_kwh = strom_wert(D, g_s, g_e)

        def wr_kosten(fehlt: float) -> tuple[str, str]:
            fehlt = max(0.0, fehlt)
            return (f"gestern fehlten grob {de(fehlt, 1)} kWh ≈ {euro(fehlt * wert_kwh)}; jeder Tag so ≈ {euro(fehlt * wert_kwh * 30)} im "
                    f"Monat ({ct(wert_kwh)}).", kurz(fehlt * wert_kwh))

        if frueher and jetzt is not None and frueher > 0.05 and jetzt < 0.6 * frueher:
            kosten_text, kosten_k = wr_kosten((sum(w_g) - w_g[1]) * frueher / (1 - frueher) - w_g[1])
            B.neu(
                "wechselrichter_anteil", "warnung", f"{D.name(ids[1])} liefert ungewöhnlich wenig",
                f"Gestern kam nur {prozent(jetzt)} des PV-Stroms von {D.name(ids[1])}, sonst {prozent(frueher)}.",
                kosten=kosten_text,
                kosten_kurz=kosten_k,
                warum="Wenn eine Anlage im Verhältnis zur anderen abfällt, ist meist sie gestört oder abgeschaltet (Wolken treffen beide).",
                tipp="Wechselrichter-Display bzw. Solarweb prüfen; ggf. Wechselrichter neu starten.",
                symbol="mdi:solar-panel",
            )
        elif frueher and jetzt is not None and frueher < 0.95 and jetzt > 1 - 0.6 * (1 - frueher):
            kosten_text, kosten_k = wr_kosten((sum(w_g) - w_g[0]) * (1 - frueher) / frueher - w_g[0])
            B.neu(
                "wechselrichter_anteil", "warnung", f"{D.name(ids[0])} liefert ungewöhnlich wenig",
                f"Gestern kam fast der ganze PV-Strom von {D.name(ids[1])}.",
                kosten=kosten_text,
                kosten_kurz=kosten_k,
                tipp="Wechselrichter-Display bzw. Solarweb prüfen.",
                symbol="mdi:solar-panel",
            )

    dunkel = pv_jetzt_kw(D) < 0.3 or D.zustand("sun.sun") == "below_horizon"
    for eid in D.liste("wechselrichter_fehler"):
        zustand = (D.zustand(eid) or "").strip()
        if dunkel and any(w in zustand.lower() for w in WENIG_LICHT):
            continue  # bei Dunkelheit/wenig Licht normal
        if zustand.lower() not in OK_WERTE and zustand.lower() not in ("unavailable", "unknown"):
            B.neu(f"fehler_{eid}", "warnung", f"{D.name(eid)}: {zustand}", f"Der Wechselrichter meldet „{zustand}“.",
                  kosten=f"{KEINE}, solange er Strom liefert – fällt er aus, fehlt sein Ertrag.",
                  tipp="Fehlercode in Solarweb bzw. im Handbuch nachschlagen.", symbol="mdi:alert-circle-outline")

    # --- Eigenverbrauch und Autarkie (7 Tage)
    s7, e7 = D.tagesbeginn(D.heute - dt.timedelta(days=7)), heute_s
    pv7 = sum(D.summe(e, s7, e7) or 0.0 for e in ids)
    einsp7 = D.summe(D.c("netz_einspeisung"), s7, e7)
    bezug7 = D.summe(D.c("netz_bezug"), s7, e7)
    verbrauch7 = gesamtverbrauch(D, s7, e7)
    if pv7 > 1 and einsp7 is not None:
        ev = max(0.0, min(1.0, (pv7 - einsp7) / pv7))
        B.kennzahl("eigenverbrauch", "Eigenverbrauch 7 Tage", ev * 100, "%", 0, symbol="mdi:home-import-outline",
                   vergleich=f"{de(einsp7)} kWh eingespeist ≈ {euro(einsp7 * verg)}")
        B.kpi["eigenverbrauch_7_tage"] = ev * 100
    if verbrauch7 and bezug7 is not None:
        aut = max(0.0, min(1.0, 1 - bezug7 / verbrauch7))
        B.kennzahl("autarkie", "Autarkie 7 Tage", aut * 100, "%", 0, symbol="mdi:shield-home-outline",
                   vergleich=f"{de(bezug7)} kWh aus dem Netz ≈ {euro(bezug7 * p)}")
        B.kpi["autarkie_7_tage"] = aut * 100

    # --- Akku
    laden, entladen = D.c("akku_laden"), D.c("akku_entladen")
    kap = zahl(D.c("akku_kapazitaet"))
    if kap and kap > 100:  # in Wh angegeben
        kap = kap / 1000
    soc = D.wert(D.c("akku_soc"))
    if laden and entladen:
        s30 = D.tagesbeginn(D.heute - dt.timedelta(days=30))
        l30, e30 = D.summe(laden, s30, heute_s), D.summe(entladen, s30, heute_s)
        en7 = D.summe(entladen, s7, e7)
        if en7 is not None and kap:
            zyklen = en7 / kap / 7
            B.kennzahl("zyklen", "Akku-Zyklen je Tag (7 T.)", zyklen, "", 2, symbol="mdi:battery-sync",
                       vergleich=f"Ladestand jetzt {de(soc, 0)} %" if soc is not None else None)
            B.kpi["akku_zyklen"] = zyklen
        if l30 and e30 is not None and l30 >= 30:
            wg = e30 / l30
            B.kennzahl("wirkungsgrad", "Akku: raus / rein (30 T.)", wg * 100, "%", 0, symbol="mdi:battery-heart-variant")
            B.kpi["akku_wirkungsgrad"] = wg * 100
            if wg < 0.8:
                B.neu(
                    "akku_wirkungsgrad", "hinweis", "Akku verliert viel Energie",
                    f"In 30 Tagen gingen {de(l30, 0)} kWh in den Akku und nur {de(e30, 0)} kWh wieder heraus ({prozent(wg)}).",
                    kosten=f"grob ≈ {euro((l30 - e30) * p)} in 30 Tagen ({de(l30 - e30, 0)} kWh, die abends fehlen und dann aus dem "
                    f"Netz kommen, {ct(p)}); gegenüber üblichen 90 % sind ≈ {euro(max(0.0, 0.9 * l30 - e30) * p)} zu viel.",
                    kosten_kurz=kurz(max(0.0, 0.9 * l30 - e30) * p, "30 T."),
                    warum="Üblich sind rund 85–95 %. Verluste entstehen durch Umwandlung, Eigenverbrauch des Speichers und "
                    "Heizung im Winter; ein großer Teil kann auch noch im Akku stecken, wenn er voller ist als vor 30 Tagen.",
                    tipp="Über einen längeren Zeitraum beobachten; bleibt es so, Speicher-Einstellungen/Firmware prüfen.",
                    symbol="mdi:battery-alert-variant-outline",
                )
        # nachts leer?
        if D.c("akku_soc"):
            leer = 0
            naechte = 0
            nachtbezug = 0.0  # Netzbezug fürs Haus 0–7 Uhr, ohne das Laden des Autos
            moeglich = 0.0  # davon hätte ein voller Akku höchstens so viel decken können
            for i in range(0, 7):
                s = D.tagesbeginn(D.heute - dt.timedelta(days=i))
                werte = [z.minimum for z in D.stundenzeilen(D.c("akku_soc"), s, s + dt.timedelta(hours=7)) if z.minimum is not None]
                if werte:
                    naechte += 1
                    if min(werte) <= 10:
                        leer += 1
                    e_n = min(D.jetzt, s + dt.timedelta(hours=7))
                    haus = max(0.0, (D.summe(D.c("netz_bezug"), s, e_n, abdeckung=0.5) or 0.0)
                               - (D.summe(D.c("wallbox_energie"), s, e_n, abdeckung=0.5) or 0.0))
                    nachtbezug += haus
                    moeglich += min(haus, kap) if kap else haus
            if naechte >= 5 and leer >= naechte - 1:
                B.neu(
                    "akku_nachts_leer", "info", "Akku ist nachts meist leer",
                    f"In {leer} der letzten {naechte} Nächte fiel der Ladestand auf 10 % oder darunter.",
                    kosten=f"nachts (0–7 Uhr) kamen in diesen {naechte} Nächten {de(nachtbezug, 0)} kWh fürs Haus aus dem Netz (ohne Auto) "
                    f"≈ {euro(nachtbezug * p)}. Mit vollem Akku wären bis zu {de(moeglich, 0)} kWh davon Sonnenstrom gewesen – "
                    f"≈ {euro(moeglich * (p - verg))} weniger ({ct(p)} statt der entgangenen Vergütung von {ct(verg)}).",
                    kosten_kurz=kurz(nachtbezug * p, f"{naechte} Nächte"),
                    warum="Im Winter liefert die PV zu wenig, um den Akku für die Nacht zu füllen – das ist normal. Im Sommer wäre es "
                    "ein Zeichen für einen zu kleinen Speicher oder große Verbraucher in der Nacht (Wallbox, Wärmepumpe).",
                    symbol="mdi:battery-10",
                )

    # --- Tipp für heute – nur, wenn an ähnlich sonnigen Tagen zuletzt wirklich Strom übrig war
    uebrig = None
    if prognose is not None and prognose >= 10 and D.jetzt.hour < 12:
        uebrig = _uebrig_bei_aehnlicher_sonne(D, prognose, pv_tag)
    if prognose is not None and uebrig is not None:
        kwh, wann = uebrig
        B.neu(
            "sonne_heute", "info", f"Heute viel Sonne erwartet ({de(prognose, 0)} kWh)",
            f"An ähnlich sonnigen Tagen waren zuletzt rund {de(kwh, 0)} kWh übrig, meist {wann} – Waschmaschine, Spülmaschine, "
            "Trockner und das Auto am besten dann laufen lassen.",
            kosten=f"wer das Übrige heute selbst nutzt statt einzuspeisen, spart bis zu ≈ {euro(kwh * (p - verg))} "
            f"({de(kwh, 0)} kWh × ({ct(p)} − {ct(verg)})).",
            kosten_kurz=f"bis −{euro(kwh * (p - verg))}",
            symbol="mdi:weather-sunny",
        )

    teile = [f"PV heute {de(pv_heute)} kWh"]
    if prognose is not None:
        teile.append(f"Prognose {de(prognose)} kWh")
    if soc is not None:
        teile.append(f"Akku {de(soc, 0)} %")
    B.zusammenfassung = " · ".join(teile)
    return B
