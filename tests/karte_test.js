// Prüft die Hilfsfunktionen der Karte ohne Browser: node tests/karte_test.js
"use strict";

const assert = require("node:assert/strict");
const path = require("node:path");

globalThis.HTMLElement = class {};
globalThis.customElements = { get: () => undefined, define: () => {}, whenDefined: () => new Promise(() => {}) };
globalThis.window = globalThis;
globalThis.document = { createElement: () => ({}) };

require(path.join(__dirname, "..", "custom_components", "pebs_hausanalyse", "frontend", "hausanalyse-karte.js"));
const { ordnen, miniMarkdown, esc } = globalThis.hausanalyseKarte;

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
console.log("Karte: alle Prüfungen bestanden");
