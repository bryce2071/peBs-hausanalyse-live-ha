# Rückfragen an Claude – Ergänzung der geplanten Claude-Aufgabe

Rückfragen aus „peBs Hausanalyse Live“ (zu einem Befund, einem Bereich, zur Heizkörper-Messung oder allgemein)
beantwortet die geplante Claude-Aufgabe des **peBs Assistenten** – dieselbe, die dort die Dokumente auswertet und auch
die Rückfragen aus „peBs Versicherungen & Verträge“ beantwortet (Vorlage: `docs/auswertung-vorlage.md` im Repository
peBs-Assistent, dort Schritt 6). Eine eigene Aufgabe oder ein eigener Token ist nicht nötig:

- **Sofort:** Die Integration bittet den Assistenten über `pebs_assistent.claude_starten`, die Aufgabe zu starten. Er
  startet nach einer kurzen Sammelpause, bei einem laufenden Lauf direkt danach, und fragt vorher mit
  `offene_auftraege` (`nur_anzahl`) nach, ob noch etwas offen ist; im Text des Starts steht dann
  „hausanalyse-auftraege ids=…“. Der API-Token bleibt im Assistenten. Ohne Token kommen Rückfragen beim nächsten
  geplanten Lauf dran.
- **Mit dem nächsten Lauf / zu einem Zeitpunkt:** Die Uhrzeiten der geplanten Läufe kommen aus den Einstellungen des
  Assistenten.

Damit die Aufgabe die Rückfragen kennt, gehören die folgenden Teile in ihre Anweisung – in **beide** Aufgaben, falls es
eine planmäßige und eine Sofort-Aufgabe (mit API-Auslöser) gibt. `<Name>` anpassen. In der Vorlage des Assistenten sind
sie schon enthalten.

---

**Einleitung, erlaubte Dienste** – ergänzen:

> … und zu Befunden und Bereichen in „peBs Hausanalyse Live“.
> … außerdem `pebs_hausanalyse.offene_auftraege`, `pebs_hausanalyse.daten_lesen`, `pebs_hausanalyse.verlauf` und
> `pebs_hausanalyse.auftrag_speichern` … Für Rückfragen zur Hausanalyse darfst du außerdem mit `ha_search`,
> `ha_get_state` und `ha_get_history` nachsehen (nur lesen).

**Schritt 0** – die Startzeile „hausanalyse-auftraege ids=h…“ (aus „peBs Hausanalyse Live“) nennen; erledigt wird, was
Schritt 1, 4, 5 und 6 als offen melden.

**Schritt 1** – nach den Rückfragen aus Versicherungen zusätzlich (ohne Nebenwirkungen, nur die Zahl):

`ha_call_service(domain="pebs_hausanalyse", service="offene_auftraege", return_response=true, data={"nur_anzahl": true})`

→ anzahl_offen = hausanalyse_offen (gibt es den Dienst nicht oder kommt ein Fehler: 0). Aufhören bzw. nur den Lauf
melden erst, wenn auch hausanalyse_offen 0 ist.

**Neuer Schritt 6** (vor „Lauf melden“, das wird Schritt 7; „Abschluss“ wird Schritt 8; bei „Lauf melden“ zählt anzahl
die Rückfragen aller Integrationen):

## 6. Rückfragen zur Hausanalyse (nur wenn hausanalyse_offen größer als 0 ist)

<Name> kann in „peBs Hausanalyse Live“ zu einem Befund, zu einem Bereich (z. B. Wärmepumpe, Strom & Verbrauch,
Heizkörper-Messung) oder allgemein eine Frage oder einen Auftrag an dich schreiben (z. B. „Warum sieht der Netzzähler
weniger, als die Wallbox lädt?“, „Warum war der Verbrauch gestern so hoch?“, „Such den Verbrauch laut Energielabel für
unseren Kühlschrank heraus“). Fällige Rückfragen holen:

`ha_call_service(domain="pebs_hausanalyse", service="offene_auftraege", return_response=true, data={"max": 3})`

Die Antwort enthält heute, jetzt, anzahl_offen, hinweis, stand (letzte Analyse, Gesamtstatus, Zusammenfassung),
bereiche (key, name, status), befunde (Kennung, Bereich, Stufe, Titel aller angezeigten Befunde), geraete (key, name,
angaben vom Typenschild), einstellungen (je Feld der Integration: name, abschnitt, art, wert, einheit, erlaubter
bereich bzw. optionen und domains; bei Entitäten je entitaet name, zustand jetzt, device_class, state_class), daten
(alle Entitäten, deren Werte daten_lesen liefert: entitaet, name, felder, art zaehler | messwert | zustand, einheit
und je Auflösung 5min, stunde, tag, verlauf der vorhandene Zeitraum) und auftraege[] mit auftrag (Kennung h…), frage,
erstellt, bezug (art: befund | bereich | allgemein, id, titel), befund (id, bereich, stufe, titel, text, kosten,
warum, tipp, quelle, werte, antwort = die bisherige Antwort von <Name>; angezeigt = false, wenn er gerade ausgeblendet
ist),
bereich (zusammenfassung, kennzahlen, befunde, extra wie Räume oder Effizienz je Vorlauf), befund_verlauf bzw.
bereich_verlauf (seit/bis aus dem Verlauf der Befunde), messung (bei der Heizkörper-Messung: Phase, Plan, Messpunkte,
Ergebnisse), uebersicht (nur bei allgemein: alle Bereiche mit Kennzahlen und die wichtigsten Befunde), hinweis und
frueher (frühere Fragen und Antworten zum selben Befund bzw. Bereich).

Je Rückfrage:
- Die Frage kommt von <Name>: Beantworte sie bzw. erledige den Auftrag – nur lesend. Nichts schalten, keine Thermostate,
  Wärmepumpe, Wallbox oder Einstellungen direkt ändern, nichts kaufen oder bestellen; was so nicht geht, in der Antwort
  sagen – mit dem, was <Name> selbst tun kann (oder als Vorschlag, siehe unten).
- **Werte lesen** (Zähler, Messwerte und Zustände, die die Hausanalyse ohnehin holt):
  `ha_call_service(domain="pebs_hausanalyse", service="daten_lesen", return_response=true, data={"entitaet": "<aus daten>", "aufloesung": "stunde", "von": "2026-12-06", "bis": "2026-12-07"})`
  → art, summe (Zähler: Verbrauch im Zeitraum) bzw. mittel/min/max (Messwerte), zeilen[] mit zeit und verbrauch bzw.
  mittel, min, max – bei verlauf mit zustand (Thermostate auch temperature, current_temperature, hvac_action).
  aufloesung: 5min (letzte 8 Tage), stunde (36 Tage), tag (bis 400 Tage, sonst aus den Stundenwerten) oder verlauf;
  von/bis als Datum (bis einschließlich) oder Zeitpunkt; statt entitaet geht feld (z. B. „netz_bezug“). Höchstens 1000
  Zeilen (max) – für lange Zeiträume tag nehmen. Höchstens etwa 12 Abrufe je Rückfrage.
- **Verlauf der Befunde** (was wann festgestellt wurde, auch nicht mehr angezeigte):
  `ha_call_service(domain="pebs_hausanalyse", service="verlauf", return_response=true, data={"tage": 14, "bereich": "strom"})`
- **Andere Entitäten** (z. B. einen passenden Sensor für einen Vorschlag finden): mit `ha_search`, `ha_get_state` und
  `ha_get_history` nachsehen – nur lesen (ToolSearch mit
  `select:mcp__ha-mcp__ha_search,mcp__ha-mcp__ha_get_state,mcp__ha-mcp__ha_get_history`).
- **Allgemeines Wissen** (Richtwerte, Herstellerangaben, EU-Datenbank für Energielabel EPREL, Stromspiegel,
  Heizspiegel, Feldtests …) darfst du im Web nachschlagen – ohne persönliche Angaben in der Suche (keine Namen,
  Adressen, Entitäts-Kennungen). Sachlich bleiben; keine bestimmten Anbieter oder Handwerker empfehlen.
- Zahlen immer mit Zeitraum und Einheit nennen und sagen, worauf du dich stützt (z. B. „laut Netzzähler 1.–7.12.:
  12,5 kWh“); Kosten mit dem Strompreis aus einstellungen.

Speichern:

`ha_call_service(domain="pebs_hausanalyse", service="auftrag_speichern", return_response=true, data={"auftrag": "<h…>", "antwort": "…", "vorschlaege": [...], "quellen": [...]})`

- antwort: 2–8 Sätze in einfachem Deutsch, das Ergebnis zuerst, mit Zahlen, Zeiträumen und Kosten.
- vorschlaege (optional, höchstens 5) – <Name> übernimmt sie in der Karte mit einem Tipp, nur mit klarem Beleg:
  - Befund beantworten: `{"art": "befund", "befund": "<id aus befunde>", "antwort": "gewollt" | "geaendert" | "notiz", "notiz": "kurz mit Beleg"}`
  - Befund ausblenden: `{"art": "ausblenden", "befund": "<id>", "tage": 7, "notiz": "Grund"}`
  - Gerätedaten eintragen: `{"art": "geraet", "geraet": "<key aus geraete>", "felder": {"hersteller_modell": "…", "art": "…", "klasse": "…", "baujahr": 2015, "etikett_kwh": 150, "notiz": "…"}, "notiz": "Quelle"}`
  - Einstellung ändern: `{"art": "einstellung", "feld": "<Schlüssel aus einstellungen>", "wert": …, "notiz": "Grund"}`
    – wert wie in einstellungen (eine Entität, eine Liste von Entitäten, eine Zahl im erlaubten bereich, true/false oder
    eine der optionen); nur Entitäten, die es gibt und deren Domain in domains steht. Die Integration startet danach neu.
- quellen (optional, höchstens 10): `{"titel": "…", "url": "https://…"}` für Webseiten, `{"titel": "…", "entitaet": "sensor.…"}`
  für Werte aus Home Assistant.

Antwortet der Dienst mit `ok=false`, die Fehler beheben und einmal erneut senden. Danach erneut offene_auftraege holen,
bis anzahl_offen 0 ist – höchstens 10 Rückfragen je Lauf.
