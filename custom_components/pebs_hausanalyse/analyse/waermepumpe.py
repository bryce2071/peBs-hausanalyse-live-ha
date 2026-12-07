"""Wärmepumpe: Arbeitszahl, Heizwärme je Gradtag, Takten, Vorlauf, Warmwasser, Plausibilität der Messwerte."""

from __future__ import annotations

import datetime as dt

from . import vergleich as V
from . import wp_messung as WM
from .basis import (
    Bereich,
    Daten,
    aufzaehlung,
    de,
    gradtage,
    median_oder_none,
    mittel,
    prozent,
    regression,
    wert_um,
)
from .energie import geraete_ids, gesamtverbrauch, ladetage, wp_strom
from .kosten import KEINE, NUR_AUSWERTUNG, ct, euro, kurz, strompreis

KEY = "waermepumpe"


def saisonbeginn(heute: dt.date) -> dt.date:
    jahr = heute.year if heute.month >= 9 else heute.year - 1
    return dt.date(jahr, 9, 1)


def _tagesdaten(D: Daten, tag: dt.date) -> dict[str, float | None]:
    return {
        "w_h": D.tag_summe(D.c("wp_waerme_heizen"), tag),
        "w_ww": D.tag_summe(D.c("wp_waerme_ww"), tag),
        "e_h": D.tag_summe(D.c("wp_strom_heizen"), tag),
        "e_ww": D.tag_summe(D.c("wp_strom_ww"), tag),
        "e_mess": D.tag_summe(D.c("wp_strom_messung"), tag),
        "t": D.tag_mittel(D.c("aussentemp"), tag),
    }


def _summe(*werte: float | None) -> float | None:
    w = [x for x in werte if x is not None]
    return sum(w) if w else None


def _cop(waerme: float | None, strom: float | None, min_strom: float = 0.5) -> float | None:
    if waerme is None or strom is None or strom < min_strom:
        return None
    return waerme / strom


def gradtage_jahr(D: Daten) -> tuple[float, float, str]:
    """Gradtage und Heiztage der letzten 12 Monate aus der eigenen Außentemperatur – sonst Einstellung bzw. Richtwert."""
    eid = D.c("aussentemp")
    if eid:
        werte = [t for _, t in D.tagesreihe(eid, 365, "mittel") if t is not None]
        if len(werte) >= 330:
            kd = sum(gradtage(t) or 0.0 for t in werte) * 365 / len(werte)
            heiztage = sum(1 for t in werte if t < 15) * 365 / len(werte)
            return kd, heiztage, "eigene Außentemperatur der letzten 12 Monate"
    if D.c("gradtage"):
        return float(D.c("gradtage")), 220.0, "Einstellung"
    return V.GRADTAGE_STANDARD, 220.0, "Richtwert Oberrhein"


def _messung_kennzahlen(B: Bereich, M: dict) -> None:
    """Kennzahlen aus Durchfluss × Spreizung: COP jetzt, Abgleich mit dem Netzzähler, Effizienz je Kelvin Vorlauf."""
    j = M["jetzt"]
    if not M["aktiv"] and j["waerme_kw"] is None:
        return
    basis_kw = j["steuerung_kw"] if j["basis"] == "steuerung" else j["zaehler_kw"]
    basis_name = "Inverter laut Steuerung" if j["basis"] == "steuerung" else "Zähler"
    if j["cop"] is not None:
        B.kennzahl("cop_jetzt", "COP jetzt (geschätzt)", j["cop"], "", 1, symbol="mdi:gauge",
                   vergleich=f"{de(j['waerme_kw'], 1)} kW Wärme ÷ {de(basis_kw, 2)} kW {basis_name} · {M['traeger']}")
    else:
        B.kennzahl("cop_jetzt", "COP jetzt (geschätzt)", None,
                   text={"abtauen": "taut ab", "aus": "Verdichter aus"}.get(j["modus"], "–"), symbol="mdi:gauge",
                   vergleich=M["traeger"])
    B.kpi["cop_jetzt"] = j["cop"]
    B.kpi["waerme_jetzt"] = j["waerme_kw"]
    a = M["abgleich"]
    if a:
        teile = [f"{name} ×{de(a[k]['faktor'], 2)}" for k, name in (("zaehler", "Zähler"), ("steuerung", "Steuerung")) if k in a]
        B.kennzahl("netz_abgleich", "Abgleich mit dem Netzzähler", None, text=" · ".join(teile),
                   symbol="mdi:transmission-tower", vergleich=f"×1,00 = Messung stimmt · {max(e['n'] for e in a.values())} Messpaare")
    e = M["effizienz"]
    if e:
        B.kennzahl("effizienz_je_kelvin", "Je Kelvin weniger Vorlauf", e["prozent_je_k"], "%", 1,
                   text=f"+{de(e['prozent_je_k'], 1)} % Effizienz", symbol="mdi:thermometer-minus",
                   vergleich=f"aus {de(e['stunden'], 0)} h Heizbetrieb · Faustwert 2–2,5 %")
        B.kpi["effizienz_je_kelvin"] = e["prozent_je_k"]
        B.extra["cop_vorlauf"] = {"stufen": e["stufen"], "prozent_je_k": e["prozent_je_k"], "strom": e["strom"],
                                  "stunden": e["stunden"], "traeger": M["traeger"], "aussen": e["aussen"]}


def _waerme_pruefen(D: Daten, B: Bereich, M: dict, zaehler_ok: bool, steuerung_ok: bool) -> float | None:
    """Wärme gegen den vom Netzzähler bestätigten Strom und die physikalische Grenze der Arbeitszahl.

    Liefert, um welchen Faktor die Wärmemengen mindestens zu hoch sind – None, wenn sie plausibel oder nicht prüfbar sind.
    """
    bil = M["bilanz"]
    if not bil:
        return None
    isg = bil["waerme_isg"] is not None
    B.kennzahl("waerme_vergleich", f"Wärme {bil['tage']} Tage: Durchfluss / Steuerung", None,
               text=f"{de(bil['waerme_fluss'], 0)} / {de(bil['waerme_isg'], 0)} kWh", symbol="mdi:water-thermometer-outline",
               vergleich=f"Durchfluss × Spreizung mit {M['traeger']}")
    if zaehler_ok and bil["strom_zaehler"]:
        strom, name = bil["strom_zaehler"], "Zähler"
    elif steuerung_ok and bil["strom_steuerung"]:
        strom, name = bil["strom_steuerung"], "Steuerung"
    else:
        return None
    grenze = bil["grenze"]
    if not grenze or strom < 5:
        return None
    waerme = bil["waerme_isg"] if isg else bil["waerme_fluss"]
    cop = waerme / strom
    if cop <= grenze * WM.PLAUSIBEL_SPIELRAUM:
        return None
    faktor = cop / grenze
    spreizung = bil["spreizung"]
    teile = []
    if isg:
        teile.append(f"Ihre Wärmemengen passen zu Durchfluss × Spreizung ({de(bil['waerme_fluss'], 0)} kWh mit {M['traeger']}) – "
                     "beide hängen an denselben Fühlern.")
    if spreizung and spreizung > 0.5:
        teile.append(f"Bei nur {de(spreizung, 1)} K Spreizung verschiebt schon ein halbes Kelvin Fühlerfehler die Wärme um rund "
                     f"{prozent(0.5 / spreizung)}; dazu kommt die Genauigkeit des Durchflusssensors.")
    if M["faktor"] < 0.999:
        teile.append(f"Das Glykol im Heizkreis ({M['traeger']}) ist schon eingerechnet: Es senkt die Wärme gegenüber Wasser um "
                     f"{prozent(1 - M['faktor'])}.")
    teile.append(("Damit sind Heizwärme je m² und Warmwasser-Wärme laut Steuerung zu hoch, die Arbeitszahl laut Steuerung ist nur ein "
                  "grober Wert." if isg else "Damit ist die Wärme aus Durchfluss × Spreizung zu hoch.")
                 + " Vergleiche mit euren eigenen Vortagen und die Effizienz je Kelvin Vorlauf bleiben aussagekräftig.")
    luft = bool(D.c("wp_luft", True))
    B.neu(
        "waerme_zu_hoch", "info", "Wärmemengen der Steuerung sind zu hoch" if isg else "Wärme aus Durchfluss × Spreizung ist zu hoch",
        f"In {bil['tage']} Tagen {'meldet die Steuerung' if isg else 'ergibt Durchfluss × Spreizung'} {de(waerme, 0)} kWh Wärme bei "
        f"{de(strom, 0)} kWh Strom laut {name} – das wäre eine Arbeitszahl von {de(cop, 1)}. Bei Ø {de(bil['vorlauf'], 0)} °C Vorlauf"
        + (f" und {de(bil['aussen'], 1)} °C draußen" if luft else "")
        + f" schafft selbst eine sehr gute Wärmepumpe höchstens etwa {de(grenze, 1)}.",
        kosten="keine – betrifft nur die Auswertung.",
        warum=" ".join(teile),
        tipp="Echte Werte liefert nur ein geeichter Wärmemengenzähler im Heizkreis der Wärmepumpe (Fachbetrieb). Den Strom kannst du "
        "selbst prüfen: Stand des Zählers vom Netzbetreiber morgens und abends ablesen und mit dem Netzbezug in Home Assistant vergleichen.",
        quelle="Grenze: 60 % der Carnot-Arbeitszahl (Verflüssigung 3 K über dem Vorlauf, Verdampfung "
        + ("6 K unter der Außenluft" if luft else "bei −3 °C") + ") – mehr schaffen auch Spitzengeräte nicht.",
        werte={"waerme_kwh": waerme, "waerme_fluss_kwh": bil["waerme_fluss"], "strom_kwh": strom, "arbeitszahl": cop,
               "grenze": grenze, "faktor_mindestens": faktor},
        symbol="mdi:thermometer-alert",
    )
    return faktor


def analysieren(D: Daten) -> Bereich:
    B = Bereich(KEY, "Wärmepumpe", "mdi:heat-pump")
    if not any(D.c(k) for k in ("wp_waerme_heizen", "wp_strom_heizen", "wp_strom_messung", "verdichter")):
        B.aktiv = False
        B.zusammenfassung = "Keine Wärmepumpe eingerichtet."
        return B

    gestern = D.gestern()
    tage60 = [gestern - dt.timedelta(days=i) for i in range(59, -1, -1)]
    daten = {t: _tagesdaten(D, t) for t in tage60}
    luft = bool(D.c("wp_luft", True))
    flaeche = float(D.c("wohnflaeche", 0) or 0)
    # Durchfluss × Spreizung, Abgleich mit dem Netzzähler, Effizienz je Kelvin (nur mit Volumenstrom eingerichtet)
    M = WM.auswerten(D)
    abgleich = M["abgleich"]
    zaehler_ok = WM.bestaetigt(abgleich, "zaehler")
    steuerung_ok = WM.bestaetigt(abgleich, "steuerung")
    effizienz = M["effizienz"]
    je_kelvin = effizienz["prozent_je_k"] / 100 if effizienz else V.COP_JE_KELVIN
    je_kelvin_quelle = "aus euren Daten" if effizienz else "Faustwert"

    def isg_strom(x: dict[str, float | None]) -> float | None:
        return _summe(x["e_h"], x["e_ww"])

    def waerme(x: dict[str, float | None]) -> float | None:
        return _summe(x["w_h"], x["w_ww"])

    def zeitraum(tage: list[dt.date]) -> dict[str, float | None]:
        return {k: _summe(*(daten[t][k] for t in tage if t in daten)) for k in ("w_h", "w_ww", "e_h", "e_ww", "e_mess")}

    letzte7 = tage60[-7:]
    letzte30 = tage60[-30:]
    z7, z30 = zeitraum(letzte7), zeitraum(letzte30)

    # Für die Kosten: Strompreis, Strom der letzten 7/30 Tage (gemessener Zähler, sonst Steuerung), Anteil Heizen an der
    # Wärme, und wie viel der Zähler im Verhältnis zur Steuerung zeigt (rechnet Werte der Steuerung auf den Zähler um)
    p = strompreis(D)
    isg30 = _summe(z30["e_h"], z30["e_ww"])
    w30 = _summe(z30["w_h"], z30["w_ww"])
    faktor = 1.0
    if D.c("wp_strom_messung") and z30["e_mess"] and isg30 and isg30 > 20:
        faktor = max(0.3, min(2.0, z30["e_mess"] / isg30))
    anteil_heizen = max(0.0, min(1.0, (z30["w_h"] or 0.0) / w30)) if w30 else 0.85
    strom7 = wp_strom(D, D.tagesbeginn(letzte7[0]), D.tagesbeginn(D.heute))
    strom30 = wp_strom(D, D.tagesbeginn(letzte30[0]), D.tagesbeginn(D.heute))

    def strom_am(tag: dt.date) -> float | None:
        """Strom der Wärmepumpe an einem Tag: gemessener Zähler, sonst Steuerung."""
        x = daten.get(tag) or {}
        return x.get("e_mess") if D.c("wp_strom_messung") and x.get("e_mess") is not None else isg_strom(x)
    cop_gestern = _cop(waerme(daten[gestern]), isg_strom(daten[gestern]), 1.0)
    cop7 = _cop(_summe(z7["w_h"], z7["w_ww"]), _summe(z7["e_h"], z7["e_ww"]), 3)
    cop30 = _cop(_summe(z30["w_h"], z30["w_ww"]), _summe(z30["e_h"], z30["e_ww"]), 10)

    # Saison seit 1. September (Tageswerte aus der Langzeitstatistik)
    beginn = saisonbeginn(D.heute)
    saison_tage = (gestern - beginn).days + 1
    cop_saison = None
    if saison_tage >= 7:
        w_s = _summe(*(_summe(D.tag_summe(D.c("wp_waerme_heizen"), t), D.tag_summe(D.c("wp_waerme_ww"), t))
                       for t in (beginn + dt.timedelta(days=i) for i in range(saison_tage))))
        e_s = _summe(*(_summe(D.tag_summe(D.c("wp_strom_heizen"), t), D.tag_summe(D.c("wp_strom_ww"), t))
                       for t in (beginn + dt.timedelta(days=i) for i in range(saison_tage))))
        cop_saison = _cop(w_s, e_s, 30)

    if cop_gestern is not None or cop7 is not None:
        B.kennzahl("cop_gestern", "Arbeitszahl gestern", cop_gestern, "", 2, symbol="mdi:gauge",
                   vergleich=f"7 Tage {de(cop7, 2)} · 30 Tage {de(cop30, 2)}"
                   + (f" · 1 kWh Wärme ≈ {de(p / cop_gestern * 100, 1)} ct" if cop_gestern else ""))
    if cop_saison is not None:
        B.kennzahl("cop_saison", "Arbeitszahl seit 1.9.", cop_saison, "", 2, symbol="mdi:calendar-range",
                   vergleich=f"Feldtest Luft/Wasser mit Heizkörpern Ø {de(V.JAZ_LUFT_HEIZKOERPER, 1)}")
    B.kpi.update({"cop_gestern": cop_gestern, "cop_7_tage": cop7, "cop_saison": cop_saison})

    heute_w = _summe(D.heute_bisher(D.c("wp_waerme_heizen")), D.heute_bisher(D.c("wp_waerme_ww")))
    heute_e = D.heute_bisher(D.c("wp_strom_messung")) if D.c("wp_strom_messung") else _summe(
        D.heute_bisher(D.c("wp_strom_heizen")), D.heute_bisher(D.c("wp_strom_ww")))
    B.kennzahl("heute", "Heute Wärme / Strom", None, text=f"{de(heute_w, 0)} / {de(heute_e, 1)} kWh",
               symbol="mdi:fire", vergleich=f"Strom bisher ≈ {euro(heute_e * p)}" if heute_e is not None else None)
    _messung_kennzahlen(B, M)

    # --- Heizwärme je Gradtag
    def kd(t: dt.date) -> float | None:
        return gradtage(daten[t]["t"]) if t in daten else None

    def waerme_je_kd(tage: list[dt.date]) -> float | None:
        w = [(daten[t]["w_h"], kd(t)) for t in tage]
        w = [(a, b) for a, b in w if a is not None and b is not None and b >= 3]
        if len(w) < 3:
            return None
        return sum(a for a, _ in w) / sum(b for _, b in w)

    je_kd7 = waerme_je_kd(letzte7)
    je_kd_basis = waerme_je_kd(tage60[-35:-7])
    if je_kd7 is not None:
        B.kennzahl("waerme_je_gradtag", "Heizwärme je Gradtag", je_kd7, "kWh/Kd", 2, symbol="mdi:thermometer-lines",
                   vergleich=f"Wochen davor {de(je_kd_basis, 2)}" if je_kd_basis else None)
        B.kpi["waerme_je_gradtag"] = je_kd7

    gt_jahr, heiztage, gt_quelle = gradtage_jahr(D)
    punkte_w = [(kd(t), daten[t]["w_h"]) for t in tage60]
    punkte_w = [(a, b) for a, b in punkte_w if a is not None and b is not None]
    reg_w = regression(punkte_w)
    heiz_jahr = None
    if reg_w and reg_w[1] > 0 and reg_w[2] >= 0.3:
        # Wärme je Tag = Sockel + Steigung × Gradtage → aufs Jahr: Steigung × Jahresgradtage + Sockel × Heiztage
        heiz_jahr = reg_w[1] * gt_jahr + max(0.0, reg_w[0]) * heiztage
    elif je_kd_basis or je_kd7:
        heiz_jahr = (je_kd_basis or je_kd7 or 0) * gt_jahr
    # Strom der Wärmepumpe aufs Jahr (Heizung + Warmwasser): letzte 12 Monate, sonst über die Gradtage hochgerechnet
    strom_ids = [D.c("wp_strom_messung")] if D.c("wp_strom_messung") else [x for x in (D.c("wp_strom_heizen"), D.c("wp_strom_ww")) if x]
    strom_jahr: float | None = None
    strom_quelle = ""
    if strom_ids:
        jahr_werte = [_summe(*(D.tag_summe(e, t) for e in strom_ids)) for t in (gestern - dt.timedelta(days=i) for i in range(365))]
        vorhanden = [w for w in jahr_werte if w is not None]
        if len(vorhanden) >= 330:
            strom_jahr = sum(vorhanden) * 365 / len(vorhanden)
            strom_quelle = "letzte 12 Monate"
        else:
            punkte_e = []
            for t in tage60:
                e = _summe(*(daten[t][k] for k in (("e_mess",) if D.c("wp_strom_messung") else ("e_h", "e_ww"))))
                if e is not None and kd(t) is not None:
                    punkte_e.append((kd(t), e))
            reg = regression(punkte_e)
            strom_jahr = (max(0.0, reg[0]) * 365 + reg[1] * gt_jahr) if reg and reg[1] > 0 and reg[2] >= 0.3 else None
            strom_quelle = "hochgerechnet über die Gradtage"
    heizstrom_jahr = strom_jahr * anteil_heizen if strom_jahr else None
    # Für andere Bereiche (Räume, Fenster): Heizstrom im Jahr und eine plausible Arbeitszahl
    D.meta["wp"] = {"heizstrom_jahr": heizstrom_jahr, "cop": max(2.0, min(5.0, cop30 or cop7 or 3.5)), "faktor": faktor}

    if heiz_jahr and flaeche > 20:
        je_m2 = heiz_jahr / flaeche
        B.kennzahl("heizwaerme_m2", "Heizwärme aufs Jahr", je_m2, "kWh/m²", 0, symbol="mdi:home-thermometer",
                   vergleich=f"{de(heiz_jahr, 0)} kWh bei {de(gt_jahr, 0)} Gradtagen ({gt_quelle})")
        B.kpi["heizwaerme_m2"] = je_m2

    # --- Mehr Heizwärme als sonst?
    if je_kd7 is not None and je_kd_basis is not None and je_kd7 > je_kd_basis * 1.2:
        gruende = []
        fuehler = D.liste("raumfuehler")
        if fuehler:
            r_jetzt = mittel(D.mittelwert(f, D.tagesbeginn(letzte7[0]), D.tagesbeginn(D.heute)) for f in fuehler)
            r_vorher = mittel(D.mittelwert(f, D.tagesbeginn(tage60[-35]), D.tagesbeginn(letzte7[0])) for f in fuehler)
            if r_jetzt is not None and r_vorher is not None and r_jetzt - r_vorher >= 0.4:
                gruende.append(f"die Räume waren im Mittel {de(r_jetzt - r_vorher, 1)} K wärmer ({de(r_jetzt)} statt {de(r_vorher)} °C)")
        offen7 = sum(D.dauer(f, D.tagesbeginn(letzte7[0]), D.tagesbeginn(D.heute), ("on", "open")) for f in D.liste("fenster"))
        offen_vorher = sum(D.dauer(f, D.tagesbeginn(tage60[-35]), D.tagesbeginn(letzte7[0]), ("on", "open")) for f in D.liste("fenster"))
        if offen7 > 0 and offen7 / 7 > max(1800, offen_vorher / 28 * 1.5):
            gruende.append(f"Fenster standen länger offen (Ø {de(offen7 / 7 / 3600, 1)} h am Tag)")
        mehr_strom = strom7 * anteil_heizen * (1 - je_kd_basis / je_kd7) if strom7 is not None else None
        B.neu(
            "mehr_heizwaerme", "hinweis", "Haus braucht mehr Heizwärme als sonst",
            f"Je Gradtag gingen in den letzten 7 Tagen {de(je_kd7, 2)} kWh Wärme ins Haus, in den Wochen davor {de(je_kd_basis, 2)} kWh "
            f"({prozent(je_kd7 / je_kd_basis - 1, vorzeichen=True)}). Der Wert ist um das Wetter bereinigt.",
            warum=("Mögliche Gründe: " + aufzaehlung(gruende) + ".") if gruende else
            "Wetterbereinigt ist der Bedarf gestiegen. Häufige Gründe: höhere Raumtemperaturen, offene Fenster/Türen, Wind, weniger Sonne.",
            kosten=(f"in den letzten 7 Tagen ≈ {euro(mehr_strom * p)} mehr Strom für die Wärmepumpe als bei gleichem Wetter in "
                    f"den Wochen davor ({de(mehr_strom, 1)} kWh × {ct(p)}); so weiter ≈ {euro(mehr_strom * p / 7 * 30)} im Monat.")
            if mehr_strom is not None else "nicht berechenbar – der Strom der Wärmepumpe fehlt.",
            kosten_kurz=kurz(mehr_strom * p, "Woche", vorzeichen=True) if mehr_strom is not None else "",
            tipp="Raumtemperaturen und Lüftung prüfen. Ein Grad weniger spart rund 6 % Heizenergie.",
            quelle=V.PROZENT_JE_GRAD_QUELLE,
            symbol="mdi:home-alert",
        )

    # --- Arbeitszahl schlechter als sonst bei ähnlichem Wetter?
    punkte_cop = []
    for t in tage60[:-1]:
        x = daten[t]
        c = _cop(waerme(x), isg_strom(x), 3)
        if c is not None and x["t"] is not None:
            punkte_cop.append((x["t"], c))
    t_gestern = daten[gestern]["t"]
    erwartet = None
    if cop_gestern is not None and t_gestern is not None:
        aehnlich = [c for t, c in punkte_cop if abs(t - t_gestern) <= 2]
        if len(aehnlich) >= 4:
            erwartet = median_oder_none(aehnlich)
        else:
            reg = regression(punkte_cop)
            if reg and reg[2] > 0.2:
                erwartet = reg[0] + reg[1] * t_gestern
    if cop_gestern is not None and erwartet and cop_gestern < erwartet * 0.85 and (isg_strom(daten[gestern]) or 0) >= 3:
        gruende = []
        ww_anteil = (daten[gestern]["w_ww"] or 0) / max(1e-6, waerme(daten[gestern]) or 1)
        ww_sonst = median_oder_none((daten[t]["w_ww"] or 0) / max(1e-6, waerme(daten[t]) or 1) for t in letzte30 if waerme(daten[t]))
        if ww_sonst is not None and ww_anteil > ww_sonst + 0.1:
            gruende.append(f"mehr Warmwasser ({prozent(ww_anteil)} der Wärme statt {prozent(ww_sonst)}) – das braucht höhere Temperaturen")
        g_s, g_e = D.tagesbeginn(gestern), D.tagesbeginn(D.heute)
        abt = len(D.einschaltungen(D.c("abtauen"), g_s, g_e, luecke_s=60))
        if abt >= 8:
            gruende.append(f"{abt}× abgetaut")
        if D.c("ww_temp"):
            ww_max = D.tag_maximum(D.c("ww_temp"), gestern)
            if ww_max is not None and ww_max >= 55:
                gruende.append(f"Warmwasser bis {de(ww_max, 0)} °C aufgeheizt (Legionellen-Programm?)")
        strom_g = strom_am(gestern)
        mehr_cop = strom_g * (1 - cop_gestern / erwartet) if strom_g is not None else None
        B.neu(
            "cop_schlechter", "hinweis", "Wärmepumpe arbeitete gestern weniger effizient",
            f"Arbeitszahl gestern {de(cop_gestern, 2)} – an Tagen mit ähnlicher Außentemperatur (Ø {de(t_gestern)} °C) sonst etwa {de(erwartet, 2)}.",
            warum=("Auffällig: " + aufzaehlung(gruende) + ".") if gruende else
            "Kein offensichtlicher Grund in den Daten. Mögliche Ursachen: höhere Vorlauftemperatur, Vereisung, häufiges Takten.",
            kosten=(f"gestern ≈ {euro(mehr_cop * p)} mehr, als mit der üblichen Arbeitszahl nötig gewesen wäre "
                    f"({de(mehr_cop, 1)} kWh × {ct(p)}).") if mehr_cop is not None else "nicht berechenbar.",
            kosten_kurz=kurz(mehr_cop * p, vorzeichen=True) if mehr_cop is not None else "",
            tipp="Bleibt der Wert mehrere Tage niedrig: Außengerät (Laub, Schnee, Eis) und Einstellungen prüfen.",
            symbol="mdi:gauge-low",
        )

    # --- Plausibilität: ISG-Strom vs. echter Zähler, Energiebilanz
    mess30 = z30["e_mess"]
    if isg30 and mess30 and mess30 > 20:
        abw = isg30 / mess30 - 1
        B.kennzahl("strom_vergleich", "Strom laut Steuerung / Zähler (30 T.)", None,
                   text=f"{de(isg30, 0)} / {de(mess30, 0)} kWh", symbol="mdi:meter-electric")
        B.kpi["strom_abweichung"] = abw
        if abs(abw) > 0.25:
            if not zaehler_ok:
                D.meta.setdefault("unsicher", set()).add("wp_strom")
            saetze = []
            if abgleich:
                teile = [f"um das {de(abgleich[k]['faktor'], 2)}-Fache {name}"
                         for k, name in (("zaehler", "des Zählers"), ("steuerung", "der Leistung laut Steuerung")) if k in abgleich]
                saetze.append(
                    f"Abgleich mit dem Netzzähler ({max(e['n'] for e in abgleich.values())} Messpaare ohne PV, Autoladen und Akku): "
                    f"Ändert sich die Leistung der Wärmepumpe, ändert sich der Netzbezug {' und '.join(teile)} – 1,0 hieße, "
                    "die Messung stimmt."
                )
            # Bilanz nur an Tagen ohne Autoladen: Ladezähler buchen oft verspätet und machen die Tagesbilanz unbrauchbar
            lade = ladetage(D, letzte30)
            ohne = [t for t in letzte30 if t not in lade]
            bilanz = []
            for t in ohne:
                s_t, e_t = D.tagesbeginn(t), D.tagesbeginn(t + dt.timedelta(days=1))
                g = gesamtverbrauch(D, s_t, e_t)
                x = daten.get(t) or {}
                isg_t, mess_t = isg_strom(x), x.get("e_mess")
                if g and isg_t is not None and mess_t is not None:
                    geraete = sum(D.summe(e, s_t, e_t) or 0 for e in geraete_ids(D).values())
                    weitere = {e: D.summe(e, s_t, e_t) or 0 for e in D.liste("weitere_geraete")}
                    bilanz.append((g, isg_t, mess_t, geraete, weitere))
            if len(bilanz) >= 3:
                n = len(bilanz)
                g_m = sum(b[0] for b in bilanz) / n
                isg_m = sum(b[1] for b in bilanz) / n
                mess_m = sum(b[2] for b in bilanz) / n
                ger_m = sum(b[3] for b in bilanz) / n
                weitere_je_geraet: dict[str, float] = {}
                for b in bilanz:
                    for e, v in b[4].items():
                        weitere_je_geraet[e] = weitere_je_geraet.get(e, 0.0) + v / n
                weit_m = sum(weitere_je_geraet.values())
                rest_isg, rest_mess = g_m - isg_m - ger_m, g_m - mess_m - ger_m
                # Untergrenze für alles Übrige: was die weiteren Messsteckdosen (NAS, Aquarium …) ohnehin zeigen,
                # mindestens aber ein halber Durchschnittshaushalt ohne die einzeln gemessenen Großgeräte
                minimum = max(2.0, weit_m + 1.0, V.stromspiegel(int(D.c("personen", 4) or 4)) / 365 * 0.5 - ger_m)
                if weit_m >= 1.0:
                    groesste = sorted(weitere_je_geraet, key=lambda e: -weitere_je_geraet[e])[:2]
                    vergleich_text = (f"weniger, als allein die übrigen einzeln gemessenen Geräte ({aufzaehlung([D.name(e) for e in groesste])} "
                                      f"u. a.) schon brauchen: {de(weit_m)} kWh am Tag")
                else:
                    vergleich_text = "weniger, als Router, Licht, Kochen und Standby allein brauchen"
                ohne_auto = f"An {n} Tagen ohne Autoladen" if len(ohne) < len(letzte30) else f"In den letzten {n} Tagen"
                if rest_isg < minimum <= rest_mess:
                    saetze.append(
                        f"{ohne_auto} hat das Haus laut Netz, PV und Akku im Mittel {de(g_m)} kWh am Tag verbraucht, die Wärmepumpe "
                        f"laut Steuerung {de(isg_m)} kWh, laut Zähler {de(mess_m)} kWh. Mit dem Wert der Steuerung "
                        + (f"bliebe für alles andere nichts übrig (rechnerisch {de(rest_isg)} kWh am Tag)" if rest_isg < 0 else
                           f"blieben für alles andere nur {de(rest_isg)} kWh am Tag – {vergleich_text}")
                        + ". Die Steuerung zeigt also zu viel an."
                    )
                elif rest_mess < minimum <= rest_isg:
                    saetze.append(
                        f"{ohne_auto} blieben mit dem Zählerwert für alles andere nur {de(rest_mess)} kWh am Tag – der Zähler misst "
                        "vermutlich zu viel (oder doppelt)."
                    )
                elif rest_isg < minimum and rest_mess < minimum:
                    saetze.append(
                        f"{ohne_auto} geht die Bilanz mit keinem der beiden Werte auf – vermutlich misst auch der Netzzähler nicht alles."
                    )
            cop_mess = _cop(w30, mess30, 10)
            if cop_mess and cop_mess > (5.5 if luft else 6.5):
                saetze.append(
                    f"Mit dem gemessenen Strom und den Wärmemengen der Steuerung ergäbe sich eine Arbeitszahl von {de(cop_mess, 1)} – "
                    f"für eine {'Luft-' if luft else ''}Wärmepumpe im Winter unrealistisch. "
                    + ("Da der Netzzähler den Zähler bestätigt, sind die Wärmemengen der Steuerung zu hoch (sie misst sie nicht)."
                       if zaehler_ok else
                       "Am wahrscheinlichsten schätzt die Steuerung auch die Wärme zu hoch (sie misst sie nicht). Möglich ist aber auch, "
                       "dass der Zähler nicht alles erfasst (z. B. eine der drei Phasen oder einen Heizstab an eigener Sicherung).")
                )
            if zaehler_ok and not steuerung_ok:
                stufe, titel = "info", "Steuerung zeigt zu viel Strom – gerechnet wird mit dem Zähler"
                tipp = ("Nichts zu tun: Der Netzzähler bestätigt den Zähler, die Analyse rechnet mit ihm. Strom und Leistung laut "
                        "Steuerung in anderen Karten nicht verwenden.")
            elif steuerung_ok and not zaehler_ok:
                stufe, titel = "warnung", "Stromzähler der Wärmepumpe misst falsch"
                tipp = ("Zangen und Spannungsanschlüsse des Zählers prüfen: Jede Zange muss auf der Leitung der Phase sitzen, deren "
                        "Spannung der Zähler an derselben Klemme misst – sonst zeigt er nur etwa die Hälfte. Auch fehlende Phasen oder "
                        "ein Heizstab an eigener Sicherung fehlen im Zähler.")
            else:
                stufe, titel = "warnung", "Strommessungen der Wärmepumpe passen nicht zusammen"
                tipp = ("Echte Arbeitszahlen gibt es nur mit Wärmemengenzähler. Bis dahin vergleicht die Analyse vor allem mit euren "
                        "eigenen Vortagen – Trends (besser/schlechter) bleiben aussagekräftig. Beim Stromzähler prüfen, ob alle Phasen "
                        "der Wärmepumpe (und ein eventueller Heizstab) erfasst sind.")
            B.neu(
                "messung_plausibel", stufe, titel,
                f"Die Steuerung meldet in 30 Tagen {de(isg30, 0)} kWh Strom, der Zähler {de(mess30, 0)} kWh ({prozent(abw, vorzeichen=True)}).",
                kosten=f"{NUR_AUSWERTUNG}. In 30 Tagen kostete die Wärmepumpe ≈ {euro(mess30 * p)} laut Zähler bzw. "
                f"≈ {euro(isg30 * p)} laut Steuerung ({ct(p)}).",
                warum=" ".join(saetze) or "Einer der beiden Werte stimmt nicht.",
                tipp=tipp,
                werte={"steuerung_kwh": isg30, "zaehler_kwh": mess30, "cop_mit_zaehler": cop_mess,
                       "netz_abgleich": abgleich},
                symbol="mdi:scale-unbalanced",
            )

    # --- Wärmemengen physikalisch möglich? Strom vom Netzzähler bestätigt, Grenze aus Vorlauf und Außentemperatur
    waerme_faktor = _waerme_pruefen(D, B, M, zaehler_ok, steuerung_ok)
    if waerme_faktor:
        D.meta.setdefault("unsicher", set()).add("wp_waerme")
        for k in B.kennzahlen:  # die Heizwärme je m² steht schon oben – dort den höchstens möglichen Wert ergänzen
            if k["key"] == "heizwaerme_m2" and isinstance(k["wert"], (int, float)):
                k["vergleich"] = (k["vergleich"] + " · " if k["vergleich"] else "") + \
                    f"laut Plausibilität höchstens ≈ {de(k['wert'] / waerme_faktor, 0)} kWh/m²"
    D.meta.setdefault("wp", {})["waerme_faktor"] = waerme_faktor
    leistung = D.wert(D.c("wp_leistung"))
    if leistung is not None and leistung < -100 and D.an(D.c("verdichter")):
        B.neu(
            "leistung_negativ", "info", "Leistung der Wärmepumpe wird negativ gemessen",
            f"Der Zähler zeigt gerade {de(leistung, 0)} W, obwohl der Verdichter läuft.",
            kosten="keine – betrifft nur die Anzeige.",
            warum="Die Stromzangen sitzen vermutlich andersherum. Die Analyse rechnet mit dem Betrag.",
            tipp="Für korrekte Anzeigen in anderen Karten die Zangen umdrehen oder in der Shelly-App die Richtung umkehren.",
            symbol="mdi:swap-horizontal",
        )

    # --- Takten, Abtauen, Sperrzeit (gestern)
    g_s, g_e = D.tagesbeginn(gestern), D.tagesbeginn(D.heute)
    if D.c("verdichter"):
        laeufe = D.einschaltungen(D.c("verdichter"), g_s, g_e, luecke_s=120)
        laeufe_heute = D.einschaltungen(D.c("verdichter"), D.tagesbeginn(D.heute), D.jetzt, luecke_s=120)
        if laeufe or laeufe_heute:
            dauer_min = mittel((b - a).total_seconds() / 60 for a, b in laeufe)
            B.kennzahl("starts", "Verdichter-Starts gestern", len(laeufe), "", 0, symbol="mdi:restart",
                       vergleich=f"Ø Laufzeit {de(dauer_min, 0)} min · heute {len(laeufe_heute)}")
            B.kpi["starts_gestern"] = float(len(laeufe))
            B.kpi["laufzeit_min"] = dauer_min
            if len(laeufe) >= 24 and dauer_min is not None and dauer_min < 15:
                B.neu(
                    "takten", "hinweis", "Wärmepumpe taktet",
                    f"Gestern {len(laeufe)} Starts mit im Mittel nur {de(dauer_min, 0)} Minuten Laufzeit.",
                    kosten=(f"schwer genau zu beziffern; je 5 % Effizienzverlust ≈ {euro((strom_am(gestern) or 0) * 0.05 * p)} am Tag "
                            f"bzw. ≈ {euro((strom_am(gestern) or 0) * 0.05 * p * 30)} im Monat ({de(strom_am(gestern), 1)} kWh Strom gestern, "
                            f"{ct(p)}).") if strom_am(gestern) else "schwer zu beziffern – kurze Läufe kosten Effizienz.",
                    warum="Kurze Läufe kosten Effizienz und verschleißen den Verdichter. Typisch, wenn die Wärmepumpe mehr leisten kann, als "
                    "das Haus gerade abnimmt, oder wenn viele Heizkörper zugedreht sind.",
                    tipp="Heizkörper möglichst offen lassen (Raumtemperatur über die Heizkurve statt über zugedrehte Ventile), "
                    "Schalthysterese der Wärmepumpe vergrößern lassen.",
                    symbol="mdi:sine-wave",
                )
    if D.c("abtauen"):
        abt = len(D.einschaltungen(D.c("abtauen"), g_s, g_e, luecke_s=60))
        if abt:
            B.kennzahl("abtauen", "Abtauungen gestern", abt, "", 0, symbol="mdi:snowflake-melt")
    if D.c("wp_sperre"):
        gesperrt = D.dauer(D.c("wp_sperre"), g_s, g_e)
        if gesperrt >= 3 * 3600:
            B.neu(
                "sperrzeit", "info", "Lange Sperrzeit des Netzbetreibers",
                f"Gestern war die Wärmepumpe {de(gesperrt / 3600, 1)} h gesperrt.",
                kosten=f"{KEINE} – nur etwas schlechtere Arbeitszahl beim Nachholen.",
                warum="In der Sperrzeit läuft keine Heizung; danach muss die Wärmepumpe nachholen (höhere Leistung, schlechtere Arbeitszahl).",
                symbol="mdi:transmission-tower-off",
            )

    # --- Vorlauf: erzeugt die WP wärmeres Wasser als der Heizkreis braucht? Spreizung?
    if D.c("wp_vorlauf") and D.c("hk_vorlauf_soll") and D.c("verdichter"):
        start = D.jetzt - dt.timedelta(days=3)
        vor = D.fuenfzeilen(D.c("wp_vorlauf"), start)
        soll = {z.start: z.mittel for z in D.fuenfzeilen(D.c("hk_vorlauf_soll"), start)}
        rueck = {z.start: z.mittel for z in D.fuenfzeilen(D.c("wp_ruecklauf"), start)} if D.c("wp_ruecklauf") else {}
        verd = [(v, b, 1.0 if (z or "").lower() == "on" else 0.0) for v, b, z, _ in D.segmente(D.c("verdichter"), start)]
        ww = [(v, b, 1.0 if (z or "").lower() == "on" else 0.0) for v, b, z, _ in D.segmente(D.c("wp_ww_betrieb"), start)] if D.c("wp_ww_betrieb") else []
        abt = [(v, b, 1.0 if (z or "").lower() == "on" else 0.0) for v, b, z, _ in D.segmente(D.c("abtauen"), start)] if D.c("abtauen") else []
        ueber, spreiz, vor_werte, rueck_werte, soll_werte = [], [], [], [], []
        for z in vor:
            mitte = z.start + dt.timedelta(minutes=2, seconds=30)
            if wert_um(verd, mitte) != 1.0 or (abt and wert_um(abt, mitte) == 1.0):
                continue
            if ww and any(wert_um(ww, mitte - dt.timedelta(minutes=m)) == 1.0 for m in (0, 5, 10, 15)):
                continue  # Warmwasser und die Minuten danach (Restwärme im Vorlauf) zählen nicht
            if z.mittel is None:
                continue
            s = soll.get(z.start)
            if s is not None and s > 20:
                ueber.append(z.mittel - s)
                vor_werte.append(z.mittel)
                soll_werte.append(s)
            r = rueck.get(z.start)
            if r is not None:
                spreiz.append(z.mittel - r)
                if s is not None and s > 20:
                    rueck_werte.append(r)
        u = mittel(ueber) if len(ueber) >= 24 else None
        sp = mittel(spreiz) if len(spreiz) >= 24 else None
        if sp is not None:
            B.kennzahl("spreizung", "Spreizung Vor-/Rücklauf (Heizen)", sp, "K", 1, symbol="mdi:arrow-expand-vertical")
            B.kpi["spreizung"] = sp
        if u is not None:
            B.kennzahl("ueberhoehung", "Vorlauf WP über Soll", u, "K", 1, symbol="mdi:thermometer-chevron-up")
            if u >= 5:
                anteil_mehr = min(0.5, u * je_kelvin)
                monat = (strom30 or 0.0) * anteil_heizen * anteil_mehr * p
                jahr = heizstrom_jahr * anteil_mehr * p if heizstrom_jahr else None
                B.neu(
                    "vorlauf_hoch", "hinweis", "Wärmepumpe heizt wärmer als nötig",
                    f"Beim Heizen lag der Vorlauf der Wärmepumpe in den letzten 3 Tagen im Mittel {de(u, 1)} K über dem, was der Heizkreis verlangt.",
                    kosten=(f"grob ≈ {euro(monat)} im Monat" + (f" bzw. ≈ {euro(jahr)} im Jahr" if jahr else "")
                            + f" – {de(u, 1)} K × {de(je_kelvin * 100, 1)} % ({je_kelvin_quelle}) ≈ {prozent(anteil_mehr)} mehr Strom fürs Heizen ({ct(p)})."),
                    kosten_kurz=kurz(jahr, "Jahr") if jahr else kurz(monat, "Monat"),
                    warum=(
                        f"Im Mittel Vorlauf {de(mittel(vor_werte))} °C bei einem Heizkreis-Soll von {de(mittel(soll_werte))} °C"
                        + (f"; selbst der Rücklauf kommt mit {de(mittel(rueck_werte))} °C wärmer zurück, als der Heizkreis braucht – "
                           "der Puffer wird also höher geladen als nötig" if len(rueck_werte) >= 24 and mittel(rueck_werte) > mittel(soll_werte) + 2
                           else "")
                        + f". Jedes Kelvin mehr kostet {'rund' if effizienz else 'grob'} {de(je_kelvin * 100, 1)} % Effizienz ({je_kelvin_quelle}). "
                        "Ursachen: Pufferspeicher mit Mischer, "
                        "große Schalthysterese, Puffer-Solltemperatur höher als der Heizkreis."
                    ),
                    tipp="Puffer-Soll an den Heizkreis koppeln bzw. Überhöhung/Hysterese reduzieren (Fachbetrieb oder ISG-Einstellungen).",
                    symbol="mdi:thermometer-high",
                )
            if sp is not None and sp < 3 and u >= 3:
                B.neu(
                    "spreizung_klein", "info", "Kleine Spreizung beim Heizen",
                    f"Vor- und Rücklauf der Wärmepumpe liegen beim Heizen nur {de(sp, 1)} K auseinander.",
                    kosten=f"{KEINE} – zeigt nur, dass gerade wenig Wärme abgenommen wird.",
                    warum="Sehr viel Durchfluss bei wenig Wärmeabnahme – typisch, wenn viele Heizkörper zu sind oder der Puffer "
                    "schon warm ist.",
                    symbol="mdi:arrow-collapse-vertical",
                )

    # --- Heizkurve aus den Daten
    if D.c("hk_vorlauf_soll") and D.c("aussentemp"):
        punkte = []
        for z in D.stundenzeilen(D.c("hk_vorlauf_soll"), D.jetzt - dt.timedelta(days=30)):
            t = next((y.mittel for y in D.stundenzeilen(D.c("aussentemp"), z.start, z.start + dt.timedelta(hours=1))), None)
            if z.mittel is not None and t is not None and z.mittel > 20 and t < 15:
                punkte.append((t, z.mittel))
        reg = regression(punkte)
        if reg:
            bei0, bei_minus10 = reg[0], reg[0] - 10 * reg[1]
            steigung = D.wert(D.c("heizkurve"))
            B.kennzahl("heizkurve", "Vorlauf-Soll bei 0 °C / −10 °C", None,
                       text=f"{de(bei0, 1)} / {de(bei_minus10, 1)} °C", symbol="mdi:chart-bell-curve-cumulative",
                       vergleich=f"eingestellte Steigung {de(steigung, 2)}" if steigung is not None else None)
            B.extra["heizkurve"] = {"bei_0": bei0, "bei_minus_10": bei_minus10, "steigung": steigung}

    # --- Warmwasser
    ww30 = [daten[t]["w_ww"] for t in letzte30]
    ww_tag = mittel(ww30)
    # Arbeitszahl beim Warmwasser (Steuerung); Strom auf den Zähler umgerechnet
    cop_ww = z30["w_ww"] / z30["e_ww"] if z30["w_ww"] and z30["e_ww"] and z30["e_ww"] > 5 else 2.8
    if ww_tag is not None and flaeche > 20:
        ref = V.WARMWASSER_KWH_M2 * flaeche / 365
        ww_strom_tag = ww_tag / cop_ww * faktor
        # Sind die Wärmemengen der Steuerung nachweislich zu hoch, wird mit dem höchstens möglichen Wert verglichen
        ww_vergleich = ww_tag / waerme_faktor if waerme_faktor else ww_tag
        B.kennzahl("warmwasser", "Warmwasser-Wärme je Tag", ww_tag, "kWh", 1, symbol="mdi:water-boiler",
                   vergleich=f"Rechenwert {de(ref, 1)} kWh · ≈ {euro(ww_strom_tag * p)} am Tag"
                   + (f" · laut Plausibilität höchstens ≈ {de(ww_vergleich, 1)} kWh" if waerme_faktor else ""))
        B.kpi["warmwasser_tag"] = ww_tag
        if ww_vergleich > ref * 1.5 and ww_vergleich - ref > 2:
            gruende = []
            ziel = D.wert(D.c("ww_soll"))
            if ziel is not None and ziel >= 50:
                gruende.append(f"Speicher-Soll {de(ziel, 0)} °C")
            gruende.append("Zirkulationspumpe (läuft sie rund um die Uhr?)")
            gruende.append("viele Wannenbäder")
            gruende.append("Legionellen-Aufheizungen")
            mehr_anteil = 1 - ref / ww_vergleich
            B.neu(
                "warmwasser_hoch", "hinweis", "Warmwasser braucht viel Energie",
                f"Für Warmwasser gingen im Mittel {de(ww_vergleich, 1)} kWh Wärme am Tag drauf – rund {de(ww_vergleich / ref, 1)}-mal so viel "
                f"wie der Rechenwert für {de(flaeche, 0)} m²" + (f" (laut Steuerung sogar {de(ww_tag, 1)} kWh)" if waerme_faktor else "") + ".",
                kosten=f"≈ {euro(ww_strom_tag * 365 * p)} im Jahr fürs Warmwasser ({de(ww_strom_tag, 1)} kWh Strom am Tag) – beim "
                f"Rechenwert wären es ≈ {euro(ww_strom_tag * (1 - mehr_anteil) * 365 * p)}, also ≈ {euro(ww_strom_tag * mehr_anteil * 365 * p)} "
                f"mehr ({ct(p)}" + ("; Strom nach dem Zähler umgerechnet" if faktor != 1.0 else "") + ").",
                kosten_kurz=kurz(ww_strom_tag * mehr_anteil * 365 * p, "Jahr", vorzeichen=True),
                warum="Mögliche Gründe: " + aufzaehlung(gruende) + "."
                + (f" Die Wärmemengen der Steuerung sind laut Plausibilitätsprüfung mindestens um den Faktor {de(waerme_faktor, 1)} "
                   "zu hoch – das ist hier schon herausgerechnet." if waerme_faktor else
                   " Vorsicht: Die Wärmemengen schätzt die Steuerung – laut Plausibilitätsprüfung eher zu hoch, der echte Wert "
                   "kann deutlich niedriger sein." if "wp_strom" in D.meta.get("unsicher", ()) else ""),
                tipp="Zirkulation per Zeitprogramm nur morgens/abends laufen lassen, Speichertemperatur so niedrig wie hygienisch "
                "möglich (Legionellen-Schutz beachten).",
                quelle=V.WARMWASSER_QUELLE,
                symbol="mdi:water-thermometer",
            )

    # --- Jahresstrom je m² (Heizspiegel)
    if strom_ids and flaeche > 20:
        quelle_text = strom_quelle
        if strom_jahr:
            je_m2 = strom_jahr / flaeche
            kat = V.heizspiegel_kategorie(je_m2)
            mittel_grenze = dict(V.HEIZSPIEGEL_WP)["mittel"]
            B.kennzahl("strom_m2", "WP-Strom je m² und Jahr", je_m2, "kWh", 0, symbol="mdi:home-lightning-bolt-outline",
                       vergleich=f"{de(strom_jahr, 0)} kWh ≈ {euro(strom_jahr * p)} ({quelle_text}) · Heizspiegel: {kat}")
            B.kpi["wp_strom_m2"] = je_m2
            B.neu(
                "heizspiegel", "hinweis" if kat in ("erhöht", "zu hoch") else "info",
                f"Heizkosten-Vergleich: {kat}",
                f"Die Wärmepumpe braucht {quelle_text} {de(strom_jahr, 0)} kWh Strom, das sind {de(je_m2, 0)} kWh je m². "
                "Im Heizspiegel gilt für Einfamilienhäuser mit Wärmepumpe: bis 20 niedrig, bis 36 mittel, bis 82 erhöht.",
                kosten=f"≈ {euro(strom_jahr * p)} im Jahr für Heizung und Warmwasser ({de(strom_jahr, 0)} kWh × {ct(p)}), "
                f"≈ {euro(strom_jahr * p / flaeche)} je m². An der Grenze zu „erhöht“ ({de(mittel_grenze, 0)} kWh/m²) wären es "
                f"≈ {euro(mittel_grenze * flaeche * p)}.",
                kosten_kurz=kurz(strom_jahr * p, "Jahr"),
                warum="Der Heizspiegel vergleicht Abrechnungen vieler Häuser aller Baujahre (Heizung und Warmwasser zusammen)."
                + (" Gerechnet mit dem Stromzähler der Wärmepumpe; solange Zähler und Steuerung nicht zusammenpassen (siehe dort), "
                   "ist die Einordnung vorläufig." if "wp_strom" in D.meta.get("unsicher", ()) else ""),
                quelle=V.HEIZSPIEGEL_QUELLE,
                symbol="mdi:chart-box-outline",
            )

    if cop_saison is not None:
        lage = "über" if cop_saison > V.JAZ_LUFT_HEIZKOERPER + 0.2 else "unter" if cop_saison < V.JAZ_LUFT_HEIZKOERPER - 0.2 else "etwa beim"
        waerme_jahr = ((heiz_jahr or 0.0) + (ww_tag or 0.0) * 365) * faktor
        jaz_kosten, jaz_kurz = "", ""
        if waerme_jahr > 0:
            diff = waerme_jahr * p * (1 / V.JAZ_LUFT_HEIZKOERPER - 1 / cop_saison)
            jaz_kosten = (f"1 kWh Wärme kostet euch ≈ {de(p / cop_saison * 100, 1)} ct, beim Durchschnitt (Arbeitszahl "
                          f"{de(V.JAZ_LUFT_HEIZKOERPER, 1)}) ≈ {de(p / V.JAZ_LUFT_HEIZKOERPER * 100, 1)} ct – bei eurem Wärmebedarf "
                          f"(≈ {de(waerme_jahr, 0)} kWh im Jahr) ≈ {euro(abs(diff))} {'weniger' if diff >= 0 else 'mehr'} im Jahr.")
            jaz_kurz = kurz(-diff, "Jahr", vorzeichen=True)
        B.neu(
            "jaz_vergleich", "info", f"Arbeitszahl {lage} Durchschnitt",
            f"Seit 1. September Arbeitszahl {de(cop_saison, 2)} (Werte der Steuerung). Im Feldtest des Fraunhofer ISE erreichten "
            f"Luft/Wasser-Wärmepumpen mit Heizkörpern im Mittel {de(V.JAZ_LUFT_HEIZKOERPER, 1)}, alle Luft/Wasser-Anlagen {de(V.JAZ_LUFT_MITTEL, 1)}.",
            kosten=jaz_kosten or "nicht berechenbar – der Wärmebedarf aufs Jahr fehlt.",
            kosten_kurz=jaz_kurz,
            warum="Der Feldtest misst mit Wärmemengenzählern übers ganze Jahr; Winterwerte liegen naturgemäß darunter. "
            "Werte der Steuerung sind geschätzt."
            + (" Wärme und Strom der Steuerung weichen hier nachweislich ab (siehe Plausibilität) – dieser Vergleich ist nur grob."
               if "wp_waerme" in D.meta.get("unsicher", ()) or WM.widerlegt(abgleich, "steuerung") else
               " Da Strom laut Steuerung und laut Zähler hier nicht zusammenpassen, ist dieser Vergleich nur grob."
               if "wp_strom" in D.meta.get("unsicher", ()) else ""),
            quelle=V.JAZ_QUELLE,
            symbol="mdi:chart-line-variant",
        )

    # --- Störung
    if D.c("wp_fehler") and D.an(D.c("wp_fehler")):
        text = D.zustand(D.c("wp_fehlertext")) if D.c("wp_fehlertext") else None
        B.neu(
            "stoerung", "alarm", "Wärmepumpe meldet eine Störung",
            f"Fehlermeldung: {text}" if text and text.lower() not in ("no error", "kein fehler") else "Die Wärmepumpe meldet einen Fehler.",
            kosten=f"{KEINE} – springt ein Heizstab ein, kostet jede kWh Wärme den vollen Strompreis ({ct(p)} statt "
            f"≈ {de(p / max(cop7 or 3.5, 1.0) * 100, 0)} ct mit der Wärmepumpe).",
            tipp="Fehlercode im Display bzw. in der ISG-Weboberfläche ablesen, ggf. Fachbetrieb anrufen.",
            symbol="mdi:alert",
        )

    # --- Zählersprünge der Steuerung
    spruenge = D.meta.get("spruenge", {})
    betroffen = [e for e in (D.c("wp_waerme_heizen"), D.c("wp_waerme_ww"), D.c("wp_strom_heizen"), D.c("wp_strom_ww")) if e and spruenge.get(e)]
    if betroffen:
        B.neu(
            "zaehlerspruenge", "info", "Zählerstände der Wärmepumpe springen",
            f"{sum(spruenge[e] for e in betroffen)} unplausible Sprünge in den Zählerständen ({aufzaehlung([D.name(e) for e in betroffen])}).",
            kosten="keine – betrifft nur die Auswertung.",
            warum="Die Steuerung liefert manchmal kurz falsche Werte (z. B. 0). Solche Stunden werden in der Analyse ausgelassen.",
            symbol="mdi:chart-timeline-variant-shimmer",
        )

    # --- Zusammenfassung
    lauf = []
    if D.an(D.c("wp_fehler")):
        lauf.append("Störung!")
    elif D.an(D.c("wp_sperre")):
        lauf.append("Sperrzeit")
    elif D.an(D.c("abtauen")):
        lauf.append("taut ab")
    elif D.an(D.c("wp_ww_betrieb")):
        lauf.append("macht Warmwasser")
    elif D.an(D.c("verdichter")):
        lauf.append("heizt")
    else:
        lauf.append("Pause")
    vl, vl_soll = D.wert(D.c("hk_vorlauf_ist")), D.wert(D.c("hk_vorlauf_soll"))
    if vl is not None:
        lauf.append(f"Heizkreis {de(vl)} °C" + (f" (Soll {de(vl_soll)})" if vl_soll is not None else ""))
    t_aussen = D.wert(D.c("aussentemp"))
    if t_aussen is not None:
        lauf.append(f"draußen {de(t_aussen)} °C")
    if cop7 is not None:
        lauf.append(f"Arbeitszahl 7 Tage {de(cop7, 1)}")
    B.zusammenfassung = " · ".join(lauf)
    return B
