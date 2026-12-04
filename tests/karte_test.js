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
const { ordnen, miniMarkdown, esc, verlaufGruppen, zeitraumText, antwortText, HausanalyseKarte } = globalThis.hausanalyseKarte;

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
      return { response: { eintraege: [{ ...befund, id: "x@1", bereich: "heizung", seit: jetzt.toISOString(), bis: null }], gespeichert: 1 } };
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
  const hass2 = {
    states: {
      "sensor.hausanalyse_status": { state: "hinweis", last_updated: "3", attributes: {
        zusammenfassung: "z", bereiche: [{ key: "geraete", name: "Haushaltsgeräte", status: "hinweis", entity_id: "sensor.hausanalyse_geraete" }] } },
      "sensor.hausanalyse_geraete": { state: "hinweis", last_updated: "3", attributes: { kennzahlen: [], befunde: [], extra: { geraete_daten: [
        { key: "kuehlschrank", name: "Kühlschrank", bild: "image.hausanalyse_typenschild_kuehlschrank", einheit: "kWh/Jahr",
          einheit_hilfe: "vom Label", hersteller_modell: "Bosch <KGV36>", etikett_kwh: 300.5, baujahr: 2008, foto: "2026-12-04T20:00:00+01:00" },
        { key: "sensor.nas", name: "NAS", bild: "image.hausanalyse_typenschild_nas", einheit: "kWh/Jahr", einheit_hilfe: "" },
      ] } } },
      "image.hausanalyse_typenschild_kuehlschrank": { state: "2026-12-04T19:00:00+00:00", attributes: {
        entity_picture: "/api/image_proxy/image.hausanalyse_typenschild_kuehlschrank?token=abc" } },
    },
    callWS: async () => ({ response: {} }),
    callService: async () => {},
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
  console.log("Karte: alle Prüfungen bestanden");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
