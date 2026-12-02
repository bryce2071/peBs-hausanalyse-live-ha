# peBs Hausanalyse Live

Analysiert jede Stunde das ganze Haus – **Wärmepumpe, Heizkörper und Räume, PV, Akku, Wallbox, E-Auto, Haushaltsgeräte,
Kühlschrank, Licht und Fenster** – vergleicht mit den eigenen Vortagen (wetterbereinigt) und mit ähnlichen Haushalten
und zeigt live, ob alles in Ordnung ist, was sich verbessern lässt und **warum** etwas anders ist als sonst.
Dazu kommt eine **geführte Heizkörper-Messung** mit den vorhandenen Thermostaten (hydraulischer Abgleich nach
Raumverhalten und Heizkurven-Test).

*English: Hourly whole-house analysis for Home Assistant (heat pump, radiators and rooms, PV, battery, wallbox, EV,
appliances, fridge, lights, windows) with weather-normalised comparisons against your own history and against typical
households, findings with reasons and tips, and a guided radiator measurement using your smart thermostats. German UI.*

## Was sie prüft (Auswahl)

| Bereich | Beispiele |
| --- | --- |
| Wärmepumpe | Arbeitszahl gestern/7 Tage/Saison, schlechter als bei ähnlichem Wetter (mit Grund), Heizwärme je Gradtag und hochgerechnet je m², Takten, Abtauen, Sperrzeit, Vorlauf über Soll, Spreizung, Heizkurve aus den Daten, Warmwasser-Anteil, **Plausibilität**: Strom laut Steuerung gegen echten Zähler und gegen die Energiebilanz des Hauses, Zählersprünge, Störung |
| Räume & Heizkörper | Ist/Soll je Raum, Wohlfühlbereich (24 h), zu kalt/zu warm **mit Begründung** (Fenster offen, Soll gerade erhöht, Wärmepumpe macht Warmwasser, Heizkörper bleibt kalt, Ziel unrealistisch, Sonne, Regler-Boost, FRITZ!-Komfort „AN“), Batterie, offline, Räume ohne Fühler, Vorschlag zur Heizkurve |
| Heizkörper-Messung | Plan mit Umbau-Anleitung, feste Messtemperatur, Regler pausieren, Fortschritt (≥ 72 h, ≥ 48 h unter 8 °C), Urteil je Heizkörper (passt, zu warm, knapp, wird nicht warm, zu klein) mit Empfehlung, Heizkurven-Test, alles wird zurückgestellt |
| Strom & Verbrauch | Verbrauch heute/gestern gegen üblich, **Treiber des Mehrverbrauchs** (Wärmepumpe wegen Kälte, Auto geladen, Geräte …), Haushaltsstrom gegen Stromspiegel (aus Tagen ohne Autoladen), Grundlast nachts und ob sie steigt, Bilanz-Prüfung, **Netzzähler gegen Wallbox** (sieht der Hauszähler die ganze Ladeleistung?) |
| PV & Akku | Ist gegen Prognose, Wechselrichter untereinander, Fehlermeldungen, Eigenverbrauch, Autarkie, Akku-Zyklen, Akku-Wirkungsgrad, Akku nachts leer, Tipp an Sonnentagen |
| Wallbox & E-Auto | geladene Energie, Verbrauch je 100 km (winterbereinigt), Netzstrom fürs Auto obwohl PV übrig war, Ladegrenze 100 %, Akku-Gesundheit |
| Haushaltsgeräte | Läufe von Waschmaschine, Trockner, Spülmaschine je Woche und kWh je Lauf gegen ähnliche Haushalte, Laufzeiten ohne Sonnenstrom, **Kühlschrank** (gegen effiziente Geräte, plötzlich mehr, Dauerlauf), weitere Geräte mit plötzlichem Mehrverbrauch |
| Licht | Lampen, die sehr lange oder nachts brennen, mehr Licht als sonst, Licht bei Abwesenheit oder kräftiger Sonne |
| Fenster | lange offen bei Kälte, gestern lange gekippt, Kontakte nicht erreichbar |
| Messwerte | nicht verfügbare Sensoren, unbekannte Anwesenheit, Zähler mit Sprüngen |

Jeder Befund hat **Stufe** (Info, Verbesserung, Prüfen, Störung), **Was ist**, **Warum**, **Tipp** und – bei Vergleichen –
die **Quelle** des Vergleichswerts.

## Vergleichswerte

- Haushaltsstrom: Stromspiegel für Deutschland 2025 (co2online), Einfamilienhaus, Wasser nicht elektrisch erwärmt (4 Personen Ø 3.800 kWh)
- Wärmepumpen-Strom je m²: Heizspiegel für Deutschland 2025 (co2online), Einfamilienhaus mit Wärmepumpe (niedrig ≤ 20, mittel ≤ 36, erhöht ≤ 82 kWh/m²)
- Arbeitszahl: Fraunhofer ISE, Feldtest Wärmepumpen im Bestand (2025): Luft/Wasser Ø 3,4, mit Heizkörpern Ø 3,1
- Warmwasser: DIN V 4701-10, 12,5 kWh/(m²·a)
- Waschgänge (4 Personen ≈ 211/Jahr), Spülgänge (280/Jahr, EU-Label), Trocknungen (160/Jahr, EU-Label)
- Kühlgeräte: effiziente Kühl-Gefrier-Kombi ≈ 150 kWh/Jahr, Altgerät von 2002 bis 330 kWh/Jahr (co2online/Öko-Institut)
- Raumtemperatur: je Grad weniger rund 6 % Heizenergie (Umweltbundesamt)

## Voraussetzungen

- Home Assistant 2025.10 oder neuer mit Recorder (Langzeitstatistik).
- Zähler für Netz, PV, Akku (am besten in den Energie-Einstellungen eingetragen), Wärmepumpen-Werte (z. B. Stiebel Eltron ISG),
  Thermostate (z. B. FRITZ!DECT 301), Raumfühler, Messsteckdosen – je mehr, desto mehr Auswertungen. Was fehlt, wird ausgelassen.

## Installation

1. **Einstellungen → Marketplace → ⋮ → Benutzerdefinierte Repositories** und
   `https://github.com/bryce2071/peBs-hausanalyse-live-ha` als **Integration** hinzufügen.
2. „peBs Hausanalyse Live“ installieren und Home Assistant neu starten.
3. **Einstellungen → Geräte & Dienste → Integration hinzufügen → peBs Hausanalyse Live**: Wohnfläche, Personen, Baujahr.
   Zähler und Sensoren werden aus den Energie-Einstellungen und typischen Namen erkannt.
4. Unter **Konfigurieren** je Abschnitt prüfen/ergänzen (Wärmepumpe, Räume und Heizkörper, Strom/PV/Akku, Wallbox/E-Auto,
   Geräte und Licht, Heizkörper-Messung).
5. Karte auf ein Dashboard legen (wird automatisch geladen):

   ```yaml
   type: custom:hausanalyse-karte
   titel: Hausanalyse
   ```

   Optional: `bereiche: [waermepumpe, heizung]`, `nur_auffaellig: true`, `messung: false`, `nur_messung: true` – alles auch im visuellen Editor.

## Entitäten

| Entität | Inhalt |
| --- | --- |
| `sensor.hausanalyse_status` | Gesamtstatus (ok, info, hinweis, warnung, alarm), Zusammenfassung, Bereiche, wichtigste Befunde |
| `sensor.hausanalyse_befunde` | Anzahl Hinweise/Warnungen/Störungen, alle Befunde als Attribut |
| `sensor.hausanalyse_<bereich>` | je Bereich Status, Kennzahlen, Befunde (`waermepumpe`, `heizung`, `strom`, `pv`, `mobilitaet`, `geraete`, `licht`, `fenster`, `messwerte`) |
| `sensor.hausanalyse_kennzahl_*` | Kennzahlen mit Langzeitstatistik (Arbeitszahl, Heizwärme je Gradtag, Grundlast, Autarkie, Kühlschrank je Tag …) |
| `sensor.hausanalyse_heizkoerper_messung` | Phase der Messung, Anleitung, Fortschritt, Ergebnisse |
| `button.hausanalyse_*` | Jetzt analysieren, Messung starten / weiter / abbrechen |
| `number.hausanalyse_messtemperatur` | Temperatur, auf der die Thermostate während der Messung gehalten werden |

Dienste: `pebs_hausanalyse.analysieren`, `pebs_hausanalyse.messung` (starten, weiter, zurueck, abbrechen),
`pebs_hausanalyse.befund_ausblenden` (z. B. 7 Tage), `pebs_hausanalyse.ergebnis` (liefert alles als Antwort).

## So arbeitet die Integration

| Schritt | Wie |
| --- | --- |
| Daten | Jede Stunde (hh:04): Langzeitstatistik je Stunde (36 Tage), je Tag (400 Tage), je 5 Minuten (8 Tage) und der Verlauf von Verdichter, Lampen, Fenstern und Thermostaten. Alle 5 Minuten werden die aktuellen Zustände neu bewertet. |
| Zähler | Verbrauch je Stunde aus der Langzeitstatistik. Kurze Ausreißer (z. B. Steuerung meldet 0) und riesige Sprünge werden ausgelassen und gezählt. |
| Wetterbereinigung | Gradtage G20/15 aus der eigenen Außentemperatur; Heizwärme je Gradtag statt absoluter kWh. |
| Vergleich | Gestern gegen den Median der 14 Tage davor, 7 Tage gegen die Wochen davor, Arbeitszahl gegen Tage mit ähnlicher Außentemperatur, dazu die Vergleichswerte oben. |
| Geräte | Läufe aus 5-Minuten-Werten der Messsteckdosen (Pausen werden überbrückt, z. B. Trocknungsphase der Spülmaschine). |

## Heizkörper-Messung

1. **Vorbereitung** – Heizkörper entlüften, Voreinstellungen notieren, normal weiterleben.
2. **Runde 1** – die Thermostate bleiben, wo sie sind; alle werden Tag und Nacht auf die Messtemperatur (Standard 21 °C)
   gehalten, Raumregler wie Thermosmart werden pausiert.
3. **Umbau** – die Anleitung sagt, welches Thermostat an welchen Heizkörper ohne Thermostat kommt und welcher Raumfühler wohin.
4. **Runde 2** – diese Heizkörper werden gemessen.
5. **Umbau zurück** – optional wird die Heizkurve für den Test um 0,05 abgesenkt.
6. **Runde 3** – Heizkurven-Test.
7. **Ergebnis** – je Heizkörper ein Urteil mit Empfehlung und eine Empfehlung zur Heizkurve. Alles Verstellte ist wieder wie vorher.

Jede Runde dauert mindestens 72 Stunden, davon 48 Stunden unter 8 °C Außentemperatur (höchstens 7 Tage).

## Datenschutz

Alles läuft lokal in Home Assistant. Die Integration ruft keine Internetdienste auf.

## Lizenz

MIT
