// Prüft die Hilfsfunktionen der Karte ohne Browser: node tests/karte_test.js
"use strict";

const assert = require("node:assert/strict");
const path = require("node:path");

globalThis.HTMLElement = class {
  attachShadow() {
    this.shadowRoot = { innerHTML: "", activeElement: null, querySelectorAll: () => [] };
    return this.shadowRoot;
  }
};
globalThis.customElements = { get: () => undefined, define: () => {}, whenDefined: () => new Promise(() => {}) };
globalThis.window = globalThis;
globalThis.document = { createElement: () => ({}) };

require(path.join(__dirname, "..", "custom_components", "pebs_hausanalyse", "frontend", "hausanalyse-karte.js"));
const {
  ordnen, miniMarkdown, esc, verlaufGruppen, zeitraumText, antwortText, zahlDe, stufe, messtempHilfe, ausblendenFrage, HausanalyseKarte,
} = globalThis.hausanalyseKarte;

const bereiche = [
  { key: "waermepumpe", status: "hinweis" },
  { key: "heizung", status: "warnung" },
  { key: "strom", status: "ok" },
  { key: "messung", status: "ok" },
  { key: "licht", status: "hinweis" },
];
assert.deepEqual(ordnen(bereiche).map((b) => b.key), ["heizung", "waermepumpe", "licht", "strom"]);
assert.deepEqual(ordnen(bereiche, ["strom", "licht"]).map((b) => b.key), ["licht", "strom"]);
assert.deepEqual(ordnen(bereiche, null, true).map((b) => b.key), ["heizung", "waermepumpe", "licht"]);
assert.equal(esc('<b a="1">'), "&lt;b a=&quot;1&quot;&gt;");
const md = miniMarkdown("**Fett** und <x>\n1. eins\n2. zwei\n- a\n\nText");
assert.ok(md.includes("<b>Fett</b> und &lt;x&gt;"));
assert.ok(md.includes("<ol><li>eins</li><li>zwei</li></ol><ul><li>a</li></ul>"));
assert.ok(md.endsWith("<p>Text</p>"));

// Verlauf: nach Tagen gruppiert, neueste zuerst; Zeitraum lesbar
const jetzt = new Date(2026, 11, 4, 19, 30);
const eintraege = [
  { id: "a", seit: new Date(2026, 11, 4, 8, 4).toISOString(), bis: null, titel: "Heute" },
  { id: "b", seit: new Date(2026, 11, 3, 0, 4).toISOString(), bis: new Date(2026, 11, 3, 13, 4).toISOString(), ende: "weg", titel: "Gestern" },
  { id: "c", seit: new Date(2026, 11, 1, 10, 4).toISOString(), bis: new Date(2026, 11, 2, 0, 4).toISOString(), ende: "neu", titel: "Alt" },
];
const gruppen = verlaufGruppen(eintraege, jetzt);
assert.deepEqual(gruppen.map((g) => g.titel.slice(0, 7)), ["Heute", "Gestern", gruppen[2].titel.slice(0, 7)]);
assert.ok(/01\.12\./.test(gruppen[2].titel));
assert.deepEqual(verlaufGruppen(eintraege, jetzt, true).map((g) => g.eintraege[0].id), ["b", "c"]);
assert.equal(zeitraumText(eintraege[0]), "seit 04.12. 08:04 · besteht noch");
assert.equal(zeitraumText(eintraege[1]), "03.12. 00:04 – 13:04 · danach nicht mehr festgestellt");
assert.equal(zeitraumText(eintraege[2]), "01.12. 10:04 – 02.12. 00:04 · danach neuer Stand");
assert.equal(antwortText(null), "");
assert.ok(antwortText({ art: "gewollt", notiz: "Ventile <offen>", zeit: jetzt.toISOString() }).includes("So gewollt – „Ventile &lt;offen&gt;“ (04.12. 19:30)"));
assert.ok(antwortText({ art: "geaendert", besteht: true }).includes("besteht aber weiterhin"));

// Karte zeichnen: Kosten-Zeile, Betrag in der Titelzeile, Antwort-Knöpfe, Antwort, Verlauf
(async () => {
  const befund = {
    id: "heizung.komfort_an_climate.h3", stufe: "ok", titel: "H3: Komfort „AN“", text: "Text", kosten: "keine, solange …",
    kosten_kurz: "≈ 8 €/Jahr", warum: "Warum", tipp: "Tipp", symbol: "mdi:valve-open",
    antwort: { art: "gewollt", notiz: "Ventile offen", zeit: jetzt.toISOString() },
  };
  const aufrufe = [];
  const hass = {
    states: {
      "sensor.hausanalyse_status": { state: "hinweis", last_updated: "1", attributes: {
        zusammenfassung: "z", bereiche: [{ key: "heizung", name: "Räume & Heizkörper", status: "info", entity_id: "sensor.hausanalyse_heizung" }] } },
      "sensor.hausanalyse_heizung": { state: "info", last_updated: "1", attributes: { kennzahlen: [], befunde: [befund] } },
    },
    callWS: async (nachricht) => {
      aufrufe.push(nachricht);
      return { response: { eintraege: [{ ...befund, id: "x@1", bereich: "heizung", seit: new Date().toISOString(), bis: null }], gespeichert: 1 } };
    },
    callService: async () => {},
  };
  const karte = new HausanalyseKarte();
  karte.setConfig({});
  karte._offen.set("b|heizung", true);
  karte.hass = hass;
  let html = karte.shadowRoot.innerHTML;
  assert.ok(html.includes('<span class="lbl">Kosten: </span>keine, solange …'));
  assert.ok(html.includes('<span class="euro">≈ 8 €/Jahr</span>') && html.includes('<span class="marke">gewollt</span>'));
  assert.ok(html.includes('data-wert="gewollt"') && html.includes('data-wert="zuruecksetzen"'));
  assert.ok(html.includes(">Ventile offen</textarea>"));
  assert.ok(html.includes('data-k="verlauf"') && !html.includes('class="tag"'));
  // zugeklappte Erklärungen: oben „Wichtig zu wissen“ und „So funktioniert's“, ohne data-k (eigener Merker)
  assert.ok(html.includes('data-hilfe="allgemein"') && html.includes('data-hilfe="befunde"') && !html.includes('data-hilfe="allgemein" open'));
  karte._hilfeOffen.add("allgemein");
  karte._zeichnen();
  assert.ok(karte.shadowRoot.innerHTML.includes('data-hilfe="allgemein" open'));
  karte._hilfeOffen.delete("allgemein");
  karte._zeichnen();
  html = karte.shadowRoot.innerHTML;
  await karte._verlaufLaden(14);
  assert.equal(aufrufe[0].type, "call_service");
  assert.equal(aufrufe[0].service, "verlauf");
  assert.equal(aufrufe[0].return_response, true);
  html = karte.shadowRoot.innerHTML;
  assert.ok(html.includes('<div class="tag">Heute</div>') && html.includes("Bereich: Räume &amp; Heizkörper"));
  assert.ok(html.includes("1 Befunde in den letzten 14 Tagen"));
  // beim Tippen in ein Notizfeld wird nicht neu gezeichnet
  karte.shadowRoot.activeElement = { tagName: "TEXTAREA" };
  karte.shadowRoot.innerHTML = "UNVERÄNDERT";
  karte.hass = { ...hass, states: { ...hass.states, "sensor.hausanalyse_status": { ...hass.states["sensor.hausanalyse_status"], last_updated: "2" } } };
  assert.equal(karte.shadowRoot.innerHTML, "UNVERÄNDERT");
  assert.equal(karte._spaeter, true);

  // Gerätedaten: Formular je Gerät, Foto vom Typenschild über die Bild-Entität, Hochladen
  const gesendet = [];
  const dienste = [];
  const hass2 = {
    states: {
      "sensor.hausanalyse_status": { state: "hinweis", last_updated: "3", attributes: {
        zusammenfassung: "z", bereiche: [{ key: "geraete", name: "Haushaltsgeräte", status: "hinweis", entity_id: "sensor.hausanalyse_geraete" }] } },
      "sensor.hausanalyse_geraete": { state: "hinweis", last_updated: "3", attributes: { kennzahlen: [
        { key: "kuehlschrank", name: "Kühlschrank je Tag", text: "1,95 kWh" },
        { key: "weitere_sensor.nas", name: "NAS", text: "0,43 kWh/Tag", vergleich: "≈ 59 € im Jahr" },
      ], befunde: [], extra: { geraete_daten: [
        { key: "kuehlschrank", name: "Kühlschrank", bild: "image.hausanalyse_typenschild_kuehlschrank", einheit: "kWh/Jahr",
          einheit_hilfe: "vom Label", hersteller_modell: "Bosch <KGV36>", etikett_kwh: 300.5, baujahr: 2008, foto: "2026-12-04T20:00:00+01:00",
          ausblendbar: false },
        { key: "sensor.nas", name: "NAS", bild: "image.hausanalyse_typenschild_nas", einheit: "kWh/Jahr", einheit_hilfe: "", ausblendbar: true },
      ], geraete_ausgeblendet: [
        { key: "sensor.smart_plug_2302_energy", name: "smart plug <2302> energy", seit: "2026-12-04T23:50:00+01:00" },
      ] } } },
      "image.hausanalyse_typenschild_kuehlschrank": { state: "2026-12-04T19:00:00+00:00", attributes: {
        entity_picture: "/api/image_proxy/image.hausanalyse_typenschild_kuehlschrank?token=abc" } },
    },
    callWS: async () => ({ response: {} }),
    callService: async (domain, dienst, daten) => { dienste.push({ domain, dienst, daten }); },
    fetchWithAuth: async (url, init) => {
      gesendet.push({ url, init });
      return { ok: true, json: async () => ({ geraet: "kuehlschrank" }) };
    },
  };
  const karte2 = new HausanalyseKarte();
  karte2.setConfig({});
  karte2._offen.set("b|geraete", true);
  karte2._offen.set("geraete_daten", true);
  karte2._offen.set("g|kuehlschrank", true);
  karte2.hass = hass2;
  html = karte2.shadowRoot.innerHTML;
  assert.ok(html.includes("Gerätedaten und Typenschilder (1 von 2 eingetragen)"));
  assert.ok(html.includes("Bosch &lt;KGV36&gt; · Etikett 300,5 kWh/Jahr · Foto ✓"));
  assert.ok(html.includes('value="Bosch &lt;KGV36&gt;"') && html.includes('value="300,5"') && html.includes('value="2008"'));
  assert.ok(html.includes('src="/api/image_proxy/image.hausanalyse_typenschild_kuehlschrank?token=abc&amp;v=2026-12-04T20%3A00%3A00%2B01%3A00"'));
  assert.ok(html.includes('capture="environment" data-typenschild="kuehlschrank"') && html.includes('data-typenschild="sensor.nas"'));
  assert.ok(html.includes('data-aktion="geraet_speichern" data-geraet="sensor.nas"') && html.includes("noch nichts eingetragen"));
  // Ausblenden: nur weitere Geräte – in den Gerätedaten und als kleiner Knopf in ihrer Kachel; darunter die ausgeblendeten
  assert.ok(html.includes('<button class="leise" data-aktion="geraet_ausblenden" data-geraet="sensor.nas" data-name="NAS">'));
  assert.ok(!html.includes('data-aktion="geraet_ausblenden" data-geraet="kuehlschrank"'));
  assert.ok(html.includes('<div class="kz mit-aus"><button class="kz-aus" data-aktion="geraet_ausblenden" data-geraet="sensor.nas" data-name="NAS"'));
  assert.ok(html.includes('<div class="kz"><div class="n">Kühlschrank je Tag</div>'));
  assert.ok(html.includes('<span class="t">Ausgeblendete Geräte</span><span class="euro">1</span>'));
  assert.ok(html.includes("smart plug &lt;2302&gt; energy<span class=\"wann\">sensor.smart_plug_2302_energy · seit 04.12.</span>"));
  assert.ok(html.includes('data-aktion="geraet_einblenden" data-geraet="sensor.smart_plug_2302_energy"'));
  assert.ok(ausblendenFrage("NAS").startsWith("„NAS“ für immer ausblenden?"));
  // erst nach der Rückfrage wird ausgeblendet; einblenden geht ohne
  const fragen = [];
  globalThis.confirm = (text) => { fragen.push(text); return false; };
  assert.equal(await karte2._geraetAusblenden("sensor.nas", "NAS"), false);
  assert.equal(dienste.length, 0);
  globalThis.confirm = (text) => { fragen.push(text); return true; };
  assert.equal(await karte2._geraetAusblenden("sensor.nas", "NAS"), true);
  assert.equal(await karte2._geraetAusblenden("sensor.smart_plug_2302_energy", "", true), true);
  assert.equal(fragen.length, 2);
  assert.deepEqual(dienste, [
    { domain: "pebs_hausanalyse", dienst: "geraet_ausblenden", daten: { geraet: "sensor.nas" } },
    { domain: "pebs_hausanalyse", dienst: "geraet_ausblenden", daten: { geraet: "sensor.smart_plug_2302_energy", einblenden: true } },
  ]);
  delete globalThis.confirm;
  // ist sonst nichts übrig, bleibt die Liste zum Einblenden trotzdem erreichbar
  const karteLeer = new HausanalyseKarte();
  karteLeer.setConfig({});
  karteLeer._offen.set("b|geraete", true);
  karteLeer.hass = { ...hass2, states: { ...hass2.states, "sensor.hausanalyse_geraete": { state: "inaktiv", last_updated: "4", attributes: {
    aktiv: false, zusammenfassung: "Keine Geräte mit Messsteckdose eingerichtet.", extra: { geraete_ausgeblendet: [
      { key: "sensor.nas", name: "NAS" }] } } } } };
  html = karteLeer.shadowRoot.innerHTML;
  assert.ok(html.includes("Keine Geräte mit Messsteckdose eingerichtet.") && html.includes('data-aktion="geraet_einblenden" data-geraet="sensor.nas"'));
  assert.ok(html.includes('<span class="wann">sensor.nas</span>'));
  // Entwurf bleibt beim Neuzeichnen erhalten
  karte2._entwuerfe.set("g|sensor.nas|hersteller_modell", "Synology DS920+");
  karte2._zeichnen();
  assert.ok(karte2.shadowRoot.innerHTML.includes('value="Synology DS920+"'));
  // Tippen in ein Textfeld hält das Neuzeichnen an, ein Dateifeld nicht
  karte2.shadowRoot.activeElement = { tagName: "INPUT", type: "text" };
  assert.equal(karte2._tippt(), true);
  karte2.shadowRoot.activeElement = { tagName: "INPUT", type: "file" };
  assert.equal(karte2._tippt(), false);
  karte2.shadowRoot.activeElement = null;
  // Hochladen: ohne createImageBitmap geht das Foto unverändert an die Integration
  const datei = { type: "image/jpeg", name: "foto.jpg" };
  await karte2._typenschildHochladen("sensor.nas", datei);
  assert.equal(gesendet[0].url, "/api/pebs_hausanalyse/typenschild/sensor.nas");
  assert.equal(gesendet[0].init.method, "POST");
  assert.equal(gesendet[0].init.body, datei);
  assert.equal(gesendet[0].init.headers["Content-Type"], "image/jpeg");
  assert.ok(karte2.shadowRoot.innerHTML.includes("Foto vom Typenschild gespeichert."));
  clearTimeout(karte2._meldungUhr);

  // Mess-Solltemperatur als Kachel: Wert, „?“ daneben klappt die Erklärung auf, − / + mit Pause vor dem Senden
  assert.equal(zahlDe(23, 1, 1), "23,0");
  assert.equal(zahlDe(23.5), "23,5");
  assert.equal(zahlDe(23), "23");
  const grenzen = { min: 20, max: 28, step: 0.5, unit_of_measurement: "°C" };
  assert.equal(stufe(23, 1, grenzen), 23.5);
  assert.equal(stufe(28, 1, grenzen), 28);
  assert.equal(stufe(20, -1, grenzen), 20);
  assert.equal(stufe(23.2, -1, { step: 0.5 }), 22.5);
  assert.ok(messtempHilfe(grenzen).includes("Einstellbar von 20 bis 28 °C, Standard 24 °C."));
  const mtGesendet = [];
  const mtZustand = (state, last_updated) => ({
    state, last_updated, attributes: { ...grenzen, icon: "mdi:thermometer-check", friendly_name: "Hausanalyse Live Mess-Solltemperatur" },
  });
  const hass3 = {
    states: {
      "sensor.hausanalyse_status": { state: "ok", last_updated: "1", attributes: { bereiche: [] } },
      "number.hausanalyse_messtemperatur": mtZustand("23.0", "1"),
    },
    callWS: async () => ({ response: {} }),
    callService: async (domain, dienst, daten) => mtGesendet.push({ domain, dienst, daten }),
  };
  const karte3 = new HausanalyseKarte();
  karte3.setConfig({ nur_messtemperatur: true, titel: "Messtemperatur" });
  assert.deepEqual(karte3.getGridOptions(), { columns: 6, rows: "auto", min_columns: 4 });
  assert.equal(karte3.getCardSize(), 2);
  karte3.hass = hass3;
  html = karte3.shadowRoot.innerHTML;
  assert.ok(html.includes('<div class="mt-name" data-aktion="mt_info">Messtemperatur</div>'));
  assert.ok(html.includes('<div class="mt-wert"><span>23,0 °C</span><button class="frage" data-aktion="mt_hilfe" aria-expanded="false"'));
  assert.ok(html.includes('<span class="mt-zahl">23 °C</span>') && !html.includes('class="mt-hilfe"'));
  assert.ok(!html.includes("Heizkörper-Messung") && !html.includes(" disabled>"));
  // „?“ klappt die Erklärung auf und wieder zu
  karte3._offen.set("mt_hilfe", true);
  karte3._zeichnen();
  html = karte3.shadowRoot.innerHTML;
  assert.ok(html.includes('aria-expanded="true"') && html.includes('<div class="mt-hilfe"><p>Auf diesen Wert stellt die Hausanalyse'));
  assert.ok(html.includes('icon="mdi:help-circle"') && html.includes("Einstellbar von 20 bis 28 °C"));
  karte3._offen.set("mt_hilfe", false);
  karte3._zeichnen();
  assert.ok(!karte3.shadowRoot.innerHTML.includes('class="mt-hilfe"'));
  // zweimal + : sofort 24 °C in der Steuerung, gesendet wird einmal nach der Pause
  karte3._mtStufe(1);
  karte3._mtStufe(1);
  html = karte3.shadowRoot.innerHTML;
  assert.ok(html.includes('<span class="mt-zahl">24 °C</span>') && html.includes("<span>23,0 °C</span>"));
  assert.equal(mtGesendet.length, 0);
  await new Promise((r) => setTimeout(r, 800));
  assert.deepEqual(mtGesendet, [{ domain: "number", dienst: "set_value", daten: { entity_id: "number.hausanalyse_messtemperatur", value: 24 } }]);
  // Home Assistant meldet den neuen Wert – der gewählte wird verworfen
  karte3.hass = { ...hass3, states: { ...hass3.states, "number.hausanalyse_messtemperatur": mtZustand("24.0", "2") } };
  html = karte3.shadowRoot.innerHTML;
  assert.ok(html.includes("<span>24,0 °C</span>") && html.includes('<span class="mt-zahl">24 °C</span>'));
  assert.equal(karte3._mt, null);
  assert.equal(karte3._mtFrist, null);
  // als Kachel zählt nur die eigene Entität – eine neue Analyse zeichnet sie nicht neu
  karte3.shadowRoot.innerHTML = "UNVERÄNDERT";
  karte3.hass = { ...karte3._hass, states: { ...karte3._hass.states, "sensor.hausanalyse_status": { state: "hinweis", last_updated: "9", attributes: {} } } };
  assert.equal(karte3.shadowRoot.innerHTML, "UNVERÄNDERT");
  // an der Grenze ist der Knopf gesperrt, ohne Wert beide
  karte3.hass = { ...hass3, states: { ...hass3.states, "number.hausanalyse_messtemperatur": mtZustand("28.0", "3") } };
  html = karte3.shadowRoot.innerHTML;
  assert.ok(html.includes('data-wert="1" title="Höher" disabled') && !html.includes('data-wert="-1" title="Niedriger" disabled'));
  karte3._mtStufe(1);
  assert.equal(karte3._mt, null);
  karte3.hass = { ...hass3, states: { ...hass3.states, "number.hausanalyse_messtemperatur": mtZustand("unavailable", "4") } };
  html = karte3.shadowRoot.innerHTML;
  assert.ok(html.includes("<span>nicht verfügbar</span>") && html.includes('<span class="mt-zahl">–</span>'));
  assert.equal((html.match(/ disabled>/g) || []).length, 2);
  // ohne Entität ein Hinweis statt eines Fehlers
  karte3.hass = { ...hass3, states: { "sensor.hausanalyse_status": hass3.states["sensor.hausanalyse_status"] } };
  assert.ok(karte3.shadowRoot.innerHTML.includes("Messtemperatur: nicht gefunden"));
  // Wärmepumpe: Effizienz je Stufe Vorlauf als Tabelle (relativ, ohne absolute Arbeitszahl)
  const karte4 = new HausanalyseKarte();
  karte4.setConfig({});
  karte4._offen.set("b|waermepumpe", true);
  karte4.hass = {
    states: {
      "sensor.hausanalyse_status": { state: "info", last_updated: "1", attributes: {
        zusammenfassung: "z", bereiche: [{ key: "waermepumpe", name: "Wärmepumpe", status: "info", entity_id: "sensor.hausanalyse_waermepumpe" }] } },
      "sensor.hausanalyse_waermepumpe": { state: "info", last_updated: "1", attributes: { kennzahlen: [], befunde: [], extra: { cop_vorlauf: {
        prozent_je_k: 2.02, stunden: 112, strom: "zaehler", traeger: "Propylenglykol 30 %",
        stufen: [{ von: 40, bis: 45, stunden: 38.7, cop: 5.64, relativ: 1.196 }, { von: 45, bis: 50, stunden: 50, cop: 4.72, relativ: 1 }] } } } },
    },
    callWS: async () => ({}), callService: async () => {},
  };
  html = karte4.shadowRoot.innerHTML;
  assert.ok(html.includes("<td>40–45 °C</td><td>38,7 h</td><td>120 %</td>") && html.includes("<td>45–50 °C</td><td>50,0 h</td><td>100 %</td>"));
  assert.ok(html.includes("Je Kelvin weniger Vorlauf ≈ 2,0 % mehr Effizienz") && html.includes("Propylenglykol 30 %") && !html.includes("5,6"));
  // die große Karte bleibt wie sie war
  assert.deepEqual(new HausanalyseKarte().getGridOptions(), {});
  console.log("Karte: alle Prüfungen bestanden");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
