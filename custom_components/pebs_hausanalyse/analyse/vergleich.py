"""Vergleichswerte ähnlicher Haushalte und Gebäude – jeweils mit Quelle.

Die Werte sind Richtwerte aus veröffentlichten Erhebungen. Sie dienen der Einordnung („liegt ihr im üblichen
Bereich?“), nicht als exakte Grenze.
"""

from __future__ import annotations

# Haushaltsstrom im Einfamilienhaus ohne elektrische Warmwasserbereitung (ohne Wärmepumpe, ohne E-Auto), kWh/Jahr.
# Quelle: co2online, Stromspiegel für Deutschland 2025 (Durchschnittswerte Einfamilienhaus).
STROMSPIEGEL_EFH = {1: 1800, 2: 2700, 3: 3500, 4: 3800, 5: 4500}
STROMSPIEGEL_QUELLE = "Stromspiegel für Deutschland 2025 (co2online), Einfamilienhaus, Wasser nicht elektrisch erwärmt"

# Heizspiegel für Deutschland 2025 (co2online), Abrechnungsjahr 2024: Einfamilienhaus mit Wärmepumpe,
# Strom für Heizung und Warmwasser je m² Wohnfläche und Jahr (Obergrenzen der Kategorien).
HEIZSPIEGEL_WP = (("niedrig", 20.0), ("mittel", 36.0), ("erhöht", 82.0))
HEIZSPIEGEL_QUELLE = "Heizspiegel für Deutschland 2025 (co2online), Einfamilienhaus mit Wärmepumpe"

# Fraunhofer ISE, Feldtest „WP-QS im Bestand“ (Abschluss 11/2025): mittlere Jahresarbeitszahlen.
JAZ_LUFT_MITTEL = 3.4
JAZ_LUFT_HEIZKOERPER = 3.1
JAZ_LUFT_FUSSBODEN = 3.7
JAZ_ERDE_MITTEL = 4.3
JAZ_LUFT_SPANNE = (2.6, 4.9)
JAZ_QUELLE = "Fraunhofer ISE, Feldtest Wärmepumpen im Bestand (2025): Luft/Wasser Ø 3,4, mit Heizkörpern Ø 3,1"

# Trinkwarmwasser: Rechenwert DIN V 4701-10 für Wohngebäude, 12,5 kWh Wärme je m² und Jahr.
WARMWASSER_KWH_M2 = 12.5
WARMWASSER_QUELLE = "DIN V 4701-10, Rechenwert Trinkwarmwasser 12,5 kWh/(m²·a)"

# Heizwärme je m² (Orientierung): Bestand 100–275, Neubau nach WSchVO 1995 54–100 kWh/(m²·a) (Baunetz Wissen).
HEIZWAERME_BESTAND = (100.0, 275.0)
HEIZWAERME_WSCHVO95 = (54.0, 100.0)
HEIZWAERME_QUELLE = "Baunetz Wissen, Energiekennzahlen: Bestand 100–275, Neubau nach WSchVO 1995 54–100 kWh/(m²·a)"

# Gradtagzahl G20/15 je Jahr, wenn keine 12 Monate Außentemperatur vorliegen (Oberrhein, langjährig grob).
GRADTAGE_STANDARD = 3200.0

# Je Grad Raumtemperatur weniger rund 6 % weniger Heizenergie (Faustwert, Umweltbundesamt).
PROZENT_JE_GRAD = 6
PROZENT_JE_GRAD_QUELLE = "Umweltbundesamt: jedes Grad weniger spart rund 6 % Heizenergie"
# Je Kelvin niedrigerer Vorlauftemperatur arbeitet eine Wärmepumpe rund 2–2,5 % effizienter (Faustwert).
COP_JE_KELVIN = 0.025

# Haushaltsgeräte, 4-Personen-Haushalt
WASCHGAENGE_JAHR = {1: 110, 2: 140, 3: 180, 4: 211, 5: 240}  # stromauskunft.de: 2 Pers. 140, 4 Pers. 211 je Jahr
WASCH_QUELLE = "stromauskunft.de: 4-Personen-Haushalt ≈ 211 Waschgänge/Jahr; sparsame Maschine ≈ 0,5 kWh je Wäsche"
SPUELGAENGE_JAHR = 280  # Rechengrundlage des (alten) EU-Energielabels
SPUEL_QUELLE = "EU-Energielabel (Rechengrundlage 280 Spülgänge/Jahr ≈ 5–6 je Woche)"
TROCKNER_JAHR = 160  # Rechengrundlage EU-Energielabel Wäschetrockner
TROCKNER_QUELLE = "EU-Energielabel (Rechengrundlage 160 Trocknungen/Jahr ≈ 3 je Woche)"
KWH_JE_WAESCHE = (0.5, 1.2)
KWH_JE_SPUELGANG = (0.6, 1.3)
KWH_JE_TROCKNUNG_WP = (1.2, 2.4)
KWH_JE_TROCKNUNG_KONDENS = 4.0

# Kühlgeräte (kWh/Jahr): effiziente Kühl-Gefrier-Kombi ≈ 150, Altgerät (2002) bis 330.
KUEHL_EFFIZIENT = 150.0
KUEHL_ALT = 330.0
KUEHL_QUELLE = "co2online/Öko-Institut: effiziente Kühl-Gefrier-Kombi ≈ 150 kWh/Jahr, Altgerät von 2002 bis 330 kWh/Jahr"

# E-Auto: Testverbrauch MG ZS EV Long Range 17,7 kWh/100 km (electrive, 2022); im Winter 20–30 % mehr.
AUTO_VERBRAUCH_STANDARD = 17.7
AUTO_QUELLE = "electrive-Test MG ZS EV Long Range: 17,7 kWh/100 km (Sommer); Winter typ. +20–30 %"


def stromspiegel(personen: int) -> int:
    p = max(1, min(5, int(personen or 4)))
    return STROMSPIEGEL_EFH[p]


def heizspiegel_kategorie(kwh_je_m2: float) -> str:
    for name, grenze in HEIZSPIEGEL_WP:
        if kwh_je_m2 <= grenze:
            return name
    return "zu hoch"


def waschgaenge_jahr(personen: int) -> int:
    p = max(1, min(5, int(personen or 4)))
    return WASCHGAENGE_JAHR[p]
