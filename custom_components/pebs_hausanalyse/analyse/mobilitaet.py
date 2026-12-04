"""Wallbox und E-Auto: geladene Energie, Verbrauch je 100 km, Sonnenstrom im Auto, Ladegrenze, Akku-Gesundheit."""

from __future__ import annotations

import datetime as dt

from . import vergleich as V
from .basis import Bereich, Daten, de, mittel, prozent, zahl
from .kosten import KEINE, ct, euro, kurz, strompreis, verguetung

KEY = "mobilitaet"


def _km_stand(D: Daten, tag: dt.date) -> float | None:
    eid = D.c("auto_km")
    if not eid:
        return None
    return D.tag_maximum(eid, tag)


def analysieren(D: Daten) -> Bereich:
    B = Bereich(KEY, "Wallbox & E-Auto", "mdi:car-electric")
    wb = D.c("wallbox_energie")
    if not wb and not D.c("auto_soc"):
        B.aktiv = False
        B.zusammenfassung = "Keine Wallbox eingerichtet."
        return B
    auto = D.c("auto_name", "E-Auto")
    heute_s = D.tagesbeginn(D.heute)
    s7 = D.tagesbeginn(D.heute - dt.timedelta(days=7))
    s30 = D.tagesbeginn(D.heute - dt.timedelta(days=30))
    geladen_heute = D.summe(wb, heute_s, D.jetzt, abdeckung=0.3) if wb else None
    geladen_7 = D.summe(wb, s7, heute_s) if wb else None
    geladen_30 = D.summe(wb, s30, heute_s) if wb else None
    # Preis je geladener kWh: Sonnenstrom zählt mit der entgangenen Einspeisevergütung, der Rest mit dem Strompreis
    p, verg = strompreis(D), verguetung(D)
    sonne = D.wert(D.c("solaranteil"))
    sonne = max(0.0, min(1.0, sonne / 100)) if sonne is not None else None
    lade_preis = (sonne * verg + (1 - sonne) * p) if sonne is not None else p
    lade_text = (f"{ct(lade_preis)} bei {prozent(sonne)} Sonnenstrom" if sonne is not None else ct(p))
    B.kennzahl("geladen", "Geladen heute / 7 Tage", None, text=f"{de(geladen_heute)} / {de(geladen_7, 0)} kWh",
               symbol="mdi:ev-station",
               vergleich=f"7 Tage ≈ {euro((geladen_7 or 0.0) * lade_preis)} ({lade_text})" if geladen_7 is not None else None)
    B.kpi["geladen_30_tage"] = geladen_30

    soc = D.wert(D.c("auto_soc"))
    if soc is not None:
        B.kennzahl("soc", f"{auto}: Ladestand", soc, "%", 0, symbol="mdi:car-battery")

    # --- Verbrauch je 100 km (Wallbox-Energie gegen gefahrene Kilometer)
    km_jetzt = _km_stand(D, D.gestern())
    km_vorher = _km_stand(D, D.heute - dt.timedelta(days=31))
    verbrauch = None
    if km_jetzt is not None and km_vorher is not None and geladen_30:
        km = km_jetzt - km_vorher
        if km >= 150:
            verbrauch = geladen_30 / km * 100
            t = mittel(D.tag_mittel(D.c("aussentemp"), D.heute - dt.timedelta(days=i)) for i in range(1, 31))
            winter = t is not None and t < 8
            ref = float(D.c("auto_referenz", V.AUTO_VERBRAUCH_STANDARD))
            erwartet = ref * (1.25 if winter else 1.0) * 1.1  # +10 % Ladeverluste an der Wallbox
            B.kennzahl("verbrauch", f"{auto}: Verbrauch (30 T.)", verbrauch, "kWh/100 km", 1, symbol="mdi:speedometer",
                       vergleich=f"{de(km, 0)} km · erwartet ≈ {de(erwartet, 1)} · ≈ {euro(verbrauch * lade_preis)} je 100 km")
            B.kpi["auto_verbrauch"] = verbrauch
            if verbrauch > erwartet * 1.2:
                B.neu(
                    "verbrauch_hoch", "hinweis", f"{auto} braucht viel Strom",
                    f"In 30 Tagen {de(geladen_30, 0)} kWh an der Wallbox für {de(km, 0)} km – {de(verbrauch, 1)} kWh/100 km "
                    f"(erwartet etwa {de(erwartet, 1)} inkl. Ladeverlusten" + (" und Winter" if winter else "") + ").",
                    kosten=f"in 30 Tagen ≈ {euro((geladen_30 - km * erwartet / 100) * lade_preis)} mehr als erwartet; das Laden kostete "
                    f"insgesamt ≈ {euro(geladen_30 * lade_preis)}, also ≈ {euro(verbrauch * lade_preis)} je 100 km ({lade_text}).",
                    kosten_kurz=kurz((geladen_30 - km * erwartet / 100) * lade_preis, "30 T.", vorzeichen=True),
                    warum="Häufige Gründe: viele Kurzstrecken mit kaltem Akku, Vorklimatisieren, Autobahn, Heizung, Ladeverluste bei "
                    "kleinen Ladeströmen.",
                    tipp="Vorklimatisieren am Kabel, solange das Auto an der Wallbox hängt; Sitz- statt Innenraumheizung.",
                    quelle=V.AUTO_QUELLE,
                    symbol="mdi:car-speed-limiter",
                )
            elif verbrauch < 10:
                B.neu(
                    "verbrauch_niedrig", "info", f"{auto}: wenig an der Wallbox geladen",
                    f"Für {de(km, 0)} km wurden nur {de(geladen_30, 0)} kWh zu Hause geladen ({de(verbrauch, 1)} kWh/100 km).",
                    kosten=f"zu Hause geladen für ≈ {euro(geladen_30 * lade_preis)} in 30 Tagen ({lade_text}); das Laden unterwegs ist "
                    "hier nicht enthalten.",
                    kosten_kurz=kurz(geladen_30 * lade_preis, "30 T."),
                    warum="Vermutlich wurde auch unterwegs geladen – dann ist der Wert nicht aussagekräftig.",
                    symbol="mdi:ev-plug-ccs2",
                )

    # --- Sonnenstrom im Auto: wurde eingespeist, während das Auto zu anderen Zeiten Netzstrom bekam?
    if wb and D.c("netz_einspeisung") and D.c("netz_bezug"):
        tage_mit = 0
        verschenkt = 0.0
        netz_geladen = 0.0
        for i in range(1, 15):
            s = D.tagesbeginn(D.heute - dt.timedelta(days=i))
            einsp_tag = 0.0
            netz_auto = 0.0
            for h in range(24):
                a = s + dt.timedelta(hours=h)
                e = D.summe(D.c("netz_einspeisung"), a, a + dt.timedelta(hours=1)) or 0.0
                w = D.summe(wb, a, a + dt.timedelta(hours=1)) or 0.0
                b = D.summe(D.c("netz_bezug"), a, a + dt.timedelta(hours=1)) or 0.0
                einsp_tag += e
                if w > 0.5 and b > 0.3:
                    netz_auto += min(w, b)
            if einsp_tag >= 3 and netz_auto >= 3:
                tage_mit += 1
                verschenkt += einsp_tag
                netz_geladen += netz_auto
        if tage_mit >= 2:
            B.neu(
                "pv_laden", "hinweis", "Auto lud mit Netzstrom, obwohl PV übrig war",
                f"An {tage_mit} der letzten 14 Tage wurde Strom eingespeist ({de(verschenkt, 0)} kWh), das Auto aber zu anderen "
                f"Zeiten mit rund {de(netz_geladen, 0)} kWh Netzstrom geladen.",
                kosten=f"≈ {euro(netz_geladen * (p - verg))} in 14 Tagen hätte Laden mit dem übrigen Sonnenstrom gespart – soweit er "
                f"gereicht hätte ({de(netz_geladen, 0)} kWh × ({ct(p)} − {ct(verg)})).",
                kosten_kurz=f"bis −{euro(netz_geladen * (p - verg))}",
                warum="Einspeisung bringt wenige Cent je kWh, Netzstrom kostet ein Vielfaches.",
                tipp="Wenn das Auto tagsüber zu Hause ist: in evcc den Modus „PV“ bzw. „Min+PV“ nutzen und einen Ladeplan nur für "
                "das, was bis morgen wirklich gebraucht wird.",
                symbol="mdi:solar-power",
            )
    anteil = D.wert(D.c("solaranteil"))
    if anteil is not None:
        B.kennzahl("solaranteil", "Sonnenstrom im Auto (30 T.)", anteil, "%", 0, symbol="mdi:white-balance-sunny")
        B.kpi["auto_solaranteil"] = anteil

    grenze = D.wert(D.c("auto_ladegrenze"))
    if grenze is not None and grenze >= 100 and soc is not None and soc >= 90:
        B.neu(
            "ladegrenze", "info", f"{auto}: Ladegrenze 100 %",
            f"Das Auto wird bis 100 % geladen und steht gerade mit {de(soc, 0)} %.",
            kosten=f"{KEINE} – der Akku altert nur etwas schneller.",
            warum="Lange bei sehr hohem Ladestand zu stehen, altert Lithium-Akkus etwas schneller.",
            tipp="Im Alltag 80 % als Grenze; 100 % nur vor langen Fahrten.",
            symbol="mdi:battery-charging-100",
        )
    gesund = D.wert(D.c("auto_gesundheit"))
    if gesund is not None:
        B.kennzahl("gesundheit", f"{auto}: Akku-Gesundheit", gesund, "%", 0, symbol="mdi:battery-heart")
        if gesund < 85:
            B.neu("gesundheit", "info", f"{auto}: Akku bei {de(gesund, 0)} %",
                  "Die geschätzte Akku-Gesundheit liegt unter 85 %.", kosten=f"{KEINE}.",
                  tipp="Garantiebedingungen des Herstellers prüfen (oft 70 % nach 8 Jahren).", symbol="mdi:battery-minus")
    if wb and not D.verfuegbar(D.c("wallbox_leistung") or wb):
        B.neu("wallbox_offline", "hinweis", "Wallbox nicht erreichbar", "Die Wallbox liefert gerade keine Werte.",
              kosten=f"{KEINE}.", tipp="WLAN der Wallbox prüfen.", symbol="mdi:ev-station")

    leistung = zahl(D.wert(D.c("wallbox_leistung")))
    teile = []
    if leistung:
        kw = leistung if leistung < 50 else leistung / 1000
        if kw > 0.1:
            teile.append(f"lädt mit {de(kw, 1)} kW")
    if soc is not None:
        teile.append(f"{auto} {de(soc, 0)} %")
    if geladen_7 is not None:
        teile.append(f"7 Tage {de(geladen_7, 0)} kWh")
    if verbrauch is not None:
        teile.append(f"{de(verbrauch, 1)} kWh/100 km")
    B.zusammenfassung = " · ".join(teile)
    return B
