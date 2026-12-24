# Hinweise für Claude

## Versionsnummern und Releases

- Jede Änderung an `custom_components/` bekommt eine neue Versionsnummer `x.y.z`: Fehlerbehebung → z, neue Funktion → y, große Umstellung → x.
- Die Nummer steht an diesen Stellen und muss überall gleich sein:
  - `custom_components/pebs_hausanalyse/manifest.json` („version“)
  - `custom_components/pebs_hausanalyse/const.py` (`VERSION`)
  - `custom_components/pebs_hausanalyse/frontend/hausanalyse-karte.js` (`VERSION`)
- Nach dem Push auf `main` legt die Action „Release“ (`.github/workflows/release.yml`) Tag und GitHub-Release mit dieser Nummer an (ohne „v“, z. B. `1.4.0`). Die Commit-Texte seit dem letzten Release werden zu den Release-Notes, die Home Assistant im Update-Dialog zeigt – deshalb als Betreff „x.y.z: Was ist neu“ und darunter kurz auf Deutsch, was sich ändert.
- Ohne neue Nummer gibt es kein Release, und der Marketplace in Home Assistant bietet kein Update an; die Action schlägt dann fehl. Tags und Releases nicht von Hand anlegen oder verschieben.
- In Home Assistant installieren: warten, bis GitHub das Release in der Liste zeigt (`gh api repos/bryce2071/peBs-hausanalyse-live-ha/releases --jq '.[0].tag_name'` ergibt `x.y.z`; das dauert manchmal einige Minuten, vorher sieht es der Marketplace nicht), dann im Marketplace `update_information` und `download` für dieses Repo, danach Home Assistant neu starten.

## Erklärungen in der Karte

- Jede neue oder geänderte Funktion auch in den zugeklappten Erklärungen der Karte beschreiben – „Wichtig zu wissen“
  (`_hilfeAllgemein`), „So funktioniert's“ (`_hilfeBefunde`), bei der Messung `_hilfeMessung` und bei den Rückfragen
  `_hilfeRueckfragen` –, damit man sie später nachlesen kann.
- Auf jeder beteiligten Seite: Nutzt eine Funktion eine andere Integration (z. B. „Als Aufgabe“ → peBs
  Familienaufgaben, Sofort-Start → peBs Assistent), auch dort in deren Karte erklären.

## Rückfragen an Claude

- Reine Logik ohne Home Assistant in `rueckfragen.py` (Zeitpunkte, Start-Entscheidung, Antworten und Vorschläge prüfen,
  Zusammenhang für die Aufgabe, Werte für `daten_lesen`); der Home-Assistant-Teil in `auftraege.py` (eigener Speicher
  `pebs_hausanalyse.<eintrag>.rueckfragen`, Dienste, Zeitplan, Sofort-Start über `pebs_assistent.claude_starten` und
  `claude_status`). Getestet in `tests/test_rueckfragen.py` mit den Attrappen aus `tests/ha_attrappe.py`.
- Beantwortet werden die Rückfragen von der geplanten Claude-Aufgabe des peBs Assistenten (Repo peBs-Assistent,
  Vorlage `docs/auswertung-vorlage.md`). Ändern sich die Dienste `offene_auftraege`, `daten_lesen`, `auftrag_speichern`
  oder ihre Felder: `docs/rueckfragen-vorlage.md`, die Vorlage im Assistenten und die Anweisung der eingerichteten
  Aufgaben (planmäßig und Sofort) mit anpassen. Die ganze Anweisung muss unter 20.000 Zeichen bleiben (der Editor auf
  claude.ai schneidet längere ab) – Ergänzungen knapp halten.
- Der Assistent fragt vor dem Start `offene_auftraege` mit `nur_anzahl` ab – diese Antwort (`anzahl_offen`) muss bleiben.
- Das Repo ist öffentlich: in Tests und Beispielen nur erfundene Werte.

## Position halten (gemeinsamer Baustein)

- `PebsPosition` steht vor den übrigen gemeinsamen Bausteinen und ist in allen peBs-Karten gleich (zuletzt aus peBs
  Kostenaufstellung 1.6.0) – Änderungen in allen Karten mitziehen. Eingebunden mit `PebsPosition.anbinden(this.shadowRoot)`
  direkt nach `attachShadow`: Was angetippt wurde, bleibt beim Neuzeichnen an seiner Stelle (verschwindet es, rückt das
  Nächste nach); ohne Tippen bleibt stehen, was oben im Bild ist. Eigenes Rollen, Mausrad, Tasten und eine Größenänderung
  des Bildes (Handy-Tastatur) beenden den Halt.
- Von selbst rollt die Karte nur über `PebsPosition.zeigen(el)`: nur so weit, dass der Anfang zu sehen ist
  (`{ ganz: true }`: das ganze Element, wenn es passt) – kein `scrollIntoView` mit `block: "start"`/`"center"`, nie von
  selbst ganz nach oben. `{ oben: true }` nur für Sprünge aus einer anderen Karte (Link mit Parameter).
- `PebsPosition` ab 1.19.1: fängt `wurzel.innerHTML = …` ab und hält die Höhe der Karte, bis die neue `ha-card` ihren
  Inhalt zeigt (Lit zeichnet erst im nächsten Microtask – vorher rollte die Seite beim Tippen ganz nach oben); beim
  Tippen gelten zuerst Elemente mit `data-…`/`id`, dann erst Klassen. Gleich in allen peBs-Karten (seit 24.12.2026).

## peBs-Verbund (ab 1.19.0)

- Zentrale im peBs Assistenten (ab 1.69.0, Beschreibung dort in `docs/verbund.md`). Keine eigenen Einträge, kein
  `verbund_suchen`. `verbund.py` (ohne HA): `wg_schluessel` = `PebsWeitergeben.schluessel` der Karte (Quelle `QUELLE`
  = `HERKUNFT` der Karte), `befund_schluessel` (id `befund:<Kennung>` in „Weitergeben“ – ändert sich die id in der
  Karte, hier mitziehen), `meldung`: „So gewollt“/„Geändert“ → erledigt, „Zurücksetzen“ danach → offen, Notiz nichts.
  `koordinator.async_beantworten` → `_verbund_melden` an `pebs_assistent.verbund_status` (die Zentrale hakt Aufgaben
  in peBs Familienaufgaben ab und legt Claude-Fragen ab). Karte: gemeinsamer Baustein `PebsVerbund` (gleich in allen
  peBs-Karten, nach „Weitergeben“), Zeile in `_befundWg` (Befund und Verlauf, gleiche id wie „Weitergeben“). Hilfe in
  `_hilfeAllgemein` und `_hilfeBefunde`. Test in `tests/test_ha.py` (Befund beantworten).
