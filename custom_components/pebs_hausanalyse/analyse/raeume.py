"""Räume und Heizkörper: Ist- und Solltemperatur, Wohlfühlbereich, kalte/warme Räume mit Begründung, Thermostate."""

from __future__ import annotations

import datetime as dt
from typing import Any

from . import messung
from . import vergleich as V
from .basis import (
    Bereich,
    Daten,
    aufzaehlung,
    de,
    median_oder_none,
    mittel,
    wert_um,
    zahl,
)
from .energie import pv_jetzt_kw, pv_spitze_kw
from .kosten import KEINE, ct, euro, kurz, strompreis

KEY = "heizung"
AN_WERT = 127.0  # FRITZ!-Thermostate melden „AN“ (Ventil ganz offen) als 127 °C, „AUS“ als 126,5 °C


def raeume(D: Daten) -> list[dict[str, Any]]:
    """Räume aus den Thermostaten (gruppiert nach Bereich) mit Raumfühler, Regler und Fenstern im selben Bereich."""
    gruppen: dict[str, dict[str, Any]] = {}
    for trv in D.liste("thermostate"):
        bereich = D.bereiche.get(trv) or D.name(trv)
        g = gruppen.setdefault(bereich, {"name": bereich, "thermostate": [], "fuehler": None, "regler": None, "fenster": []})
        g["thermostate"].append(trv)
    for f in D.liste("raumfuehler"):
        b = D.bereiche.get(f)
        if b in gruppen and not gruppen[b]["fuehler"]:
            gruppen[b]["fuehler"] = f
    for r in D.liste("raumregler"):
        b = D.bereiche.get(r)
        if b in gruppen and not gruppen[b]["regler"]:
            gruppen[b]["regler"] = r
    for w in D.liste("fenster"):
        b = D.bereiche.get(w)
        if b in gruppen:
            gruppen[b]["fenster"].append(w)
    return list(gruppen.values())


def trv_temp(D: Daten, trv: str) -> float | None:
    sensor = D.geschwister.get(trv, {}).get("temp")
    w = D.wert(sensor) if sensor else None
    return w if w is not None else zahl(D.attr(trv, "current_temperature"))


def raum_ist(D: Daten, r: dict[str, Any]) -> tuple[float | None, bool]:
    """Raumtemperatur und ob sie nur am Thermostat (Heizkörper) gemessen ist."""
    if r["fuehler"] and D.wert(r["fuehler"]) is not None:
        return D.wert(r["fuehler"]), False
    if r["regler"]:
        w = zahl(D.attr(r["regler"], "current_temperature"))
        if w is not None:
            return w, False
    return mittel(trv_temp(D, t) for t in r["thermostate"]), True


def raum_soll(D: Daten, r: dict[str, Any]) -> float | None:
    if r.get("name") and any(r["name"] == raum for raum in messung.raeume_im_test(D)):
        # Während der Heizkörper-Messung stehen die Thermostate dieses Raums auf der Mess-Solltemperatur (Regler pausiert)
        return messung.testtemp(D, messung.gueltig(D.messung))
    if r["regler"]:
        w = zahl(D.attr(r["regler"], "temperature"))
        if w is not None and D.zustand(r["regler"]) not in ("off",):
            return w
    werte = [zahl(D.attr(t, "temperature")) for t in r["thermostate"] if D.zustand(t) not in ("off", None)]
    werte = [w for w in werte if w is not None and w < 100]
    return median_oder_none(werte)


def _soll_reihe(D: Daten, r: dict[str, Any], start: dt.datetime) -> list[tuple[dt.datetime, dt.datetime, float | None]]:
    quelle = r["regler"] or (r["thermostate"][0] if r["thermostate"] else None)
    return [(v, b, w if w is not None and w < 100 else None) for v, b, w in D.attr_reihe(quelle, "temperature", start)]


def _fenster_offen(D: Daten, r: dict[str, Any]) -> list[str]:
    offen = [D.name(w) for w in r["fenster"] if D.zustand(w) in ("on", "open")]
    for t in r["thermostate"]:
        erkannt = D.geschwister.get(t, {}).get("fenster")
        if erkannt and D.zustand(erkannt) == "on":
            offen.append(f"{D.name(t)} erkennt ein offenes Fenster")
    if r["regler"] and D.attr(r["regler"], "window_open") is True and not offen:
        offen.append("Regler erkennt ein offenes Fenster")
    return offen


def _wp_jetzt(D: Daten) -> str:
    if D.an(D.c("wp_sperre")):
        return "Die Wärmepumpe ist gerade vom Netzbetreiber gesperrt"
    if D.an(D.c("abtauen")):
        return "Die Wärmepumpe taut gerade ab"
    if D.an(D.c("wp_ww_betrieb")):
        return "Die Wärmepumpe macht gerade Warmwasser (der Heizkreis bekommt so lange nur den Puffer)"
    return ""


def analysieren(D: Daten) -> Bereich:
    B = Bereich(KEY, "Räume & Heizkörper", "mdi:radiator")
    liste = raeume(D)
    if not liste:
        B.aktiv = False
        B.zusammenfassung = "Keine Thermostate eingerichtet."
        return B

    start24 = D.jetzt - dt.timedelta(hours=24)
    start72 = D.jetzt - dt.timedelta(hours=72)
    pv_jetzt = pv_jetzt_kw(D)
    pv_spitze = pv_spitze_kw(D)
    zusammenfassung = []
    uebersicht = []
    komfort_alle = []
    abweichungen_72: list[tuple[str, float, float]] = []  # (Raum, Ø Abweichung, kalte Stunden)
    zu_kalt_jetzt = 0

    # Kosten: Heizstrom im Jahr (aus dem Bereich Wärmepumpe), aufgeteilt nach der Zahl der Heizkörper je Raum
    p = strompreis(D)
    heizstrom_jahr = (D.meta.get("wp") or {}).get("heizstrom_jahr")
    anzahl_hk = len(D.liste("thermostate")) + sum(1 for h in messung.heizkoerper_ohne(D) if not h.get("aus"))

    def je_grad(r: dict[str, Any]) -> float | None:
        """Was ein Grad mehr in diesem Raum grob im Jahr kostet: 6 % auf seinen Anteil am Heizstrom."""
        if not heizstrom_jahr or not anzahl_hk:
            return None
        return heizstrom_jahr * len(r["thermostate"]) / anzahl_hk * V.PROZENT_JE_GRAD / 100 * p

    def grundlage_raum(r: dict[str, Any]) -> str:
        return (f"{V.PROZENT_JE_GRAD} % je Grad auf den Anteil des Raums – {len(r['thermostate'])} von {anzahl_hk} Heizkörpern – "
                f"an ≈ {euro((heizstrom_jahr or 0) * p)} Heizstrom im Jahr")

    for r in liste:
        name = r["name"]
        ist, geschaetzt = raum_ist(D, r)
        soll = raum_soll(D, r)
        offen = _fenster_offen(D, r)
        trv_daten = []
        for t in r["thermostate"]:
            komfort = D.wert(D.geschwister.get(t, {}).get("komfort"))
            trv_daten.append({
                "entity_id": t,
                "name": D.name(t),
                "ist": trv_temp(D, t),
                "soll": zahl(D.attr(t, "temperature")),
                "verfuegbar": D.verfuegbar(t),
                "komfort_an": komfort is not None and komfort >= AN_WERT - 0.1,
                "batterie": D.wert(D.geschwister.get(t, {}).get("batterie")),
            })

        # Stundenwerte der letzten 72 h: Ist (Raumfühler bzw. Thermostat) gegen Soll
        quelle_ist = r["fuehler"] or (D.geschwister.get(r["thermostate"][0], {}).get("temp") if r["thermostate"] else None)
        soll_reihe = _soll_reihe(D, r, start72)
        kalt_h = warm_h = ok_h = gezaehlt = 0
        abw_72 = []
        kalt_72 = 0
        for z in D.stundenzeilen(quelle_ist, start72):
            s = wert_um(soll_reihe, z.start + dt.timedelta(minutes=30))
            if z.mittel is None or s is None or s < 16:
                continue
            diff = z.mittel - s
            abw_72.append(diff)
            if diff < -1.0:
                kalt_72 += 1
            if z.start >= start24:
                gezaehlt += 1
                if diff < -1.0:
                    kalt_h += 1
                elif diff > 1.5:
                    warm_h += 1
                elif -0.5 <= diff <= 1.0:
                    ok_h += 1
        komfort_anteil = ok_h / gezaehlt if gezaehlt >= 6 else None
        if komfort_anteil is not None:
            komfort_alle.append(komfort_anteil)
        if abw_72 and not geschaetzt:
            abweichungen_72.append((name, sum(abw_72) / len(abw_72), kalt_72))

        # Heizkörper warm? (Thermostat-Temperatur minus Raumtemperatur bei Wärmebedarf)
        hk_deltas = []
        if not geschaetzt and ist is not None:
            for t in trv_daten:
                if t["ist"] is not None:
                    hk_deltas.append(t["ist"] - ist)
        hk_delta = max(hk_deltas) if hk_deltas else None

        status = "ok"
        if ist is not None and soll is not None:
            diff = ist - soll
            letzte_stunde = D.mittelwert(quelle_ist, D.jetzt - dt.timedelta(hours=1, minutes=30), D.jetzt)
            dauerhaft_kalt = letzte_stunde is None or letzte_stunde - soll <= -0.7
            dauerhaft_warm = letzte_stunde is None or letzte_stunde - soll >= 1.2
            # Soll-Änderung in den letzten 2 h?
            aenderung = None
            for v, _, w in soll_reihe:
                if v >= D.jetzt - dt.timedelta(hours=2) and w is not None:
                    vorher = wert_um(soll_reihe, v - dt.timedelta(seconds=1))
                    if vorher is not None and abs(w - vorher) >= 0.5:
                        aenderung = (v, vorher, w)
            # Ein unrealistisch hohes Ziel (≥ 24 °C) bei behaglicher Raumtemperatur ist kein „zu kalt“ – dafür gibt es „Ziel gewollt?“
            ziel_unrealistisch = soll >= 24 and ist >= 19.5
            if diff <= -1.0 and dauerhaft_kalt and soll >= 16 and not ziel_unrealistisch:
                zu_kalt_jetzt += 1
                gruende = []
                stufe = "warnung" if diff <= -2.0 else "hinweis"
                if offen:
                    gruende.append(aufzaehlung(offen) + " – deshalb heizt der Raum nicht bzw. kühlt aus")
                    stufe = "info"
                if aenderung and aenderung[2] > aenderung[1]:
                    gruende.append(f"Solltemperatur wurde um {aenderung[0].astimezone(D.tz):%H:%M} von {de(aenderung[1])} auf {de(aenderung[2])} °C erhöht – das Aufheizen dauert")
                    stufe = "info"
                wp = _wp_jetzt(D)
                if wp:
                    gruende.append(wp)
                if hk_delta is not None and hk_delta <= 1.0 and not offen:
                    vl = D.wert(D.c("hk_vorlauf_ist"))
                    gruende.append(
                        "Der Heizkörper ist kaum wärmer als der Raum: Das warme Wasser kommt nicht an (Luft im Heizkörper, "
                        "Ventilstift klemmt, Voreinstellung zu klein)" + (f" – der Heizkreis liefert gerade {de(vl)} °C" if vl else "")
                    )
                if soll >= 24:
                    gruende.append(f"Das Ziel ist mit {de(soll)} °C sehr hoch – das schafft der Heizkörper womöglich nicht")
                    stufe = "hinweis" if stufe == "warnung" else stufe
                if geschaetzt:
                    gruende.append("Hinweis: ohne Raumfühler misst nur das Thermostat direkt am Heizkörper")
                B.neu(
                    f"kalt_{name}", stufe, f"{name} ist zu kalt",
                    f"{de(ist)} °C statt {de(soll)} °C ({de(diff, 1)} K).",
                    kosten="keine Mehrkosten – ein kühlerer Raum braucht eher weniger Heizenergie.",
                    warum=("Mögliche Gründe: " + "; ".join(gruende) + ".") if gruende else
                    "Kein offensichtlicher Grund: Fenster zu, Wärmepumpe heizt. Vermutlich reicht der Heizkörper bei dieser Vorlauftemperatur nicht.",
                    tipp="Bleibt der Raum öfter zu kalt, zeigt die Heizkörper-Messung, ob es am Heizkörper oder an der Heizkurve liegt.",
                    werte={"ist": ist, "soll": soll},
                    symbol="mdi:snowflake-thermometer",
                )
                status = stufe if stufe != "info" else "info"
            elif diff >= 1.5 and dauerhaft_warm:
                gruende = []
                stufe = "hinweis"
                if aenderung and aenderung[2] < aenderung[1]:
                    gruende.append(f"die Absenkung auf {de(aenderung[2])} °C begann um {aenderung[0].astimezone(D.tz):%H:%M} – der Raum kühlt langsam aus")
                    stufe = "info"
                if pv_spitze and pv_jetzt >= max(0.5, 0.4 * pv_spitze):
                    gruende.append("die Sonne scheint kräftig (PV liefert viel)")
                    stufe = "info"
                if r["regler"]:
                    trv_soll = zahl(D.attr(r["regler"], "trv_setpoint"))
                    if trv_soll is not None and trv_soll >= ist:
                        gruende.append(f"der Regler gibt dem Thermostat {de(trv_soll)} °C vor – das Ventil bleibt offen")
                an = [t["name"] for t in trv_daten if t["komfort_an"]]
                if an:
                    gruende.append(f"bei {aufzaehlung(an)} steht die Komfort-Temperatur in der FRITZ!Box auf „AN“ (Ventil ganz offen)")
                if "küche" in name.lower():
                    gruende.append("Kochen und Backen heizen mit")
                if not gruende:
                    gruende.append("Wärme aus Nachbarräumen, Sonne durchs Fenster oder viele Personen im Raum")
                k_grad = je_grad(r)
                B.neu(
                    f"warm_{name}", stufe, f"{name} ist wärmer als eingestellt",
                    f"{de(ist)} °C statt {de(soll)} °C (+{de(diff, 1)} K).",
                    kosten=(f"bleibt es so, grob ≈ {euro(k_grad * diff)} im Jahr ({grundlage_raum(r)})." if k_grad is not None
                            else f"bleibt es so, rund {de(V.PROZENT_JE_GRAD * diff, 0)} % mehr Heizenergie für den Raum (ohne Heizstrom nicht in € rechenbar)."),
                    kosten_kurz=kurz(k_grad * diff, "Jahr") if k_grad is not None else "",
                    warum="Mögliche Gründe: " + "; ".join(gruende) + ".",
                    tipp=f"Dauerhaft zu warm kostet Energie: ein Grad weniger spart rund {V.PROZENT_JE_GRAD} % Heizenergie.",
                    quelle=V.PROZENT_JE_GRAD_QUELLE,
                    werte={"ist": ist, "soll": soll},
                    symbol="mdi:thermometer-alert",
                )
                status = stufe
            if soll >= 24:
                erreicht = ""
                if diff <= -1.0:
                    erreicht = f" Erreicht werden gerade {de(ist)} °C – das Ventil steht deshalb dauernd offen."
                    if hk_delta is not None and hk_delta <= 1.0:
                        erreicht += (" Auffällig: Das Thermostat am Heizkörper misst kaum mehr als der Raum – "
                                     "das warme Wasser scheint dort nicht richtig anzukommen (die Heizkörper-Messung klärt das).")
                k_grad = je_grad(r)
                ueber = soll - 21.0
                B.neu(
                    f"ziel_hoch_{name}", "hinweis", f"{name}: Ziel {de(soll)} °C – gewollt?",
                    f"Für {name} ist {de(soll)} °C eingestellt.{erreicht}",
                    kosten=(f"wird es erreicht, grob ≈ {euro(k_grad * ueber)} im Jahr mehr als bei 21 °C ({grundlage_raum(r)})"
                            + (" – solange es nicht erreicht wird, weniger." if diff <= -1.0 else ".")) if k_grad is not None
                    else f"wird es erreicht, rund {de(V.PROZENT_JE_GRAD * ueber, 0)} % mehr Heizenergie für den Raum als bei 21 °C.",
                    kosten_kurz=f"bis {kurz(k_grad * ueber, 'Jahr', ca=False)}" if k_grad is not None else "",
                    warum=f"Jedes Grad mehr kostet rund {V.PROZENT_JE_GRAD} % mehr Heizenergie. Mit Heizkörpern und niedriger Vorlauftemperatur "
                    "wird so ein hohes Ziel oft gar nicht erreicht – der Heizkörper läuft dann dauernd voll.",
                    tipp="Wenn es nicht bewusst so gewollt ist: Ziel auf 20–22 °C stellen.",
                    quelle=V.PROZENT_JE_GRAD_QUELLE,
                    symbol="mdi:thermometer-high",
                )

        # Thermostate selbst
        for t in trv_daten:
            if not t["verfuegbar"]:
                B.neu(f"offline_{t['entity_id']}", "warnung", f"{t['name']} nicht erreichbar",
                      f"Das Thermostat {t['name']} meldet sich nicht.", kosten=f"{KEINE}.",
                      tipp="Batterien prüfen; Abstand zur FRITZ!Box/zum Repeater.", symbol="mdi:lan-disconnect")
            if t["batterie"] is not None and t["batterie"] <= 20:
                B.neu(f"batterie_{t['entity_id']}", "hinweis", f"{t['name']}: Batterie {de(t['batterie'], 0)} %",
                      "Die Batterien sind bald leer.", kosten="nur zwei AA-Batterien.", tipp="Zwei AA-Batterien bereitlegen.",
                      symbol="mdi:battery-low")
            if t["komfort_an"]:
                B.neu(
                    f"komfort_an_{t['entity_id']}", "info", f"{t['name']}: Komfort-Temperatur steht auf „AN“",
                    "In der FRITZ!Box ist als Komfort-Temperatur „AN“ (Ventil ganz offen) eingetragen.",
                    kosten="keine, solange der Raum dadurch nicht zu warm wird" + (
                        f"; jedes Grad zu warm kostet grob ≈ {euro(je_grad(r))} im Jahr." if je_grad(r) is not None else "."),
                    warum="Schaltet ein Wochenplan der FRITZ!Box auf Komfort oder drückt jemand am Thermostat auf Komfort, heizt der Heizkörper "
                    "ungeregelt voll. Wenn ein anderer Regler (z. B. Thermosmart) die Temperatur vorgibt, kann das so gewollt sein.",
                    tipp="Falls nicht gewollt: in der FRITZ!Box unter Smart Home → Thermostat → Komforttemperatur einen Wert wie 21 °C eintragen.",
                    symbol="mdi:valve-open",
                )
        if r["regler"] and D.attr(r["regler"], "heating_failure") is True:
            B.neu(f"heizfehler_{name}", "warnung", f"{name}: Regler meldet Heizproblem",
                  "Der Raumregler meldet, dass der Raum trotz Heizen nicht warm wird.", kosten=f"{KEINE}.", symbol="mdi:radiator-off")
        if geschaetzt and r["thermostate"]:
            B.neu(
                f"ohne_fuehler_{name}", "info", f"{name} hat keinen Raumfühler",
                "Die Temperatur stammt vom Thermostat direkt am Heizkörper.",
                kosten=f"{KEINE}.",
                warum="Dort ist es beim Heizen meist 2–3 K wärmer als im Raum. Das Thermostat schließt dann zu früh, und die Analyse "
                "kann den Raum nur grob bewerten.",
                tipp="Einen kleinen Funk-Temperaturfühler auf Sitzhöhe an eine Innenwand stellen.",
                symbol="mdi:thermometer-off",
            )

        uebersicht.append({
            "name": name,
            "ist": ist,
            "soll": soll,
            "geschaetzt": geschaetzt,
            "fenster_offen": bool(offen),
            "komfort_24h": komfort_anteil,
            "zu_kalt_h": kalt_h,
            "zu_warm_h": warm_h,
            "heizkoerper_delta": hk_delta,
            "thermostate": trv_daten,
            "status": status,
        })
        if ist is not None:
            zusammenfassung.append(f"{name} {de(ist)}" + (f"/{de(soll)}" if soll is not None else ""))

    B.extra["raeume"] = uebersicht
    komfort = mittel(komfort_alle)
    if komfort is not None:
        B.kennzahl("komfort", "Im Wohlfühlbereich (24 h)", komfort * 100, "%", 0, symbol="mdi:sofa-outline",
                   vergleich="Anteil der Stunden mit −0,5 bis +1 K um das Ziel")
        B.kpi["raumkomfort"] = komfort * 100
    B.kennzahl("zu_kalt", "Räume gerade zu kalt", zu_kalt_jetzt, "", 0, symbol="mdi:snowflake")
    B.kpi["raeume_zu_kalt"] = float(zu_kalt_jetzt)

    # --- Heizkurve: sind alle Räume dauerhaft wärmer als nötig – oder mehrere zu kalt?
    if len(abweichungen_72) >= 2:
        alle_warm = all(a >= 0.7 and k <= 1 for _, a, k in abweichungen_72)
        kalte = [n for n, a, k in abweichungen_72 if k >= 4]
        steigung = D.wert(D.c("heizkurve"))
        if alle_warm:
            kleinste = min(a for _, a, _ in abweichungen_72)
            vorschlag = f" Vorschlag: Steigung von {de(steigung, 2)} auf {de(max(0.2, steigung - 0.05), 2)} senken und ein paar Tage beobachten." if steigung else ""
            je_kelvin = heizstrom_jahr * V.COP_JE_KELVIN * p if heizstrom_jahr else None
            B.neu(
                "heizkurve_runter", "hinweis", "Heizkurve kann vermutlich etwas runter",
                f"In den letzten 3 Tagen waren alle Räume mit Fühler im Mittel mindestens {de(kleinste, 1)} K wärmer als ihr Ziel – "
                "die Thermostate mussten also drosseln." + vorschlag,
                kosten=(f"jedes Kelvin weniger Vorlauf spart grob ≈ {euro(je_kelvin)} im Jahr ({de(V.COP_JE_KELVIN * 100, 1)} % von "
                        f"≈ {euro(heizstrom_jahr * p)} Heizstrom, {ct(p)}).") if je_kelvin else
                f"jedes Kelvin weniger Vorlauf spart grob {de(V.COP_JE_KELVIN * 100, 1)} % Heizstrom.",
                kosten_kurz=f"−{kurz(je_kelvin, 'Jahr', ca=False)} je K" if je_kelvin else "",
                warum=f"Niedrigerer Vorlauf = bessere Arbeitszahl (grob {de(V.COP_JE_KELVIN * 100, 1)} % je Kelvin). Die Räume bleiben "
                "trotzdem warm, wenn die Heizkörper dann weiter aufmachen.",
                tipp="Schritt für Schritt absenken (je Schritt 0,05 Steigung bzw. 1 K) und jeweils 2–3 kalte Tage abwarten. "
                "Die Heizkörper-Messung macht das geführt.",
                symbol="mdi:chart-bell-curve",
            )
        elif len(kalte) >= 2:
            B.neu(
                "mehrere_kalt", "hinweis", "Mehrere Räume öfter zu kalt",
                f"In den letzten 3 Tagen waren {aufzaehlung(kalte)} jeweils mehrere Stunden über 1 K unter dem Ziel.",
                kosten=f"{KEINE}; die Heizkurve höher zu stellen kostet je Kelvin grob "
                + (f"≈ {euro(heizstrom_jahr * V.COP_JE_KELVIN * p)} im Jahr" if heizstrom_jahr else f"{de(V.COP_JE_KELVIN * 100, 1)} % Heizstrom")
                + ", ein hydraulischer Abgleich spart eher.",
                warum="Entweder ist die Heizkurve zu niedrig, oder einzelne Heizkörper bekommen zu wenig Wasser (hydraulischer Abgleich).",
                tipp="Die Heizkörper-Messung zeigt, welcher Heizkörper bremst und ob die Kurve hoch muss.",
                symbol="mdi:home-thermometer-outline",
            )

    # --- Folge-Empfehlung: Ventile bewusst offen (Antwort „gewollt“ auf Komfort „AN“ oder ein hohes Ziel)
    antworten = D.meta.get("antworten") or {}
    offen_gewollt = [bid for bid, a in antworten.items() if a.get("art") == "gewollt"
                     and (bid.startswith(f"{KEY}.komfort_an_") or bid.startswith(f"{KEY}.ziel_hoch_"))]
    if offen_gewollt:
        namen = []
        for bid in offen_gewollt:
            rest = bid.split("_an_", 1)[1] if "komfort_an_" in bid else bid.split("ziel_hoch_", 1)[1]
            namen.append(D.name(rest) if "." in rest else rest)
        zu_warm = [(u["name"], u["ist"] - u["soll"]) for u in uebersicht
                   if u["ist"] is not None and u["soll"] is not None and not u["geschaetzt"] and u["ist"] - u["soll"] >= 1.0]
        je_kelvin = heizstrom_jahr * V.COP_JE_KELVIN * p if heizstrom_jahr else None
        k_warm = sum((je_grad(r) or 0.0) * d for r in liste for n, d in zu_warm if r["name"] == n)
        B.neu(
            "ventile_offen", "hinweis" if zu_warm else "info", "Ventile bewusst offen – Regelung über die Heizkurve",
            f"Als gewollt markiert: {aufzaehlung(sorted(set(namen)))}. Die Ventile bleiben offen, die Raumtemperatur soll über die "
            "Heizkurve der Wärmepumpe kommen."
            + (f" Gerade zu warm: {aufzaehlung([f'{n} +{de(d, 1)} K' for n, d in zu_warm])}." if zu_warm else " Gerade ist kein Raum zu warm – passt."),
            kosten=((f"zu warme Räume grob ≈ {euro(k_warm)} im Jahr; " if zu_warm and k_warm else "")
                    + (f"jedes Kelvin weniger Vorlauf spart grob ≈ {euro(je_kelvin)} im Jahr." if je_kelvin else
                       f"jedes Kelvin weniger Vorlauf spart grob {de(V.COP_JE_KELVIN * 100, 1)} % Heizstrom.")),
            kosten_kurz=kurz(k_warm, "Jahr") if zu_warm and k_warm else "",
            warum="Offene Ventile senken den nötigen Vorlauf – die Wärmepumpe arbeitet effizienter und taktet weniger. Ganz ohne "
            "Begrenzung heizen Räume mit Sonne, Kochen oder Besuch aber über, und ein Heizkörper mit zu wenig Wasser zwingt die "
            "ganze Kurve nach oben.",
            tipp="Statt „AN“ das Thermostat 1–2 K über die Wunschtemperatur stellen (z. B. 22 °C): Im Alltag bleibt es offen, bei "
            "Fremdwärme drosselt es. Die Heizkurve in kleinen Schritten ändern (0,05 Steigung oder 1 K) und 2–3 ähnlich kalte Tage "
            "abwarten – bei Frost die Steigung, bei mildem Wetter das Niveau. Maßstab ist der Raum, der als Erster zu kalt wird. "
            "Vorher mit der Heizkörper-Messung prüfen, ob jeder Heizkörper genug Wasser bekommt.",
            werte={"zu_warm": len(zu_warm)},
            symbol="mdi:valve-open",
        )

    phase = messung.gueltig(D.messung)["phase"]
    if phase in ("aus", "abgebrochen"):
        B.neu(
            "messung_empfohlen", "info", "Heizkörper-Messung noch nicht gemacht",
            "Mit Anlegefühlern an Vor- und Rücklauf lässt sich messen, wie viel Wärme an jedem Heizkörper ankommt – und ob ein "
            "Raum (z. B. das Wohnzimmer) vom Flur-Heizkörper abhängt.",
            kosten=f"{KEINE} – die Messung zeigt, wo sich sparen lässt.",
            tipp="Im Bereich „Heizkörper-Messung“ auf „Messung starten“ tippen – die Anleitung führt Schritt für Schritt.",
            symbol="mdi:clipboard-play-outline",
        )

    B.zusammenfassung = " · ".join(zusammenfassung[:6])
    return B
