"""Fenster und Lüften: offene Fenster bei Kälte, lange Öffnungszeiten, nicht erreichbare Kontakte."""

from __future__ import annotations

from .basis import Bereich, Daten, aufzaehlung, dauer_text, de
from .kosten import KEINE, euro, kurz, strompreis

KEY = "fenster"
OFFEN = ("on", "open")
LUFT_GEKIPPT = 50.0  # m³/h, die ein gekipptes Fenster grob austauscht (je nach Wind und Temperatur 20–150)
RAUM = 20.0


def kosten_je_stunde(D: Daten, aussen: float | None) -> float | None:
    """Was ein gekipptes Fenster je Stunde grob kostet: Lüftungswärme 0,34 Wh/(m³·K) × 50 m³/h × (20 °C − außen), erzeugt von
    der Wärmepumpe (Arbeitszahl aus dem Bereich Wärmepumpe, sonst 3,5), mal Strompreis."""
    if aussen is None:
        return None
    waerme_kw = 0.34 * LUFT_GEKIPPT * max(0.0, RAUM - aussen) / 1000
    cop = (D.meta.get("wp") or {}).get("cop") or 3.5
    return waerme_kw / cop * strompreis(D)


def analysieren(D: Daten) -> Bereich:
    B = Bereich(KEY, "Fenster & Lüften", "mdi:window-open-variant")
    fenster = D.liste("fenster")
    if not fenster:
        B.aktiv = False
        B.zusammenfassung = "Keine Fensterkontakte ausgewählt."
        return B
    aussen = D.wert(D.c("aussentemp"))
    gestern = D.gestern()
    g_s, g_e = D.tagesbeginn(gestern), D.tagesbeginn(D.heute)
    t_gestern = D.tag_mittel(D.c("aussentemp"), gestern)

    offen_jetzt = [f for f in fenster if D.zustand(f) in OFFEN]
    B.kennzahl("offen", "Fenster offen", len(offen_jetzt), "", 0, symbol="mdi:window-open",
               vergleich=aufzaehlung([D.name(f) for f in offen_jetzt]) if offen_jetzt else "alle zu")
    gesamt_gestern = 0.0
    lange: list[str] = []
    lange_s = 0.0
    for f in fenster:
        dauer = D.dauer(f, g_s, g_e, OFFEN)
        gesamt_gestern += dauer
        if dauer >= 2 * 3600:
            lange.append(f"{D.name(f)} {dauer_text(dauer)}")
            lange_s += dauer
    B.kennzahl("gestern", "Fenster offen gestern (Summe)", gesamt_gestern / 3600, "h", 1, symbol="mdi:timer-outline")
    B.kpi["fenster_offen_gestern_h"] = gesamt_gestern / 3600

    for f in offen_jetzt:
        seit = D.seit(f)
        if not seit:
            continue
        dauer = (D.jetzt - seit).total_seconds()
        if dauer >= 20 * 60 and (aussen is None or aussen < 12):
            je_h = kosten_je_stunde(D, aussen)
            B.neu(
                f"offen_{f}", "hinweis", f"{D.name(f)} ist seit {dauer_text(dauer)} offen",
                f"Geöffnet seit {seit.astimezone(D.tz):%H:%M} Uhr" + (f", draußen {de(aussen)} °C." if aussen is not None else "."),
                kosten=(f"grob {euro(je_h * dauer / 3600)} bisher, jede weitere Stunde ≈ {euro(je_h)} – nur für die ausgetauschte Luft "
                        f"(gekippt, ≈ {de(LUFT_GEKIPPT, 0)} m³/h); das Auskühlen der Wände kommt dazu.") if je_h is not None
                else "ohne Außentemperatur nicht rechenbar.",
                kosten_kurz=kurz(je_h * dauer / 3600) if je_h is not None else "",
                warum="Beim Stoßlüften reichen im Winter 5–10 Minuten – danach kühlen Wände und Möbel aus, und das kostet viel mehr Heizenergie "
                "als die Luft selbst.",
                tipp="Schließen; zum Lüften lieber 3–4-mal am Tag kurz ganz öffnen statt lange kippen.",
                symbol="mdi:window-open-variant",
            )
    if lange and (t_gestern is None or t_gestern < 10):
        B.neu(
            "gestern_lange", "hinweis", "Gestern lange gelüftet",
            "Lange offen waren: " + aufzaehlung(lange) + (f" – bei Ø {de(t_gestern)} °C draußen." if t_gestern is not None else "."),
            kosten=(f"grob {euro(kosten_je_stunde(D, t_gestern) * lange_s / 3600)} – nur für die ausgetauschte Luft (gekippt, "
                    f"≈ {de(LUFT_GEKIPPT, 0)} m³/h); das Auskühlen der Wände kommt dazu.") if t_gestern is not None
            else "ohne Außentemperatur nicht rechenbar.",
            kosten_kurz=kurz(kosten_je_stunde(D, t_gestern) * lange_s / 3600) if t_gestern is not None else "",
            warum="Gekippte Fenster tauschen die Luft kaum aus, kühlen aber die Laibung aus (Schimmelgefahr) und lassen die Heizung "
            "dagegen anheizen.",
            tipp="Stoßlüften statt Kippen; Thermostat beim Lüften kurz runter (die FRITZ!-Thermostate erkennen offene Fenster oft selbst).",
            symbol="mdi:window-shutter-open",
        )
    for f in fenster:
        if not D.verfuegbar(f):
            seit = D.seit(f)
            if seit is None or (D.jetzt - seit).total_seconds() >= 3600:
                B.neu(
                    f"nicht_erreichbar_{f}", "hinweis", f"{D.name(f)} nicht erreichbar",
                    "Der Fensterkontakt meldet sich nicht" + (f" (seit {seit.astimezone(D.tz):%d.%m. %H:%M})." if seit else "."),
                    kosten=f"{KEINE} – nur eine neue Knopfzelle.",
                    warum="Ohne Kontakt sieht die Analyse nicht, ob dort gelüftet wird – und Heizregler pausieren nicht bei offenem Fenster.",
                    tipp="Batterie (meist CR1632/CR2032) wechseln oder Kontakt neu mit Zigbee verbinden.",
                    symbol="mdi:wifi-off",
                )
    B.zusammenfassung = (f"offen: {aufzaehlung([D.name(f) for f in offen_jetzt])}" if offen_jetzt else "alle Fenster zu") + \
        f" · gestern {de(gesamt_gestern / 3600, 1)} h offen"
    return B
