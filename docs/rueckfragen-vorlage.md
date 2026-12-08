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

Die Anweisung muss unter **20.000 Zeichen** bleiben – der Editor auf claude.ai schneidet längere beim Einfügen ohne
Hinweis ab. Deshalb die kurze Schreibweise der Vorlage: Dienste als `domain.service {data}` (aufgerufen mit
`ha_call_service(…, return_response=true)`), Antwortfelder nur grob genannt.

**Einleitung, erlaubte Dienste** – ergänzen:

> … und zu Befunden und Bereichen in „peBs Hausanalyse Live“. …
> … pebs_hausanalyse: offene_auftraege, daten_lesen, verlauf, auftrag_speichern. … für die Hausanalyse außerdem lesend
> `ha_search`, `ha_get_state` und `ha_get_history`.

**Schritt 0** – die Startzeile „hausanalyse-auftraege ids=h…“ nennen; erledigt wird, was Schritt 1, 4, 5 und 6 als
offen melden.

**Schritt 1** – nach den Rückfragen aus Versicherungen zusätzlich (ohne Nebenwirkungen, nur die Zahl):
`pebs_hausanalyse.offene_auftraege {"nur_anzahl": true}` → anzahl_offen = hausanalyse_offen (gibt es den Dienst nicht
oder kommt ein Fehler: 0). Aufhören bzw. nur den Lauf melden erst, wenn auch hausanalyse_offen 0 ist.

**Schritt 4** – die gemeinsamen Regeln für alle Rückfragen (nur lesen, nichts schalten, Web ohne persönliche Angaben,
höchstens 10 Rückfragen je Integration und Lauf) gelten auch hier.

**Neuer Schritt 6** (vor „Lauf melden“, das wird Schritt 7; „Abschluss“ wird Schritt 8; bei „Lauf melden“ zählt anzahl
die Rückfragen aller Integrationen):

## 6. Rückfragen zur Hausanalyse (nur wenn hausanalyse_offen größer als 0 ist)

<Name> kann in „peBs Hausanalyse Live“ zu einem Befund, einem Bereich (z. B. Wärmepumpe, Strom & Verbrauch,
Heizkörper-Messung) oder allgemein fragen. `pebs_hausanalyse.offene_auftraege {"max": 3}` → befunde, geraete (key,
angaben vom Typenschild), einstellungen (je Feld: wert, art, erlaubter bereich bzw. optionen und domains), daten
(Entitäten für daten_lesen) und auftraege[] mit auftrag (Kennung h…), frage, bezug und allem dazu: befund (mit der
bisherigen Antwort; angezeigt = false, wenn ausgeblendet), bereich, messung, uebersicht, frueher.

- **Werte lesen:** `pebs_hausanalyse.daten_lesen {"entitaet": "<aus daten>", "aufloesung": "stunde", "von":
  "2026-12-06", "bis": "2026-12-07"}` → summe (Zähler) bzw. mittel/min/max (Messwerte) und zeilen[]; bei verlauf die
  Zustände (Thermostate mit temperature, current_temperature, hvac_action). aufloesung: 5min (8 Tage), stunde
  (36 Tage), tag (400 Tage) oder verlauf; von/bis als Datum (bis einschließlich) oder Zeitpunkt; statt entitaet geht
  feld (z. B. „netz_bezug“). Höchstens 1000 Zeilen – für lange Zeiträume tag. Höchstens etwa 12 Abrufe je Rückfrage.
- **Verlauf der Befunde** (auch nicht mehr angezeigte): `pebs_hausanalyse.verlauf {"tage": 14, "bereich": "strom"}`
- **Andere Entitäten** (z. B. ein passender Sensor für einen Vorschlag): ToolSearch mit
  `select:mcp__ha-mcp__ha_search,mcp__ha-mcp__ha_get_state,mcp__ha-mcp__ha_get_history`, nur lesen.
- Zahlen immer mit Zeitraum, Einheit und Quelle nennen (z. B. „laut Netzzähler 1.–7.12.: 12,5 kWh“); Kosten mit dem
  Strompreis aus einstellungen. Im Web z. B. Herstellerangaben oder die EU-Energielabel-Datenbank EPREL.

Speichern: `pebs_hausanalyse.auftrag_speichern {"auftrag": "<h…>", "antwort": "…", "vorschlaege": [...], "quellen":
[...]}`
- antwort: 2–8 Sätze mit Zahlen, Zeiträumen und Kosten.
- vorschlaege (optional, höchstens 5, nur mit klarem Beleg – <Name> übernimmt sie in der Karte):
  - `{"art": "befund", "befund": "<id>", "antwort": "gewollt" | "geaendert" | "notiz", "notiz": "kurz mit Beleg"}`
  - `{"art": "ausblenden", "befund": "<id>", "tage": 7, "notiz": "Grund"}`
  - `{"art": "geraet", "geraet": "<key>", "felder": {"hersteller_modell": "…", "art": "…", "klasse": "…", "baujahr":
    2015, "etikett_kwh": 150, "notiz": "…"}, "notiz": "Quelle"}`
  - `{"art": "einstellung", "feld": "<Schlüssel aus einstellungen>", "wert": …, "notiz": "Grund"}` – wert wie in
    einstellungen (Entität, Liste von Entitäten, Zahl im erlaubten bereich, true/false oder eine der optionen); nur
    Entitäten, die es gibt und deren Domain in domains steht. Die Integration startet danach neu.
- quellen (optional, höchstens 10): `{"titel": "…", "url": "https://…"}` oder `{"titel": "…", "entitaet": "sensor.…"}`.
