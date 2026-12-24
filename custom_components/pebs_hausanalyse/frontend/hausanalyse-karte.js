/*
 * peBs Hausanalyse Live – Karte „hausanalyse-karte“
 *
 * Zeigt den Gesamtstatus, je Bereich (Wärmepumpe, Räume, Strom, PV, Wallbox, Geräte, Licht, Fenster, Messwerte) eine
 * aufklappbare Zeile mit Kennzahlen und Befunden (Was ist los – was kostet es – warum – was tun), den Verlauf aller
 * Befunde der letzten Tage und die geführte Heizkörper-Messung mit Anleitung, Fortschritt, Knöpfen und Ergebnissen.
 * Rückfragen an Claude (allgemein, je Bereich, je Befund, zur Messung) über den Dienst auftrag; beantwortet werden sie
 * von der geplanten Claude-Aufgabe des peBs Assistenten. Geladen werden sie mit dem Dienst rueckfragen, sobald sich
 * rueckfragen_stand am Status-Sensor ändert. Antworten lassen sich kopieren, teilen (Android: Auswahl der App) und als
 * Aufgabe in peBs Familienaufgaben anlegen (deren Formular, vorausgefüllt über dieser Seite). Dieselben Knöpfe haben
 * jeder Befund (auch im Verlauf) und das Ergebnis der Heizkörper-Messung (Baustein „Weitergeben“).
 *
 *   type: custom:hausanalyse-karte
 *   titel: Hausanalyse             # optional
 *   bereiche: [waermepumpe, heizung]   # optional, sonst alle
 *   nur_auffaellig: false          # nur Bereiche mit Hinweis/Warnung/Störung zeigen
 *   verlauf: true                  # Verlauf der Befunde anzeigen (Standard: ja)
 *   messung: true                  # Heizkörper-Messung anzeigen (Standard: ja)
 *   nur_messung: false             # nur die Heizkörper-Messung zeigen
 *   nur_messtemperatur: false      # nur die Mess-Solltemperatur als Kachel: Wert, „?“ daneben klappt die Erklärung
 *                                  # auf und zu, darunter − / + (der Titel ist dann der Name der Kachel)
 *   rueckfragen: true              # oben „Rückfragen an Claude“ zeigen (Standard: ja); die Fragen je Befund und
 *                                  # Bereich gibt es immer
 *
 * Wird von der Integration automatisch geladen – eine Ressource ist nicht nötig.
 */

(() => {
  const VERSION = "1.19.1";
  const TYP = "hausanalyse-karte";
  const DOMAIN = "pebs_hausanalyse";
  const STATUS = "sensor.hausanalyse_status";
  const MESSUNG = "sensor.hausanalyse_heizkoerper_messung";
  const MESSTEMP = "number.hausanalyse_messtemperatur";
  const RANG = { ok: 0, info: 1, hinweis: 2, warnung: 3, alarm: 4, inaktiv: -1 };
  const FARBE = {
    ok: "var(--success-color, #43a047)",
    info: "var(--info-color, #039be5)",
    hinweis: "#f9a825",
    warnung: "var(--warning-color, #ef6c00)",
    alarm: "var(--error-color, #db4437)",
    inaktiv: "var(--disabled-text-color, #9e9e9e)",
  };
  const STUFE_TEXT = {
    ok: "In Ordnung", info: "Info", hinweis: "Verbesserung", warnung: "Warnung", alarm: "Störung", inaktiv: "nicht eingerichtet",
  };
  const STUFE_MEHRZAHL = { info: "Infos", hinweis: "Verbesserungen", warnung: "Warnungen", alarm: "Störungen" };
  // diese Stufen zählt die Zusammenfassung oben – in derselben Reihenfolge stehen die Schildchen am Bereich
  const GEZAEHLT = ["alarm", "warnung", "hinweis"];
  const KNOPF = {
    starten: ["Messung starten", "mdi:play"],
    weiter: ["Weiter", "mdi:skip-next"],
    neu_zuordnen: ["Zuordnung neu", "mdi:restore"],
    rundgang: ["Rundgang starten", "mdi:skip-next"],
    beenden: ["Messung beenden", "mdi:flag-checkered"],
    abbrechen: ["Abbrechen", "mdi:stop"],
  };
  const RUECKFRAGE = {
    abbrechen: "Messung wirklich abbrechen? Thermostate und Regler werden zurückgestellt.",
    beenden: "Messung hier beenden? Das Ergebnis der bisherigen Runden bleibt.",
  };

  // Knopf aus der Ansicht: neues Format {aktion, text, icon, art} oder alter Text-Schlüssel
  const knopfDaten = (k) => {
    if (k && typeof k === "object") {
      return { aktion: k.aktion, text: k.text || (KNOPF[k.aktion] || [k.aktion])[0], icon: k.icon || (KNOPF[k.aktion] || [0, "mdi:circle"])[1], art: k.art || "" };
    }
    const [text, icon] = KNOPF[k] || [k, "mdi:circle"];
    return { aktion: k, text, icon, art: k === "weiter" || k === "starten" ? "haupt" : k === "abbrechen" ? "gefahr" : "" };
  };
  const URTEIL_FARBE = { ok: FARBE.ok, hinweis: FARBE.hinweis, warnung: FARBE.warnung, info: FARBE.info };

  const esc = (s) =>
    String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

  /** „1 Warnung“, „2 Warnungen“, „3 Verbesserungen“ … */
  const anzahlText = (s, n) => `${n} ${n === 1 ? STUFE_TEXT[s] : STUFE_MEHRZAHL[s] || STUFE_TEXT[s]}`;

  /** Befunde je Stufe eines Bereichs: vom Status-Sensor („stufen“, gleiche Quelle wie die Zusammenfassung oben),
   *  bei älterer Integration aus den Befunden des Bereichs gezählt. */
  const stufenZahlen = (bereich, befunde) => {
    if (bereich && bereich.stufen && typeof bereich.stufen === "object") return bereich.stufen;
    const zahlen = {};
    for (const x of befunde || []) if (GEZAEHLT.includes(x.stufe)) zahlen[x.stufe] = (zahlen[x.stufe] || 0) + 1;
    return zahlen;
  };

  /** Schildchen am Bereich: je Stufe eins mit eigener Zahl und Farbe – zusammen ergeben sie die Zahlen oben.
   *  Ohne Zahlen (Befunde noch nicht geladen) nur die höchste Stufe ohne Zahl. */
  const stufenChips = (zahlen, status) => {
    const chips = GEZAEHLT.filter((s) => (zahlen && zahlen[s]) > 0)
      .map((s) => `<span class="chip" style="background:${FARBE[s]}">${esc(anzahlText(s, zahlen[s]))}</span>`);
    if (!chips.length && (RANG[status] ?? 0) >= RANG.hinweis) {
      chips.push(`<span class="chip" style="background:${FARBE[status]}">${esc(STUFE_TEXT[status])}</span>`);
    }
    return chips.length ? `<span class="chips">${chips.join("")}</span>` : "";
  };

  const zeit = (iso) => {
    const d = new Date(iso || "");
    if (Number.isNaN(d.getTime())) return "";
    return d.toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" });
  };

  const datum = (iso) => {
    const d = new Date(iso || "");
    return Number.isNaN(d.getTime()) ? null : d;
  };
  const tagSchluessel = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  const tagKurz = (d) => d.toLocaleDateString("de-DE", { day: "2-digit", month: "2-digit" });
  const uhr = (d) => d.toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" });
  const VERLAUF_TAGE = [14, 30, 90, 400];
  /** Rückfrage vor dem Ausblenden eines Geräts. */
  const ausblendenFrage = (name) => `„${name}“ für immer ausblenden?\n\nEs wird dann nicht mehr ausgewertet und nirgends mehr `
    + "angezeigt – auch nicht, wenn die Erkennung es wieder vorschlägt. Wieder einblenden geht unter Haushaltsgeräte → "
    + "Gerätedaten und Typenschilder → Ausgeblendete Geräte.";
  const zahlText = (x) => Number(x).toLocaleString("de-DE", { maximumFractionDigits: 2 });

  // ---------------------------------------------------------------- Rückfragen an Claude
  const FA_KARTE = "familienaufgaben-karte"; // peBs Familienaufgaben: Formular „Neue Aufgabe“ für andere Karten
  const FA_SENSOR = "sensor.familienaufgaben"; // … und Sensor mit dem Link auf ihre Seite
  const FA_NOTIZ_MAX = 5000;
  const HERKUNFT = "peBs Hausanalyse Live";
  const RF_OFFEN = ["geplant", "faellig", "laeuft"];
  const RF_PLATZHALTER = {
    befund: "z. B. „Woran liegt das, und was kostet es mich im Jahr?“",
    bereich: "z. B. „Warum war der Verbrauch gestern so hoch?“",
    messung: "z. B. „Was heißen die Ergebnisse fürs Wohnzimmer – was soll ich als Nächstes tun?“",
    allgemein: "z. B. „Wo kann ich im Haus am meisten Strom sparen?“",
  };
  const BEREICH_NAMEN = { messung: "Heizkörper-Messung" };
  /** Zeitpunkt als „heute 19:33“, „morgen 07:00“, „gestern 18:02“ oder „09.12.2026 07:00“. */
  const zeitText = (iso, jetzt = new Date()) => {
    if (!iso) return "–";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return String(iso);
    const um = d.toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" });
    const tag = (versatz) => new Date(jetzt.getFullYear(), jetzt.getMonth(), jetzt.getDate() + versatz).toDateString();
    if (d.toDateString() === tag(0)) return `heute ${um}`;
    if (d.toDateString() === tag(1)) return `morgen ${um}`;
    if (d.toDateString() === tag(-1)) return `gestern ${um}`;
    return `${d.toLocaleDateString("de-DE", { day: "2-digit", month: "2-digit", year: "numeric" })} ${um}`;
  };
  /** Zeitpunkt fest als „07.12.2026 21:06“ (für Texte, die später gelesen werden – „heute“ stimmt dann nicht mehr). */
  const datumUhr = (iso) => {
    const d = new Date(iso);
    if (!iso || Number.isNaN(d.getTime())) return "";
    return `${d.toLocaleDateString("de-DE", { day: "2-digit", month: "2-digit", year: "numeric" })} ${d.toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" })}`;
  };
  const mehrzeilig = (t) => esc(t).replace(/\n/g, "<br>");
  const kuerzen = (t, n) => { const x = String(t || "").trim(); return x.length <= n ? x : `${x.slice(0, n - 1).trimEnd()}…`; };
  /** Innerhalb von Home Assistant zu einem Pfad wechseln (wie navigate() im Frontend). */
  const navigieren = (pfad) => {
    if (!pfad) return;
    if (/^https?:/i.test(pfad)) { window.location.assign(pfad); return; }
    window.history.pushState(null, "", pfad);
    window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } }));
  };
  /** Schlüssel einer Gruppe von Rückfragen: „befund:<id>“, „bereich:<key>“ oder „allgemein“. */
  const bezugKey = (bezug) => (bezug && ["befund", "bereich"].includes(bezug.art) ? `${bezug.art}:${bezug.id}` : "allgemein");
  /** Bereich eines Befunds – seine Kennung beginnt mit ihm („strom.netz_wallbox“). */
  const befundBereich = (id) => String(id || "").split(".")[0];
  /** Beantwortet und noch nicht gelesen. */
  const istNeu = (x) => !!x && x.status === "beantwortet" && !x.gelesen;
  /** Auswahl „Wann?“: sofort, in n Stunden, heute Mittag/Abend (solange nicht vorbei), morgen früh, nächster Lauf. */
  const wannOptionen = (rf = {}, jetzt = new Date()) => {
    const st = rf.assistent || {};
    const uhrzeit = { mittag: "12:00", abend: "18:00", morgen: "07:00", ...(rf.uhrzeiten || {}) };
    const hm = `${String(jetzt.getHours()).padStart(2, "0")}:${String(jetzt.getMinutes()).padStart(2, "0")}`;
    const opt = [["sofort", st.aktiv ? "Sofort" : "Sofort (ohne Sofort-Start: beim nächsten Lauf)"]];
    for (const n of rf.stunden || [1, 2, 3, 6, 12]) opt.push([`stunden:${n}`, n === 1 ? "In 1 Stunde" : `In ${n} Stunden`]);
    if (hm < uhrzeit.mittag) opt.push(["mittag", `Heute Mittag (${uhrzeit.mittag})`]);
    if (hm < uhrzeit.abend) opt.push(["abend", `Heute Abend (${uhrzeit.abend})`]);
    opt.push(["morgen", `${hm < uhrzeit.morgen ? "Heute" : "Morgen"} früh (${uhrzeit.morgen})`]);
    opt.push(["lauf", `Mit dem nächsten Lauf${st.naechster_lauf ? ` (${zeitText(st.naechster_lauf, jetzt)})` : ""}`]);
    return opt;
  };
  /** Zahl auf Deutsch mit min bis max Nachkommastellen: zahlDe(23, 1, 1) = „23,0“, zahlDe(23.5) = „23,5“. */
  const zahlDe = (x, min = 0, max = 1) => Number(x).toLocaleString("de-DE", { minimumFractionDigits: min, maximumFractionDigits: max });

  /** Nächster Wert nach − (richtung −1) oder + (richtung 1): auf das Raster der Entität (step) und in ihre Grenzen. */
  const stufe = (wert, richtung, attr = {}) => {
    const schritt = Number(attr.step) > 0 ? Number(attr.step) : 0.5;
    const min = attr.min !== undefined && Number.isFinite(Number(attr.min)) ? Number(attr.min) : -Infinity;
    const max = attr.max !== undefined && Number.isFinite(Number(attr.max)) ? Number(attr.max) : Infinity;
    const roh = Math.round((Number(wert) + richtung * schritt) / schritt) * schritt;
    return Math.min(max, Math.max(min, Math.round(roh * 1000) / 1000));
  };

  /** Erklärung hinter dem „?“ der Mess-Solltemperatur (Bereich aus der Entität). */
  const messtempHilfe = (attr = {}) => {
    const einheit = attr.unit_of_measurement || "°C";
    const grenzen = Number.isFinite(Number(attr.min)) && Number.isFinite(Number(attr.max)) && attr.min !== undefined && attr.max !== undefined
      ? `Einstellbar von ${zahlDe(attr.min)} bis ${zahlDe(attr.max)} ${einheit}, Standard 24 ${einheit}.`
      : `Standard 24 ${einheit}.`;
    return "<p>Auf diesen Wert stellt die Hausanalyse während einer Messrunde die Funk-Thermostate der gemessenen Heizkörper. "
      + "Er soll über der Raumtemperatur liegen, damit die Ventile offen bleiben. Dann zeigt die Messung, wie viel warmes "
      + "Wasser wirklich am Heizkörper ankommt, und nicht, wie stark das Thermostat gerade drosselt.</p><ul>"
      + "<li>Wirkt erst, wenn eine Messrunde läuft. Änderungen während der Messung gelten sofort.</li>"
      + "<li>Betroffen sind nur die Thermostate der Heizkörper in der laufenden Runde. Der Raum-Regler dieser Räume "
      + "(z. B. Thermosmart) macht so lange Pause. Alle 5 Minuten wird nachgestellt, falls jemand am Thermostat dreht.</li>"
      + "<li>Nach jeder Runde und beim Abbrechen kommen die alten Sollwerte zurück. Heizkörper ohne Funk-Thermostat "
      + "betrifft das nicht.</li>"
      + "<li>Faustregel: 2–3 °C über dem, was die Thermostate sonst anzeigen. Sie messen direkt am Heizkörper, dort ist es "
      + "oft wärmer als im Raum. Wird der Raum fast so warm wie dieser Wert, drosseln die Thermostate – das Ergebnis "
      + "weist dann darauf hin.</li>"
      + `<li>${esc(grenzen)}</li></ul>`;
  };

  /** Foto fürs Hochladen verkleinern (längste Seite 2400 px, JPEG) – die Schrift auf dem Typenschild bleibt lesbar. */
  const verkleinern = async (datei, max = 2400) => {
    try {
      let bild;
      try {
        bild = await createImageBitmap(datei, { imageOrientation: "from-image" });
      } catch (err) {
        bild = await createImageBitmap(datei);
      }
      const f = Math.min(1, max / Math.max(bild.width, bild.height));
      const leinwand = document.createElement("canvas");
      leinwand.width = Math.round(bild.width * f);
      leinwand.height = Math.round(bild.height * f);
      leinwand.getContext("2d").drawImage(bild, 0, 0, leinwand.width, leinwand.height);
      return await new Promise((fertig) => leinwand.toBlob((b) => fertig(b || datei), "image/jpeg", 0.88));
    } catch (err) {
      return datei;
    }
  };

  /** Verlauf nach dem Tag des Beginns gruppieren, neueste zuerst: „Heute“, „Gestern“, „Mi., 02.12.“ … */
  const verlaufGruppen = (eintraege, jetzt = new Date(), nurBeendet = false) => {
    const heute = tagSchluessel(jetzt);
    const gestern = tagSchluessel(new Date(jetzt.getFullYear(), jetzt.getMonth(), jetzt.getDate() - 1));
    const gruppen = new Map();
    for (const e of eintraege || []) {
      if (nurBeendet && !e.bis) continue;
      const d = datum(e.seit);
      if (!d) continue;
      const k = tagSchluessel(d);
      if (!gruppen.has(k)) {
        const titel = k === heute ? "Heute" : k === gestern ? "Gestern"
          : d.toLocaleDateString("de-DE", { weekday: "short", day: "2-digit", month: "2-digit" });
        gruppen.set(k, { tag: k, titel, eintraege: [] });
      }
      gruppen.get(k).eintraege.push(e);
    }
    return [...gruppen.values()].sort((a, b) => (a.tag < b.tag ? 1 : a.tag > b.tag ? -1 : 0));
  };

  /** Die Antwort des Nutzers auf einen Befund als Absatz (leer ohne Antwort). */
  const antwortText = (a) => {
    if (!a || !a.art) return "";
    const wort = { gewollt: "So gewollt", geaendert: "Als geändert gemeldet", notiz: "Notiz" }[a.art] || a.art;
    const d = datum(a.zeit);
    return `<p><span class="lbl">Deine Antwort: </span>${esc(wort)}${a.notiz ? ` – „${esc(a.notiz)}“` : ""}`
      + `${d ? ` (${esc(tagKurz(d))} ${esc(uhr(d))})` : ""}${a.besteht ? " – <b>besteht aber weiterhin.</b>" : ""}</p>`;
  };

  /** Von wann bis wann ein Befund bestand: „04.12. 08:04 – 13:04 · danach nicht mehr festgestellt“. */
  const zeitraumText = (e) => {
    const s = datum(e.seit);
    const b = datum(e.bis);
    if (!s) return "";
    if (!b) return `seit ${tagKurz(s)} ${uhr(s)} · besteht noch`;
    const bis = tagSchluessel(s) === tagSchluessel(b) ? uhr(b) : `${tagKurz(b)} ${uhr(b)}`;
    return `${tagKurz(s)} ${uhr(s)} – ${bis} · ${e.ende === "neu" ? "danach neuer Stand" : "danach nicht mehr festgestellt"}`;
  };

  /** Bereiche in Anzeige-Reihenfolge: auffällige zuerst, innerhalb gleicher Stufe wie geliefert. */
  const ordnen = (bereiche, auswahl, nurAuffaellig) => {
    let liste = (bereiche || []).filter((b) => b.key !== "messung");
    if (Array.isArray(auswahl) && auswahl.length) liste = liste.filter((b) => auswahl.includes(b.key));
    if (nurAuffaellig) liste = liste.filter((b) => (RANG[b.status] ?? 0) >= RANG.hinweis);
    return liste
      .map((b, i) => ({ ...b, _i: i }))
      .sort((a, b) => (RANG[b.status] ?? 0) - (RANG[a.status] ?? 0) || a._i - b._i);
  };

  /** Sehr einfaches Markdown als Ersatz, falls ha-markdown (noch) fehlt: **fett**, Listen, Absätze. */
  const miniMarkdown = (text) => {
    const zeilen = String(text || "").split("\n");
    let html = "";
    let liste = null;
    const inline = (t) => esc(t).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>");
    for (const z of zeilen) {
      const m = z.match(/^\s*(?:[-*]|\d+\.)\s+(.*)$/);
      if (m) {
        const art = /^\s*\d+\./.test(z) ? "ol" : "ul";
        if (liste !== art) {
          if (liste) html += `</${liste}>`;
          html += `<${art}>`;
          liste = art;
        }
        html += `<li>${inline(m[1])}</li>`;
      } else {
        if (liste) {
          html += `</${liste}>`;
          liste = null;
        }
        if (z.trim()) html += `<p>${inline(z)}</p>`;
      }
    }
    if (liste) html += `</${liste}>`;
    return html;
  };

  let markdownWarten = null;
  const markdownBereit = () => {
    if (customElements.get("ha-markdown")) return Promise.resolve(true);
    if (!markdownWarten) {
      markdownWarten = Promise.race([
        customElements.whenDefined("ha-markdown").then(() => true),
        new Promise((r) => setTimeout(() => r(false), 3000)),
      ]);
    }
    return markdownWarten;
  };

  const STIL = `
    :host { display: block; }
    ha-card { padding: 12px 14px 14px; }
    .kopf { display: flex; align-items: center; gap: 10px; }
    .kopf ha-icon.status { --mdc-icon-size: 34px; }
    .kopf .text { flex: 1; min-width: 0; }
    .kopf .titel { font-size: 1.15em; font-weight: 600; }
    .kopf .zus { color: var(--secondary-text-color); font-size: 0.92em; line-height: 1.35; }
    .kopf .stand { color: var(--secondary-text-color); font-size: 0.8em; margin-top: 2px; }
    button.icon { background: none; border: none; color: var(--secondary-text-color); cursor: pointer; padding: 6px; border-radius: 50%; }
    button.icon:hover { background: var(--secondary-background-color); }
    button.icon.dreht ha-icon { animation: drehen 1s linear infinite; }
    @keyframes drehen { to { transform: rotate(360deg); } }
    details { border-top: 1px solid var(--divider-color); }
    details.bereich > summary { display: flex; align-items: center; gap: 10px; padding: 10px 2px; cursor: pointer; list-style: none; }
    summary::-webkit-details-marker { display: none; }
    details.bereich > summary .name { font-weight: 500; }
    details.bereich > summary .unter { display: block; color: var(--secondary-text-color); font-size: 0.85em; font-weight: 400;
      white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    details.bereich > summary .mitte { flex: 1; min-width: 0; }
    .chip { font-size: 0.75em; padding: 2px 8px; border-radius: 10px; color: #fff; white-space: nowrap; }
    .chips { display: flex; flex-direction: column; align-items: flex-end; gap: 3px; flex: none; }
    .pfeil { transition: transform 0.2s; color: var(--secondary-text-color); }
    details[open] > summary .pfeil { transform: rotate(180deg); }
    .inhalt { padding: 0 2px 10px 34px; }
    .kennzahlen { display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 6px; margin: 2px 0 8px; }
    .kz { background: var(--secondary-background-color); border-radius: 8px; padding: 6px 8px; }
    .kz .n { font-size: 0.75em; color: var(--secondary-text-color); }
    .kz .w { font-weight: 600; }
    .kz .v { font-size: 0.72em; color: var(--secondary-text-color); }
    .kz.mit-aus { position: relative; }
    .kz.mit-aus .n { padding-right: 20px; }
    button.kz-aus { position: absolute; top: 2px; right: 2px; display: flex; padding: 3px; border: none; border-radius: 50%;
      background: none; color: var(--secondary-text-color); opacity: 0.6; cursor: pointer; }
    button.kz-aus:hover { opacity: 1; background: var(--card-background-color, #fff); }
    button.kz-aus ha-icon { --mdc-icon-size: 16px; }
    .knoepfe button.leise { border-color: var(--divider-color); color: var(--secondary-text-color); }
    .aus-zeile { display: flex; align-items: center; gap: 8px; padding: 4px 0; }
    .aus-zeile .t { flex: 1; min-width: 0; overflow-wrap: anywhere; }
    .aus-zeile .wann { display: block; font-size: 0.78em; color: var(--secondary-text-color); }
    .aus-zeile .knoepfe { margin: 0; flex: none; }
    details.befund { border: none; margin: 4px 0; }
    details.befund > summary { display: flex; gap: 8px; align-items: flex-start; cursor: pointer; list-style: none; padding: 4px 0; }
    details.befund > summary ha-icon { --mdc-icon-size: 20px; flex: none; }
    details.befund > summary .t { flex: 1; }
    .befund .koerper { padding: 2px 0 6px 28px; font-size: 0.92em; line-height: 1.4; }
    .befund .koerper p { margin: 4px 0; }
    .befund .koerper .lbl { font-weight: 600; }
    details.befund > summary .euro { font-size: 0.8em; color: var(--secondary-text-color); white-space: nowrap; padding-top: 2px; }
    .befund .wann { display: block; font-size: 0.78em; color: var(--secondary-text-color); }
    .verlauf .tag { font-weight: 600; font-size: 0.85em; margin: 12px 0 2px; color: var(--secondary-text-color); }
    .verlauf .fuss { color: var(--secondary-text-color); font-size: 0.8em; }
    .filter { display: flex; flex-wrap: wrap; gap: 6px; margin: 2px 0 6px; }
    .filter button { display: flex; align-items: center; border: 1px solid var(--divider-color); border-radius: 14px; background: none;
      color: var(--primary-text-color); padding: 3px 10px; cursor: pointer; font: inherit; font-size: 0.85em; }
    .filter button.an { background: var(--primary-color); color: var(--text-primary-color, #fff); border-color: var(--primary-color); }
    .filter button ha-icon { --mdc-icon-size: 16px; }
    .marke { font-size: 0.75em; padding: 1px 7px; border-radius: 10px; color: #fff; background: var(--success-color, #43a047);
      white-space: nowrap; align-self: center; }
    details.befund > summary .marke.stufe-marke { align-self: flex-start; margin-top: 2px; }
    .antwort { margin: 8px 0 4px; }
    .antwort textarea { width: 100%; box-sizing: border-box; font: inherit; font-size: 0.92em; padding: 6px 8px; border-radius: 8px;
      border: 1px solid var(--divider-color); background: var(--card-background-color, #fff); color: var(--primary-text-color);
      resize: vertical; }
    .knoepfe.klein { margin: 6px 0 4px; gap: 6px; }
    .knoepfe.klein button { padding: 3px 10px; font-size: 0.85em; }
    .knoepfe.klein button ha-icon { --mdc-icon-size: 16px; }
    .knoepfe label.knopf { display: flex; align-items: center; gap: 4px; border: 1px solid var(--primary-color); border-radius: 18px;
      padding: 3px 10px; color: var(--primary-color); cursor: pointer; font-size: 0.85em; }
    .knoepfe label.knopf ha-icon { --mdc-icon-size: 16px; }
    details.geraet { margin: 4px 0; border-top: 1px solid var(--divider-color); }
    details.geraet > summary { display: flex; gap: 8px; align-items: flex-start; cursor: pointer; list-style: none; padding: 6px 0; }
    details.geraet > summary .t { flex: 1; font-weight: 500; }
    details.geraet > summary .euro { font-size: 0.8em; color: var(--secondary-text-color); text-align: right; }
    .geraet .koerper { padding: 0 0 8px; font-size: 0.92em; }
    .feld { display: block; margin: 6px 0; }
    .feld span { display: block; font-size: 0.8em; color: var(--secondary-text-color); margin-bottom: 2px; }
    .feld input { width: 100%; box-sizing: border-box; font: inherit; padding: 6px 8px; border-radius: 8px;
      border: 1px solid var(--divider-color); background: var(--card-background-color, #fff); color: var(--primary-text-color); }
    img.typenschild { display: block; max-width: 100%; max-height: 280px; border-radius: 8px; margin: 4px 0 8px; }
    .befund .quelle { color: var(--secondary-text-color); font-size: 0.8em; }
    .befund .aus { color: var(--secondary-text-color); font-size: 0.8em; cursor: pointer; text-decoration: underline; }
    table { width: 100%; border-collapse: collapse; font-size: 0.88em; margin: 4px 0 8px; }
    th, td { text-align: left; padding: 3px 4px; border-bottom: 1px solid var(--divider-color); vertical-align: top; }
    th { color: var(--secondary-text-color); font-weight: 500; }
    .punkt { display: inline-block; width: 9px; height: 9px; border-radius: 50%; margin-right: 4px; }
    .messung { border-top: 1px solid var(--divider-color); padding-top: 10px; margin-top: 2px; }
    .messung .mt { display: flex; align-items: center; gap: 8px; font-weight: 600; }
    .balken { height: 8px; background: var(--secondary-background-color); border-radius: 4px; overflow: hidden; margin: 8px 0; }
    .balken > div { height: 100%; background: var(--primary-color); }
    .anleitung { font-size: 0.92em; line-height: 1.45; }
    .knoepfe { display: flex; flex-wrap: wrap; gap: 8px; margin: 10px 0 4px; }
    .knoepfe button { display: flex; align-items: center; gap: 4px; border: 1px solid var(--primary-color); border-radius: 18px;
      padding: 6px 14px; background: none; color: var(--primary-color); cursor: pointer; font: inherit; }
    .knoepfe button.haupt { background: var(--primary-color); color: var(--text-primary-color, #fff); }
    .knoepfe button.gefahr { border-color: var(--error-color, #db4437); color: var(--error-color, #db4437); }
    .meldung { font-size: 0.85em; color: var(--secondary-text-color); }
    details.hilfe { margin: 6px 0; }
    details.hilfe > summary { cursor: pointer; color: var(--primary-color); font-size: 0.9em; padding: 4px 0; list-style: none; }
    table.punkte td:first-child { width: 60%; }
    .leer { color: var(--secondary-text-color); padding: 8px 2px; }
    /* Mess-Solltemperatur als Kachel (nur_messtemperatur) – angelehnt an die Kachel-Karte von Home Assistant */
    ha-card.kachel { padding: 0; overflow: hidden; }
    .kachel .leer { padding: 12px; }
    .mt-kopf { display: flex; align-items: center; gap: 10px; padding: 10px; }
    .mt-symbol { flex: none; width: 36px; height: 36px; display: flex; align-items: center; justify-content: center; padding: 0;
      border: none; border-radius: 50%; background: none; color: var(--state-icon-color, #44739e); cursor: pointer; }
    .mt-symbol ha-icon { --mdc-icon-size: 24px; }
    .mt-text { flex: 1; min-width: 0; }
    .mt-name { font-size: var(--ha-font-size-m, 14px); font-weight: 500; line-height: 20px; letter-spacing: 0.1px; cursor: pointer;
      white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .mt-wert { display: flex; align-items: center; font-size: var(--ha-font-size-s, 12px); line-height: 16px; letter-spacing: 0.4px; }
    button.frage { display: inline-flex; flex: none; padding: 6px; margin: -6px 0 -6px 2px; border: none; border-radius: 50%;
      background: none; color: var(--secondary-text-color); cursor: pointer; }
    button.frage:hover { background: var(--secondary-background-color); }
    button.frage.an { color: var(--primary-color); }
    button.frage ha-icon { --mdc-icon-size: 18px; }
    .mt-hilfe { margin: 0 12px 10px; padding: 8px 12px; border-radius: 10px; background: var(--secondary-background-color);
      font-size: 0.9em; line-height: 1.45; }
    .mt-hilfe p { margin: 4px 0; }
    .mt-hilfe ul { margin: 4px 0; padding-left: 18px; }
    .mt-hilfe li { margin: 3px 0; }
    details.pebs-hilfe { border: 1px dashed var(--divider-color); border-radius: 10px; padding: 6px 10px; margin: 6px 0; }
    details.pebs-hilfe > summary { cursor: pointer; list-style: none; display: flex; gap: 6px; align-items: center; color: var(--primary-color); font-size: 0.9em; font-weight: 500; }
    details.pebs-hilfe > summary ha-icon { --mdc-icon-size: 18px; flex: none; }
    details.pebs-hilfe .pebs-hilfe-pfeil { margin-left: auto; transition: transform .2s; }
    details.pebs-hilfe[open] .pebs-hilfe-pfeil { transform: rotate(180deg); }
    .pebs-hilfe-text { font-size: 0.88em; line-height: 1.45; padding-top: 6px; color: var(--primary-text-color); }
    .pebs-hilfe-text ul { margin: 0; padding-left: 18px; display: flex; flex-direction: column; gap: 5px; }
    .pebs-hilfe-text p { margin: 6px 0 0; }
    .pebs-hilfe-text b { font-weight: 600; }
    .mt-steuer { position: relative; display: flex; align-items: center; justify-content: space-between; height: 42px;
      margin: 0 12px 12px; border-radius: 12px; overflow: hidden; }
    .mt-steuer::before { content: ""; position: absolute; inset: 0; background: var(--disabled-color, #bdbdbd); opacity: 0.2;
      pointer-events: none; }
    .mt-steuer button { position: relative; width: 48px; height: 100%; display: flex; align-items: center; justify-content: center;
      border: none; background: none; color: var(--primary-text-color); cursor: pointer; }
    .mt-steuer button:disabled { color: var(--disabled-text-color, #bdbdbd); cursor: default; }
    .mt-steuer button ha-icon { --mdc-icon-size: 20px; }
    .mt-zahl { position: relative; font-size: var(--ha-font-size-m, 14px); font-weight: 500; }
    /* Rückfragen an Claude */
    .rf-chip { display: inline-flex; align-items: center; gap: 3px; font-size: 0.75em; padding: 1px 7px; border-radius: 10px;
      white-space: nowrap; align-self: center; flex: none; }
    .rf-chip ha-icon { --mdc-icon-size: 14px; }
    .rf-chip.neu { background: #0aac23; color: #fff; }
    .rf-chip.offen { border: 1px solid var(--divider-color); color: var(--secondary-text-color); }
    .rf-status { font-size: 0.85em; color: var(--secondary-text-color); margin: 4px 0 6px; line-height: 1.4; }
    .warn { color: var(--warning-color, #ef6c00); }
    .gruen { color: var(--success-color, #43a047); }
    .auftraege { margin: 6px 0; }
    .auftrag { border: 1px solid var(--divider-color); border-radius: 10px; padding: 6px 10px; margin: 6px 0; font-size: 0.92em;
      line-height: 1.4; background: var(--card-background-color, #fff); }
    .auftrag.neu { border-color: #0aac23; box-shadow: 0 0 0 1px #0aac23 inset; }
    .auftrag.fehler { border-color: var(--warning-color, #ef6c00); }
    .auftrag .bezug { font-size: 0.85em; color: var(--secondary-text-color); margin-bottom: 4px; }
    .auftrag a, .quellen a { color: var(--primary-color); cursor: pointer; text-decoration: underline; }
    .auftrag .q, .a-antwort, .vorschlag { display: flex; gap: 8px; align-items: flex-start; }
    .auftrag .q > div, .a-antwort > div, .vorschlag > div { min-width: 0; flex: 1; overflow-wrap: anywhere; }
    .auftrag ha-icon { --mdc-icon-size: 18px; color: var(--secondary-text-color); flex: none; margin-top: 1px; }
    .auftrag .klein { font-size: 0.85em; color: var(--secondary-text-color); }
    .auftrag .klein.gruen, .auftrag b.gruen { color: var(--success-color, #43a047); }
    .a-antwort { margin-top: 6px; padding-top: 6px; border-top: 1px dashed var(--divider-color); }
    .a-antwort > ha-icon { color: var(--primary-color); }
    .quellen { font-size: 0.85em; color: var(--secondary-text-color); margin-top: 4px; }
    .vorschlag { margin-top: 6px; background: var(--secondary-background-color); border-radius: 8px; padding: 6px 8px; }
    .vorschlag > ha-icon { color: #f18a59; }
    .vorschlag .knoepfe { margin: 4px 0 0; }
    .auftrag .knoepfe button ha-icon { color: inherit; margin: 0; }
    .knoepfe button.rechts { margin-left: auto; }
    .knoepfe button.erledigt-knopf { color: var(--success-color, #43a047); border-color: var(--success-color, #43a047); }
    .a-aufgabe { display: flex; gap: 4px; align-items: center; margin-top: 6px; }
    .auftrag .a-aufgabe ha-icon { --mdc-icon-size: 15px; color: var(--primary-color); margin: 0; }
    details.rueckfrage { border: none; margin: 2px 0 4px; }
    details.rueckfrage > summary { cursor: pointer; list-style: none; color: var(--primary-color); font-size: 0.88em; padding: 4px 0; }
    details.rueckfrage > summary ha-icon { --mdc-icon-size: 16px; vertical-align: -3px; }
    .rf-form { display: flex; flex-direction: column; gap: 6px; margin: 4px 0 2px; }
    .rf-form textarea { width: 100%; box-sizing: border-box; min-height: 48px; font: inherit; font-size: 0.92em; padding: 6px 8px;
      border-radius: 8px; border: 1px solid var(--divider-color); background: var(--card-background-color, #fff);
      color: var(--primary-text-color); resize: vertical; }
    .rf-zeile { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }
    .knoepfe.rf-zeile { margin: 0; }
    .rf-zeile select { flex: 1 1 200px; min-width: 0; font: inherit; font-size: 0.9em; padding: 5px 8px; border-radius: 8px;
      border: 1px solid var(--divider-color); background: var(--card-background-color, #fff); color: var(--primary-text-color); }
    details.rf-aeltere { border: none; }
    details.rf-aeltere > summary { cursor: pointer; list-style: none; color: var(--secondary-text-color); font-size: 0.85em; padding: 6px 0; }
    .rf-meldung { font-size: 0.85em; color: var(--primary-color); margin: 4px 0; }
    .rf-antwort { margin: 4px 0 4px 22px; padding-left: 8px; border-left: 2px solid var(--primary-color); } .rf-antwort > .klein { opacity: .8; }
  `;

  // ------------------------------------------------------------------ Position halten (gleich in allen peBs-Karten)
  // Was man antippt, bleibt beim Neuzeichnen der Karte genau an seiner Stelle auf dem Bildschirm – auch wenn sie kurz
  // nachlädt (solange hält die Karte ihre Höhe). Verschwindet es (z. B. ein erledigter Eintrag), rückt das Nächste an
  // seine Stelle. Zeichnet die Karte ohne Tippen neu (neue Daten), bleibt stehen, was oben im Bild ist. Rollt man selbst
  // (Wischen, Mausrad, Tasten), tippt man außerhalb der Karte oder ändert sich die Größe des Bildes (Tastatur auf dem
  // Handy), hält der Baustein nichts mehr fest; Elemente in einem Fenster über der Seite hält er nie. Von selbst rollt
  // eine Karte nie mehr ganz nach oben: PebsPosition.zeigen(el) bringt Aufgeklapptes nur so weit ins Bild, dass sein
  // Anfang zu sehen ist ({ ganz: true }: das ganze Element, wenn es passt); nur Sprünge aus einer anderen Karte dürfen
  // mit { oben: true } an den oberen Rand. Erkannt werden Elemente am Merkmal (data-…, id, name, for, href; sonst Tag und
  // Klassen) und ihrer Nummer darunter – so übersteht der Halt das Neuzeichnen (innerHTML).
  // Einbinden: PebsPosition.anbinden(this.shadowRoot) direkt nach attachShadow; mehrfaches Anbinden schadet nicht.
  class PebsPosition {
    static anbinden(wurzel) {
      if (!wurzel || typeof MutationObserver === "undefined" || typeof wurzel.addEventListener !== "function") return null;
      let p = PebsPosition.gebunden.get(wurzel);
      if (!p) {
        try {
          p = new PebsPosition(wurzel);
        } catch (_e) {
          return null; // Tests ohne echtes DOM: ohne Halt
        }
        PebsPosition.gebunden.set(wurzel, p);
      }
      return p;
    }

    // Element ins Bild bringen, ohne zu springen: nur wenn sein Anfang nicht zu sehen ist, und nur so weit wie nötig.
    static zeigen(el, { oben = false, ganz = false, glatt = true } = {}) {
      if (!el?.isConnected || typeof el.getBoundingClientRect !== "function") return;
      for (const w of [el.shadowRoot, el.getRootNode?.()]) {
        const p = w && PebsPosition.gebunden.get(w);
        if (!p) continue;
        p.loslassen(); // die Karte will selbst dorthin – nichts mehr festhalten …
        p.frei = Date.now() + 1200; // … auch nicht beim gleich folgenden Neuzeichnen
      }
      const r = el.getBoundingClientRect();
      if (!r.height && !r.width) return;
      const kopf = PebsPosition.kopf(el);
      const hoehe = window.innerHeight || document.documentElement.clientHeight || 0;
      let dy = 0;
      if (oben || r.top < kopf) dy = r.top - kopf - 8;
      else {
        // so viel vom Anfang soll zu sehen sein: ein Drittel des Bildes – mit ganz das ganze Element, wenn es passt
        const passt = ganz && r.height <= hoehe - kopf - 16;
        const anfang = passt ? r.height : Math.min(r.height, Math.max(80, (hoehe - kopf) * 0.33));
        if (r.top + anfang > hoehe) dy = Math.min(r.top + anfang - hoehe + 8, r.top - kopf - 8);
      }
      if (Math.abs(dy) >= 1) PebsPosition.rollen(el, dy, glatt);
    }

    // Unterkante der Kopfleiste von Home Assistant (Titel und Tabs) – darunter beginnt das Sichtbare
    static kopf(start) {
      let n = start;
      for (let i = 0; i < 40 && n; i += 1) {
        const host = n.getRootNode?.()?.host;
        if (!host) break;
        if (host.localName === "hui-root") {
          const r = host.shadowRoot?.querySelector(".header")?.getBoundingClientRect();
          if (r) return r.height > 0 ? Math.max(0, r.bottom) : 0;
          break;
        }
        n = host;
      }
      try {
        const h = parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--header-height"));
        return Number.isFinite(h) && h > 0 ? h : 56;
      } catch (_e) {
        return 56;
      }
    }

    // Der Bereich, in dem die Karte rollt (in Home Assistant meist die ganze Seite)
    static rollbar(start) {
      for (let n = start; n;) {
        n = n.assignedSlot || n.parentElement || n.parentNode?.host || null;
        if (!n || n === document.body || n === document.documentElement) break;
        let oy = "";
        try {
          oy = getComputedStyle(n).overflowY;
        } catch (_e) {
          oy = "";
        }
        if (["auto", "scroll", "overlay"].includes(oy) && n.scrollHeight > n.clientHeight + 1) return n;
      }
      return document.scrollingElement || document.documentElement;
    }

    // Rollen; gibt den Bereich zurück und wie weit er sich (sofort) bewegt hat
    static rollen(start, dy, glatt = false) {
      const s = PebsPosition.rollbar(start);
      const vorher = s.scrollTop;
      let ruhig = false;
      try {
        ruhig = matchMedia("(prefers-reduced-motion: reduce)").matches;
      } catch (_e) {
        ruhig = false;
      }
      try {
        s.scrollBy({ top: dy, behavior: glatt && !ruhig ? "smooth" : "instant" });
      } catch (_e) {
        s.scrollTop += dy;
      }
      return { s, bewegt: s.scrollTop - vorher };
    }

    // Merkmal eines Elements, das das Neuzeichnen übersteht (leer: keins)
    static merkmal(el) {
      if (!el || el.nodeType !== 1 || !el.attributes) return "";
      const teile = [];
      for (const a of el.attributes) {
        const stark = (a.name.startsWith("data-") && !a.name.startsWith("data-pebs")) ||
          ["id", "name", "for", "href"].includes(a.name);
        if (stark && a.value.length <= 300) teile.push(`[${a.name}="${window.CSS.escape(a.value)}"]`);
      }
      if (teile.length) return el.localName + teile.join("");
      const klassen = [...(el.classList || [])].filter((k) => !/^(auf|zu|offen|aktiv|an|aus|busy|laeuft|neu|gewaehlt|markiert)$/.test(k));
      return klassen.length ? el.localName + klassen.map((k) => `.${window.CSS.escape(k)}`).join("") : "";
    }

    static global() {
      if (PebsPosition.angemeldet) return;
      PebsPosition.angemeldet = true;
      const nutzer = () => {
        const t = Date.now();
        for (const p of PebsPosition.alle) {
          if (!p.wurzel.host?.isConnected) PebsPosition.alle.delete(p); // kommt beim nächsten Tippen wieder dazu
          p.bewegt = t;
          p.loslassen();
        }
      };
      let startY = null;
      window.addEventListener("wheel", nutzer, { passive: true, capture: true });
      window.addEventListener("touchstart", (ev) => { startY = ev.touches?.[0]?.clientY ?? null; }, { passive: true, capture: true });
      window.addEventListener("touchmove", (ev) => {
        const y = ev.touches?.[0]?.clientY;
        if (startY === null || y === undefined || Math.abs(y - startY) > 10) nutzer(); // kleines Zittern beim Tippen zählt nicht
      }, { passive: true, capture: true });
      window.addEventListener("keydown", (ev) => {
        const t = ev.composedPath?.()[0];
        if (t && (t.isContentEditable || ["input", "textarea", "select"].includes(t.localName))) return;
        if (["PageDown", "PageUp", "ArrowDown", "ArrowUp", "Home", "End", " "].includes(ev.key)) nutzer();
      }, true);
      // Ein Tipp außerhalb einer Karte (auch auf die Bildlaufleiste) beendet ihren Halt
      window.addEventListener("pointerdown", (ev) => {
        const pfad = ev.composedPath?.() || [];
        for (const p of PebsPosition.alle) if (!pfad.includes(p.wurzel)) p.loslassen();
      }, { passive: true, capture: true });
      // Tastatur auf dem Handy, Drehen, anderes Fenster: das Bild ändert sich – der Browser rollt dann selbst
      window.addEventListener("resize", nutzer, { passive: true });
      window.visualViewport?.addEventListener("resize", nutzer, { passive: true });
    }

    constructor(wurzel) {
      this.wurzel = wurzel;
      this.halt = null; // nach dem Tippen: { kette, seit, ende, max, hoehe }
      this.oben = null; // ohne Tippen: was oben im Bild ist
      this.bewegt = 0;
      this.gerollt = 0;
      this.min = null;
      this.box = null;
      this.uhr = null;
      this.bild = 0;
      this.frei = 0; // bis dahin hält der Baustein nichts fest (die Karte rollt selbst, zeigen)
      const merken = (ev) => this.tippen(ev);
      wurzel.addEventListener("pointerdown", merken, true);
      wurzel.addEventListener("click", merken, true);
      wurzel.addEventListener("change", merken, true);
      wurzel.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") merken(ev); }, true);
      PebsPosition.global();
      this.zeichnenAbfangen();
      this.beob = new MutationObserver(() => this.neu());
      this.beob.observe(wurzel, { childList: true, subtree: true });
    }

    // Zeichnet die Karte alles neu (wurzel.innerHTML = …), ist die neue ha-card einen Moment lang leer. Der Browser
    // rollte dann ganz nach oben. Deshalb vorher die Höhe festhalten; neu() gibt sie wieder frei.
    zeichnenAbfangen() {
      const art = typeof ShadowRoot === "undefined" ? null : Object.getOwnPropertyDescriptor(ShadowRoot.prototype, "innerHTML")
        || Object.getOwnPropertyDescriptor(window.Element?.prototype || {}, "innerHTML");
      if (!art?.set || !(this.wurzel instanceof ShadowRoot)) return;
      const p = this;
      Object.defineProperty(this.wurzel, "innerHTML", {
        configurable: true,
        get() { return art.get.call(this); },
        set(html) {
          const host = this.host;
          if (!p.min && host?.isConnected && host.style) {
            const h = host.getBoundingClientRect().height;
            if (h && PebsPosition.rollbar(host).scrollTop >= 1) {
              p.min = { alt: host.style.minHeight };
              host.style.minHeight = `${Math.round(h)}px`;
            }
          }
          art.set.call(this, html);
        },
      });
    }

    // Die neue ha-card, solange sie ihren Inhalt noch nicht zeigt (Lit zeichnet erst im nächsten Schritt)
    unfertig() {
      const k = this.wurzel.querySelector("ha-card");
      return k?.shadowRoot && !k.shadowRoot.querySelector("slot") ? k : null;
    }

    tippen(ev) {
      const jetzt = Date.now();
      if (ev.type !== "pointerdown" && this.halt && jetzt - this.halt.seit < 800) return; // schon gemerkt
      const host = this.wurzel.host;
      if (!host?.isConnected) return;
      const pfad = ev.composedPath?.() || [];
      const ziel = pfad.find((n) => n?.nodeType === 1 && n.getRootNode?.() === this.wurzel);
      const kette = [];
      for (let el = ziel; el && kette.length < 8; el = el.parentElement) {
        const k = this.eintrag(el);
        if (k) kette.push(k);
      }
      // Eindeutige Merkmale (data-…, id) zuerst: Klassen allein treffen nach dem Aufklappen leicht die nächste Zeile
      kette.sort((a, b) => b.sel.includes("[") - a.sel.includes("["));
      const oben = this.obenFinden();
      if (oben) kette.push(oben); // zur Not: was oben im Bild ist
      if (!kette.length) return;
      PebsPosition.alle.add(this);
      this.anschliessen();
      this.mindestEnde();
      this.halt = { kette, seit: jetzt, ende: jetzt + PebsPosition.FENSTER, max: jetzt + PebsPosition.MAX,
        hoehe: host.getBoundingClientRect().height || 0 };
      this.wecker();
    }

    eintrag(el) {
      const sel = PebsPosition.merkmal(el);
      if (!sel) return null;
      const r = el.getBoundingClientRect();
      if (!r.height && !r.width) return null;
      return { sel, nr: this.nummer(el, sel), top: r.top, danach: this.nachbar(el, "nextElementSibling"),
        davor: this.nachbar(el, "previousElementSibling") };
    }

    nachbar(el, richtung) {
      let n = el[richtung];
      for (let i = 0; n && i < 6; i += 1, n = n[richtung]) {
        const sel = PebsPosition.merkmal(n);
        const r = n.getBoundingClientRect();
        if (sel && (r.height || r.width)) return { sel, nr: this.nummer(n, sel), top: r.top };
      }
      return null;
    }

    nummer(el, sel) {
      try {
        return Math.max(0, [...this.wurzel.querySelectorAll(sel)].indexOf(el));
      } catch (_e) {
        return 0;
      }
    }

    finden(sel, nr) {
      try {
        return this.wurzel.querySelectorAll(sel)[nr] || null;
      } catch (_e) {
        return null;
      }
    }

    // Nach dem Neuzeichnen (MutationObserver – noch vor dem nächsten Bild)
    neu(versuch = 0) {
      const jetzt = Date.now();
      if (this.halt && jetzt > this.halt.ende) this.loslassen(false);
      const host = this.wurzel.host;
      if (!host?.isConnected) {
        this.mindestEnde();
        return;
      }
      const karte = versuch < 5 ? this.unfertig() : null;
      if (karte) { // erst messen, wenn die ha-card fertig ist – noch vor dem nächsten Bild, notfalls im nächsten
        const weiter = () => this.neu(versuch + 1);
        if (versuch < 4) Promise.resolve(karte.updateComplete).then(weiter, weiter);
        else requestAnimationFrame(weiter);
        return;
      }
      PebsPosition.alle.add(this);
      this.anschliessen(); // ab jetzt merkt sich der Baustein beim Rollen, was oben im Bild ist
      if (jetzt < this.frei) {
        // die Karte rollt gerade selbst (zeigen) – nichts festhalten
      } else if (this.halt) {
        this.halt.ende = Math.min(this.halt.max, Math.max(this.halt.ende, jetzt + PebsPosition.NACHLAUF));
        this.mindestHalten(); // erst die Höhe halten, dann messen – sonst rollt der Browser schon nach oben
        if (this.halten(this.halt.kette, true)) this.mindestEnde();
        this.wecker();
      } else if (this.oben && jetzt - this.bewegt > 400 && jetzt - this.gerollt > 200) {
        this.halten([this.oben], false); // nicht, während die Seite noch rollt (Schwung nach dem Wischen)
      }
      if (!this.halt) this.mindestEnde();
      this.oben = this.obenFinden();
    }

    halten(kette, tipp) {
      for (const k of kette) {
        let el = this.finden(k.sel, k.nr);
        let soll = k.top;
        if (!el && k.danach) el = this.finden(k.danach.sel, k.danach.nr); // das Nächste rückt an die Stelle
        if (!el && k.davor) {
          el = this.finden(k.davor.sel, k.davor.nr);
          soll = k.davor.top;
        }
        if (!el) continue;
        const r = el.getBoundingClientRect();
        if (!r.height && !r.width) continue;
        const dy = r.top - soll;
        if (Math.abs(dy) < 1) return true;
        const { s, bewegt } = PebsPosition.rollen(this.wurzel.host, dy, false);
        if (Math.abs(bewegt) >= 1 && Math.abs(el.getBoundingClientRect().top - r.top) < 0.5) {
          // bleibt beim Rollen stehen (z. B. in einem Fenster über der Seite): zurück, das Nächste versuchen
          try {
            s.scrollBy({ top: -bewegt, behavior: "instant" });
          } catch (_e) {
            s.scrollTop -= bewegt;
          }
          continue;
        }
        return true;
      }
      return !tipp;
    }

    // Was oben im Bild ist (nur wenn die Karte oben aus dem Bild ragt)
    obenFinden() {
      const host = this.wurzel.host;
      if (!host?.isConnected || typeof this.wurzel.elementFromPoint !== "function") return null;
      const kopf = PebsPosition.kopf(host);
      const h = host.getBoundingClientRect();
      if (h.top >= kopf || h.bottom <= kopf + 20) return null;
      const x = Math.min(Math.max(h.left + h.width / 2, 1), (window.innerWidth || 1) - 1);
      let el = this.wurzel.elementFromPoint(x, kopf + 12);
      for (; el && el.getRootNode?.() === this.wurzel; el = el.parentElement) {
        const k = this.eintrag(el);
        if (k) return k;
      }
      return null;
    }

    anschliessen() {
      const s = PebsPosition.rollbar(this.wurzel.host);
      if (s === this.box) return;
      const auf = s === document.scrollingElement || s === document.documentElement ? window : s;
      if (this.box) (this.box === document.scrollingElement || this.box === document.documentElement ? window : this.box)
        .removeEventListener("scroll", this.beimRollen);
      this.beimRollen = this.beimRollen || (() => {
        this.gerollt = Date.now();
        if (this.bild) return;
        this.bild = requestAnimationFrame(() => {
          this.bild = 0;
          if (!this.halt) this.oben = this.obenFinden();
        });
      });
      auf.addEventListener("scroll", this.beimRollen, { passive: true });
      this.box = s;
    }

    mindestHalten() {
      const host = this.wurzel.host;
      if (this.min || !host?.style || !this.halt?.hoehe) return;
      this.min = { alt: host.style.minHeight };
      host.style.minHeight = `${Math.round(this.halt.hoehe)}px`;
    }

    mindestEnde() {
      const host = this.wurzel.host;
      if (!this.min) return;
      if (host?.style) host.style.minHeight = this.min.alt;
      this.min = null;
    }

    wecker() {
      clearTimeout(this.uhr);
      const h = this.halt;
      if (!h) return;
      this.uhr = setTimeout(() => {
        if (this.halt === h && Date.now() >= h.ende) this.loslassen();
        else if (this.halt === h) this.wecker();
      }, Math.max(50, h.ende - Date.now() + 20));
    }

    loslassen(freigeben = true) {
      this.halt = null;
      clearTimeout(this.uhr);
      if (freigeben) this.mindestEnde();
    }
  }
  PebsPosition.gebunden = new WeakMap();
  PebsPosition.alle = new Set();
  PebsPosition.angemeldet = false;
  PebsPosition.FENSTER = 2500; // so lange nach dem Tippen hält der Baustein fest …
  PebsPosition.NACHLAUF = 1500; // … und nach jedem Neuzeichnen noch so lange (die Antwort des Diensts kommt später) …
  PebsPosition.MAX = 10000; // … höchstens aber so lange

  // ------------------------------------------------------------------ Rückmeldung beim Speichern (gleich in allen peBs-Karten)
  // Der gedrückte Knopf blinkt „Wird gespeichert …“, danach steht dort „✓ Gespeichert“ oder „✗ Nicht gespeichert“ mit dem
  // Grund darunter. Der Zustand hängt am Merkmal des Knopfs (Aktion, Formular, Kennung, Beschriftung) und übersteht so
  // das Neuzeichnen der Karte. arbeit() meldet: false = nicht gespeichert, Text = nicht gespeichert mit Grund,
  // Fehler werfen = nicht gespeichert mit Fehlertext, null = abgebrochen bzw. Rückfrage (keine Anzeige),
  // alles andere = gespeichert.
  class PebsSpeichern {
    constructor(wurzel) {
      this.wurzel = wurzel;
      this.stand = null;
      this.geaendert = new Set();
      try {
        const blatt = new CSSStyleSheet();
        blatt.replaceSync(PebsSpeichern.STIL);
        wurzel.adoptedStyleSheets = [...wurzel.adoptedStyleSheets, blatt];
      } catch (e) {
        /* ohne eigenen Stil: nur der Text am Knopf wechselt */
      }
      this.beobachter = typeof MutationObserver === "undefined" ? null : new MutationObserver(() => this.anwenden());
    }

    static merkmal(knopf) {
      const attr = (el) => [...el.attributes]
        .filter((a) => /^(data-|id$|name$|value$|type$)/.test(a.name))
        .map((a) => `${a.name}=${a.value}`).join(",");
      const teile = [`${knopf.tagName}[${attr(knopf)}]`];
      const form = knopf.closest("form");
      if (form) {
        teile.push(`form[${attr(form)}]`);
        form.querySelectorAll('input[type="hidden"]').forEach((i) => teile.push(`${i.name}=${i.value}`));
      }
      for (let el = knopf.parentElement; el; el = el.parentElement) {
        const d = el.dataset || {};
        if (el !== form && (d.id || d.key || d.uid)) {
          teile.push(`${el.tagName}[${d.id || ""},${d.key || ""},${d.uid || ""}]`);
          break;
        }
      }
      teile.push(knopf._pebsSp ? knopf._pebsSp.text : (knopf.textContent || "").trim());
      return teile.join("|");
    }

    // arbeit ausführen und den Stand am Knopf zeigen; texte: {laeuft, ok, fehler} ersetzt die Standardtexte
    async speichern(knopf, arbeit, texte = {}) {
      if (!knopf || !knopf.isConnected) return arbeit();
      const merkmal = PebsSpeichern.merkmal(knopf);
      if (this.stand && this.stand.merkmal === merkmal && this.stand.phase === "laeuft") return undefined; // läuft schon
      this.beenden();
      const s = {
        merkmal, phase: "laeuft", grund: "",
        texte: { laeuft: "Wird gespeichert …", ok: "✓ Gespeichert", fehler: "✗ Nicht gespeichert", ...texte },
      };
      this.stand = s;
      this.anwenden();
      const beginn = Date.now();
      let ergebnis;
      let grund = "";
      try {
        ergebnis = await arbeit();
      } catch (e) {
        ergebnis = false;
        grund = String(e?.message || e || "");
      }
      if (ergebnis === null && !grund) {
        if (this.stand === s) this.beenden();
        return null;
      }
      if (typeof ergebnis === "string") grund = ergebnis;
      const ok = ergebnis !== false && typeof ergebnis !== "string" && !grund;
      const rest = 450 - (Date.now() - beginn); // „Wird gespeichert …“ kurz sichtbar lassen
      if (rest > 0) await new Promise((fertig) => setTimeout(fertig, rest));
      if (this.stand !== s) return ergebnis;
      s.phase = ok ? "ok" : "fehler";
      s.grund = ok ? "" : grund;
      this.anwenden();
      clearTimeout(this.uhr);
      this.uhr = setTimeout(() => {
        if (this.stand === s) this.beenden();
      }, ok ? 2500 : 6000);
      return ergebnis;
    }

    anwenden() {
      const s = this.stand;
      if (!s || !this.wurzel) return;
      this.beobachter?.disconnect();
      try {
        for (const k of this.wurzel.querySelectorAll("button")) {
          const merk = k._pebsSp ? k._pebsSp.merkmal : PebsSpeichern.merkmal(k);
          if (merk === s.merkmal) this.zeigen(k, s);
        }
      } finally {
        this.beobachter?.observe(this.wurzel, { childList: true, subtree: true });
      }
    }

    zeigen(k, s) {
      if (!k._pebsSp) {
        k._pebsSp = { merkmal: s.merkmal, html: k.innerHTML, text: (k.textContent || "").trim(), phase: "" };
        this.geaendert.add(k);
      }
      if (k._pebsSp.phase === s.phase) return;
      k._pebsSp.phase = s.phase;
      k.classList.remove("pebs-sp-laeuft", "pebs-sp-ok", "pebs-sp-fehler");
      k.classList.add(`pebs-sp-${s.phase}`);
      k.textContent = s.texte[s.phase];
      if (s.phase === "laeuft") k.setAttribute("aria-busy", "true");
      else k.removeAttribute("aria-busy");
      // Liegt der Knopf nach dem Neuzeichnen in einem zugeklappten Bereich, steht der Stand an dessen Überschrift
      let zu = null;
      for (let el = k.parentElement; el && el !== this.wurzel; el = el.parentElement) {
        if (el.tagName === "DETAILS" && !el.open) zu = el;
      }
      const ueberschrift = zu && zu.querySelector(":scope > summary");
      k._pebsSpMarke?.remove();
      k._pebsSpMarke = null;
      if (ueberschrift) {
        const m = document.createElement("span");
        m.className = `pebs-sp-marke pebs-sp-${s.phase}`;
        m.textContent = s.texte[s.phase];
        ueberschrift.appendChild(m);
        k._pebsSpMarke = m;
      }
      k._pebsSpGrund?.remove();
      if (s.phase === "fehler" && s.grund) {
        const g = document.createElement("span");
        g.className = "pebs-sp-grund";
        g.setAttribute("role", "alert");
        g.textContent = s.grund;
        if (k.parentElement) k.parentElement.appendChild(g); // unter die Knopfreihe, nicht zwischen die Knöpfe
        else k.insertAdjacentElement("afterend", g);
        k._pebsSpGrund = g;
      }
    }

    beenden() {
      clearTimeout(this.uhr);
      this.stand = null;
      this.beobachter?.disconnect();
      for (const k of this.geaendert) {
        k._pebsSpGrund?.remove();
        k._pebsSpMarke?.remove();
        if (k.isConnected && k._pebsSp) {
          k.innerHTML = k._pebsSp.html;
          k.classList.remove("pebs-sp-laeuft", "pebs-sp-ok", "pebs-sp-fehler");
          k.removeAttribute("aria-busy");
        }
        delete k._pebsSp;
        delete k._pebsSpGrund;
        delete k._pebsSpMarke;
      }
      this.geaendert.clear();
    }
  }
  PebsSpeichern.STIL = `
    .pebs-sp-laeuft { pointer-events:none; cursor:progress; animation:pebs-sp-blinken .9s ease-in-out infinite; }
    .pebs-sp-ok { background:var(--success-color, #43a047) !important; border-color:var(--success-color, #43a047) !important; color:#fff !important; }
    .pebs-sp-fehler { background:var(--error-color, #db4437) !important; border-color:var(--error-color, #db4437) !important; color:#fff !important; }
    .pebs-sp-marke { display:inline-block; margin-left:8px; padding:1px 8px; border-radius:10px; font-size:.78rem; font-weight:600; vertical-align:middle; }
    .pebs-sp-grund { display:block; flex-basis:100%; margin-top:4px; color:var(--error-color, #db4437); font-size:.8rem; line-height:1.3; }
    @keyframes pebs-sp-blinken { 50% { opacity:.35; } }
    @media (prefers-reduced-motion: reduce) { .pebs-sp-laeuft { animation:none; opacity:.6; } }
  `;

  // ------------------------------------------------------------------ Animierter Aktualisieren-Knopf (gleich in allen peBs-Karten)
  // Knöpfe, die Daten neu holen, tragen data-pebs-ak. Gedrückt dreht sich das ⟳, ein Lichtstreifen läuft über den Knopf und
  // dort steht „Wird aktualisiert …“; danach steht kurz „Aktualisiert“ mit ✓ (grün) oder „Nicht aktualisiert“ (rot, Grund
  // darunter). Läuft eine Aktualisierung im Hintergrund (Zeitplan, anderes Gerät), setzt die Karte data-pebs-ak="laeuft" –
  // dann dreht sich der Knopf ebenso (ohne ✓ am Ende). Der Zustand hängt am Merkmal des Knopfs (Aktion,
  // Kennung, Beschriftung) und übersteht das Neuzeichnen der Karte; die Drehung läuft dabei ohne Sprung weiter. Eigene
  // Texte: data-pebs-ak-text="Wird eingelesen …|Eingelesen|Nicht eingelesen" am Knopf oder optionen beim Drücken.
  // Einbinden: PebsAktualisieren.anbinden(shadowRoot) – auch für Fenster mit eigener Wurzel; mehrfaches Anbinden schadet nicht.
  // Drücken: PebsAktualisieren.anbinden(wurzel).aktualisieren(knopf, arbeit, optionen). arbeit() meldet: false = nicht
  // aktualisiert, Text = nicht aktualisiert mit Grund, Fehler werfen = nicht aktualisiert mit Fehlertext, null = abgebrochen
  // (keine Anzeige), alles andere = aktualisiert. optionen: { laeuft, ok, fehler } ersetzt die Texte; warten (ms, Standard
  // 15 s): so lange weiterdrehen, wie die Karte den Knopf danach noch als laufend zeigt.
  class PebsAktualisieren {
    static anbinden(wurzel) {
      if (!wurzel) return null;
      let a = PebsAktualisieren.gebunden.get(wurzel);
      if (!a) {
        a = new PebsAktualisieren(wurzel);
        PebsAktualisieren.gebunden.set(wurzel, a);
      }
      return a;
    }

    constructor(wurzel) {
      this.wurzel = wurzel;
      this.staende = new Map(); // Merkmal → { phase, beginn, texte, grund }
      this.extern = new Map(); // Merkmal → Beginn einer Aktualisierung, die die Karte als laufend zeigt
      this.geaendert = new Set();
      try {
        const blatt = new CSSStyleSheet();
        blatt.replaceSync(PebsAktualisieren.STIL);
        wurzel.adoptedStyleSheets = [...wurzel.adoptedStyleSheets, blatt];
      } catch (e) {
        /* ohne eigenen Stil: nur Symbol und Text wechseln */
      }
      this.beobachter = typeof MutationObserver === "undefined" ? null : new MutationObserver(() => this.anwenden());
      this.anwenden();
    }

    static merkmal(knopf) {
      if (knopf._pebsAk) return knopf._pebsAk.merkmal;
      const attr = (el) => [...el.attributes]
        .filter((a) => /^(data-|id$|name$|value$|type$)/.test(a.name) && !a.name.startsWith("data-pebs-"))
        .map((a) => `${a.name}=${a.value}`).join(",");
      const teile = [`${knopf.tagName}[${attr(knopf)}]`];
      for (let el = knopf.parentElement; el; el = el.parentElement) {
        const d = el.dataset || {};
        if (d.id || d.key || d.uid) {
          teile.push(`${el.tagName}[${d.id || ""},${d.key || ""},${d.uid || ""}]`);
          break;
        }
      }
      teile.push((knopf.textContent || "").trim());
      return teile.join("|");
    }

    static texte(knopf, s) {
      const [laeuft, ok, fehler] = String(knopf.getAttribute("data-pebs-ak-text") || "").split("|");
      const eigen = Object.fromEntries(Object.entries({ laeuft, ok, fehler }).filter(([, t]) => t));
      return { ...PebsAktualisieren.TEXTE, ...eigen, ...(s ? s.texte : {}) };
    }

    // Zeigt die Karte den Knopf (nach dem Neuzeichnen) als laufend?
    laeuftExtern(merkmal) {
      if (typeof this.wurzel.querySelectorAll !== "function") return false;
      return [...this.wurzel.querySelectorAll('[data-pebs-ak="laeuft"]')].some((k) => PebsAktualisieren.merkmal(k) === merkmal);
    }

    // arbeit ausführen und den Stand am Knopf zeigen
    async aktualisieren(knopf, arbeit, optionen = {}) {
      if (!knopf || !knopf.isConnected) return arbeit();
      if (!knopf.hasAttribute("data-pebs-ak")) knopf.setAttribute("data-pebs-ak", "");
      const merkmal = PebsAktualisieren.merkmal(knopf);
      const alt = this.staende.get(merkmal);
      if (alt && alt.phase === "laeuft") return undefined; // läuft schon
      clearTimeout(alt?.uhr);
      const { warten = 15000, ...texte } = optionen || {};
      const s = { merkmal, phase: "laeuft", beginn: this.extern.get(merkmal) ?? Date.now(), grund: "", texte };
      this.staende.set(merkmal, s);
      this.anwenden();
      const start = Date.now();
      let ergebnis;
      let grund = "";
      try {
        ergebnis = await arbeit();
      } catch (e) {
        ergebnis = false;
        grund = String(e?.message || e || "");
      }
      if (ergebnis === null && !grund) {
        if (this.staende.get(merkmal) === s) this.loesen(merkmal);
        return null;
      }
      if (typeof ergebnis === "string") grund = ergebnis;
      const ok = ergebnis !== false && typeof ergebnis !== "string" && !grund;
      const rest = 1000 - (Date.now() - start); // mindestens eine Umdrehung – man sieht, dass der Druck ankam
      if (rest > 0) await new Promise((fertig) => setTimeout(fertig, rest));
      // Zeigt die Karte noch „läuft“ (Arbeit im Hintergrund), weiterdrehen, bis sie fertig meldet
      const bis = Date.now() + warten;
      while (ok && this.staende.get(merkmal) === s && Date.now() < bis && this.laeuftExtern(merkmal)) {
        await new Promise((fertig) => setTimeout(fertig, 250));
      }
      if (this.staende.get(merkmal) !== s) return ergebnis;
      this.extern.delete(merkmal); // das ✓ kommt von hier, nicht noch einmal vom Ende im Hintergrund
      s.phase = ok ? "ok" : "fehler";
      s.grund = ok ? "" : grund;
      this.anwenden();
      s.uhr = setTimeout(() => {
        if (this.staende.get(merkmal) === s) this.loesen(merkmal);
      }, ok ? 2200 : 6000);
      return ergebnis;
    }

    loesen(merkmal) {
      clearTimeout(this.staende.get(merkmal)?.uhr);
      this.staende.delete(merkmal);
      this.anwenden();
    }

    anwenden() {
      if (!this.wurzel || typeof this.wurzel.querySelectorAll !== "function") return;
      this.beobachter?.disconnect();
      try {
        const jetzt = Date.now();
        const knoepfe = [...this.wurzel.querySelectorAll("[data-pebs-ak]")];
        const gesehen = new Map(); // Merkmal → läuft laut Karte
        for (const k of knoepfe) {
          const m = PebsAktualisieren.merkmal(k);
          gesehen.set(m, gesehen.get(m) || k.getAttribute("data-pebs-ak") === "laeuft");
        }
        // Lauf im Hintergrund zu Ende (oder Knopf nicht mehr zu sehen): einfach wieder normal – das ✓ gibt es nur nach dem Drücken
        for (const m of this.extern.keys()) {
          if (!gesehen.get(m)) this.extern.delete(m);
        }
        for (const [m, laeuft] of gesehen) {
          if (laeuft && !this.extern.has(m)) this.extern.set(m, this.staende.get(m)?.beginn ?? jetzt);
        }
        for (const k of this.geaendert) {
          if (!k.isConnected) {
            k._pebsAkGrund?.remove();
            this.geaendert.delete(k);
          }
        }
        for (const k of knoepfe) {
          const m = PebsAktualisieren.merkmal(k);
          const s = this.staende.get(m);
          const phase = s ? s.phase : this.extern.has(m) ? "laeuft" : "";
          this.zeigen(k, phase, s, s?.beginn ?? this.extern.get(m) ?? jetzt);
        }
      } finally {
        this.beobachter?.observe(this.wurzel, { childList: true, subtree: true, attributes: true, attributeFilter: ["data-pebs-ak"] });
      }
    }

    zeigen(k, phase, s, beginn) {
      if (!phase) {
        if (k._pebsAk) this.zuruecksetzen(k);
        return;
      }
      const grund = phase === "fehler" && s ? s.grund : "";
      if (!k._pebsAk) {
        k._pebsAk = {
          merkmal: PebsAktualisieren.merkmal(k), html: k.innerHTML, phase: "", grund: "",
          titel: k.getAttribute("title"), aria: k.getAttribute("aria-label"),
        };
        this.geaendert.add(k);
      }
      if (k._pebsAk.phase === phase && k._pebsAk.grund === grund) return;
      if (phase === "laeuft" && k._pebsAk.phase !== "laeuft") {
        k.style.setProperty("--pebs-ak-phase", `-${(Date.now() - beginn) % 1000}ms`); // Drehung ohne Sprung fortsetzen
      }
      k._pebsAk.phase = phase;
      k._pebsAk.grund = grund;
      const texte = PebsAktualisieren.texte(k, s);
      const vorlage = document.createElement("template");
      vorlage.innerHTML = k._pebsAk.html;
      const inhalt = vorlage.content;
      const symbol = { laeuft: "mdi:refresh", ok: "mdi:check", fehler: "mdi:alert-circle-outline" }[phase];
      let ikon = inhalt.querySelector("ha-icon");
      if (!ikon) {
        ikon = document.createElement("ha-icon");
        const anderes = inhalt.querySelector("ha-svg-icon, svg");
        if (anderes) anderes.replaceWith(ikon);
        else inhalt.prepend(ikon);
      }
      ikon.setAttribute("icon", symbol);
      ikon.classList.add("pebs-ak-ikon");
      // Beschriftung: der erste Text außerhalb des Symbols bekommt den neuen Text (Leerzeichen davor und danach bleiben),
      // weitere Texte werden leer
      let beschriftet = false;
      const gang = document.createTreeWalker(inhalt, NodeFilter.SHOW_TEXT);
      for (let t = gang.nextNode(); t; t = gang.nextNode()) {
        if (ikon.contains(t) || !t.nodeValue.trim()) continue;
        const [, vor, , nach] = t.nodeValue.match(/^(\s*)([\s\S]*?)(\s*)$/);
        t.nodeValue = beschriftet ? "" : vor + texte[phase] + nach;
        beschriftet = true;
      }
      k.replaceChildren(inhalt);
      k.classList.remove("pebs-ak-laeuft", "pebs-ak-ok", "pebs-ak-fehler");
      k.classList.add(`pebs-ak-${phase}`);
      k.classList.toggle("pebs-ak-rund", !beschriftet);
      if (phase === "laeuft") k.setAttribute("aria-busy", "true");
      else k.removeAttribute("aria-busy");
      const titel = grund ? `${texte[phase]}: ${grund}` : texte[phase];
      k.setAttribute("title", titel);
      if (!beschriftet) k.setAttribute("aria-label", titel);
      k._pebsAkGrund?.remove();
      k._pebsAkGrund = null;
      if (grund && beschriftet) {
        const g = document.createElement("span");
        g.className = "pebs-ak-grund";
        g.setAttribute("role", "alert");
        g.textContent = grund;
        if (k.parentElement) k.parentElement.appendChild(g); // unter die Knopfreihe, nicht zwischen die Knöpfe
        else k.insertAdjacentElement("afterend", g);
        k._pebsAkGrund = g;
      }
    }

    zuruecksetzen(k) {
      const a = k._pebsAk;
      k._pebsAkGrund?.remove();
      k.innerHTML = a.html;
      k.classList.remove("pebs-ak-laeuft", "pebs-ak-ok", "pebs-ak-fehler", "pebs-ak-rund");
      k.removeAttribute("aria-busy");
      k.style.removeProperty("--pebs-ak-phase");
      if (a.titel === null) k.removeAttribute("title");
      else k.setAttribute("title", a.titel);
      if (a.aria === null) k.removeAttribute("aria-label");
      else k.setAttribute("aria-label", a.aria);
      delete k._pebsAk;
      delete k._pebsAkGrund;
      this.geaendert.delete(k);
    }
  }
  PebsAktualisieren.gebunden = new WeakMap();
  PebsAktualisieren.TEXTE = { laeuft: "Wird aktualisiert …", ok: "Aktualisiert", fehler: "Nicht aktualisiert" };
  PebsAktualisieren.STIL = `
    [data-pebs-ak] { transition:transform .12s ease, background-color .25s ease, border-color .25s ease, color .25s ease; }
    [data-pebs-ak]:active { transform:scale(.94); }
    [data-pebs-ak] ha-icon { display:inline-flex; transition:transform .45s ease; }
    @media (hover: hover) {
      [data-pebs-ak]:not(.pebs-ak-laeuft, .pebs-ak-ok, .pebs-ak-fehler, :disabled):hover ha-icon { transform:rotate(180deg); }
    }
    .pebs-ak-laeuft, .pebs-ak-ok, .pebs-ak-fehler { position:relative; overflow:hidden; opacity:1 !important; }
    .pebs-ak-laeuft { pointer-events:none; cursor:progress; }
    .pebs-ak-laeuft .pebs-ak-ikon { animation:pebs-ak-drehen 1s linear infinite; animation-delay:var(--pebs-ak-phase, 0ms); }
    .pebs-ak-laeuft:not(.pebs-ak-rund)::after {
      content:""; position:absolute; inset:0; border-radius:inherit; pointer-events:none;
      background:linear-gradient(105deg, transparent 30%, rgba(255,255,255,.5) 50%, transparent 70%) no-repeat;
      background:linear-gradient(105deg, transparent 30%, color-mix(in srgb, currentColor 40%, transparent) 50%, transparent 70%) no-repeat;
      background-size:250% 100%; animation:pebs-ak-streifen 1.4s ease-in-out infinite;
    }
    .pebs-ak-laeuft.pebs-ak-rund { color:var(--primary-color, #03a9f4) !important; animation:pebs-ak-puls 1.2s ease-out infinite; }
    .pebs-ak-ok { background:var(--success-color, #43a047) !important; border-color:var(--success-color, #43a047) !important; color:#fff !important; }
    .pebs-ak-fehler { background:var(--error-color, #db4437) !important; border-color:var(--error-color, #db4437) !important; color:#fff !important;
      animation:pebs-ak-wackeln .45s ease-in-out; }
    .pebs-ak-ok .pebs-ak-ikon { animation:pebs-ak-hupf .5s cubic-bezier(.3, 1.6, .5, 1) both; }
    .pebs-ak-grund { display:block; flex-basis:100%; margin-top:4px; color:var(--error-color, #db4437); font-size:.8rem; line-height:1.3; }
    @keyframes pebs-ak-drehen { to { transform:rotate(360deg); } }
    @keyframes pebs-ak-streifen { from { background-position:130% 0; } to { background-position:-30% 0; } }
    @keyframes pebs-ak-puls {
      from { box-shadow:0 0 0 0 rgba(3, 169, 244, .45); box-shadow:0 0 0 0 color-mix(in srgb, var(--primary-color, #03a9f4) 45%, transparent); }
      to { box-shadow:0 0 0 10px rgba(3, 169, 244, 0); box-shadow:0 0 0 10px color-mix(in srgb, var(--primary-color, #03a9f4) 0%, transparent); }
    }
    @keyframes pebs-ak-hupf { from { transform:scale(.2) rotate(-120deg); opacity:0; } to { transform:none; opacity:1; } }
    @keyframes pebs-ak-wackeln { 20%, 60% { transform:translateX(-3px); } 40%, 80% { transform:translateX(3px); } }
    @media (prefers-reduced-motion: reduce) {
      .pebs-ak-laeuft .pebs-ak-ikon { animation-duration:2.5s; }
      .pebs-ak-laeuft::after, .pebs-ak-laeuft.pebs-ak-rund, .pebs-ak-ok .pebs-ak-ikon, .pebs-ak-fehler { animation:none; }
    }
  `;
  // ------------------------------------------------------------------ Ende „Animierter Aktualisieren-Knopf“

  // ------------------------------------------------------------------ ✕ zum Leeren (gleich in allen peBs-Karten)
  // Jedes Eingabe- und Suchfeld (Text, Zahl, Suche, E-Mail, Telefon, Passwort, mehrzeilig) zeigt rechts ein ✕, sobald etwas
  // drinsteht: in Suchfeldern immer, in den anderen Feldern, solange man darin schreibt (am Rechner auch beim Darüberfahren).
  // Ein Tipp aufs ✕ leert das Feld und meldet das der Karte wie getippt: „input“ sofort, „change“ beim Verlassen des Felds –
  // oder sofort, wenn das Feld nicht ausgewählt war. Ein Suchfeld, das nicht ausgewählt war, wird dabei nicht ausgewählt
  // (am Handy geht keine Tastatur auf). Strg+Z direkt danach holt den Text zurück. Am Aufbau der Karte ändert sich nichts:
  // Das ✕ ist ein Hintergrundbild im Feld, ein Tipp in seinen Bereich wird abgefangen. Ohne ✕ bleiben Datum und Uhrzeit,
  // schreibgeschützte Felder und Felder mit data-pebs-x="aus" (z. B. mit eigenem Knopf zum Leeren).
  // Einbinden: PebsLeeren.anbinden(shadowRoot) – auch für Fenster mit eigener Wurzel; mehrfaches Anbinden schadet nicht.
  class PebsLeeren {
    static anbinden(wurzel) {
      if (!wurzel) return null;
      let l = PebsLeeren.gebunden.get(wurzel);
      if (!l) {
        l = new PebsLeeren(wurzel);
        PebsLeeren.gebunden.set(wurzel, l);
      }
      return l;
    }

    constructor(wurzel) {
      this.wurzel = wurzel;
      this.treffer = null;
      this.ueber = null;
      try {
        const blatt = new CSSStyleSheet();
        blatt.replaceSync(PebsLeeren.stil());
        wurzel.adoptedStyleSheets = [...(wurzel.adoptedStyleSheets || []), blatt];
      } catch (e) {
        return; // ältere Browser oder Tests ohne echtes DOM: ohne ✕
      }
      if (typeof wurzel.addEventListener !== "function") return;
      this.markieren(wurzel);
      if (typeof MutationObserver !== "undefined") {
        new MutationObserver((liste) => {
          for (const m of liste) for (const n of m.addedNodes) if (n.nodeType === 1) this.markieren(n);
        }).observe(wurzel, { childList: true, subtree: true });
      }
      const an = (art, f) => wurzel.addEventListener(art, f, true);
      an("pointerdown", (e) => this.runter(e));
      an("mousedown", (e) => {
        if (this.treffer && this.treffer.el === e.target) e.preventDefault(); // Fokus und Einfügemarke bleiben, wo sie sind
      });
      an("click", (e) => this.klick(e));
      an("pointerover", (e) => {
        if (e.pointerType === "mouse") this.breite(e.target);
      });
      an("pointermove", (e) => this.zeiger(e));
      an("pointerout", (e) => {
        if (e.target === this.ueber) this.zeiger(null);
      });
      an("focusin", (e) => this.breite(e.target));
      an("focusout", (e) => this.verlassen(e.target));
      an("input", (e) => {
        if (e.isTrusted && e.target) delete e.target._pebsLeerAlt; // danach selbst getippt: Strg+Z wie gewohnt
        if (e.target && e.target.localName === "textarea") this.breite(e.target); // Rollbalken kann dazukommen
      });
      an("change", (e) => {
        if (e.target) delete e.target._pebsLeerOffen;
      });
      an("keydown", (e) => this.taste(e));
    }

    static feld(el) {
      if (!el || el.nodeType !== 1) return false;
      if (el.localName === "textarea") return true;
      return el.localName === "input" && PebsLeeren.TYPEN.includes(el.type);
    }

    static suche(el) {
      if (el.type === "search" || el.getAttribute("role") === "searchbox") return true;
      const d = el.dataset ? Object.values(el.dataset) : [];
      const text = [el.name, el.getAttribute("class"), el.getAttribute("aria-label"), el.getAttribute("placeholder"), ...d].join(" ");
      return /such|search|filter/i.test(text);
    }

    // Felder kennzeichnen; ohne Platzhalter bekommen sie einen leeren, damit :placeholder-shown „leer“ anzeigt
    markieren(knoten) {
      const liste = PebsLeeren.feld(knoten) ? [knoten] : knoten.querySelectorAll ? knoten.querySelectorAll("input, textarea") : [];
      for (const el of liste) {
        if (!PebsLeeren.feld(el) || el.hasAttribute("data-pebs-x")) continue;
        const suche = PebsLeeren.suche(el);
        el.setAttribute("data-pebs-x", suche ? "suche" : "");
        if (!(el.getAttribute("placeholder") || "").trim()) el.setAttribute("placeholder", " ");
        if (suche && el.isConnected) this.breite(el);
      }
    }

    aktiv(el) {
      const a = el && el.getAttribute("data-pebs-x");
      return a !== null && a !== undefined && a !== "aus";
    }

    // Schmale Felder bekommen ein kleineres ✕; in mehrzeiligen Feldern rückt es links neben den Rollbalken
    breite(el) {
      if (!PebsLeeren.feld(el) || !this.aktiv(el)) return;
      if (el.localName === "textarea") {
        const st = getComputedStyle(el);
        const rb = el.offsetWidth - el.clientWidth - (parseFloat(st.borderLeftWidth) || 0) - (parseFloat(st.borderRightWidth) || 0);
        const neu = rb > 0 ? `${rb}px` : "";
        if (el.style.getPropertyValue("--pebs-x-rb") !== neu) {
          if (neu) el.style.setProperty("--pebs-x-rb", neu);
          else el.style.removeProperty("--pebs-x-rb");
        }
        return;
      }
      const w = el.offsetWidth;
      if (w) el.toggleAttribute("data-pebs-x-eng", w < 110);
    }

    leer(el) {
      try {
        return el.matches(":placeholder-shown");
      } catch (e) {
        return !el.value;
      }
    }

    // Ist das ✕ gerade zu sehen?
    sichtbar(el, e) {
      if (!this.aktiv(el) || el.readOnly || el.disabled || this.leer(el)) return false;
      if (el.getAttribute("data-pebs-x") === "suche" || this.wurzel.activeElement === el) return true;
      if (!e || e.pointerType !== "mouse") return false;
      try {
        return matchMedia("(any-hover: hover)").matches;
      } catch (x) {
        return true;
      }
    }

    // Liegt der Zeiger auf dem ✕? Rechts im Feld, bei mehrzeiligen Feldern oben rechts
    imX(el, e) {
      const r = el.getBoundingClientRect();
      if (!r.width) return false;
      const st = getComputedStyle(el);
      const rechts = el.localName === "textarea" // mehrzeilig: links vom Rollbalken
        ? r.left + (parseFloat(st.borderLeftWidth) || 0) + el.clientWidth
        : r.right - (parseFloat(st.borderRightWidth) || 0);
      const breite = el.hasAttribute("data-pebs-x-eng") ? 26 : 34;
      if (e.clientX < rechts - breite || e.clientX > rechts + 1) return false;
      if (el.localName === "textarea") return e.clientY <= r.top + (parseFloat(st.borderTopWidth) || 0) + 34;
      return true;
    }

    runter(e) {
      this.treffer = null;
      const el = e.target;
      if (e.button || !PebsLeeren.feld(el) || !this.sichtbar(el, e) || !this.imX(el, e)) return;
      this.treffer = { el, fokus: this.wurzel.activeElement === el, zeit: Date.now() };
    }

    klick(e) {
      const t = this.treffer;
      this.treffer = null;
      if (!t || t.el !== e.target || e.button || Date.now() - t.zeit > 2500 || !this.imX(t.el, e)) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      this.leeren(t.el, t.fokus);
    }

    leeren(el, fokus) {
      el._pebsLeerAlt = el.value;
      el.value = "";
      this.melden(el, fokus);
      if (fokus && !el.isConnected) this.wiederfinden(el); // die Karte hat das Feld neu gezeichnet: dort weiterschreiben
    }

    // input sofort; change beim Verlassen des Felds wie beim Tippen – oder sofort, wenn es nicht ausgewählt ist
    melden(el, fokus) {
      let ereignis;
      try {
        ereignis = new InputEvent("input", { bubbles: true, composed: true, inputType: "deleteContentBackward" });
      } catch (x) {
        ereignis = new Event("input", { bubbles: true, composed: true });
      }
      el.dispatchEvent(ereignis);
      if (fokus && el.isConnected && this.wurzel.activeElement === el) el._pebsLeerOffen = true;
      else el.dispatchEvent(new Event("change", { bubbles: true }));
    }

    verlassen(el) {
      if (!el || !el._pebsLeerOffen) return;
      delete el._pebsLeerOffen;
      el.dispatchEvent(new Event("change", { bubbles: true }));
    }

    wiederfinden(alt) {
      const merkmal = (el) => [el.localName, el.type, el.name, el.getAttribute("class"),
        ...[...el.attributes].filter((a) => a.name.startsWith("data-") && !a.name.startsWith("data-pebs-x")).map((a) => `${a.name}=${a.value}`)].join("|");
      const m = merkmal(alt);
      const gleich = [...this.wurzel.querySelectorAll("input, textarea")].filter((el) => merkmal(el) === m);
      if (gleich.length === 1) {
        try {
          gleich[0].focus({ preventScroll: true });
        } catch (x) {
          /* nichts */
        }
      }
    }

    // Strg+Z gleich nach dem Leeren holt den Text zurück
    taste(e) {
      const el = e.target;
      if (!el || el._pebsLeerAlt === undefined || el.value !== "") return;
      if (!(e.ctrlKey || e.metaKey) || e.shiftKey || e.altKey || String(e.key).toLowerCase() !== "z") return;
      e.preventDefault();
      const alt = el._pebsLeerAlt;
      delete el._pebsLeerAlt;
      el.value = alt;
      const offen = el._pebsLeerOffen;
      delete el._pebsLeerOffen;
      el.dispatchEvent(new Event("input", { bubbles: true, composed: true }));
      if (!offen) el.dispatchEvent(new Event("change", { bubbles: true })); // war das Leeren schon gemeldet, auch das Zurückholen
    }

    // Maus über dem ✕: Hand als Zeiger, ✕ dunkler
    zeiger(e) {
      const el = e && e.pointerType === "mouse" && PebsLeeren.feld(e.target) && this.sichtbar(e.target, e) && this.imX(e.target, e)
        ? e.target : null;
      if (el === this.ueber) return;
      if (this.ueber) this.ueber.removeAttribute("data-pebs-x-ueber");
      this.ueber = el;
      if (el) el.setAttribute("data-pebs-x-ueber", "");
    }

    static stil() {
      const bild = (deckung) => `url("data:image/svg+xml,${encodeURIComponent(
        `<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'><circle cx='12' cy='12' r='10' fill='#7a7a7a' fill-opacity='${deckung}'/>`
        + "<path d='M8.2 8.2l7.6 7.6M15.8 8.2l-7.6 7.6' stroke='#fff' stroke-width='2.2' stroke-linecap='round'/></svg>")}")`;
      const v = '[data-pebs-x]:not([data-pebs-x="aus"]):not(:placeholder-shown):read-write';
      const zu = (z) => [`${v}:is(:focus, [data-pebs-x="suche"])${z}`];
      const ueber = (z) => [`${v}:hover${z}`];
      const regel = (sel, inhalt) => `${sel.join(", ")} { ${inhalt} }`;
      const an = `padding-right:30px !important; background-image:${bild(0.6)} !important; background-repeat:no-repeat !important;
        background-size:18px 18px !important; background-position:right 7px center !important; background-origin:padding-box !important;`;
      const eng = "padding-right:24px !important; background-size:15px 15px !important; background-position:right 5px center !important;";
      const oben = "background-position:right calc(7px + var(--pebs-x-rb, 0px)) top 7px !important;";
      const ohneDreher = "-webkit-appearance:none; appearance:none; margin:0;";
      return `
        ${regel(zu(""), an)}
        ${regel(zu("[data-pebs-x-eng]"), eng)}
        ${regel(zu("").map((s) => `textarea${s}`), oben)}
        ${regel(zu("[data-pebs-x-eng]").map((s) => `input[type="number"]${s}::-webkit-inner-spin-button`), ohneDreher)}
        @media (any-hover: hover) {
          ${regel(ueber(""), an)}
          ${regel(ueber("[data-pebs-x-eng]"), eng)}
          ${regel(ueber("").map((s) => `textarea${s}`), oben)}
          ${regel(ueber("[data-pebs-x-eng]").map((s) => `input[type="number"]${s}::-webkit-inner-spin-button`), ohneDreher)}
          ${v}[data-pebs-x-ueber] { cursor:pointer !important; background-image:${bild(0.9)} !important; }
        }
        textarea[data-pebs-x]:not([data-pebs-x="aus"]):read-write { padding-right:30px !important; }
        input[type="search"][data-pebs-x]:not([data-pebs-x="aus"])::-webkit-search-cancel-button { -webkit-appearance:none; appearance:none; display:none; }
      `;
    }
  }
  PebsLeeren.TYPEN = ["text", "search", "number", "email", "url", "tel", "password"];
  PebsLeeren.gebunden = new WeakMap();
  // ------------------------------------------------------------------ Ende „✕ zum Leeren“

  // ------------------------------------------------------------------ Markieren und kopieren (gleich in allen peBs-Karten)
  // Home Assistant sperrt im Dashboard das Markieren (hui-root: user-select:none). Der Baustein macht Texte und Zahlen der
  // Karte wieder markierbar (am Handy lange drücken, am Rechner ziehen oder doppelklicken); Knöpfe, Reiter und Schalter
  // bleiben ausgenommen. Solange etwas markiert oder ein Zettel offen ist, hält halten() das Neuzeichnen an und holt es
  // danach nach. Der Klick am Ende einer Markierung löst nichts aus. In Diagrammen öffnet ein Tipp auf einen Teil mit
  // data-tip (HTML) oder SVG-<title> einen Zettel mit den Werten: Er bleibt stehen, bis woanders getippt wird, lässt sich
  // markieren und kopiert mit „Kopieren“ alles. zeigen(html|{text}, ereignis, element[, behaelter]) öffnet ihn auch für eigene Tooltips.
  // Optionen: nurIn = nur diese Teile markierbar, tips = eigene Tooltips der Karte (bei offenem Zettel ausgeblendet),
  // aktionen = weitere Teile, die selbst etwas tun (dort kein Zettel), titel = auch der Hinweistext (title) von HTML-Teilen.
  class PebsMarkieren {
    constructor(wurzel, optionen = {}) {
      this.wurzel = wurzel;
      this.opt = optionen;
      this.wartet = new Map(); // aufgeschobenes Neuzeichnen, je Aufruf nur das letzte
      this.zettelEl = null;
      this.tippsBlatt = null;
      try {
        const blatt = new CSSStyleSheet();
        blatt.replaceSync(PebsMarkieren.stil(optionen));
        const neu = [blatt];
        if (optionen.tips) {
          this.tippsBlatt = new CSSStyleSheet();
          this.tippsBlatt.replaceSync(`${optionen.tips} { visibility:hidden !important; }`);
          this.tippsBlatt.disabled = true;
          neu.push(this.tippsBlatt);
        }
        wurzel.adoptedStyleSheets = [...(wurzel.adoptedStyleSheets || []), ...neu];
      } catch (e) {
        /* ältere Browser: ohne eigenen Stil */
      }
      if (!wurzel || typeof wurzel.addEventListener !== "function") return; // ohne echtes DOM (Tests)
      wurzel.addEventListener("pointerdown", (e) => this._runter(e), true);
      wurzel.addEventListener("click", (e) => this._klickVorher(e), true);
      wurzel.addEventListener("click", (e) => this._klickNachher(e));
      PebsMarkieren.global();
    }

    static stil(o) {
      return `${o.nurIn || ":host"} { -webkit-user-select:text; user-select:text; -webkit-touch-callout:default; }
      ${PebsMarkieren.NICHT_MARKIERBAR} { -webkit-user-select:none; user-select:none; }
      input, textarea, [contenteditable]:not([contenteditable="false"]) { -webkit-user-select:text; user-select:text; }
      .pebs-mk-zettel { position:absolute; z-index:30; box-sizing:border-box; min-width:130px; max-width:min(300px, calc(100% - 8px));
        padding:8px 10px 6px; border-radius:10px; border:1px solid var(--divider-color, #ddd); text-align:left; white-space:normal;
        background:var(--card-background-color, var(--ha-card-background, #fff)); color:var(--primary-text-color, #212121);
        box-shadow:0 4px 14px rgba(0,0,0,.22); font-size:.82rem; line-height:1.4; font-weight:normal; letter-spacing:normal;
        -webkit-user-select:text; user-select:text; pointer-events:auto; cursor:auto; }
      .pebs-mk-inhalt { overflow-wrap:anywhere; }
      .pebs-mk-inhalt.pebs-mk-text { white-space:pre-line; }
      .pebs-mk-leiste { display:flex; justify-content:flex-end; gap:6px; margin-top:6px; }
      .pebs-mk-zettel button { all:unset; display:inline-flex; align-items:center; box-sizing:border-box; padding:3px 10px; min-height:26px;
        border-radius:13px; border:1px solid var(--divider-color, #ddd); font:inherit; font-size:.78rem; line-height:1.2;
        color:var(--primary-color, #03a9f4); background:transparent; cursor:pointer; -webkit-user-select:none; user-select:none; }
      .pebs-mk-zettel button:focus-visible { outline:2px solid var(--primary-color, #03a9f4); outline-offset:1px; }
      .pebs-mk-zettel button.pebs-mk-zu { color:var(--secondary-text-color, #727272); }`;
    }

    // Markierter Text in dieser Karte?
    markiert() {
      let s = null;
      try {
        s = this.wurzel.getSelection ? this.wurzel.getSelection() : document.getSelection();
      } catch (e) {
        s = null;
      }
      if (!s || s.isCollapsed || !s.rangeCount || !String(s).trim()) return false;
      const drin = (n) => !!n && (n === this.wurzel.host || this.wurzel.contains(n));
      if (drin(s.anchorNode) || drin(s.focusNode)) return true;
      try {
        const r = s.getComposedRanges ? s.getComposedRanges({ shadowRoots: [this.wurzel] })[0] : null;
        return !!r && (drin(r.startContainer) || drin(r.endContainer));
      } catch (e) {
        return false;
      }
    }

    belegt() {
      if (this.zettelEl && !this.zettelEl.isConnected) this.zettelZu(false);
      return !!this.zettelEl || this.markiert();
    }

    // Am Anfang des Neuzeichnens: if (this._mk.halten(() => this._render())) return; – später kommt jeder Aufruf einmal dran
    halten(weiter) {
      if (!this.belegt()) return false;
      const k = String(weiter);
      this.wartet.delete(k);
      this.wartet.set(k, weiter);
      PebsMarkieren.wartende.add(this);
      return true;
    }

    nachholen() {
      if (PebsMarkieren.unten || this.belegt()) return;
      PebsMarkieren.wartende.delete(this);
      const alle = [...this.wartet.values()];
      this.wartet.clear();
      alle.forEach((f) => {
        try {
          f();
        } catch (e) {
          console.error(e);
        }
      });
    }

    // Knopf antippen beendet die Markierung, damit er wirkt; in Text tippen erledigt der Browser selbst
    _runter(e) {
      if (e.button || !this.markiert()) return;
      let weg = !!this.opt.nurIn;
      for (const el of e.composedPath()) {
        if (el === this.wurzel) break;
        if (!el || el.nodeType !== 1) continue;
        if (el.matches(PebsMarkieren.STEUERUNG)) {
          weg = true;
          break;
        }
        const st = getComputedStyle(el);
        const us = st.userSelect || st.webkitUserSelect;
        if (us && us !== "auto") {
          weg = us === "none";
          break;
        }
      }
      if (weg) {
        try {
          document.getSelection().removeAllRanges();
        } catch (e2) {
          /* nichts */
        }
      }
    }

    // Ende einer Markierung (ziehen, doppelt oder dreifach klicken): nicht auf- und zuklappen oder auswählen
    _klickVorher(e) {
      if (e.button || !this.markiert()) return;
      let zusammenfassung = false;
      for (const el of e.composedPath()) {
        if (el === this.wurzel) break;
        if (!el || el.nodeType !== 1) continue;
        if (el.matches(PebsMarkieren.STEUERUNG)) return;
        if (el.localName === "summary") zusammenfassung = true;
      }
      e.stopImmediatePropagation();
      e.stopPropagation();
      if (zusammenfassung) e.preventDefault();
    }

    _klickNachher(e) {
      if (e.button || this.markiert()) return;
      let quelle = null;
      for (const el of e.composedPath()) {
        if (el === this.wurzel) break;
        if (!el || el.nodeType !== 1) continue;
        if (el.classList.contains("pebs-mk-zettel") || el.matches(PebsMarkieren.AKTION)) return;
        if (this.opt.aktionen && el.matches(this.opt.aktionen)) return;
        if (!quelle) quelle = PebsMarkieren.quelle(el, this.opt.titel);
      }
      if (!quelle) return;
      // erst nach den Klick-Handlern der Karte: zeichnet sie dabei neu, war es eine Aktion – dann kein Zettel
      const pfad = e.composedPath();
      const ort = { clientX: e.clientX, clientY: e.clientY, composedPath: () => pfad };
      setTimeout(() => {
        if (quelle.el.isConnected && !this.markiert()) {
          this.zeigen(quelle.html != null ? quelle.html : { text: quelle.text }, ort, quelle.el);
        }
      }, 0);
    }

    static quelle(el, mitTitel) {
      const tip = el.getAttribute("data-tip");
      if (tip && tip.trim()) return { el, html: tip };
      if (typeof SVGElement !== "undefined" && el instanceof SVGElement) {
        const t = [...el.children].find((k) => k.localName === "title");
        const text = t ? t.textContent.trim() : "";
        if (text) return { el, text };
      }
      const titel = mitTitel ? (el.getAttribute("title") || "").trim() : "";
      return titel ? { el, text: titel } : null;
    }

    // Zettel mit den Werten (html: Text mit HTML der Karte, sonst { text }); behaelter: wohin (auch die Wurzel selbst)
    zeigen(inhaltWert, ereignis, el, behaelter) {
      this.zettelZu(false);
      const pfad = ereignis && ereignis.composedPath ? ereignis.composedPath() : [];
      // Kind ohne eigenes Schatten-DOM (dort würde der Zettel nicht gezeigt), sonst die Wurzel selbst
      const ohne = (x) => x && x.nodeType === 1 && !x.shadowRoot && !/^(style|link|script|template)$/.test(x.localName);
      behaelter = behaelter
        || pfad.find((x) => x && x.localName === "ha-card" && this.wurzel.contains(x))
        || (el && el.closest && el.closest("ha-card"))
        || this.wurzel.querySelector("ha-card")
        || [...this.wurzel.children].find(ohne)
        || this.wurzel;
      const mass = behaelter.host || behaelter; // an der Wurzel selbst: an der Karte messen
      const z = document.createElement("div");
      z.className = "pebs-mk-zettel";
      z.setAttribute("role", "dialog");
      z.setAttribute("aria-label", "Werte");
      z.innerHTML = '<div class="pebs-mk-inhalt"></div><div class="pebs-mk-leiste">'
        + '<button type="button" class="pebs-mk-kopieren">Kopieren</button>'
        + '<button type="button" class="pebs-mk-zu" title="Schließen" aria-label="Schließen">✕</button></div>';
      const inhalt = z.firstElementChild;
      if (typeof inhaltWert === "string") inhalt.innerHTML = inhaltWert;
      else {
        inhalt.textContent = (inhaltWert && inhaltWert.text) || "";
        inhalt.classList.add("pebs-mk-text");
      }
      z.querySelector(".pebs-mk-kopieren").addEventListener("click", async (ev) => {
        ev.stopPropagation();
        const k = ev.currentTarget;
        const ok = await PebsMarkieren.kopieren(inhalt.innerText.trim());
        k.textContent = ok ? "✓ Kopiert" : "✗ Nicht kopiert";
        clearTimeout(k._uhr);
        k._uhr = setTimeout(() => { k.textContent = "Kopieren"; }, 1800);
      });
      z.querySelector(".pebs-mk-zu").addEventListener("click", (ev) => {
        ev.stopPropagation();
        this.zettelZu();
      });
      if (getComputedStyle(mass).position === "static") mass.style.position = "relative";
      behaelter.appendChild(z);
      this.zettelEl = z;
      PebsMarkieren.offen.add(this);
      if (this.tippsBlatt) this.tippsBlatt.disabled = false;
      this._legen(z, mass, ereignis, el);
    }

    _legen(z, b, e, el) {
      const er = el && el.getBoundingClientRect ? el.getBoundingClientRect() : b.getBoundingClientRect();
      const x = e && e.clientX ? e.clientX : er.left + er.width / 2;
      const y = e && e.clientY ? e.clientY : er.top + er.height / 2;
      const br = b.getBoundingClientRect();
      const ox = br.left + b.clientLeft;
      const oy = br.top + b.clientTop;
      const zb = z.offsetWidth;
      const zh = z.offsetHeight;
      const bb = b.clientWidth;
      const bh = b.clientHeight;
      const links = Math.max(4, Math.min(x - ox - zb / 2, bb - zb - 4));
      let oben = y - oy + 16;
      if (oben + zh > bh - 4 && y - oy - zh - 16 >= 4) oben = y - oy - zh - 16;
      const st = getComputedStyle(b);
      const schneidet = st.overflowX !== "visible" || st.overflowY !== "visible";
      if (schneidet && (oben + zh > bh - 2 || oben < 2 || zb > bb - 8)) {
        // Karte zu klein und schneidet ab: über allem am Bildschirm festmachen
        z.style.position = "fixed";
        const fl = Math.max(4, Math.min(x - zb / 2, window.innerWidth - zb - 4));
        const fo = y + 16 + zh > window.innerHeight - 4 ? Math.max(4, y - zh - 16) : y + 16;
        z.style.left = `${fl}px`;
        z.style.top = `${fo}px`;
        const ist = z.getBoundingClientRect(); // ein Vorfahr mit transform verschiebt „fixed“ – ausgleichen
        z.style.left = `${2 * fl - ist.left}px`;
        z.style.top = `${2 * fo - ist.top}px`;
        return;
      }
      z.style.left = `${links}px`;
      z.style.top = `${oben}px`;
    }

    zettelZu(nachholen = true) {
      if (this.zettelEl) this.zettelEl.remove();
      this.zettelEl = null;
      PebsMarkieren.offen.delete(this);
      if (this.tippsBlatt) this.tippsBlatt.disabled = true;
      if (nachholen) PebsMarkieren.spaeter();
    }

    static async kopieren(text) {
      try {
        if (navigator.clipboard && window.isSecureContext) {
          await navigator.clipboard.writeText(text);
          return true;
        }
      } catch (e) {
        /* weiter mit dem alten Weg */
      }
      const feld = document.createElement("textarea");
      feld.value = text;
      feld.setAttribute("readonly", "");
      feld.style.cssText = "position:fixed;top:0;left:0;width:1px;height:1px;opacity:0;";
      document.body.appendChild(feld);
      feld.select();
      let ok = false;
      try {
        ok = document.execCommand("copy");
      } catch (e) {
        ok = false;
      }
      feld.remove();
      return ok;
    }

    static spaeter(ms = 150) {
      clearTimeout(PebsMarkieren.uhr);
      PebsMarkieren.uhr = setTimeout(() => [...PebsMarkieren.wartende].forEach((m) => m.nachholen()), ms);
    }

    static global() {
      if (PebsMarkieren.bereit || typeof document === "undefined" || typeof document.addEventListener !== "function") return;
      PebsMarkieren.bereit = true;
      document.addEventListener("selectionchange", () => PebsMarkieren.spaeter());
      window.addEventListener("pointerdown", (e) => {
        PebsMarkieren.unten = true;
        const pfad = e.composedPath();
        [...PebsMarkieren.offen].forEach((m) => {
          if (!pfad.includes(m.zettelEl)) m.zettelZu();
        });
        // Tipp außerhalb einer wartenden Karte beendet deren Markierung – wo nichts markierbar ist, hebt der Browser
        // sie sonst nicht auf und die Karte bliebe angehalten
        if (!e.button) {
          [...PebsMarkieren.wartende].forEach((m) => {
            if (!pfad.includes(m.wurzel.host) && m.markiert()) {
              try {
                document.getSelection().removeAllRanges();
              } catch (e2) {
                /* nichts */
              }
            }
          });
        }
      }, true);
      const hoch = () => {
        PebsMarkieren.unten = false;
        PebsMarkieren.spaeter(300);
      };
      window.addEventListener("pointerup", hoch, true);
      window.addEventListener("pointercancel", hoch, true);
      window.addEventListener("keydown", (e) => {
        if (e.key === "Escape") [...PebsMarkieren.offen].forEach((m) => m.zettelZu());
      }, true);
    }
  }
  PebsMarkieren.wartende = new Set();
  PebsMarkieren.offen = new Set();
  PebsMarkieren.unten = false;
  PebsMarkieren.LEER = { halten: () => false, zeigen() {}, zettelZu() {}, markiert: () => false };
  PebsMarkieren.STEUERUNG = "button, a[href], input, select, textarea, label, option, [role=tab], [role=link], [role=menuitem], "
    + "[role=option], [role=checkbox], [role=switch], [role=slider], [contenteditable]:not([contenteditable=false]), ha-icon-button, "
    + "ha-button, mwc-button, ha-switch, ha-checkbox, ha-radio, ha-select, ha-textfield, ha-slider, ha-formfield";
  PebsMarkieren.AKTION = `${PebsMarkieren.STEUERUNG}, summary, [role=button], [data-aktion], [data-action], [data-a], [data-tab], [data-pick], [onclick]`;
  PebsMarkieren.NICHT_MARKIERBAR = "button, label, select, option, [role=tab], [role=switch], [role=checkbox], [draggable=true], "
    + "ha-icon, ha-svg-icon, ha-state-icon, ha-icon-button, ha-button, mwc-button, ha-switch, ha-checkbox, ha-radio, ha-slider, ha-select";
  // ------------------------------------------------------------------ Ende „Markieren und kopieren“

  // ------------------------------------------------------------------ Weitergeben (gleich in allen peBs-Karten)
  // Unter Einschätzungen – Befunden, Hinweisen, Empfehlungen, Auswertungen und Antworten von Claude – stehen drei Knöpfe:
  // „Kopieren“ legt Titel und Text in die Zwischenablage (auch ohne HTTPS). „Teilen“ schickt sie an eine App: in der
  // Android-App von Home Assistant über die Android-Auswahl „Teilen mit …“ (ein intent:-Link, den die App an Android
  // weiterreicht), im Browser mit HTTPS über die Teilen-Funktion des Systems, sonst wird kopiert. „Als Aufgabe“ öffnet das
  // Formular „Neue Aufgabe“ von peBs Familienaufgaben vorausgefüllt über der Seite (ohne Familienaufgaben fehlt der Knopf).
  // Angelegte Aufgaben merkt sich peBs Familienaufgaben (ab 1.13.0, Feld „verweis“ = Schlüssel des Eintrags): In der
  // Leiste steht dann auf jedem Gerät „Als Aufgabe angelegt: …“ mit Link (bei älteren Fassungen nur auf diesem Gerät).
  // Karte: PebsWeitergeben.knoepfe(this, { id, titel, text, quelle, tags, aufgabe, notiz, kopieren, betreff }) gibt die
  // Leiste als HTML zurück – id = fester Schlüssel des Eintrags (sonst der Titel), quelle = Name der Integration, aufgabe =
  // Titel der Aufgabe (sonst titel), notiz = Notiz der Aufgabe (sonst Titel, Text und Herkunft), kopieren = nur dieser Text
  // beim Kopieren, frist bzw. geplant = Frist bzw. Termin der Aufgabe (JJJJ-MM-TT; ab peBs Familienaufgaben 1.13.0).
  // Die Klicks fängt der Baustein selbst an this.shadowRoot ab, in der Erfassungsphase – so klappt ein
  // umgebender Klick-Bereich nichts auf oder zu. PebsWeitergeben.text(...teile) setzt Zeilen ohne leere Teile zusammen.
  class PebsWeitergeben {
    static knoepfe(karte, e, opt = {}) {
      if (!karte || !e || !(e.titel || e.text)) return "";
      const k = PebsWeitergeben.schluessel(e);
      PebsWeitergeben.ablegen(karte, k, e);
      PebsWeitergeben.binden(karte);
      const esc = PebsWeitergeben.esc;
      const knopf = (art, icon, text, hinweis) => `<button type="button" class="pebs-wg-knopf" data-pebs-wg="${art}" data-pebs-wg-k="${k}" title="${esc(hinweis)}"><ha-icon icon="${icon}"></ha-icon><span>${text}</span></button>`;
      return `<div class="pebs-wg${opt.klasse ? ` ${esc(opt.klasse)}` : ""}" data-pebs-wg-leiste="${k}">`
        + knopf("kopieren", "mdi:content-copy", "Kopieren", "Text in die Zwischenablage kopieren")
        + knopf("teilen", "mdi:share-variant", "Teilen", "An eine App senden, z. B. WhatsApp oder E-Mail")
        + (PebsWeitergeben.aufgabenDa(karte) ? knopf("aufgabe", "mdi:clipboard-plus-outline", "Als Aufgabe", "Als Aufgabe in peBs Familienaufgaben anlegen – das Formular öffnet sich vorausgefüllt") : "")
        + PebsWeitergeben.angelegtHtml(k) + "</div>";
    }

    // Zeilen zusammensetzen: leere Teile fallen weg, Listen werden aufgelöst
    static text(...teile) {
      return teile.flat(3).map((t) => (t === null || t === undefined || t === false ? "" : String(t).trim())).filter(Boolean).join("\n");
    }

    static schluessel(e) {
      const s = `${e.quelle || ""}|${e.id || e.titel || e.text || ""}`;
      let h = 0x811c9dc5;
      for (let i = 0; i < s.length; i += 1) {
        h ^= s.charCodeAt(i);
        h = Math.imul(h, 0x01000193) >>> 0;
      }
      return `w${h.toString(36)}`;
    }

    static ablegen(karte, k, e) {
      if (!karte.__pebsWg) karte.__pebsWg = new Map();
      const m = karte.__pebsWg;
      m.delete(k);
      m.set(k, e);
      if (m.size > 600) [...m.keys()].slice(0, 300).forEach((alt) => m.delete(alt));
    }

    static binden(karte) {
      const w = karte.shadowRoot;
      if (!w || typeof w.addEventListener !== "function") return;
      if (!w.__pebsWgBlatt) {
        try {
          w.__pebsWgBlatt = new CSSStyleSheet();
          w.__pebsWgBlatt.replaceSync(PebsWeitergeben.STIL);
        } catch (x) {
          w.__pebsWgBlatt = "ohne"; // ältere Browser: ohne eigenen Stil
        }
      }
      // Setzt eine Karte ihre Stile später neu, den eigenen wieder dazunehmen
      if (w.__pebsWgBlatt !== "ohne" && Array.isArray(w.adoptedStyleSheets) && !w.adoptedStyleSheets.includes(w.__pebsWgBlatt)) {
        try {
          w.adoptedStyleSheets = [...w.adoptedStyleSheets, w.__pebsWgBlatt];
        } catch (x) {
          /* ohne eigenen Stil */
        }
      }
      if (!PebsWeitergeben.karten) PebsWeitergeben.karten = new Set();
      PebsWeitergeben.karten.add(karte);
      PebsWeitergeben.verweiseLaden(karte);
      if (w.__pebsWgAn) return;
      w.__pebsWgAn = true;
      w.addEventListener("click", (ev) => {
        const el = ev.target && ev.target.closest ? ev.target.closest("[data-pebs-wg]") : null;
        if (!el) return;
        ev.preventDefault();
        ev.stopPropagation();
        PebsWeitergeben.klick(karte, el);
      }, true);
    }

    static async klick(karte, el) {
      const art = el.dataset.pebsWg;
      if (art === "oeffnen") {
        PebsWeitergeben.navigieren(el.getAttribute("href"));
        return;
      }
      if (el.disabled) return;
      const k = el.dataset.pebsWgK;
      const e = karte.__pebsWg && karte.__pebsWg.get(k);
      if (!e) return;
      if (art === "kopieren") {
        const ok = await PebsWeitergeben.kopieren(PebsWeitergeben.kopierText(e));
        PebsWeitergeben.meldung(karte, el, ok ? "Kopiert" : "Kopieren ging nicht", ok);
      } else if (art === "teilen") {
        await PebsWeitergeben.teilen(karte, el, e);
      } else if (art === "aufgabe") {
        await PebsWeitergeben.alsAufgabe(karte, el, e, k);
      }
    }

    static kopierText(e) {
      if (e.kopieren !== undefined && e.kopieren !== null) return String(e.kopieren);
      return [e.titel, e.text].map((x) => String(x || "").trim()).filter(Boolean).join("\n\n");
    }

    static teilText(e) {
      const teile = [e.titel, e.text].map((x) => String(x || "").trim()).filter(Boolean);
      if (e.quelle) teile.push(`– aus ${e.quelle} (Home Assistant)`);
      return teile.join("\n\n");
    }

    static kuerzen(t, n) {
      const x = String(t || "").trim();
      return x.length <= n ? x : `${x.slice(0, n - 1).trimEnd()}…`;
    }

    // Zwischenablage – ohne HTTPS (lokale Adresse, VPN) gibt es navigator.clipboard nicht, dann über ein Textfeld
    static async kopieren(text) {
      try {
        if (navigator.clipboard && window.isSecureContext) {
          await navigator.clipboard.writeText(text);
          return true;
        }
      } catch (x) {
        /* weiter mit dem alten Weg */
      }
      const feld = document.createElement("textarea");
      feld.value = text;
      feld.setAttribute("readonly", "");
      feld.style.cssText = "position:fixed;top:0;left:0;width:1px;height:1px;opacity:0;";
      document.body.appendChild(feld);
      feld.select();
      try {
        feld.setSelectionRange(0, text.length);
      } catch (x) {
        /* nicht überall nötig */
      }
      let ok = false;
      try {
        ok = document.execCommand("copy");
      } catch (x) {
        ok = false;
      }
      feld.remove();
      return ok;
    }

    // Android-App von Home Assistant (WebView mit der Schnittstelle „externalApp“)
    static androidApp() {
      const ua = (typeof navigator !== "undefined" && navigator.userAgent) || "";
      return !!window.externalApp || (/Android/i.test(ua) && /Home ?Assistant\//i.test(ua));
    }

    // Die WebView der Android-App kennt navigator.share nicht – dort öffnet ein intent:-Link die Auswahl „Teilen mit …“
    static async teilen(karte, el, e) {
      const titel = e.betreff || e.titel || "";
      const text = PebsWeitergeben.teilText(e);
      if (PebsWeitergeben.androidApp()) {
        const k = encodeURIComponent;
        window.location.href = `intent:#Intent;action=android.intent.action.SEND;type=text/plain;S.android.intent.extra.SUBJECT=${k(titel)};S.android.intent.extra.TEXT=${k(text)};end`;
        return;
      }
      if (navigator.share) {
        try {
          await navigator.share({ title: titel, text });
          return;
        } catch (err) {
          if (err && err.name === "AbortError") return; // Auswahl geschlossen
        }
      }
      const ok = await PebsWeitergeben.kopieren(text);
      PebsWeitergeben.meldung(karte, el, ok ? "Kopiert – in der App einfügen" : "Teilen geht hier nicht", ok);
    }

    static aufgabenDa(karte) {
      const h = karte && karte._hass;
      return !!((h && h.services && h.services.familienaufgaben)
        || (typeof customElements !== "undefined" && customElements.get(PebsWeitergeben.FA_KARTE)));
    }

    // Sprunglink zur Aufgabe auf der Seite mit der Karte von peBs Familienaufgaben (Option „Link“ der Integration)
    static faLink(hass, id) {
      const st = (hass && hass.states) || {};
      let s = st["sensor.familienaufgaben"];
      if (!s) {
        const n = Object.keys(st).find((x) => x.startsWith("sensor.familienaufgaben") && "in_planung" in ((st[x] && st[x].attributes) || {}));
        s = n ? st[n] : null;
      }
      const basis = (s && s.attributes && s.attributes.link) || "/familienaufgaben";
      return `${basis}${basis.includes("?") ? "&" : "?"}aufgabe=${encodeURIComponent(id)}`;
    }

    // Formular von peBs Familienaufgaben vorausgefüllt über dieser Seite (ab Familienaufgaben 1.10.0); ältere Fassungen
    // legen nach Rückfrage direkt an. Abbrechen, Schließen oder die Zurück-Taste legen nichts an.
    static async alsAufgabe(karte, el, e, k) {
      const hass = karte._hass;
      const vorlage = {
        titel: PebsWeitergeben.kuerzen(String(e.aufgabe || e.titel || e.text || "").replace(/\s+/g, " "), 120),
        notiz: PebsWeitergeben.kuerzen(e.notiz || PebsWeitergeben.teilText(e), 5000),
        tags: Array.isArray(e.tags) ? e.tags : e.tags ? [e.tags] : [],
        quelle: e.quelle || "",
        verweis: k,
      };
      const tag = (x) => (/^\d{4}-\d{2}-\d{2}$/.test(String(x || "")) ? String(x) : "");
      if (tag(e.frist)) vorlage.frist = tag(e.frist);
      if (tag(e.geplant)) vorlage.geplant = tag(e.geplant);
      const K = typeof customElements !== "undefined" ? customElements.get(PebsWeitergeben.FA_KARTE) : null;
      let r = null;
      el.disabled = true;
      try {
        if (K && typeof K.neueAufgabe === "function") {
          r = await K.neueAufgabe(hass, vorlage); // null = abgebrochen
        } else if (hass && hass.services && hass.services.familienaufgaben && hass.services.familienaufgaben.speichern) {
          // eslint-disable-next-line no-alert
          if (!confirm(`Aufgabe „${vorlage.titel}“ in peBs Familienaufgaben anlegen?`)) return;
          const aufgabe = { titel: vorlage.titel, notiz: vorlage.notiz, tags: vorlage.tags };
          if (vorlage.frist) aufgabe.frist = vorlage.frist;
          if (vorlage.geplant) aufgabe.geplant = vorlage.geplant;
          aufgabe.verweis = k;
          const w = await hass.callWS({ type: "call_service", domain: "familienaufgaben", service: "speichern", service_data: { aufgabe }, return_response: true });
          const a = (w && w.response) || {};
          if (!a.ok || !a.aufgabe) throw new Error(a.fehler || "Speichern ging nicht.");
          r = { id: a.aufgabe.id, titel: a.aufgabe.titel };
          PebsWeitergeben.meldung(karte, el, "Aufgabe angelegt", true);
        } else {
          PebsWeitergeben.meldung(karte, el, "peBs Familienaufgaben fehlt", false);
        }
      } catch (err) {
        PebsWeitergeben.meldung(karte, el, `Ging nicht: ${(err && err.message) || err}`, false);
      } finally {
        el.disabled = false;
      }
      if (r && r.id) {
        const mitVerweis = !!(hass && hass.services && hass.services.familienaufgaben && hass.services.familienaufgaben.verweise);
        PebsWeitergeben.merken(k, { id: r.id, titel: r.titel || vorlage.titel, link: r.link || PebsWeitergeben.faLink(hass, r.id), verweis: mitVerweis });
        PebsWeitergeben.angelegtZeigen(karte, k);
        PebsWeitergeben.verweiseLaden(karte, true);
      }
    }

    // Angelegte Aufgaben aus peBs Familienaufgaben (ab 1.13.0): Verweis → { id, titel, status, link } – für alle Karten
    // der Seite zusammen, höchstens einmal je Minute (sofort = nach dem Anlegen); ohne den Dienst bleibt es beim Gerät
    static async verweiseLaden(karte, sofort = false) {
      const hass = karte && karte._hass;
      if (!hass || !hass.services || !hass.services.familienaufgaben || !hass.services.familienaufgaben.verweise) return;
      const s = PebsWeitergeben.server || (PebsWeitergeben.server = { zeit: 0, laeuft: null, liste: null });
      if (s.laeuft) {
        if (!sofort) return;
        await s.laeuft;
      }
      if (!sofort && Date.now() - s.zeit < 60000) return;
      const start = Date.now();
      s.zeit = start;
      s.laeuft = (async () => {
        try {
          const w = await hass.callWS({ type: "call_service", domain: "familienaufgaben", service: "verweise", service_data: {}, return_response: true });
          const v = w && w.response && w.response.verweise;
          if (v && typeof v === "object") {
            s.liste = v;
            s.stand = start;
          }
        } catch (x) {
          /* ohne Liste: nur, was dieses Gerät sich gemerkt hat */
        }
      })();
      await s.laeuft;
      s.laeuft = null;
      for (const k of [...PebsWeitergeben.karten || []]) {
        if (!k.isConnected) PebsWeitergeben.karten.delete(k);
        else if (k.shadowRoot && typeof k.shadowRoot.querySelectorAll === "function") {
          k.shadowRoot.querySelectorAll("[data-pebs-wg-leiste]").forEach((l) => PebsWeitergeben.angelegtZeigen(k, l.dataset.pebsWgLeiste));
        }
      }
    }

    // Aufgabe zu einem Eintrag: aus peBs Familienaufgaben (jedes Gerät), sonst was sich dieses Gerät gemerkt hat
    static angelegt(k) {
      const liste = PebsWeitergeben.server && PebsWeitergeben.server.liste;
      const a = liste && liste[k];
      if (a && a.id) return { id: a.id, titel: a.titel, link: a.link, erledigt: a.status === "erledigt" };
      const g = PebsWeitergeben.gemerkt()[k] || null;
      // mit Verweis angelegt, laut der Liste (geholt nach dem Anlegen) aber nicht mehr da: inzwischen gelöscht
      if (g && g.verweis && liste && (PebsWeitergeben.server.stand || 0) > (g.zeit || 0)) return null;
      return g;
    }

    // Angelegte Aufgaben je Eintrag – nur auf diesem Gerät (Browser bzw. App)
    static gemerkt() {
      if (!PebsWeitergeben.liste) {
        let d = {};
        try {
          d = JSON.parse(window.localStorage.getItem(PebsWeitergeben.SPEICHER) || "{}") || {};
        } catch (x) {
          d = {};
        }
        PebsWeitergeben.liste = d && typeof d === "object" ? d : {};
      }
      return PebsWeitergeben.liste;
    }

    static merken(k, a) {
      PebsWeitergeben.liste = null; // andere Karten haben vielleicht inzwischen etwas gemerkt
      const d = PebsWeitergeben.gemerkt();
      d[k] = { ...a, zeit: Date.now() };
      const alle = Object.entries(d);
      if (alle.length > 300) alle.sort((x, y) => (x[1].zeit || 0) - (y[1].zeit || 0)).slice(0, alle.length - 300).forEach(([n]) => delete d[n]);
      try {
        window.localStorage.setItem(PebsWeitergeben.SPEICHER, JSON.stringify(d));
      } catch (x) {
        /* ohne Speicher nur bis zum Neuladen */
      }
    }

    static angelegtHtml(k) {
      const a = PebsWeitergeben.angelegt(k);
      if (!a || !a.link) return "";
      const esc = PebsWeitergeben.esc;
      return `<span class="pebs-wg-angelegt"><ha-icon icon="mdi:clipboard-check-outline"></ha-icon><span>Als Aufgabe angelegt: <a href="${esc(a.link)}" data-pebs-wg="oeffnen" title="In peBs Familienaufgaben öffnen">${esc(a.titel || "öffnen")}</a>${a.erledigt ? " · erledigt" : ""}</span></span>`;
    }

    static angelegtZeigen(karte, k) {
      const w = karte.shadowRoot;
      if (!w || typeof w.querySelectorAll !== "function") return;
      w.querySelectorAll(`[data-pebs-wg-leiste="${k}"]`).forEach((l) => {
        const alt = l.querySelector(".pebs-wg-angelegt");
        if (alt) alt.remove();
        l.insertAdjacentHTML("beforeend", PebsWeitergeben.angelegtHtml(k));
      });
    }

    // Kurze Rückmeldung am Knopf (ist er inzwischen neu gezeichnet, am neuen)
    static meldung(karte, el, text, ok = true) {
      const w = karte.shadowRoot;
      if (el && !el.isConnected && w && typeof w.querySelector === "function") {
        el = w.querySelector(`[data-pebs-wg="${el.dataset.pebsWg}"][data-pebs-wg-k="${el.dataset.pebsWgK}"]`) || el;
      }
      if (!el || !el.isConnected) return;
      if (el.__pebsWgVorher === undefined) el.__pebsWgVorher = el.innerHTML;
      el.innerHTML = `<ha-icon icon="${ok ? "mdi:check" : "mdi:alert-circle-outline"}"></ha-icon><span>${PebsWeitergeben.esc(text)}</span>`;
      el.classList.toggle("pebs-wg-ok", !!ok);
      el.classList.toggle("pebs-wg-fehler", !ok);
      clearTimeout(el.__pebsWgUhr);
      el.__pebsWgUhr = setTimeout(() => {
        el.innerHTML = el.__pebsWgVorher;
        el.__pebsWgVorher = undefined;
        el.classList.remove("pebs-wg-ok", "pebs-wg-fehler");
      }, 2500);
    }

    static navigieren(pfad) {
      if (!pfad) return;
      if (/^https?:/i.test(pfad)) {
        window.open(pfad, "_blank", "noopener");
        return;
      }
      window.history.pushState(null, "", pfad);
      window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } }));
    }

    static esc(s) {
      return String(s === null || s === undefined ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
    }
  }
  PebsWeitergeben.FA_KARTE = "familienaufgaben-karte";
  PebsWeitergeben.SPEICHER = "pebs-weitergeben-aufgaben";
  PebsWeitergeben.liste = null;
  PebsWeitergeben.server = null; // angelegte Aufgaben laut peBs Familienaufgaben (für alle Karten der Seite)
  PebsWeitergeben.karten = null; // Karten mit Leisten – nach dem Laden der Liste die Hinweise auffrischen
  PebsWeitergeben.STIL = `.pebs-wg { display:flex; flex-wrap:wrap; align-items:center; gap:6px; margin:8px 0 2px; }
    .pebs-wg .pebs-wg-knopf.pebs-wg-knopf { all:unset; box-sizing:border-box; display:inline-flex; align-items:center; gap:5px; min-height:30px;
      padding:4px 12px; margin:0; border-radius:16px; border:1px solid var(--divider-color, #ddd); font:inherit; font-size:.85rem; line-height:1.2;
      white-space:nowrap; color:var(--primary-color, #03a9f4); background:transparent; cursor:pointer; -webkit-user-select:none; user-select:none; }
    .pebs-wg .pebs-wg-knopf.pebs-wg-knopf ha-icon { --mdc-icon-size:18px; width:18px; height:18px; display:inline-flex; flex:none; margin:0; color:inherit; }
    .pebs-wg .pebs-wg-knopf.pebs-wg-knopf:hover { background:rgba(var(--rgb-primary-color, 3, 169, 244), .08); }
    .pebs-wg .pebs-wg-knopf.pebs-wg-knopf:focus-visible { outline:2px solid var(--primary-color, #03a9f4); outline-offset:1px; }
    .pebs-wg .pebs-wg-knopf.pebs-wg-knopf[disabled] { opacity:.55; cursor:progress; }
    .pebs-wg .pebs-wg-knopf.pebs-wg-knopf.pebs-wg-ok { color:var(--success-color, #43a047); border-color:currentColor; }
    .pebs-wg .pebs-wg-knopf.pebs-wg-knopf.pebs-wg-fehler { color:var(--error-color, #db4437); border-color:currentColor; white-space:normal; }
    .pebs-wg .pebs-wg-angelegt { flex-basis:100%; display:flex; align-items:center; gap:6px; font-size:.82rem; color:var(--secondary-text-color, #727272); }
    .pebs-wg .pebs-wg-angelegt ha-icon { --mdc-icon-size:16px; width:16px; height:16px; display:inline-flex; flex:none; margin:0; color:var(--success-color, #43a047); }
    .pebs-wg .pebs-wg-angelegt a { color:var(--primary-color, #03a9f4); cursor:pointer; text-decoration:none; }
    @media print { .pebs-wg { display:none !important; } }`;
  // ------------------------------------------------------------------ Ende „Weitergeben“

  // ------------------------------------------------------------------ Verbund (gleich in allen peBs-Karten)
  // peBs-Verbund: Unter jedem Eintrag (Meldung, Hinweis, Aufgabe, Frage …) steht eingeklappt eine Kurzzeile „Dazu in
  // anderen Integrationen: …“ – was die Zentrale im peBs Assistenten (Dienst zusammenhang, ab Assistent 1.69.0) zu
  // diesem Eintrag in den anderen peBs-Integrationen findet: dieselbe Sache dort (mit Stand), Buchungen, Bestellungen,
  // Dokumente, Mails, Claude-Fragen und Aufgaben. Antippen klappt alles auf, „Öffnen“ springt zum Eintrag. Wurde
  // dieselbe Sache woanders erledigt, steht darunter „Erledigt in … am …“. Ohne die Zentrale fehlt die Zeile; findet
  // sie nichts, auch.
  // Karte: PebsVerbund.html(karte, { herkunft, id, schluessel, bezuege }) gibt die Zeile als HTML zurück – herkunft =
  // Domain der Integration, id = Kennung des Eintrags dort, schluessel = Schlüssel aus „Weitergeben“
  // (PebsWeitergeben.schluessel, daran hängen Claude-Fragen und Aufgaben), bezuege = Liste „art:wert“ (buchung:…,
  // vertrag:…, bestellnr:…, vertragsnr:…, paperless:…, mail:…; Beschreibung in docs/verbund.md im Repo
  // peBs-Assistent). Die Kurzzeilen aller gezeigten Einträge holt der Baustein gesammelt mit einem Aufruf kurz nach
  // dem Zeichnen (gemerkt PebsVerbund.MERKEN_MS), das Aufgeklappte beim Antippen. Er zeichnet nur seine eigene Zeile
  // neu – die Karte muss dafür nichts tun. Klicks fängt er an this.shadowRoot ab (Erfassungsphase).
  class PebsVerbund {
    static html(karte, e) {
      if (!karte || !e || !e.herkunft || !e.id || !PebsVerbund.da(karte)) return "";
      const k = PebsVerbund.schluessel(e);
      PebsVerbund.eintraege.set(k, {
        herkunft: String(e.herkunft), id: String(e.id), schluessel: e.schluessel ? String(e.schluessel) : "",
        bezuege: (Array.isArray(e.bezuege) ? e.bezuege : []).map(String).slice(0, 80),
      });
      PebsVerbund.binden(karte);
      PebsVerbund.planen(karte, k);
      return `<div class="pebs-vb" data-pebs-vb="${k}">${PebsVerbund.zeile(k)}</div>`;
    }

    static da(karte) {
      const s = karte && karte._hass && karte._hass.services;
      return !!(s && s.pebs_assistent && s.pebs_assistent.zusammenhang);
    }

    static schluessel(e) {
      const s = `${e.herkunft}|${e.id}`;
      let h = 0x811c9dc5;
      for (let i = 0; i < s.length; i += 1) {
        h ^= s.charCodeAt(i);
        h = Math.imul(h, 0x01000193) >>> 0;
      }
      return `v${h.toString(36)}`;
    }

    // Kurzzeile (zugeklappt) bzw. alles (aufgeklappt)
    static zeile(k) {
      const esc = PebsVerbund.esc;
      const r = PebsVerbund.cache.get(k);
      if (!r || !r.daten) return "";
      const d = r.daten;
      const erledigt = d.erledigt && d.erledigt.text
        ? `<div class="pebs-vb-erledigt"><ha-icon icon="mdi:check-circle-outline"></ha-icon><span>${esc(d.erledigt.text)}</span></div>` : "";
      if (!d.anzahl) return erledigt;
      const auf = PebsVerbund.offen.has(k);
      const kopf = `<div class="pebs-vb-kopf" data-pebs-vb-auf="${k}" role="button" tabindex="0" title="${auf ? "Zuklappen" : "Alles zeigen, was die anderen peBs-Integrationen dazu wissen"}">`
        + `<ha-icon icon="mdi:link-variant"></ha-icon><span><b>Dazu in anderen Integrationen:</b> ${esc(d.kurz || `${d.anzahl} Treffer`)}</span>`
        + `<ha-icon class="pebs-vb-pfeil" icon="mdi:chevron-${auf ? "up" : "down"}"></ha-icon></div>`;
      return kopf + erledigt + (auf ? `<div class="pebs-vb-inhalt">${PebsVerbund.voll(k)}</div>` : "");
    }

    static voll(k) {
      const esc = PebsVerbund.esc;
      const r = PebsVerbund.cache.get(k);
      const v = r && r.voll;
      if (!v) return `<div class="pebs-vb-klein">${r && r.vollFehler ? esc(r.vollFehler) : "Wird geladen …"}</div>`;
      const gruppen = v.gruppen || [];
      if (!gruppen.length) return `<div class="pebs-vb-klein">Nichts mehr gefunden.</div>`;
      return gruppen.map((g) => `<div class="pebs-vb-gruppe"><div class="pebs-vb-gname">${g.icon ? `<ha-icon icon="${esc(g.icon)}"></ha-icon>` : ""}${esc(g.name || g.domain || "")}</div>`
        + (g.treffer || []).map((t) => {
          const stand = t.status_text ? `<span class="pebs-vb-stand${t.status && t.status !== "offen" ? " zu" : ""}">${esc(t.status_text)}</span>` : "";
          const link = t.link && t.link.pfad ? `<a href="#" data-pebs-vb-link="${esc(t.link.pfad)}" title="Dort öffnen">Öffnen</a>` : "";
          return `<div class="pebs-vb-treffer"><div class="pebs-vb-titel">${esc(t.titel || "")}${stand}${link}</div>${t.text ? `<div class="pebs-vb-text">${esc(t.text)}</div>` : ""}</div>`;
        }).join("") + "</div>").join("");
    }

    // Kurzzeilen gesammelt holen: alle Einträge der Karte ohne frische Antwort mit einem Aufruf
    static planen(karte, k) {
      const r = PebsVerbund.cache.get(k);
      if (r && (r.laedt || Date.now() - r.zeit < PebsVerbund.MERKEN_MS)) return;
      PebsVerbund.wartend.add(k);
      PebsVerbund.karteZuletzt = karte;
      clearTimeout(PebsVerbund.uhr);
      PebsVerbund.uhr = setTimeout(() => PebsVerbund.laden(), 80);
    }

    static async laden() {
      const karte = PebsVerbund.karteZuletzt;
      const hass = karte && karte._hass;
      const keys = [...PebsVerbund.wartend].slice(0, 120);
      PebsVerbund.wartend.clear();
      if (!hass || typeof hass.callWS !== "function" || !keys.length) return;
      const liste = keys.map((k) => ({ ref: k, ...PebsVerbund.eintraege.get(k) })).filter((e) => e.herkunft);
      keys.forEach((k) => PebsVerbund.cache.set(k, { ...(PebsVerbund.cache.get(k) || {}), laedt: true, zeit: Date.now() }));
      let antwort = null;
      try {
        const w = await hass.callWS({ type: "call_service", domain: "pebs_assistent", service: "zusammenhang", service_data: { eintraege: liste }, return_response: true });
        antwort = (w && w.response && w.response.eintraege) || {};
      } catch (x) {
        antwort = {};
      }
      keys.forEach((k) => {
        const alt = PebsVerbund.cache.get(k) || {};
        PebsVerbund.cache.set(k, { ...alt, laedt: false, zeit: Date.now(), daten: antwort[k] || { anzahl: 0 }, voll: alt.voll && antwort[k] ? alt.voll : null });
        PebsVerbund.zeichnen(k);
      });
    }

    static async vollLaden(karte, k) {
      const hass = karte && karte._hass;
      const e = PebsVerbund.eintraege.get(k);
      if (!hass || !e) return;
      try {
        const w = await hass.callWS({ type: "call_service", domain: "pebs_assistent", service: "zusammenhang", service_data: { eintraege: [{ ref: k, ...e }], voll: true }, return_response: true });
        const d = w && w.response && w.response.eintraege && w.response.eintraege[k];
        const alt = PebsVerbund.cache.get(k) || {};
        PebsVerbund.cache.set(k, { ...alt, daten: d || alt.daten, voll: d || { gruppen: [] }, vollFehler: "", zeit: Date.now() });
      } catch (x) {
        const alt = PebsVerbund.cache.get(k) || {};
        PebsVerbund.cache.set(k, { ...alt, vollFehler: `Nicht geladen: ${x.message || x}` });
      }
      PebsVerbund.zeichnen(k);
    }

    // nur die eigene Zeile neu zeichnen – in allen Karten, die sie zeigen
    static zeichnen(k) {
      for (const karte of PebsVerbund.karten) {
        const w = karte.shadowRoot;
        if (!w || typeof w.querySelectorAll !== "function") continue;
        w.querySelectorAll(`[data-pebs-vb="${k}"]`).forEach((el) => { el.innerHTML = PebsVerbund.zeile(k); });
      }
    }

    static binden(karte) {
      PebsVerbund.karten.add(karte);
      const w = karte.shadowRoot;
      if (!w || typeof w.addEventListener !== "function") return;
      if (!w.__pebsVbBlatt) {
        try {
          w.__pebsVbBlatt = new CSSStyleSheet();
          w.__pebsVbBlatt.replaceSync(PebsVerbund.STIL);
        } catch (x) {
          w.__pebsVbBlatt = "ohne";
        }
      }
      if (w.__pebsVbBlatt !== "ohne" && Array.isArray(w.adoptedStyleSheets) && !w.adoptedStyleSheets.includes(w.__pebsVbBlatt)) {
        try {
          w.adoptedStyleSheets = [...w.adoptedStyleSheets, w.__pebsVbBlatt];
        } catch (x) {
          /* ohne eigenen Stil */
        }
      }
      if (w.__pebsVbAn) return;
      w.__pebsVbAn = true;
      const handeln = (ev) => {
        const t = ev.target && ev.target.closest ? ev.target : null;
        if (!t) return;
        const link = t.closest("[data-pebs-vb-link]");
        const auf = link ? null : t.closest("[data-pebs-vb-auf]");
        if (!link && !auf) return;
        if (ev.type === "keydown" && ev.key !== "Enter" && ev.key !== " ") return;
        ev.preventDefault();
        ev.stopPropagation();
        if (link) {
          PebsVerbund.navigieren(link.dataset.pebsVbLink);
          return;
        }
        const k = auf.dataset.pebsVbAuf;
        if (PebsVerbund.offen.has(k)) PebsVerbund.offen.delete(k);
        else {
          PebsVerbund.offen.add(k);
          const r = PebsVerbund.cache.get(k);
          if (!r || !r.voll) PebsVerbund.vollLaden(karte, k);
        }
        PebsVerbund.zeichnen(k);
      };
      w.addEventListener("click", handeln, true);
      w.addEventListener("keydown", handeln, true);
    }

    static navigieren(pfad) {
      if (!pfad) return;
      window.history.pushState(null, "", pfad);
      window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } }));
    }

    // nach einer eigenen Antwort (Erledigt, Ignorieren …): Kurzzeilen neu holen
    static vergessen() {
      PebsVerbund.cache.clear();
    }

    static esc(s) {
      return String(s === null || s === undefined ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
    }
  }
  PebsVerbund.MERKEN_MS = 120000;
  PebsVerbund.eintraege = new Map(); // Schlüssel → { herkunft, id, schluessel, bezuege }
  PebsVerbund.cache = new Map(); // Schlüssel → { zeit, laedt, daten, voll, vollFehler }
  PebsVerbund.offen = new Set();
  PebsVerbund.wartend = new Set();
  PebsVerbund.karten = new Set();
  PebsVerbund.karteZuletzt = null;
  PebsVerbund.uhr = null;
  PebsVerbund.STIL = `.pebs-vb { margin:6px 0 0; font-size:.85rem; line-height:1.35; }
    .pebs-vb:empty { display:none; }
    .pebs-vb .pebs-vb-kopf { display:flex; align-items:flex-start; gap:6px; padding:5px 8px; border-radius:8px; cursor:pointer;
      border:1px dashed var(--divider-color, #ddd); color:var(--secondary-text-color, #727272); -webkit-user-select:none; user-select:none; }
    .pebs-vb .pebs-vb-kopf:hover { background:rgba(var(--rgb-primary-color, 3, 169, 244), .06); }
    .pebs-vb .pebs-vb-kopf:focus-visible { outline:2px solid var(--primary-color, #03a9f4); outline-offset:1px; }
    .pebs-vb .pebs-vb-kopf b { color:var(--primary-text-color, #212121); font-weight:600; }
    .pebs-vb .pebs-vb-kopf > span { flex:1; min-width:0; overflow-wrap:anywhere; }
    .pebs-vb ha-icon { --mdc-icon-size:16px; width:16px; height:16px; display:inline-flex; flex:none; margin:1px 0 0; }
    .pebs-vb .pebs-vb-kopf > ha-icon:first-child { color:var(--primary-color, #03a9f4); }
    .pebs-vb .pebs-vb-erledigt { display:flex; align-items:center; gap:6px; margin:4px 2px 0; color:var(--success-color, #43a047); font-size:.82rem; }
    .pebs-vb .pebs-vb-inhalt { margin:4px 0 0 10px; padding-left:10px; border-left:2px solid var(--divider-color, #ddd); display:flex; flex-direction:column; gap:8px; }
    .pebs-vb .pebs-vb-gname { display:flex; align-items:center; gap:5px; font-weight:600; font-size:.8rem; color:var(--secondary-text-color, #727272);
      text-transform:none; margin-bottom:2px; }
    .pebs-vb .pebs-vb-treffer { padding:3px 0; }
    .pebs-vb .pebs-vb-titel { display:flex; flex-wrap:wrap; align-items:baseline; gap:6px; color:var(--primary-text-color, #212121); overflow-wrap:anywhere; }
    .pebs-vb .pebs-vb-titel a { color:var(--primary-color, #03a9f4); text-decoration:none; font-size:.8rem; cursor:pointer; }
    .pebs-vb .pebs-vb-text { font-size:.8rem; color:var(--secondary-text-color, #727272); white-space:pre-line; overflow-wrap:anywhere; }
    .pebs-vb .pebs-vb-stand { font-size:.72rem; padding:0 6px; border-radius:8px; border:1px solid var(--warning-color, #ffa600); color:var(--warning-color, #ffa600); }
    .pebs-vb .pebs-vb-stand.zu { border-color:var(--success-color, #43a047); color:var(--success-color, #43a047); }
    .pebs-vb .pebs-vb-klein { font-size:.8rem; color:var(--secondary-text-color, #727272); }
    @media print { .pebs-vb { display:none !important; } }`;
  // ------------------------------------------------------------------ Ende „Verbund“

  class HausanalyseKarte extends HTMLElement {
    // Rückmeldung beim Speichern (Knopf blinkt, dann ✓ oder ✗)
    get _sp() {
      if (!this.__sp) this.__sp = new PebsSpeichern(this.shadowRoot);
      return this.__sp;
    }

    constructor() {
      super();
      this.attachShadow({ mode: "open" });
      PebsPosition.anbinden(this.shadowRoot);
      this._mk = new PebsMarkieren(this.shadowRoot);
      PebsLeeren.anbinden(this.shadowRoot); // ✕ zum Leeren in allen Eingabe- und Suchfeldern
      PebsAktualisieren.anbinden(this.shadowRoot); // animierte Aktualisieren-Knöpfe
      this._offen = new Map();
      this._schluessel = "";
      this._laedt = false;
      this._verlauf = null;
      this._verlaufLaedt = false;
      this._verlaufFehler = "";
      this._nurBeendet = false;
      this._entwuerfe = new Map();
      this._spaeter = false;
      this._geraetMeldung = null;
      this._mt = null; // Mess-Solltemperatur nach − / +, bis Home Assistant den neuen Wert meldet
      this._mtUhr = null;
      this._mtFrist = null;
      // Rückfragen an Claude: Antwort des Dienstes rueckfragen, geladener Stand, Entwürfe je Bezug, neue Antworten
      this._rf = null;
      this._rfStand = undefined;
      this._rfLaedt = false;
      this._rfNochmal = false;
      this._rfFehler = "";
      this._rfEntwurf = {};
      this._rfMeldung = null;
      this._rfAntwortAuf = new Set(); // „Ort|Rückfrage“, unter denen das Feld „Antworten“ offen ist
      this._neuGezeigt = new Set(); // beim Ansehen neu – bleiben grün umrandet, bis die Seite neu geladen wird
      this._gelesenGesendet = new Set();
    }

    /** Wird gerade in ein Eingabefeld getippt? Dann nicht neu zeichnen (sonst ginge der Text verloren). */
    _tippt() {
      const aktiv = this.shadowRoot && this.shadowRoot.activeElement;
      return !!aktiv && (aktiv.tagName === "TEXTAREA" || (aktiv.tagName === "INPUT" && aktiv.type !== "file"));
    }

    static getStubConfig() {
      return { titel: "Hausanalyse" };
    }

    static getConfigElement() {
      return document.createElement(`${TYP}-editor`);
    }

    setConfig(config) {
      this._cfg = { messung: true, verlauf: true, rueckfragen: true, ...(config || {}) };
      this._schluessel = "";
      if (this._hass) this._zeichnen();
    }

    getCardSize() {
      return this._cfg && this._cfg.nur_messtemperatur ? 2 : 8;
    }

    getGridOptions() {
      return this._cfg && this._cfg.nur_messtemperatur ? { columns: 6, rows: "auto", min_columns: 4 } : {};
    }

    set hass(hass) {
      this._hass = hass;
      const nurMt = !!(this._cfg && this._cfg.nur_messtemperatur);
      const teile = nurMt ? [MESSTEMP] : [STATUS, MESSUNG];
      if (!nurMt) {
        const s = hass.states[STATUS];
        for (const b of (s && s.attributes.bereiche) || []) teile.push(b.entity_id);
        const m = hass.states[MESSUNG];
        for (const p of (m && m.attributes.messpunkte) || []) if (p.fuehler) teile.push(p.fuehler);
      }
      const schluessel = teile.map((e) => (hass.states[e] ? hass.states[e].last_updated : "-")).join("|");
      if (schluessel !== this._schluessel) {
        this._schluessel = schluessel;
        this._rfPruefen();
        if (this._tippt()) {
          this._spaeter = true;
          return;
        }
        this._zeichnen();
        // offener Verlauf: nach neuen Analysen nachladen (höchstens alle 10 Minuten)
        if (this._verlauf && this._istOffen("verlauf", false) && Date.now() - this._verlauf.geladen > 10 * 60 * 1000) {
          this._verlaufLaden(this._verlauf.tage);
        }
      }
    }

    _zustand(eid) {
      return this._hass && this._hass.states[eid];
    }

    _istOffen(k, standard) {
      return this._offen.has(k) ? this._offen.get(k) : standard;
    }

    async _verlaufLaden(tage) {
      if (this._verlaufLaedt || !this._hass) return;
      this._verlaufLaedt = true;
      this._verlaufFehler = "";
      this._zeichnen();
      try {
        const antwort = await this._hass.callWS({
          type: "call_service", domain: DOMAIN, service: "verlauf", service_data: { tage }, return_response: true,
        });
        const r = (antwort && antwort.response) || {};
        this._verlauf = { tage, eintraege: r.eintraege || [], gespeichert: r.gespeichert || 0, aeltester: r.aeltester, geladen: Date.now() };
      } catch (err) {
        this._verlaufFehler = err && err.message ? err.message : String(err);
      }
      this._verlaufLaedt = false;
      this._zeichnen();
    }

    // still: kein Fenster bei einem Fehler – der Fehler steht dann in this._letzterFehler (z. B. unter dem Knopf)
    async _dienst(name, daten, still = false) {
      try {
        await this._hass.callService(DOMAIN, name, daten || {});
        return true;
      } catch (err) {
        this._letzterFehler = `Fehler: ${err && err.message ? err.message : err}`;
        // eslint-disable-next-line no-alert
        if (!still) alert(this._letzterFehler);
        return false;
      }
    }

    _zeichnen() {
      if (this._mk.halten(() => this._zeichnen())) return;
      if (!this._hass || !this._cfg) return;
      if (this._cfg.nur_messtemperatur) {
        this.shadowRoot.innerHTML = `<style>${STIL}</style>${this._messtempHtml()}`;
        this._verbinden();
        return;
      }
      const status = this._zustand(STATUS);
      const cfg = this._cfg;
      let html = `<style>${STIL}</style><ha-card>`;
      if (!status) {
        html += `<div class="leer">peBs Hausanalyse Live ist noch nicht eingerichtet oder lädt gerade.</div></ha-card>`;
        this.shadowRoot.innerHTML = html;
        return;
      }
      const a = status.attributes || {};
      const st = status.state;
      if (!cfg.nur_messung) {
        const titel = cfg.titel || "Hausanalyse";
        const symbol = st === "alarm" ? "mdi:home-alert" : st === "warnung" ? "mdi:home-alert-outline" : st === "hinweis" ? "mdi:home-edit-outline" : "mdi:home-heart";
        html += `<div class="kopf"><ha-icon class="status" icon="${symbol}" style="color:${FARBE[st] || FARBE.info}"></ha-icon>`
          + `<div class="text"><div class="titel">${esc(titel)}</div><div class="zus">${esc(a.zusammenfassung || "Noch keine Analyse – die erste läuft kurz nach dem Start.")}</div>`
          + `<div class="stand">Stand ${esc(zeit(a.letzte_analyse))}${a.naechste_analyse ? ` · nächste ${esc(zeit(a.naechste_analyse))}` : ""}</div></div>`
          + `<button class="icon" data-aktion="analysieren" data-pebs-ak title="Jetzt analysieren"><ha-icon icon="mdi:refresh"></ha-icon></button></div>`;
        html += this._hilfeAllgemein() + this._hilfeBefunde();
        if (cfg.rueckfragen !== false) html += this._rfBereichHtml();
        const bereiche = ordnen(a.bereiche, cfg.bereiche, cfg.nur_auffaellig);
        if (!bereiche.length && cfg.nur_auffaellig) html += `<div class="leer">Nichts Auffälliges.</div>`;
        for (const b of bereiche) html += this._bereichHtml(b);
        if (cfg.verlauf !== false) html += this._verlaufHtml(a.bereiche);
      }
      const zeigeMessung = cfg.nur_messung || (cfg.messung !== false && !(Array.isArray(cfg.bereiche) && cfg.bereiche.length && !cfg.bereiche.includes("messung")));
      if (zeigeMessung) html += this._messungHtml();
      html += `</ha-card>`;
      this.shadowRoot.innerHTML = html;
      this._verbinden();
    }

    /* Zugeklappte Erklärung; ob offen oder zu, bleibt beim Neuzeichnen erhalten. Leere Punkte (false, "") fallen weg. */
    _hilfe(key, titel, punkte, nachsatz = "") {
      if (!this._hilfeOffen) {
        this._hilfeOffen = new Set();
        const wurzel = this.shadowRoot || this;
        // Der Klick merkt den neuen Zustand sofort (falls gleich neu gezeichnet wird), „toggle“ gleicht danach ab.
        if (typeof wurzel.addEventListener === "function") wurzel.addEventListener("click", (ev) => {
          const d = ev.target.closest ? ev.target.closest("summary")?.parentElement : null;
          if (d?.dataset?.hilfe) { if (d.open) this._hilfeOffen.delete(d.dataset.hilfe); else this._hilfeOffen.add(d.dataset.hilfe); }
        }, true);
        if (typeof wurzel.addEventListener === "function") wurzel.addEventListener("toggle", (ev) => {
          const d = ev.target;
          if (d?.dataset?.hilfe) { if (d.open) this._hilfeOffen.add(d.dataset.hilfe); else this._hilfeOffen.delete(d.dataset.hilfe); }
        }, true);
      }
      return `<details class="pebs-hilfe" data-hilfe="${key}"${this._hilfeOffen.has(key) ? " open" : ""}><summary><ha-icon icon="mdi:help-circle-outline"></ha-icon><span>${titel}</span><ha-icon class="pebs-hilfe-pfeil" icon="mdi:chevron-down"></ha-icon></summary><div class="pebs-hilfe-text"><ul>${punkte.filter(Boolean).map((p) => `<li>${p}</li>`).join("")}</ul>${nachsatz ? `<p>${nachsatz}</p>` : ""}</div></details>`;
    }

    _hilfeAllgemein() {
      return this._hilfe("allgemein", "Wichtig zu wissen", [
        "<b>Aufgaben und Fragen schließen sich mit (peBs-Verbund, neu in 1.19):</b> Hast du zu einem Befund „Als Aufgabe“ oder „Claude fragen“ genutzt, hakt peBs Familienaufgaben die Aufgabe ab und die Claude-Frage wird abgelegt, sobald du den Befund mit „So gewollt“ oder „Geändert“ beantwortest – „Zurücksetzen“ öffnet die Aufgabe wieder. Unter jedem Befund steht zugeklappt „Dazu in anderen Integrationen“ mit Aufgabe und Frage samt Stand.",
        "Jede Stunde analysiert die Integration das ganze Haus: Wärmepumpe, Heizkörper und Räume, Strom, PV und Akku, Wallbox und E-Auto, Haushaltsgeräte, Licht, Fenster und Messwerte. ⟳ startet sofort eine Analyse.",
        "Verglichen wird mit deinen eigenen Vortagen – wetterbereinigt – und mit ähnlichen Haushalten. Woher ein Vergleichswert kommt (z. B. Stromspiegel, Heizspiegel, Feldtest Wärmepumpen), steht beim Befund.",
        "Kosten rechnet die Analyse mit deinem Strompreis; wo Sonnenstrom im Spiel ist, mit der entgangenen Einspeisevergütung.",
        "Was an Zählern und Sensoren fehlt, wird ausgelassen. Welche genutzt werden, legst du unter Einstellungen → Geräte &amp; Dienste → peBs Hausanalyse Live → Konfigurieren fest.",
        "Bereiche mit Warnung oder Störung sind beim Öffnen aufgeklappt, die übrigen zu.",
        "<b>Rückfragen an Claude</b> – allgemein, zu jedem Bereich, jedem Befund und zur Heizkörper-Messung – beantwortet die Claude-Aufgabe des peBs Assistenten. Claude liest dafür die Analyse und die Messwerte (nur lesen) und ändert nichts selbst; Einzelheiten stehen bei „Rückfragen an Claude“. Unter der neuesten Antwort steht <b>Antworten</b> (neu in 1.18): Das Feld öffnet sich direkt darunter.",
        "<b>Weitergeben:</b> Unter jedem Befund (auch im Verlauf), unter dem Ergebnis der Heizkörper-Messung und unter jeder Antwort von Claude stehen <b>Kopieren</b>, <b>Teilen</b> (an eine App, z. B. WhatsApp oder E-Mail – in der Android-App von Home Assistant erscheint „Teilen mit …“, dort „Nur einmal“ wählen) und <b>Als Aufgabe</b> (Formular „Neue Aufgabe“ von peBs Familienaufgaben, vorausgefüllt über dieser Seite, Tag #Haus).",
        "<b>Speichern</b> (z. B. Gerätedaten): Der Knopf blinkt „Wird gespeichert …“ und zeigt danach „✓ Gespeichert“ – klappt es nicht, steht dort rot „✗ Nicht gespeichert“ mit dem Grund darunter.",
        "<b>Markieren und kopieren:</b> Texte und Zahlen lange antippen (Handy, Tablet) oder mit der Maus ziehen bzw. doppelt klicken – dann wie gewohnt kopieren. Solange etwas markiert ist, aktualisiert sich die Karte nicht, damit die Markierung bleibt; danach holt sie es nach.",
        "<b>✕ zum Leeren:</b> Steht in einem Such- oder Eingabefeld etwas, zeigt es rechts ein ✕ – in Suchfeldern immer, in den anderen Feldern, während du darin schreibst (am Rechner auch beim Darüberfahren). Ein Tipp darauf leert das Feld; ein Suchfeld leert sich, ohne dass die Tastatur aufgeht. Strg+Z holt den Text gleich danach zurück. Datum und Uhrzeit haben kein ✕.",
        "<b>Aktualisieren:</b> Drückst du das ⟳ oben („Jetzt analysieren“), dreht es sich mit pulsierendem Ring, bis die Analyse fertig ist – danach kurz ein grünes ✓, bei einem Problem ein rotes ⚠ (Grund im Hinweis). Genauso das ⟳ im Verlauf, bis die Befunde neu geladen sind.",
        "<b>Ansicht bleibt stehen (neu in 1.17):</b> Was du antippst, bleibt an seiner Stelle auf dem Bildschirm – auch wenn die Karte neu zeichnet oder kurz lädt. Verschwindet es (etwa weil es erledigt ist), rückt das Nächste an seinen Platz. Aufgeklapptes rollt nur so weit ins Bild, dass sein Anfang zu sehen ist – nie mehr von selbst ganz nach oben. Sobald du selbst rollst, hält die Karte nichts mehr fest.",
      ]);
    }

    _hilfeBefunde() {
      return this._hilfe("befunde", "So funktioniert's", [
        "<b>Dazu in anderen Integrationen</b> (neu in 1.19): Unter jedem Befund steht zugeklappt, welche Aufgabe und welche Claude-Frage daraus entstanden ist und wie weit sie ist. Deine Antwort hier („So gewollt“, „Geändert“) hakt die Aufgabe in peBs Familienaufgaben mit ab.",
        "Jeder Befund hat eine Stufe – Info (blaues Symbol), Verbesserung (gelb), Warnung (orange, bitte prüfen) oder Störung (rot) – und sagt, was ist, was es kostet oder sparen würde, warum es so ist und was du tun kannst.",
        "<b>Zählen</b>: Oben steht, wie viele Störungen, Warnungen und Verbesserungen es gerade gibt. Die Schildchen an den Bereichen (und an der Heizkörper-Messung) zählen dieselben Befunde je Stufe getrennt – zusammen ergeben sie die Zahlen oben. Warnungen und Störungen tragen ihr Schildchen auch am Befund selbst. Infos zählen nicht mit.",
        "<b>Antworten</b>: „So gewollt“ macht den Befund grün, er zählt nicht mehr als Problem. „Geändert“ blendet ihn 12 Stunden aus; besteht er danach noch, kommt er mit „besteht weiterhin“ zurück. Oder nur eine Notiz – jeweils mit Grund.",
        "Unter Haushaltsgeräte → „Gerätedaten und Typenschilder“ trägst du Hersteller, Modell und den Verbrauch laut Energielabel ein und fotografierst das Typenschild – dann vergleicht die Analyse das Gerät mit sich selbst. Das kleine Auge in einer Kachel blendet eine Messsteckdose, die kein echtes Gerät ist, für immer aus.",
        this._cfg.verlauf !== false ? "<b>Verlauf</b> zeigt alle Befunde mit Texten, Kosten und Antworten nach Tagen – auch die, die gerade nicht mehr angezeigt werden." : "",
        "<b>Rückfrage an Claude</b> unter jedem Befund und am Ende jedes Bereichs (im Verlauf auch zu nicht mehr angezeigten Befunden): Frage oder Auftrag eintippen, Zeitpunkt wählen, senden. Eine neue Antwort ist grün markiert – „neue Antwort“ am Befund, die Zahl am Bereich.",
        "<b>Kopieren, Teilen, Als Aufgabe</b> unter jedem Befund (über „So gewollt“ usw.): mit Stufe und Titel, Kosten, Text, Warum, Tipp, Vergleichswert, Bereich und deiner Antwort – im Verlauf auch mit dem Zeitraum. Als Aufgabe: Titel = Befund, Notiz = alles davon. Danach steht dort „Als Aufgabe angelegt: …“ mit Link – auf jedem Gerät (die Aufgabe merkt sich in peBs Familienaufgaben ab 1.13.0, aus welchem Befund sie kommt; erledigt mit „erledigt“ dahinter, gelöscht ohne Hinweis; vorher angelegte nur auf dem Gerät, mit dem sie angelegt wurden).",
      ]);
    }

    _hilfeRueckfragen() {
      return this._hilfe("rueckfragen", "So funktioniert's", [
        "Frag Claude oder gib einen Auftrag – <b>allgemein</b> hier unten, <b>zu einem Bereich</b> am Ende jedes Bereichs, <b>zu einem Befund</b> direkt beim Befund (im Verlauf auch zu nicht mehr angezeigten) und <b>zur Heizkörper-Messung</b> ganz unten in der Messung.",
        "<b>Wann</b>: sofort, in 1–12 Stunden, heute Mittag oder Abend, morgen früh oder mit dem nächsten Lauf. Beantwortet wird von der Claude-Aufgabe des peBs Assistenten – sofort nur mit dem Token dort, sonst beim nächsten geplanten Lauf.",
        "Claude bekommt den Befund mit allen Texten und seinem Verlauf, die Kennzahlen des Bereichs und die Einstellungen der Integration (welcher Sensor wofür, mit aktuellem Wert). Dazu liest es bei Bedarf die Messwerte der Hausanalyse: 5-Minuten-Werte der letzten 8 Tage, Stundenwerte der letzten 36 Tage, Tageswerte und Zustandswechsel. Richtwerte schlägt es im Web nach. Es schaltet und ändert nichts.",
        "<b>Vorschläge</b> unter einer Antwort übernimmst du mit „Übernehmen“: einen Befund beantworten (so gewollt, geändert, Notiz) oder ein paar Tage ausblenden, Gerätedaten eintragen (z. B. Verbrauch laut Energielabel) oder eine Einstellung der Integration ändern – dafür startet die Hausanalyse neu.",
        "Ungelesene Antworten sind grün markiert: „neue Antwort“ am Befund, die Zahl am Bereich und hier oben. Gelesen ist eine Antwort, sobald sie aufgeklappt zu sehen ist; bis zum Neuladen der Seite bleibt sie grün umrandet.",
        "Jede Antwort lässt sich <b>kopieren</b>, <b>teilen</b> (an eine App, z. B. WhatsApp oder E-Mail – in der Android-App von Home Assistant dort „Nur einmal“ wählen) und <b>als Aufgabe</b> in peBs Familienaufgaben anlegen (Tag #Haus); darunter steht dann ein Link zur Aufgabe.",
        "<b>Claude antworten (neu in 1.18):</b> Unter der neuesten Antwort von Claude – allgemein, zu einem Bereich, einem Befund oder zur Messung – steht <b>Antworten</b>. Das Feld öffnet sich genau dort, auch hier oben in der Liste, ohne irgendwo anders hinzuspringen. Deine Antwort geht als neue Rückfrage zum selben Thema, und Claude sieht dabei die Frage und seine Antwort davor.",
        "„Abbrechen“ nimmt eine offene Rückfrage zurück, „Entfernen“ löscht eine erledigte. Antworten bleiben gespeichert, je Befund bzw. Bereich die letzten 20.",
      ]);
    }

    _hilfeMessung() {
      return this._hilfe("messung", "So funktioniert's", [
        "Mit Anlegefühlern an Vor- und Rücklauf misst die Integration, wie viel Wärme an jedem Heizkörper ankommt und ob ein Raum vom Flur-Heizkörper abhängt.",
        "Ablauf: Fühler koppeln und zuordnen (durch Anwärmen in der Hand), Flur-Test – Flur wie immer, dann zu, dann wieder auf, je mindestens 12 Stunden –, danach ein Rundgang über die übrigen Heizkörper. Die Anleitung hier führt Schritt für Schritt, die Knöpfe gehen jeweils weiter.",
        "Während der Messung stehen die Thermostate der gemessenen Heizkörper auf der Messtemperatur (Standard 24 °C), damit die Ventile offen sind. Am Ende wird alles zurückgestellt.",
        "Das Ergebnis zeigt je Heizkörper, wie die Vorlauftemperatur ankommt und wie groß die Spreizung ist – mit Urteil und Empfehlung. Darunter <b>Kopieren</b>, <b>Teilen</b> und <b>Als Aufgabe</b> für alle Ergebnisse zusammen (Tags #Haus, #Heizung).",
        "Ganz unten: <b>Rückfrage an Claude</b> zur Messung – Claude bekommt dafür Plan, Messpunkte und Ergebnisse und kann die Fühlerwerte lesen.",
      ]);
    }

    _bereichHtml(b) {
      const sensor = this._zustand(b.entity_id);
      const attr = (sensor && sensor.attributes) || {};
      const status = b.status || "ok";
      const befunde = attr.befunde || [];
      const offen = this._istOffen(`b|${b.key}`, (RANG[status] ?? 0) >= RANG.warnung);
      let html = `<details class="bereich"${offen ? " open" : ""} data-k="b|${esc(b.key)}"><summary>`
        + `<ha-icon icon="${esc(b.symbol || "mdi:circle")}" style="color:${FARBE[status] || FARBE.info}"></ha-icon>`
        + `<span class="mitte"><span class="name">${esc(b.name)}</span><span class="unter">${esc(b.zusammenfassung || "")}</span></span>`
        + this._rfChip(this._rfImBereich(b.key), true)
        + (status !== "inaktiv" ? stufenChips(stufenZahlen(b, befunde), status) : "")
        + `<ha-icon class="pfeil" icon="mdi:chevron-double-down"></ha-icon></summary><div class="inhalt">`;
      const extra = attr.extra || {};
      if (attr.aktiv === false) {
        html += `<div class="leer">${esc(attr.zusammenfassung || "Nicht eingerichtet.")} In den Optionen der Integration einstellbar.</div>`;
        if (b.key === "geraete") html += this._ausgeblendetHtml(extra.geraete_ausgeblendet);
      } else {
        const kz = attr.kennzahlen || [];
        if (kz.length) {
          html += `<div class="kennzahlen">`;
          for (const k of kz) {
            // weitere Geräte (Messsteckdosen): lassen sich für immer ausblenden
            const geraet = b.key === "geraete" && String(k.key || "").startsWith("weitere_") ? String(k.key).slice(8) : "";
            html += `<div class="kz${geraet ? " mit-aus" : ""}">`
              + (geraet ? `<button class="kz-aus" data-aktion="geraet_ausblenden" data-geraet="${esc(geraet)}" data-name="${esc(k.name)}" `
                + `title="Gerät für immer ausblenden" aria-label="${esc(k.name)} ausblenden"><ha-icon icon="mdi:eye-off-outline"></ha-icon></button>` : "")
              + `<div class="n">${esc(k.name)}</div><div class="w">${esc(k.text)}</div>`
              + (k.vergleich ? `<div class="v">${esc(k.vergleich)}</div>` : "") + `</div>`;
          }
          html += `</div>`;
        }
        if (b.key === "heizung" && attr.extra && Array.isArray(attr.extra.raeume) && attr.extra.raeume.length) {
          html += this._raeumeHtml(attr.extra.raeume);
        }
        if (b.key === "waermepumpe" && extra.cop_vorlauf && Array.isArray(extra.cop_vorlauf.stufen) && extra.cop_vorlauf.stufen.length) {
          html += this._copVorlaufHtml(extra.cop_vorlauf);
        }
        if (b.key === "geraete") {
          const daten = Array.isArray(extra.geraete_daten) ? extra.geraete_daten : [];
          const aus = Array.isArray(extra.geraete_ausgeblendet) ? extra.geraete_ausgeblendet : [];
          if (daten.length || aus.length) html += this._geraeteHtml(daten, aus);
        }
        if (!befunde.length) html += `<div class="leer">Keine Befunde – alles im grünen Bereich.</div>`;
        for (const f of befunde) html += this._befundHtml(f);
      }
      html += this._auftraegeHtml({ art: "bereich", id: b.key })
        + this._frageDetails({ art: "bereich", id: b.key }, `Frage an Claude zu „${b.name || b.key}“`);
      return `${html}</div></details>`;
    }

    /** Gerätedaten je Gerät: Hersteller/Modell, Verbrauch laut Energielabel …, Foto vom Typenschild; weitere Geräte
     *  lassen sich für immer ausblenden, die ausgeblendeten stehen darunter. */
    _geraeteHtml(liste, ausgeblendet = []) {
      const eingetragen = liste.filter((g) => g.hersteller_modell || g.etikett_kwh || g.foto).length;
      let html = `<details class="hilfe geraete" data-k="geraete_daten"${this._istOffen("geraete_daten", false) ? " open" : ""}>`
        + `<summary>Gerätedaten und Typenschilder (${eingetragen} von ${liste.length} eingetragen)</summary>`;
      for (const g of liste) {
        const k = `g|${g.key}`;
        const wert = (feld) => (this._entwuerfe.has(`${k}|${feld}`) ? this._entwuerfe.get(`${k}|${feld}`)
          : g[feld] === null || g[feld] === undefined ? "" : String(g[feld]).replace(".", feld === "etikett_kwh" ? "," : "."));
        const bild = g.bild ? this._zustand(g.bild) : null;
        const bildUrl = g.foto && bild && bild.attributes && bild.attributes.entity_picture
          ? `${bild.attributes.entity_picture}${bild.attributes.entity_picture.includes("?") ? "&" : "?"}v=${encodeURIComponent(g.foto)}` : "";
        const kurzText = [g.hersteller_modell, g.etikett_kwh ? `Etikett ${zahlText(g.etikett_kwh)} ${g.einheit}` : "",
          g.foto ? "Foto ✓" : ""].filter(Boolean).join(" · ");
        const feld = (name, titel, platzhalter = "", zahl = false) =>
          `<label class="feld"><span>${esc(titel)}</span><input type="text" data-feld="${name}" data-k="${esc(k)}"`
          + `${zahl ? ' inputmode="decimal"' : ""} placeholder="${esc(platzhalter)}" value="${esc(wert(name))}"></label>`;
        html += `<details class="geraet" data-k="${esc(k)}"${this._istOffen(k, false) ? " open" : ""}><summary>`
          + `<span class="t">${esc(g.name)}</span><span class="euro">${esc(kurzText || "noch nichts eingetragen")}</span></summary>`
          + `<div class="koerper">`
          + (bildUrl ? `<a href="${esc(bildUrl)}" target="_blank" rel="noopener"><img class="typenschild" src="${esc(bildUrl)}" `
            + `alt="Typenschild ${esc(g.name)}"></a>` : "")
          + feld("hersteller_modell", "Hersteller und Modell", "wie auf dem Typenschild, z. B. Bosch KGV36VL32")
          + feld("art", "Art", g.key === "kuehlschrank" ? "z. B. Kühl-Gefrier-Kombi, 2 Türen, 300 l" : "")
          + (g.einheit ? feld("etikett_kwh", `Verbrauch laut Energielabel (${g.einheit})`, g.einheit_hilfe || "", true) : "")
          + feld("klasse", "Energieeffizienzklasse", "z. B. A++ (altes Label) oder D (neues Label)")
          + feld("baujahr", "Baujahr", "z. B. 2008", true)
          + feld("notiz", "Notiz")
          + `<div class="knoepfe klein">`
          + `<button data-aktion="geraet_speichern" data-geraet="${esc(g.key)}"><ha-icon icon="mdi:content-save-outline"></ha-icon>Speichern</button>`
          + `<label class="knopf"><input type="file" accept="image/*" capture="environment" data-typenschild="${esc(g.key)}" hidden>`
          + `<ha-icon icon="mdi:camera-outline"></ha-icon>${g.foto ? "Neu fotografieren" : "Typenschild fotografieren"}</label>`
          + `<label class="knopf"><input type="file" accept="image/*" data-typenschild="${esc(g.key)}" hidden>`
          + `<ha-icon icon="mdi:image-outline"></ha-icon>Foto auswählen</label>`
          + (g.ausblendbar ? `<button class="leise" data-aktion="geraet_ausblenden" data-geraet="${esc(g.key)}" data-name="${esc(g.name)}">`
            + `<ha-icon icon="mdi:eye-off-outline"></ha-icon>Ausblenden</button>` : "")
          + `</div>`
          + (this._geraetMeldung && this._geraetMeldung.key === g.key ? `<div class="meldung">${esc(this._geraetMeldung.text)}</div>` : "")
          + `</div></details>`;
      }
      html += `<p class="meldung">Das Typenschild sitzt beim Kühlschrank meist innen an der Seitenwand (oft hinter dem Gemüsefach), `
        + `bei Waschmaschine und Trockner in der Tür bzw. hinter der Klappe unten, beim Geschirrspüler am Türrand. Mit Hersteller und `
        + `Modell lässt sich der Verbrauch laut Energielabel in der EU-Datenbank EPREL nachschlagen.</p>`;
      return `${html}${this._ausgeblendetHtml(ausgeblendet)}</details>`;
    }

    /** Gerät für immer ausblenden (nach Rückfrage) oder wieder einblenden. */
    async _geraetAusblenden(key, name, einblenden = false) {
      // eslint-disable-next-line no-alert
      if (!einblenden && !confirm(ausblendenFrage(name || key))) return false;
      return this._dienst("geraet_ausblenden", einblenden ? { geraet: key, einblenden: true } : { geraet: key });
    }

    /** Für immer ausgeblendete Geräte – jedes lässt sich wieder einblenden. */
    _ausgeblendetHtml(liste) {
      if (!Array.isArray(liste) || !liste.length) return "";
      let html = `<details class="geraet" data-k="g_aus"${this._istOffen("g_aus", false) ? " open" : ""}><summary>`
        + `<span class="t">Ausgeblendete Geräte</span><span class="euro">${liste.length}</span></summary><div class="koerper">`
        + `<p class="meldung">Werden nicht ausgewertet und nicht angezeigt – auch nicht, wenn die Erkennung sie wieder vorschlägt. `
        + `Gerätedaten und Fotos bleiben gespeichert.</p>`;
      for (const g of liste) {
        const seit = datum(g.seit);
        html += `<div class="aus-zeile"><div class="t">${esc(g.name || g.key)}`
          + `<span class="wann">${esc(g.key)}${seit ? ` · seit ${esc(tagKurz(seit))}` : ""}</span></div>`
          + `<div class="knoepfe klein"><button data-aktion="geraet_einblenden" data-geraet="${esc(g.key)}">`
          + `<ha-icon icon="mdi:eye-outline"></ha-icon>Wieder einblenden</button></div></div>`;
      }
      return `${html}</div></details>`;
    }

    /** Meldung beim Gerät anzeigen; Erfolgsmeldungen verschwinden nach einer Weile wieder. */
    _meldung(key, text, dauer = 0) {
      this._geraetMeldung = { key, text };
      clearTimeout(this._meldungUhr);
      if (dauer) {
        this._meldungUhr = setTimeout(() => {
          this._geraetMeldung = null;
          if (this._tippt()) this._spaeter = true;
          else this._zeichnen();
        }, dauer);
      }
      if (this._tippt()) this._spaeter = true;
      else this._zeichnen();
    }

    async _typenschildHochladen(key, datei) {
      this._meldung(key, "Foto wird hochgeladen …");
      try {
        const bild = await verkleinern(datei);
        const antwort = await this._hass.fetchWithAuth(`/api/pebs_hausanalyse/typenschild/${encodeURIComponent(key)}`, {
          method: "POST", body: bild, headers: { "Content-Type": bild.type || "image/jpeg" },
        });
        const daten = await antwort.json().catch(() => ({}));
        if (antwort.ok) this._meldung(key, "Foto vom Typenschild gespeichert.", 15000);
        else this._meldung(key, `Hochladen fehlgeschlagen: ${daten.message || antwort.status}`);
      } catch (err) {
        this._meldung(key, `Hochladen fehlgeschlagen: ${err && err.message ? err.message : err}`);
      }
    }

    _raeumeHtml(raeume) {
      let html = `<table><tr><th>Raum</th><th>Ist</th><th>Soll</th><th>Wohlfühl 24 h</th></tr>`;
      for (const r of raeume) {
        const fmt = (x) => (x === null || x === undefined ? "–" : Number(x).toLocaleString("de-DE", { maximumFractionDigits: 1, minimumFractionDigits: 1 }));
        const farbe = FARBE[r.status] || FARBE.ok;
        html += `<tr><td><span class="punkt" style="background:${farbe}"></span>${esc(r.name)}${r.fenster_offen ? " 🪟" : ""}</td>`
          + `<td>${fmt(r.ist)} °C${r.geschaetzt ? "*" : ""}</td><td>${fmt(r.soll)} °C</td>`
          + `<td>${r.komfort_24h === null || r.komfort_24h === undefined ? "–" : Math.round(r.komfort_24h * 100) + " %"}</td></tr>`;
      }
      html += `</table>`;
      if (raeume.some((r) => r.geschaetzt)) html += `<div class="quelle">* am Thermostat gemessen (ohne Raumfühler)</div>`;
      return html;
    }

    /** Effizienz der Wärmepumpe je 5-K-Stufe Vorlauf (Heizbetrieb), relativ zur häufigsten Stufe. Absolute Arbeitszahlen
     *  zeigt die Tabelle bewusst nicht: Durchfluss × Spreizung ist nur eine Schätzung, das Verhältnis der Stufen bleibt aber gültig. */
    _copVorlaufHtml(e) {
      const fmt = (x, n = 1) => (x === null || x === undefined ? "–" : Number(x).toLocaleString("de-DE", { maximumFractionDigits: n, minimumFractionDigits: n }));
      let html = `<table><tr><th>Vorlauf</th><th>Heizbetrieb</th><th>Effizienz</th></tr>`;
      for (const s of e.stufen) {
        html += `<tr><td>${esc(s.von)}–${esc(s.bis)} °C</td><td>${fmt(s.stunden)} h</td><td>${Math.round(Number(s.relativ) * 100)} %</td></tr>`;
      }
      html += `</table><div class="quelle">Je Kelvin weniger Vorlauf ≈ ${fmt(e.prozent_je_k)} % mehr Effizienz – aus ${fmt(e.stunden, 0)} h `
        + `Heizbetrieb ohne Abtauen und Warmwasser, 100 % = häufigste Stufe`
        + (e.aussen === null || e.aussen === undefined ? "" : `, umgerechnet auf ${fmt(e.aussen)} °C draußen`)
        + ` (Wärme aus Durchfluss × Spreizung, ${esc(e.traeger)}).</div>`;
      return html;
    }

    /** Inhalt eines Befunds: Was ist los – was kostet es – warum – was tun – Vergleichswert – deine Antwort. */
    _befundKoerper(f) {
      let html = `<p>${esc(f.text)}</p>`;
      if (f.kosten) html += `<p><span class="lbl">Kosten: </span>${esc(f.kosten)}</p>`;
      if (f.warum) html += `<p><span class="lbl">Warum: </span>${esc(f.warum)}</p>`;
      if (f.tipp) html += `<p><span class="lbl">Tipp: </span>${esc(f.tipp)}</p>`;
      if (f.quelle) html += `<p class="quelle">Vergleichswert: ${esc(f.quelle)}</p>`;
      html += antwortText(f.antwort);
      return html;
    }

    /** Kopieren, Teilen, Als Aufgabe für einen Befund (auch im Verlauf): Kosten, Text, Warum, Tipp, Vergleichswert,
     *  Bereich und deine Antwort. */
    _befundWg(f, opt = {}) {
      const a = f.antwort;
      const antwort = a ? `Deine Antwort: ${{ gewollt: "So gewollt", geaendert: "Geändert", notiz: "Notiz" }[a.art] || a.art}${a.notiz ? ` – ${a.notiz}` : ""}` : "";
      const bereich = opt.bereich || this._bereichName(befundBereich(f.befund || f.id));
      const text = [f.kosten ? `Kosten: ${f.kosten}` : "", f.text, f.warum ? `Warum: ${f.warum}` : "", f.tipp ? `Tipp: ${f.tipp}` : "",
        f.quelle ? `Vergleichswert: ${f.quelle}` : "", [bereich ? `Bereich: ${bereich}` : "", opt.verlauf ? zeitraumText(f) : ""].filter(Boolean).join(" · "), antwort]
        .filter(Boolean).join("\n\n");
      const id = `${opt.verlauf ? "verlauf" : "befund"}:${f.id}`;
      // ab 1.19.0 (peBs-Verbund): darunter zugeklappt Aufgaben und Claude-Fragen, die aus dem Befund entstanden sind
      return PebsWeitergeben.knoepfe(this, { id, titel: `${STUFE_TEXT[f.stufe] || "Info"}: ${f.titel}`, aufgabe: f.titel, text, quelle: HERKUNFT, tags: ["Haus"] })
        + PebsVerbund.html(this, { herkunft: DOMAIN, id, schluessel: PebsWeitergeben.schluessel({ quelle: HERKUNFT, id }) });
    }

    _befundHtml(f) {
      const k = `f|${f.id}`;
      const offen = this._istOffen(k, false);
      const farbe = FARBE[f.stufe] || FARBE.info;
      const a = f.antwort || null;
      const entwurf = this._entwuerfe.has(f.id) ? this._entwuerfe.get(f.id) : ((a && a.notiz) || "");
      const knopf = (wert, icon, text) =>
        `<button data-aktion="antwort" data-id="${esc(f.id)}" data-wert="${wert}"><ha-icon icon="${icon}"></ha-icon>${text}</button>`;
      return `<details class="befund"${offen ? " open" : ""} data-k="${esc(k)}"><summary>`
        + `<ha-icon icon="${esc(f.symbol || "mdi:information-outline")}" style="color:${farbe}"></ha-icon>`
        + `<span class="t">${esc(f.titel)}</span>`
        + this._rfChip(this._rfFuer({ art: "befund", id: f.id }))
        + (f.stufe === "warnung" || f.stufe === "alarm" ? `<span class="marke stufe-marke" style="background:${farbe}">${esc(STUFE_TEXT[f.stufe])}</span>` : "")
        + (a && a.art === "gewollt" ? `<span class="marke">gewollt</span>` : "")
        + (f.kosten_kurz ? `<span class="euro">${esc(f.kosten_kurz)}</span>` : "")
        + `</summary><div class="koerper">${this._befundKoerper(f)}${this._befundWg(f)}`
        + `<div class="antwort"><textarea rows="2" data-entwurf="${esc(f.id)}" `
        + `placeholder="Grund oder Notiz (optional) – z. B. warum es so gewollt ist oder was du geändert hast">${esc(entwurf)}</textarea>`
        + `<div class="knoepfe klein">`
        + knopf("gewollt", "mdi:check", "So gewollt")
        + knopf("geaendert", "mdi:wrench-check-outline", "Geändert")
        + knopf("notiz", "mdi:note-edit-outline", "Nur Notiz speichern")
        + (a ? knopf("zuruecksetzen", "mdi:undo", "Antwort zurücknehmen") : "")
        + `</div></div>`
        + this._auftraegeHtml({ art: "befund", id: f.id })
        + this._frageDetails({ art: "befund", id: f.id })
        + `<span class="aus" data-aktion="ausblenden" data-id="${esc(f.id)}">7 Tage ausblenden</span></div></details>`;
    }

    // ---------------------------------------------------------------- Rückfragen an Claude

    _rfDa() {
      return !!this._rf && !(this._cfg && this._cfg.nur_messtemperatur);
    }

    _auftraege() {
      return (this._rf && this._rf.auftraege) || [];
    }

    _rfFuer(bezug) {
      const k = bezugKey(bezug);
      return this._auftraege().filter((x) => bezugKey(x.bezug) === k);
    }

    /** Rückfragen zu einem Bereich und zu seinen Befunden. */
    _rfImBereich(key) {
      return this._auftraege().filter((x) => x.bezug && ((x.bezug.art === "bereich" && x.bezug.id === key)
        || (x.bezug.art === "befund" && befundBereich(x.bezug.id) === key)));
    }

    /** Lädt die Rückfragen neu, wenn sich ihr Stand am Status-Sensor geändert hat (oder beim ersten Mal). */
    _rfPruefen() {
      if (!this._hass || !this._cfg || this._cfg.nur_messtemperatur) return;
      const s = this._hass.states[STATUS];
      if (!s) return;
      const stand = s.attributes.rueckfragen_stand ?? null;
      if (stand !== this._rfStand) this._rfLaden();
    }

    async _rfLaden() {
      if (this._rfLaedt) {
        this._rfNochmal = true;
        return;
      }
      this._rfLaedt = true;
      const s = this._hass && this._hass.states[STATUS];
      this._rfStand = s ? (s.attributes.rueckfragen_stand ?? null) : null;
      try {
        const r = await this._hass.callWS({ type: "call_service", domain: DOMAIN, service: "rueckfragen", service_data: {}, return_response: true });
        this._rf = (r && r.response) || {};
        this._rfFehler = "";
      } catch (err) {
        this._rfFehler = err && err.message ? err.message : String(err);
      }
      this._rfLaedt = false;
      if (this._rfNochmal) {
        this._rfNochmal = false;
        await this._rfLaden();
        return;
      }
      if (this._tippt()) this._spaeter = true;
      else this._zeichnen();
    }

    async _rfDienst(daten) {
      try {
        const r = await this._hass.callWS({ type: "call_service", domain: DOMAIN, service: "auftrag", service_data: daten, return_response: true });
        return (r && r.response) || {};
      } catch (err) {
        // eslint-disable-next-line no-alert
        alert(`Fehler: ${err && err.message ? err.message : err}`);
        return null;
      }
    }

    _bereichName(key) {
      const s = this._zustand(STATUS);
      const b = ((s && s.attributes.bereiche) || []).find((x) => x.key === key);
      return (b && b.name) || BEREICH_NAMEN[key] || "";
    }

    _befund(id) {
      const s = this._zustand(`sensor.hausanalyse_${befundBereich(id)}`);
      return ((s && s.attributes.befunde) || []).find((b) => b.id === id) || null;
    }

    /** Marker in der Titelzeile: „neue Antwort“ (grün) bzw. „Rückfrage offen“ – am Bereich nur mit Zahl. */
    _rfChip(liste, mitZahl = false) {
      if (!this._rfDa() || !liste.length) return "";
      const neu = liste.filter(istNeu).length;
      if (neu) {
        const titel = neu === 1 ? "Neue Antwort von Claude" : `${neu} neue Antworten von Claude`;
        return `<span class="rf-chip neu" title="${titel}"><ha-icon icon="mdi:robot-outline"></ha-icon>${mitZahl ? neu : "neue Antwort"}</span>`;
      }
      if (liste.some((x) => RF_OFFEN.includes(x.status))) {
        return `<span class="rf-chip offen" title="Rückfrage an Claude in Arbeit"><ha-icon icon="mdi:chat-processing-outline"></ha-icon>${mitZahl ? "" : "Rückfrage offen"}</span>`;
      }
      return "";
    }

    _rfStatus() {
      const rf = this._rf || {};
      const st = rf.assistent || {};
      const lauf = st.naechster_lauf ? ` (${zeitText(st.naechster_lauf)})` : "";
      let s;
      if (!st.da) s = `<span class="warn">Beantwortet werden Rückfragen von der geplanten Claude-Aufgabe des peBs Assistenten – der ist in Home Assistant nicht eingerichtet.</span>`;
      else if (st.aktiv) s = `Claude beantwortet sie über die Aufgabe des peBs Assistenten – sofort oder zum gewählten Zeitpunkt. Nächster geplanter Lauf${esc(lauf)}.`;
      else s = `Ohne Sofort-Start (API-Token im peBs Assistenten) kommen Rückfragen beim nächsten geplanten Lauf dran${esc(lauf)}.`;
      const fehler = (rf.sofort && rf.sofort.fehler) || "";
      return s + (fehler ? ` <span class="warn">Letzter Start: ${esc(fehler)}</span>` : "");
    }

    /** Oben: alle Rückfragen (neueste zuerst, ältere zugeklappt) und die allgemeine Frage. */
    _rfBereichHtml() {
      // zuletzt gestellt oder beantwortet zuerst
      const zuletzt = (x) => Date.parse(x.beantwortet || x.beendet || x.erstellt || "") || 0;
      const liste = this._auftraege().map((x, i) => [x, i]).sort((a, b) => zuletzt(b[0]) - zuletzt(a[0]) || b[1] - a[1]).map(([x]) => x);
      const neu = liste.filter(istNeu).length;
      const offen = liste.filter((x) => RF_OFFEN.includes(x.status)).length;
      let unter;
      if (!this._rf) unter = this._rfFehler ? `nicht abrufbar: ${this._rfFehler}` : "lädt …";
      else {
        unter = [neu ? `${neu} neue ${neu === 1 ? "Antwort" : "Antworten"}` : "", offen ? `${offen} in Arbeit` : ""].filter(Boolean).join(" · ")
          || (liste.length ? `${liste.length} ${liste.length === 1 ? "Rückfrage" : "Rückfragen"} – allgemein, zu Bereichen und Befunden`
            : "Frage oder Auftrag an Claude – allgemein, zu einem Bereich oder einem Befund");
      }
      let html = `<details class="bereich rf-bereich"${this._istOffen("rueckfragen", false) ? " open" : ""} data-k="rueckfragen"><summary>`
        + `<ha-icon icon="mdi:robot-outline" style="color:var(--primary-color)"></ha-icon>`
        + `<span class="mitte"><span class="name">Rückfragen an Claude</span><span class="unter">${esc(unter)}</span></span>`
        + (neu ? `<span class="rf-chip neu" title="${neu === 1 ? "Neue Antwort" : `${neu} neue Antworten`} von Claude"><ha-icon icon="mdi:robot-outline"></ha-icon>${neu} neu</span>` : "")
        + `<ha-icon class="pfeil" icon="mdi:chevron-double-down"></ha-icon></summary><div class="inhalt">`;
      html += this._hilfeRueckfragen();
      if (!this._rf) return `${html}<div class="leer">${esc(unter)}</div></div></details>`;
      html += `<div class="rf-status">${this._rfStatus()}</div>`;
      const grenze = Date.now() - 30 * 86400000;
      const aktuell = (x) => RF_OFFEN.includes(x.status) || istNeu(x) || this._neuGezeigt.has(x.id)
        || new Date(x.beantwortet || x.beendet || x.erstellt).getTime() > grenze;
      const jetzt = liste.filter(aktuell);
      const alt = liste.filter((x) => !aktuell(x));
      html += jetzt.map((x) => this._auftragHtml(x, true)).join("");
      if (alt.length) {
        html += `<details class="rf-aeltere" data-k="rf_aeltere"${this._istOffen("rf_aeltere", false) ? " open" : ""}>`
          + `<summary>Ältere Rückfragen (${alt.length})</summary>${alt.map((x) => this._auftragHtml(x, true)).join("")}</details>`;
      }
      html += this._frageDetails({ art: "allgemein", id: "" }, "Allgemeine Frage an Claude");
      return `${html}</div></details>`;
    }

    /** Aufklappbares Formular: Frage oder Auftrag, Zeitpunkt, Senden. ``ort`` trennt gleiche Bezüge (z. B. im Verlauf). */
    _frageDetails(bezug, label = "Rückfrage an Claude", ort = "") {
      if (!this._rfDa()) return "";
      const k = bezugKey(bezug);
      const dk = `rf${ort}|${k}`;
      const entwurf = this._rfEntwurf[k] || {};
      const opt = wannOptionen(this._rf);
      const wahl = opt.some(([w]) => w === entwurf.wann) ? entwurf.wann : "sofort";
      const art = bezug.art === "bereich" && bezug.id === "messung" ? "messung" : bezug.art;
      const meldung = this._rfMeldung && this._rfMeldung.k === k ? `<div class="rf-meldung">${esc(this._rfMeldung.text)}</div>` : "";
      return `${meldung}<details class="rueckfrage" data-k="${esc(dk)}"${this._istOffen(dk, false) ? " open" : ""}>`
        + `<summary><ha-icon icon="mdi:chat-question-outline"></ha-icon> ${esc(label)}</summary>`
        + `<div class="rf-form"><textarea rows="2" data-rf="${esc(k)}" placeholder="${esc(RF_PLATZHALTER[art] || RF_PLATZHALTER.allgemein)}">${esc(entwurf.text || "")}</textarea>`
        + `<div class="rf-zeile knoepfe klein"><select data-rf-wann="${esc(k)}" aria-label="Wann?">`
        + opt.map(([w, n]) => `<option value="${esc(w)}"${w === wahl ? " selected" : ""}>${esc(n)}</option>`).join("")
        + `</select><button class="haupt" data-aktion="rf_fragen" data-art="${esc(bezug.art)}" data-id="${esc(bezug.id || "")}">`
        + `<ha-icon icon="mdi:send"></ha-icon>Senden</button></div></div></details>`;
    }

    /** ``ort`` trennt gleiche Rückfragen an verschiedenen Stellen (z. B. im Verlauf) – für das Feld „Antworten“. */
    _auftraegeHtml(bezug, ort = "") {
      if (!this._rfDa()) return "";
      const liste = this._rfFuer(bezug);
      return liste.length ? `<div class="auftraege">${liste.map((x) => this._auftragHtml(x, false, ort)).join("")}</div>` : "";
    }

    _bezugText(bezug) {
      if (!bezug || bezug.art === "allgemein") return "Allgemeine Frage";
      if (bezug.art === "bereich") {
        const name = this._bereichName(bezug.id) || bezug.titel || bezug.id;
        return `Zum Bereich <a data-aktion="rf_zu" data-art="bereich" data-id="${esc(bezug.id)}">${esc(name)}</a>`;
      }
      return this._befund(bezug.id)
        ? `Zum Befund <a data-aktion="rf_zu" data-art="befund" data-id="${esc(bezug.id)}">${esc(bezug.titel || bezug.id)}</a>`
        : `Zum Befund „${esc(bezug.titel || bezug.id)}“ (wird gerade nicht angezeigt)`;
    }

    _quelleLink(q) {
      if (q.url) return `<a href="${esc(q.url)}" target="_blank" rel="noopener">${esc(q.titel || q.url)}</a>`;
      if (q.entitaet) return `<a data-aktion="rf_entitaet" data-id="${esc(q.entitaet)}" title="${esc(q.entitaet)}">${esc(q.titel || q.entitaet)}</a>`;
      return esc(q.titel || "");
    }

    _auftragHtml(x, mitBezug = false, ort = "") {
      const st = (this._rf && this._rf.assistent) || {};
      const lauf = `beim nächsten geplanten Lauf${st.naechster_lauf ? ` (${zeitText(st.naechster_lauf)})` : ""}`;
      const stand = {
        geplant: `geplant für ${zeitText(x.faellig)}`,
        faellig: !st.da ? "wartet – der peBs Assistent ist nicht eingerichtet"
          : x.wann === "lauf" || !st.aktiv || (x.starts || 0) >= 2 ? `kommt ${lauf} dran` : "Claude wird gestartet …",
        laeuft: `Claude arbeitet daran (seit ${zeitText(x.gestartet)})`,
        beantwortet: `beantwortet ${zeitText(x.beantwortet)}`,
        abgebrochen: "abgebrochen",
        fehler: x.fehler || "nicht beantwortet",
      }[x.status] || x.status;
      const offen = RF_OFFEN.includes(x.status);
      const neu = istNeu(x) || this._neuGezeigt.has(x.id);
      let html = `<div class="auftrag${neu ? " neu" : ""}${x.status === "fehler" ? " fehler" : ""}" data-auftrag="${esc(x.id)}">`
        + (mitBezug ? `<div class="bezug">${this._bezugText(x.bezug)}</div>` : "")
        + `<div class="q"><ha-icon icon="mdi:account-question-outline"></ha-icon><div><div>${mehrzeilig(x.text)}</div>`
        + `<div class="klein">${esc(stand)}${neu ? ' · <b class="gruen">neu</b>' : ""}</div></div></div>`;
      if (x.antwort) {
        const quellen = (x.quellen || []).map((q) => this._quelleLink(q)).join(" · ");
        const vorschlaege = (x.vorschlaege || []).map((v, i) => `<div class="vorschlag"><ha-icon icon="mdi:lightbulb-on-outline"></ha-icon><div><div>${esc(v.text)}</div>`
          + (v.uebernommen ? `<div class="klein gruen">übernommen ${esc(zeitText(v.uebernommen))}</div>`
            : `<div class="knoepfe klein"><button data-aktion="rf_uebernehmen" data-auftrag="${esc(x.id)}" data-nr="${i}"><ha-icon icon="mdi:check"></ha-icon>Übernehmen</button></div>`)
          + `</div></div>`).join("");
        const aufgaben = (x.aufgaben || []).map((t) => `<div class="klein a-aufgabe"><ha-icon icon="mdi:clipboard-check-outline"></ha-icon>`
          + `<span>Als Aufgabe angelegt: <a href="${esc(this._faLink(t.id))}" data-aktion="rf_aufgabe_oeffnen" data-id="${esc(t.id)}" title="In peBs Familienaufgaben öffnen">${esc(t.titel || "öffnen")}</a></span></div>`).join("");
        html += `<div class="a-antwort"><ha-icon icon="mdi:robot-outline"></ha-icon><div><div class="antwort-text">${mehrzeilig(x.antwort)}</div>`
          + `${quellen ? `<div class="quellen">Quellen: ${quellen}</div>` : ""}${vorschlaege}${aufgaben}</div></div>`;
      }
      // dieselbe Rückfrage steht oben in der Liste und beim Bereich bzw. Befund: das Feld nur dort, wo getippt wurde
      const platz = mitBezug ? "oben" : ort || "b";
      const auf = this._rfAntwortAuf.has(`${platz}|${x.id}`);
      const antworten = this._rfAntwortenMoeglich(x)
        ? `<button data-aktion="rf_antworten" data-auftrag="${esc(x.id)}" data-ort="${platz}" title="Claude direkt hier antworten – Claude sieht dabei die Frage und seine Antwort davor"><ha-icon icon="mdi:reply-outline"></ha-icon>Antworten</button>`
        : "";
      const weitergeben = antworten + (x.antwort ? this._antwortKnoepfe(x) : "");
      const ak = `antwort:${platz}:${x.id}`;
      const meldung = this._rfMeldung && this._rfMeldung.k === ak ? `<div class="rf-meldung">${esc(this._rfMeldung.text)}</div>` : "";
      html += `<div class="knoepfe klein">${weitergeben}<button class="${offen ? "" : "gefahr"}${weitergeben ? " rechts" : ""}" `
        + `data-aktion="${offen ? "rf_abbrechen" : "rf_entfernen"}" data-auftrag="${esc(x.id)}">${offen ? "Abbrechen" : "Entfernen"}</button></div>`
        + `${antworten && auf ? this._rfAntwortFormHtml(x, platz) : ""}${meldung}</div>`;
      return html;
    }

    /** „Antworten“ nur unter der neuesten Rückfrage zum selben Bezug, wenn sie beantwortet ist – kommt danach schon eine
     * neue, wartet man auf deren Antwort. */
    _rfAntwortenMoeglich(x) {
      if (!this._rfDa() || x.status !== "beantwortet" || !x.antwort) return false;
      const zeit = (y) => Date.parse(y.erstellt || "") || 0;
      const liste = this._rfFuer(x.bezug);
      const neueste = liste.reduce((n, y) => (!n || zeit(y) >= zeit(n) ? y : n), null);
      return !!neueste && neueste.id === x.id;
    }

    /** Feld für die Antwort direkt unter der Antwort von Claude: geht als neue Rückfrage zum selben Bezug – Claude bekommt
     * dabei die letzten Fragen und Antworten dazu (frueher) und sieht so, worauf du antwortest. */
    _rfAntwortFormHtml(x, platz) {
      const k = `antwort:${platz}:${x.id}`;
      const entwurf = this._rfEntwurf[k] || {};
      const opt = wannOptionen(this._rf);
      const wahl = opt.some(([w]) => w === entwurf.wann) ? entwurf.wann : "sofort";
      const b = x.bezug || { art: "allgemein", id: "" };
      return `<div class="rf-form rf-antwort"><textarea rows="2" data-rf="${esc(k)}" placeholder="Deine Antwort – z. B. „Passt so, ist für mich in Ordnung“ oder eine Nachfrage">${esc(entwurf.text || "")}</textarea>`
        + `<div class="rf-zeile knoepfe klein"><select data-rf-wann="${esc(k)}" aria-label="Wann?">`
        + opt.map(([w, n]) => `<option value="${esc(w)}"${w === wahl ? " selected" : ""}>${esc(n)}</option>`).join("")
        + `</select><button class="haupt" data-aktion="rf_fragen" data-art="${esc(b.art || "allgemein")}" data-id="${esc(b.id || "")}" data-auf="${esc(x.id)}" data-ort="${platz}">`
        + `<ha-icon icon="mdi:send"></ha-icon>Senden</button><button data-aktion="rf_antworten" data-auftrag="${esc(x.id)}" data-ort="${platz}">Abbrechen</button></div>`
        + `<div class="klein">Geht als neue Rückfrage zum selben Thema; Claude sieht dabei die Frage und seine Antwort davor.</div></div>`;
    }

    // ---------------------------------------------------------------- Antwort kopieren, teilen, als Aufgabe

    _antwortKnoepfe(x) {
      const id = esc(x.id);
      const aufgabe = this._faDa() ? `<button data-aktion="rf_aufgabe" data-auftrag="${id}" title="Als Aufgabe in peBs Familienaufgaben anlegen – das Formular öffnet sich vorausgefüllt"><ha-icon icon="mdi:clipboard-plus-outline"></ha-icon>Als Aufgabe</button>` : "";
      return `<button data-aktion="rf_kopieren" data-auftrag="${id}" title="Antwort in die Zwischenablage kopieren"><ha-icon icon="mdi:content-copy"></ha-icon>Kopieren</button>`
        + `<button data-aktion="rf_teilen" data-auftrag="${id}" title="Frage und Antwort an eine App senden"><ha-icon icon="mdi:share-variant"></ha-icon>Teilen</button>${aufgabe}`;
    }

    /** Worum es geht: Befund, Bereich oder allgemeine Frage. */
    _worum(x) {
      const bezug = x.bezug || { art: "allgemein" };
      if (bezug.art === "befund") {
        const b = this._befund(bezug.id);
        return { art: "Befund", titel: (b && b.titel) || bezug.titel || "Befund", befund: b };
      }
      if (bezug.art === "bereich") return { art: "Bereich", titel: this._bereichName(bezug.id) || bezug.titel || bezug.id };
      return { art: "", titel: "Allgemeine Frage" };
    }

    _quellenText(x) {
      return (x.quellen || []).map((q) => {
        if (q.url) return q.titel && q.titel !== q.url ? `${q.titel}: ${q.url}` : q.url;
        if (q.entitaet) return `${q.titel || q.entitaet} (${q.entitaet})`;
        return q.titel || "";
      }).filter(Boolean);
    }

    /** Frage und Antwort als Text – zum Teilen (kurz) bzw. als Notiz einer Aufgabe (mit Befund und Vorschlägen). */
    _antwortText(x, notiz = false) {
      const w = this._worum(x);
      const z = [w.art ? `${w.art}: ${w.titel}` : w.titel];
      if (notiz && w.befund) {
        if (w.befund.text) z.push(kuerzen(w.befund.text, 900));
        if (w.befund.kosten) z.push(`Kosten: ${kuerzen(w.befund.kosten, 300)}`);
        if (w.befund.tipp) z.push(`Tipp: ${kuerzen(w.befund.tipp, 300)}`);
      }
      z.push("", `Frage${notiz && x.erstellt ? ` (${datumUhr(x.erstellt)})` : ""}:`, x.text || "");
      z.push("", `Antwort von Claude${x.beantwortet ? ` (${datumUhr(x.beantwortet)})` : ""}:`, x.antwort || "");
      if (notiz) for (const v of x.vorschlaege || []) z.push("", `Vorschlag${v.uebernommen ? " (übernommen)" : ""}: ${v.text}`);
      const quellen = this._quellenText(x);
      if (quellen.length) z.push("", "Quellen:", ...quellen.map((q) => `• ${q}`));
      z.push("", `– aus ${HERKUNFT} (Home Assistant)`);
      let t = z.join("\n");
      if (notiz && t.length > FA_NOTIZ_MAX) t = `${t.slice(0, FA_NOTIZ_MAX - 1).trimEnd()}…`;
      return t;
    }

    /** Kurze Rückmeldung direkt am Knopf (eine Meldung oben ist beim Weiterscrollen nicht zu sehen). */
    _knopfMeldung(el, text, icon = "mdi:check") {
      if (el && !el.isConnected) {
        el = this.shadowRoot.querySelector(`[data-aktion="${el.dataset.aktion}"][data-auftrag="${CSS.escape(el.dataset.auftrag || "")}"]`);
      }
      if (!el) return;
      if (el._vorher === undefined) el._vorher = el.innerHTML;
      el.innerHTML = `<ha-icon icon="${icon}"></ha-icon>${esc(text)}`;
      el.classList.add("erledigt-knopf");
      clearTimeout(el._zeit);
      el._zeit = setTimeout(() => {
        el.innerHTML = el._vorher;
        el._vorher = undefined;
        el.classList.remove("erledigt-knopf");
      }, 2500);
    }

    /** In die Zwischenablage – ohne HTTPS gibt es navigator.clipboard nicht, dann über ein unsichtbares Textfeld. */
    async _kopieren(text) {
      try {
        if (navigator.clipboard && navigator.clipboard.writeText && window.isSecureContext) {
          await navigator.clipboard.writeText(text);
          return true;
        }
      } catch (err) { /* weiter mit dem Rückfall */ }
      const feld = document.createElement("textarea");
      feld.value = text;
      feld.setAttribute("readonly", "");
      feld.style.cssText = "position:fixed;top:0;left:0;width:1px;height:1px;opacity:0;";
      (this.shadowRoot.querySelector("ha-card") || this.shadowRoot).appendChild(feld);
      feld.select();
      feld.setSelectionRange(0, text.length);
      let ok = false;
      try { ok = document.execCommand("copy"); } catch (err) { ok = false; }
      feld.remove();
      return ok;
    }

    async _antwortKopieren(el, x) {
      const ok = await this._kopieren(x.antwort || "");
      this._knopfMeldung(el, ok ? "Kopiert" : "Kopieren ging nicht", ok ? "mdi:check" : "mdi:alert-circle-outline");
    }

    _androidApp() {
      const ua = navigator.userAgent || "";
      return !!window.externalApp || (/Android/i.test(ua) && /Home ?Assistant\//i.test(ua));
    }

    /** Teilen: In der Android-App von Home Assistant öffnet ein intent:-Link die Auswahl „Teilen mit …“; im Browser
     *  (HTTPS) die Teilen-Funktion des Systems, sonst kopieren. */
    async _antwortTeilen(el, x) {
      const titel = `Rückfrage an Claude: ${this._worum(x).titel}`;
      const text = this._antwortText(x);
      if (this._androidApp()) {
        const k = encodeURIComponent;
        window.location.href = `intent:#Intent;action=android.intent.action.SEND;type=text/plain;S.android.intent.extra.SUBJECT=${k(titel)};S.android.intent.extra.TEXT=${k(text)};end`;
        return;
      }
      if (navigator.share) {
        try {
          await navigator.share({ title: titel, text });
          return;
        } catch (err) {
          if (err && err.name === "AbortError") return; // Auswahl geschlossen
        }
      }
      const ok = await this._kopieren(text);
      this._knopfMeldung(el, ok ? "Kopiert – in der App einfügen" : "Teilen geht hier nicht", ok ? "mdi:check" : "mdi:alert-circle-outline");
    }

    _faSensor() {
      const st = (this._hass && this._hass.states) || {};
      if (st[FA_SENSOR]) return st[FA_SENSOR];
      const id = Object.keys(st).find((e) => e.startsWith(FA_SENSOR) && "in_planung" in (st[e].attributes || {}));
      return id ? st[id] : null;
    }

    _faDa() {
      return !!((this._hass && this._hass.services && this._hass.services.familienaufgaben) || customElements.get(FA_KARTE));
    }

    /** Sprunglink zur Aufgabe auf der Seite mit der Karte von peBs Familienaufgaben (Option „Link“ der Integration). */
    _faLink(id) {
      const s = this._faSensor();
      const basis = (s && s.attributes && s.attributes.link) || "/familienaufgaben";
      return `${basis}${basis.includes("?") ? "&" : "?"}aufgabe=${encodeURIComponent(id)}`;
    }

    _aufgabeVorlage(x) {
      const w = this._worum(x);
      const frage = String(x.text || "").split("\n")[0];
      const titel = w.art === "Befund" ? w.titel : w.art === "Bereich" ? `${w.titel}: ${frage}` : frage;
      return { titel: kuerzen(titel, 120), notiz: this._antwortText(x, true), tags: ["Haus"], quelle: HERKUNFT };
    }

    /** Als Aufgabe: Formular von peBs Familienaufgaben vorausgefüllt über dieser Seite; bei älteren Fassungen nach
     *  Rückfrage direkt anlegen. Die angelegte Aufgabe merkt sich die Rückfrage (Sprunglink unter der Antwort). */
    async _alsAufgabe(el, x) {
      const vorlage = this._aufgabeVorlage(x);
      const K = customElements.get(FA_KARTE);
      let r = null;
      el.disabled = true;
      try {
        if (K && typeof K.neueAufgabe === "function") {
          r = await K.neueAufgabe(this._hass, vorlage); // null = abgebrochen
        } else if (this._hass.services && this._hass.services.familienaufgaben && this._hass.services.familienaufgaben.speichern) {
          // eslint-disable-next-line no-alert
          if (!confirm(`Aufgabe „${vorlage.titel}“ in peBs Familienaufgaben anlegen?\n\nNotiz: Frage, Antwort und Quellen.`)) return;
          const w = await this._hass.callWS({ type: "call_service", domain: "familienaufgaben", service: "speichern", service_data: { aufgabe: { titel: vorlage.titel, notiz: vorlage.notiz, tags: vorlage.tags } }, return_response: true });
          const antwort = (w && w.response) || {};
          if (!antwort.ok || !antwort.aufgabe) throw new Error(antwort.fehler || "Speichern ging nicht.");
          r = { id: antwort.aufgabe.id, titel: antwort.aufgabe.titel };
        } else {
          // eslint-disable-next-line no-alert
          alert("peBs Familienaufgaben ist nicht eingerichtet.");
        }
      } catch (err) {
        // eslint-disable-next-line no-alert
        alert(`Aufgabe anlegen: ${err && err.message ? err.message : err}`);
      } finally {
        el.disabled = false;
      }
      if (r && r.id) {
        await this._rfDienst({ aktion: "aufgabe", auftrag: x.id, aufgabe_id: r.id, aufgabe_titel: r.titel || vorlage.titel });
        await this._rfLaden();
      }
    }

    // ---------------------------------------------------------------- Bedienung der Rückfragen

    async _rfFragen(el) {
      const bezug = { art: el.dataset.art || "allgemein", id: el.dataset.id || "" };
      const auf = el.dataset.auf || ""; // Antwort auf eine Antwort von Claude: eigenes Feld direkt darunter
      const platz = el.dataset.ort || "";
      const k = auf ? `antwort:${platz}:${auf}` : bezugKey(bezug);
      const form = el.closest(".rf-form");
      const feld = form && form.querySelector("textarea");
      const auswahl = form && form.querySelector("select");
      const text = ((feld && feld.value) || "").trim();
      const wahl = (auswahl && auswahl.value) || "sofort";
      if (!text) {
        this._rfMeldung = { k, text: "Bitte eine Frage oder einen Auftrag eingeben." };
        this._zeichnen();
        return;
      }
      const [wann, stunden] = wahl.split(":");
      const daten = { aktion: "neu", text, wann };
      if (stunden) daten.stunden = Number(stunden);
      if (bezug.art === "befund") daten.befund_id = bezug.id;
      if (bezug.art === "bereich") daten.bereich = bezug.id;
      el.disabled = true;
      const r = await this._rfDienst(daten);
      el.disabled = false;
      if (!r) return;
      delete this._rfEntwurf[k];
      if (auf) this._rfAntwortAuf.delete(`${platz}|${auf}`);
      for (const key of [...this._offen.keys()]) if (key.startsWith("rf") && key.endsWith(`|${k}`)) this._offen.set(key, false);
      this._rfMeldungZeigen(k, r.hinweis || "Gesendet.");
      const aktiv = this.shadowRoot.activeElement;
      if (aktiv && aktiv.blur) aktiv.blur(); // sonst wartet das Neuzeichnen auf das Verlassen des Textfelds
      await this._rfLaden();
    }

    _rfMeldungZeigen(k, text) {
      this._rfMeldung = { k, text };
      clearTimeout(this._rfMeldungUhr);
      this._rfMeldungUhr = setTimeout(() => {
        this._rfMeldung = null;
        if (this._tippt()) this._spaeter = true;
        else this._zeichnen();
      }, 20000);
    }

    /** Zum Bezug einer Rückfrage springen: Bereich (und Befund) aufklappen und hinscrollen. */
    _rfZu(art, id) {
      const ziel = art === "bereich" ? (id === "messung" ? "messung" : `b|${id}`) : `f|${id}`;
      if (art === "befund") this._offen.set(`b|${befundBereich(id)}`, true);
      this._offen.set(ziel, true);
      this._zeichnen();
      const el = this.shadowRoot.querySelector(`details[data-k="${CSS.escape(ziel)}"]`);
      if (el) PebsPosition.zeigen(el);
    }

    async _rfAktion(el, aktion) {
      if (aktion === "rf_fragen") return this._rfFragen(el);
      if (aktion === "rf_zu") return this._rfZu(el.dataset.art, el.dataset.id);
      if (aktion === "rf_entitaet") {
        this.dispatchEvent(new CustomEvent("hass-more-info", { detail: { entityId: el.dataset.id }, bubbles: true, composed: true }));
        return undefined;
      }
      if (aktion === "rf_aufgabe_oeffnen") {
        navigieren(this._faLink(el.dataset.id));
        return undefined;
      }
      const x = this._auftraege().find((y) => y.id === el.dataset.auftrag);
      if (!x) return undefined;
      if (aktion === "rf_antworten") {
        const platz = el.dataset.ort || "";
        const sk = `${platz}|${x.id}`;
        if (this._rfAntwortAuf.has(sk)) this._rfAntwortAuf.delete(sk); else this._rfAntwortAuf.add(sk);
        this._zeichnen();
        const feld = [...this.shadowRoot.querySelectorAll("textarea[data-rf]")].find((t) => t.dataset.rf === `antwort:${platz}:${x.id}`);
        if (feld && typeof feld.focus === "function") {
          feld.focus({ preventScroll: true });
          PebsPosition.zeigen((feld.closest && feld.closest(".rf-antwort")) || feld, { ganz: true });
        }
        return undefined;
      }
      if (aktion === "rf_kopieren") return this._antwortKopieren(el, x);
      if (aktion === "rf_teilen") return this._antwortTeilen(el, x);
      if (aktion === "rf_aufgabe") return this._alsAufgabe(el, x);
      const art = { rf_abbrechen: "abbrechen", rf_entfernen: "entfernen", rf_uebernehmen: "uebernehmen" }[aktion];
      if (!art) return undefined;
      const daten = { aktion: art, auftrag: x.id };
      if (art === "uebernehmen") {
        const v = (x.vorschlaege || [])[Number(el.dataset.nr)];
        // eslint-disable-next-line no-alert
        if (v && v.art === "einstellung" && !confirm(`${v.text}\n\nÜbernehmen? Die Hausanalyse startet dafür neu.`)) return undefined;
        daten.vorschlag = Number(el.dataset.nr);
      }
      el.disabled = true;
      const r = await this._rfDienst(daten);
      el.disabled = false;
      if (r && art === "uebernehmen") this._rfMeldungZeigen(bezugKey(x.bezug), r.hinweis || "Übernommen.");
      await this._rfLaden();
      return undefined;
    }

    /** Neue Antworten als gelesen melden, sobald sie wirklich zu sehen sind (aufgeklappt und im Bild) – sie bleiben
     *  bis zum Neuladen der Seite grün umrandet. Ohne IntersectionObserver: sobald sie aufgeklappt angezeigt werden. */
    _gelesenPruefen() {
      if (!this._rf || !this._hass || !this.isConnected) return;
      const neue = [...this.shadowRoot.querySelectorAll(".auftrag.neu[data-auftrag]")]
        .filter((el) => istNeu(this._auftraege().find((y) => y.id === el.dataset.auftrag)));
      if (typeof IntersectionObserver === "function") {
        if (!this._beobachter) {
          this._beobachter = new IntersectionObserver((eintraege) => {
            for (const e of eintraege) {
              if (e.isIntersecting && (e.intersectionRatio >= 0.3 || e.intersectionRect.height >= 120)) this._alsGelesen(e.target.dataset.auftrag);
            }
          }, { threshold: [0, 0.3, 0.6] });
        }
        this._beobachter.disconnect();
        neue.forEach((el) => this._beobachter.observe(el));
        return;
      }
      neue.forEach((el) => { if (el.getClientRects().length) this._alsGelesen(el.dataset.auftrag); });
    }

    _alsGelesen(id) {
      if (!id || this._gelesenGesendet.has(id) || document.visibilityState === "hidden") return;
      const x = this._auftraege().find((y) => y.id === id);
      if (!istNeu(x)) return;
      this._gelesenGesendet.add(id);
      this._neuGezeigt.add(id);
      x.gelesen = new Date().toISOString();
      this._hass.callWS({ type: "call_service", domain: DOMAIN, service: "auftrag", service_data: { aktion: "gelesen", auftrag: id }, return_response: true }).catch(() => {});
    }

    connectedCallback() {
      if (this._rf) setTimeout(() => this._gelesenPruefen(), 100);
    }

    disconnectedCallback() {
      if (this._beobachter) this._beobachter.disconnect();
    }

    _verlaufHtml(bereiche) {
      const offen = this._istOffen("verlauf", false);
      const v = this._verlauf;
      const namen = Object.fromEntries((bereiche || []).map((b) => [b.key, b.name]));
      let html = `<details class="bereich verlauf"${offen ? " open" : ""} data-k="verlauf"><summary>`
        + `<ha-icon icon="mdi:history" style="color:var(--primary-color)"></ha-icon>`
        + `<span class="mitte"><span class="name">Verlauf</span><span class="unter">${esc(v
          ? `${v.eintraege.length} Befunde in den letzten ${v.tage} Tagen – auch die nicht mehr angezeigten`
          : "alle Befunde der letzten Tage mit allen Texten – auch die nicht mehr angezeigten")}</span></span>`
        + `<ha-icon class="pfeil" icon="mdi:chevron-double-down"></ha-icon></summary><div class="inhalt">`;
      if (this._verlaufFehler) html += `<div class="leer">Verlauf nicht abrufbar: ${esc(this._verlaufFehler)}</div>`;
      if (!v) return `${html}<div class="leer">${this._verlaufLaedt ? "Lädt …" : ""}</div></div></details>`;
      html += `<div class="filter">`
        + `<button class="${this._nurBeendet ? "" : "an"}" data-aktion="verlauf_filter" data-wert="alle">Alle</button>`
        + `<button class="${this._nurBeendet ? "an" : ""}" data-aktion="verlauf_filter" data-wert="beendet">Nur nicht mehr angezeigte</button>`
        + `<button data-aktion="verlauf_laden" data-wert="${v.tage}" data-pebs-ak title="Neu laden"><ha-icon icon="mdi:refresh"></ha-icon></button></div>`;
      const gruppen = verlaufGruppen(v.eintraege, new Date(), this._nurBeendet);
      if (!gruppen.length) html += `<div class="leer">Keine Befunde in diesem Zeitraum.</div>`;
      for (const g of gruppen) {
        html += `<div class="tag">${esc(g.titel)}</div>`;
        for (const e of g.eintraege) {
          const k = `v|${e.id}`;
          const farbe = FARBE[e.stufe] || FARBE.info;
          html += `<details class="befund"${this._istOffen(k, false) ? " open" : ""} data-k="${esc(k)}"><summary>`
            + `<ha-icon icon="${esc(e.symbol || "mdi:information-outline")}" style="color:${farbe}"></ha-icon>`
            + `<span class="t">${esc(e.titel)}<span class="wann">${esc(zeitraumText(e))}</span></span>`
            + (e.kosten_kurz ? `<span class="euro">${esc(e.kosten_kurz)}</span>` : "")
            + `</summary><div class="koerper">${this._befundKoerper(e)}`
            + `<p class="quelle">Bereich: ${esc(namen[e.bereich] || e.bereich || "")}</p>`
            + this._befundWg(e, { verlauf: true, bereich: namen[e.bereich] || e.bereich || "" })
            + (e.bis ? this._auftraegeHtml({ art: "befund", id: e.befund }, "v") + this._frageDetails({ art: "befund", id: e.befund }, "Rückfrage an Claude", "v") : "")
            + `</div></details>`;
        }
      }
      const mehr = VERLAUF_TAGE.find((t) => t > v.tage);
      html += `<div class="knoepfe">${mehr ? `<button data-aktion="verlauf_laden" data-wert="${mehr}">Ältere laden (${mehr} Tage)</button>` : ""}</div>`;
      html += `<div class="fuss">Gespeichert sind ${esc(v.gespeichert)} Einträge${v.aeltester ? ` seit ${esc(tagKurz(new Date(v.aeltester)))}` : ""}`
        + ` – ${this._verlaufLaedt ? "lädt …" : `Stand ${esc(uhr(new Date(v.geladen)))}`}.</div>`;
      return `${html}</div></details>`;
    }

    _messungHtml() {
      const s = this._zustand(MESSUNG);
      if (!s) return "";
      const v = s.attributes || {};
      const offen = this._istOffen("messung", ["zuordnung", "bereit", "messen", "warten", "zwischenergebnis"].includes(s.state) || !!this._cfg.nur_messung);
      // Befunde der Messung zählen oben in der Zusammenfassung mit – deshalb auch hier ihre Schildchen
      const mb = ((this._zustand(STATUS) || {}).attributes?.bereiche || []).find((x) => x.key === "messung");
      let html = `<details class="bereich messung"${offen ? " open" : ""} data-k="messung"><summary>`
        + `<ha-icon icon="mdi:clipboard-pulse-outline" style="color:var(--primary-color)"></ha-icon>`
        + `<span class="mitte"><span class="name">${esc(v.titel || "Heizkörper-Messung")}</span>`
        + `<span class="unter">${esc(v.runde && v.runden_gesamt ? `Runde ${v.runde} von ${v.runden_gesamt}` : "geführte Messung mit Anlegefühlern")}</span></span>`
        + this._rfChip(this._rfImBereich("messung"), true)
        + (mb && mb.status !== "inaktiv" ? stufenChips(stufenZahlen(mb, null), mb.status) : "")
        + `<ha-icon class="pfeil" icon="mdi:chevron-double-down"></ha-icon></summary><div class="inhalt">`;
      html += this._hilfeMessung();
      if (typeof v.fortschritt === "number") {
        html += `<div class="balken"><div style="width:${Math.round(v.fortschritt * 100)}%"></div></div>`;
      }
      const knoepfe = (v.knoepfe || []).map(knopfDaten);
      const knopfHtml = () => {
        if (!knoepfe.length) return "";
        let k = `<div class="knoepfe">`;
        for (const b of knoepfe) {
          k += `<button class="${esc(b.art)}" data-aktion="messung" data-wert="${esc(b.aktion)}"><ha-icon icon="${esc(b.icon)}"></ha-icon>${esc(b.text)}</button>`;
        }
        return `${k}</div>`;
      };
      html += knopfHtml();
      html += `<div class="anleitung" data-markdown="anleitung"></div>`;
      const punkte = v.messpunkte || [];
      if (punkte.length) {
        html += `<table class="punkte"><tr><th>Messstelle</th><th>Fühler jetzt</th></tr>`;
        for (const p of punkte) {
          const st = p.fuehler ? this._zustand(p.fuehler) : null;
          const wert = st && !Number.isNaN(parseFloat(st.state)) ? `${parseFloat(st.state).toLocaleString("de-DE", { maximumFractionDigits: 1 })} °C` : "–";
          const name = st ? (st.attributes.friendly_name || p.fuehler) : "";
          html += `<tr><td>${p.fuehler ? "✅" : "⬜"} ${esc(p.text)}</td><td>${p.fuehler ? `<b>${esc(wert)}</b><br><small>${esc(name)}</small>` : "<small>noch offen</small>"}</td></tr>`;
        }
        html += `</table>`;
      }
      if (v.hilfe) {
        const hilfeOffen = this._istOffen("hilfe", false);
        html += `<details class="hilfe" data-k="hilfe"${hilfeOffen ? " open" : ""}><summary>Anleitung: koppeln und anbringen</summary>`
          + `<div class="anleitung" data-markdown="hilfe"></div></details>`;
      }
      if (v.meldung) html += `<div class="meldung">${esc(v.meldung)}</div>`;
      const erg = v.ergebnisse || [];
      if (erg.length) {
        html += `<table><tr><th>Heizkörper</th><th>Ergebnis</th></tr>`;
        for (const e of erg) {
          const farbe = URTEIL_FARBE[e.stufe] || FARBE.info;
          html += `<tr><td><span class="punkt" style="background:${farbe}"></span>${esc(e.heizkoerper)}<br><small>${esc(e.thermostat_name || "")}</small></td>`
            + `<td><b>${esc(e.titel)}</b><br><small>${esc(e.text)}</small>${e.empfehlung ? `<br><small><b>Tipp:</b> ${esc(e.empfehlung)}</small>` : ""}</td></tr>`;
        }
        html += `</table>`;
        // Weitergeben: alle Ergebnisse der Messung als Text
        const ergText = erg.map((e) => [`${e.heizkoerper}${e.thermostat_name ? ` (${e.thermostat_name})` : ""}: ${e.titel}`, e.text, e.empfehlung ? `Tipp: ${e.empfehlung}` : ""].filter(Boolean).join("\n")).join("\n\n");
        html += PebsWeitergeben.knoepfe(this, { id: "messung:ergebnis", titel: `${v.titel || "Heizkörper-Messung"}: Ergebnis`, text: ergText, quelle: HERKUNFT, tags: ["Haus", "Heizung"] });
      }
      html += this._auftraegeHtml({ art: "bereich", id: "messung" })
        + this._frageDetails({ art: "bereich", id: "messung" }, "Frage an Claude zur Heizkörper-Messung");
      return `${html}</div></details>`;
    }

    /** Gewählten Wert verwerfen, sobald Home Assistant ihn meldet (oder die Frist abgelaufen ist). */
    _mtAbgleichen(s) {
      const zahl = parseFloat(s.state);
      if (this._mt !== null && !this._mtUhr && Number.isFinite(zahl) && Math.abs(zahl - this._mt) < 1e-6) {
        this._mt = null;
        clearTimeout(this._mtFrist);
        this._mtFrist = null;
      }
    }

    _messtempHtml() {
      const s = this._zustand(MESSTEMP);
      const name = this._cfg.titel || "Mess-Solltemperatur";
      if (!s) {
        return `<ha-card class="kachel"><div class="leer">${esc(name)}: nicht gefunden – ist peBs Hausanalyse Live eingerichtet?</div></ha-card>`;
      }
      this._mtAbgleichen(s);
      const a = s.attributes || {};
      const einheit = a.unit_of_measurement || "°C";
      const zahl = parseFloat(s.state);
      const istZahl = Number.isFinite(zahl);
      const wert = this._mt !== null ? this._mt : istZahl ? zahl : null;
      const anzeige = istZahl ? `${zahlDe(zahl, 1, 1)} ${einheit}` : s.state === "unavailable" ? "nicht verfügbar" : "unbekannt";
      const offen = this._istOffen("mt_hilfe", false);
      const min = a.min !== undefined && Number.isFinite(Number(a.min)) ? Number(a.min) : -Infinity;
      const max = a.max !== undefined && Number.isFinite(Number(a.max)) ? Number(a.max) : Infinity;
      const aus = wert === null;
      let html = `<ha-card class="kachel"><div class="mt-kopf">`
        + `<button class="mt-symbol" data-aktion="mt_info" title="Verlauf und Details"><ha-icon icon="${esc(this._cfg.icon || a.icon || "mdi:thermometer-check")}"></ha-icon></button>`
        + `<div class="mt-text"><div class="mt-name" data-aktion="mt_info">${esc(name)}</div>`
        + `<div class="mt-wert"><span>${esc(anzeige)}</span>`
        + `<button class="frage${offen ? " an" : ""}" data-aktion="mt_hilfe" aria-expanded="${offen}" aria-label="Erklärung ${offen ? "zuklappen" : "aufklappen"}" title="Was bewirkt das?">`
        + `<ha-icon icon="${offen ? "mdi:help-circle" : "mdi:help-circle-outline"}"></ha-icon></button></div></div></div>`;
      if (offen) html += `<div class="mt-hilfe">${messtempHilfe(a)}</div>`;
      html += `<div class="mt-steuer">`
        + `<button data-aktion="mt_stufe" data-wert="-1" title="Niedriger"${aus || wert <= min ? " disabled" : ""}><ha-icon icon="mdi:minus"></ha-icon></button>`
        + `<span class="mt-zahl">${aus ? "–" : `${esc(zahlDe(wert))} ${esc(einheit)}`}</span>`
        + `<button data-aktion="mt_stufe" data-wert="1" title="Höher"${aus || wert >= max ? " disabled" : ""}><ha-icon icon="mdi:plus"></ha-icon></button>`
        + `</div></ha-card>`;
      return html;
    }

    /** − / +: Wert sofort zeigen, erst nach einer kurzen Pause an Home Assistant senden (mehrmals tippen = ein Aufruf). */
    _mtStufe(richtung) {
      const s = this._zustand(MESSTEMP);
      if (!s || !this._hass) return;
      const basis = this._mt !== null ? this._mt : parseFloat(s.state);
      if (!Number.isFinite(basis)) return;
      const neu = stufe(basis, richtung, s.attributes || {});
      if (neu === basis) return;
      this._mt = neu;
      clearTimeout(this._mtFrist);
      this._mtFrist = null;
      clearTimeout(this._mtUhr);
      this._mtUhr = setTimeout(() => this._mtSenden(), 700);
      this._zeichnen();
    }

    async _mtSenden() {
      this._mtUhr = null;
      const wert = this._mt;
      if (wert === null || !this._hass) return;
      try {
        await this._hass.callService("number", "set_value", { entity_id: MESSTEMP, value: wert });
      } catch (err) {
        this._mt = null;
        this._zeichnen();
        // eslint-disable-next-line no-alert
        alert(`Fehler: ${err && err.message ? err.message : err}`);
        return;
      }
      // bis Home Assistant den neuen Wert meldet, den gewählten zeigen – höchstens 8 Sekunden
      this._mtFrist = setTimeout(() => {
        this._mtFrist = null;
        if (this._mt === wert && !this._mtUhr) {
          this._mt = null;
          this._zeichnen();
        }
      }, 8000);
      this._zeichnen();
    }

    async _verbinden() {
      const root = this.shadowRoot;
      root.querySelectorAll("input[data-typenschild]").forEach((eingabe) => {
        eingabe.addEventListener("change", () => {
          const datei = eingabe.files && eingabe.files[0];
          if (datei) this._typenschildHochladen(eingabe.dataset.typenschild, datei);
        });
      });
      root.querySelectorAll("textarea[data-entwurf], input[data-feld]").forEach((t) => {
        t.addEventListener("input", () => this._entwuerfe.set(t.dataset.entwurf || `${t.dataset.k}|${t.dataset.feld}`, t.value));
        t.addEventListener("blur", () => {
          // erst nach einem Klick auf „So gewollt“ & Co. neu zeichnen, sonst ginge der Klick ins Leere
          setTimeout(() => {
            if (this._spaeter && !this._tippt()) {
              this._spaeter = false;
              this._zeichnen();
            }
          }, 400);
        });
      });
      // Rückfragen: Entwurf und Zeitpunkt über das Neuzeichnen hinweg behalten
      root.querySelectorAll("textarea[data-rf]").forEach((t) => {
        t.addEventListener("input", () => { (this._rfEntwurf[t.dataset.rf] ||= {}).text = t.value; });
        t.addEventListener("blur", () => {
          setTimeout(() => {
            if (this._spaeter && !this._tippt()) {
              this._spaeter = false;
              this._zeichnen();
            }
          }, 400);
        });
      });
      root.querySelectorAll("select[data-rf-wann]").forEach((sel) => {
        sel.addEventListener("change", () => { (this._rfEntwurf[sel.dataset.rfWann] ||= {}).wann = sel.value; });
      });
      root.querySelectorAll("details[data-k]").forEach((d) => {
        d.addEventListener("toggle", () => {
          this._offen.set(d.dataset.k, d.open);
          if (d.dataset.k === "verlauf" && d.open && !this._verlauf) this._verlaufLaden(VERLAUF_TAGE[0]);
          // ohne IntersectionObserver: neue Antworten beim Aufklappen als gelesen prüfen (sonst merkt er es selbst)
          if (d.open && typeof IntersectionObserver !== "function") setTimeout(() => this._gelesenPruefen(), 60);
        });
      });
      // Fragefeld nur nach einem Tipp auf „Rückfrage an Claude“ fokussieren – nicht, wenn es beim Neuzeichnen offen ist
      root.querySelectorAll("details.rueckfrage > summary").forEach((sum) => {
        sum.addEventListener("click", () => setTimeout(() => {
          const d = sum.parentElement;
          const t = d && d.open ? d.querySelector("textarea") : null;
          if (t) t.focus();
        }, 60));
      });
      root.querySelectorAll("[data-aktion]").forEach((el) => {
        el.addEventListener("click", async (ev) => {
          ev.preventDefault();
          ev.stopPropagation();
          const aktion = el.dataset.aktion;
          if (aktion.startsWith("rf_")) {
            await this._rfAktion(el, aktion);
            return;
          }
          if (aktion === "analysieren") {
            // Animierter Knopf: ⟳ dreht sich, bis die Analyse fertig ist, danach ✓ bzw. ⚠
            await PebsAktualisieren.anbinden(this.shadowRoot).aktualisieren(el,
              async () => (await this._dienst("analysieren")) || this._letzterFehler || false,
              { laeuft: "Wird analysiert …", ok: "Analysiert", fehler: "Nicht analysiert" });
          } else if (aktion === "ausblenden") {
            await this._dienst("befund_ausblenden", { befund_id: el.dataset.id, tage: 7 });
          } else if (aktion === "antwort") {
            const feld = el.closest(".antwort") && el.closest(".antwort").querySelector("textarea");
            const notiz = feld ? feld.value : this._entwuerfe.get(el.dataset.id) || "";
            el.disabled = true;
            await this._dienst("befund_beantworten", { befund_id: el.dataset.id, antwort: el.dataset.wert, notiz });
            this._entwuerfe.delete(el.dataset.id);
            el.disabled = false;
          } else if (aktion === "geraet_speichern") {
            const kasten = el.closest("details.geraet");
            const daten = { geraet: el.dataset.geraet };
            (kasten ? kasten.querySelectorAll("[data-feld]") : []).forEach((f) => { daten[f.dataset.feld] = f.value.trim(); });
            for (const z of ["etikett_kwh", "baujahr"]) {
              if (z in daten) {
                const n = parseFloat(String(daten[z]).replace(/\./g, z === "baujahr" ? "" : ".").replace(",", "."));
                daten[z] = Number.isFinite(n) ? n : 0;
              }
            }
            // Der Knopf zeigt „Wird gespeichert …“, dann „✓ Gespeichert“ oder „✗ Nicht gespeichert“ mit Grund
            await this._sp.speichern(el, async () => {
              this._letzterFehler = "";
              if (!(await this._dienst("geraet_angaben", daten, true))) return this._letzterFehler || false;
              for (const s of [...this._entwuerfe.keys()]) if (s.startsWith(`g|${el.dataset.geraet}|`)) this._entwuerfe.delete(s);
              this._meldung(el.dataset.geraet, "Gerätedaten gespeichert.", 15000);
              return true;
            });
          } else if (aktion === "geraet_ausblenden" || aktion === "geraet_einblenden") {
            el.disabled = true;
            await this._geraetAusblenden(el.dataset.geraet, el.dataset.name, aktion === "geraet_einblenden");
            el.disabled = false;
          } else if (aktion === "verlauf_laden") {
            const laden = async () => {
              await this._verlaufLaden(Number(el.dataset.wert) || VERLAUF_TAGE[0]);
              return this._verlaufFehler || true;
            };
            // ⟳ im Verlauf: animierter Knopf („Ältere laden“ ohne)
            if (el.hasAttribute("data-pebs-ak")) await PebsAktualisieren.anbinden(this.shadowRoot).aktualisieren(el, laden);
            else await laden();
          } else if (aktion === "verlauf_filter") {
            this._nurBeendet = el.dataset.wert === "beendet";
            this._zeichnen();
          } else if (aktion === "mt_hilfe") {
            this._offen.set("mt_hilfe", !this._istOffen("mt_hilfe", false));
            this._zeichnen();
          } else if (aktion === "mt_stufe") {
            this._mtStufe(Number(el.dataset.wert) || 0);
          } else if (aktion === "mt_info") {
            this.dispatchEvent(new CustomEvent("hass-more-info", { detail: { entityId: MESSTEMP }, bubbles: true, composed: true }));
          } else if (aktion === "messung") {
            const wert = el.dataset.wert;
            // eslint-disable-next-line no-alert
            if (RUECKFRAGE[wert] && !confirm(RUECKFRAGE[wert])) return;
            el.disabled = true;
            await this._dienst("messung", { aktion: wert });
            el.disabled = false;
          }
        });
      });
      this._gelesenPruefen();
      const ziele = root.querySelectorAll(".anleitung[data-markdown]");
      if (ziele.length) {
        const s = this._zustand(MESSUNG);
        const attr = (s && s.attributes) || {};
        const bereit = await markdownBereit();
        ziele.forEach((ziel) => {
          const text = attr[ziel.dataset.markdown] || "";
          if (bereit) {
            const md = document.createElement("ha-markdown");
            md.breaks = true;
            md.content = text;
            ziel.replaceChildren(md);
          } else {
            ziel.innerHTML = miniMarkdown(text);
          }
        });
      }
    }
  }

  class HausanalyseKarteEditor extends HTMLElement {
    setConfig(config) {
      this._cfg = { ...config };
      this._zeichnen();
    }

    set hass(hass) {
      this._hass = hass;
      if (this._form) this._form.hass = hass;
    }

    _zeichnen() {
      if (!this._form) {
        this._form = document.createElement("ha-form");
        this._form.computeLabel = (s) => ({
          titel: "Titel",
          bereiche: "Nur diese Bereiche (leer = alle)",
          nur_auffaellig: "Nur Bereiche mit Hinweisen zeigen",
          verlauf: "Verlauf der Befunde anzeigen",
          messung: "Heizkörper-Messung anzeigen",
          nur_messung: "Nur die Heizkörper-Messung zeigen",
          nur_messtemperatur: "Nur die Mess-Solltemperatur zeigen (Kachel mit Erklärung hinter „?“)",
          rueckfragen: "Rückfragen an Claude oben anzeigen",
        })[s.name] || s.name;
        this._form.addEventListener("value-changed", (ev) => {
          this._cfg = { ...this._cfg, ...ev.detail.value };
          this.dispatchEvent(new CustomEvent("config-changed", { detail: { config: this._cfg }, bubbles: true, composed: true }));
        });
        this.appendChild(this._form);
      }
      this._form.schema = [
        { name: "titel", selector: { text: {} } },
        {
          name: "bereiche",
          selector: {
            select: {
              multiple: true,
              options: [
                { value: "waermepumpe", label: "Wärmepumpe" },
                { value: "heizung", label: "Räume & Heizkörper" },
                { value: "strom", label: "Strom & Verbrauch" },
                { value: "pv", label: "PV & Akku" },
                { value: "mobilitaet", label: "Wallbox & E-Auto" },
                { value: "geraete", label: "Haushaltsgeräte" },
                { value: "licht", label: "Licht" },
                { value: "fenster", label: "Fenster & Lüften" },
                { value: "messwerte", label: "Messwerte & Sensoren" },
                { value: "messung", label: "Heizkörper-Messung" },
              ],
            },
          },
        },
        { name: "nur_auffaellig", selector: { boolean: {} } },
        { name: "verlauf", selector: { boolean: {} } },
        { name: "messung", selector: { boolean: {} } },
        { name: "nur_messung", selector: { boolean: {} } },
        { name: "nur_messtemperatur", selector: { boolean: {} } },
        { name: "rueckfragen", selector: { boolean: {} } },
      ];
      this._form.data = this._cfg;
      if (this._hass) this._form.hass = this._hass;
    }
  }

  if (!customElements.get(TYP)) customElements.define(TYP, HausanalyseKarte);
  if (!customElements.get(`${TYP}-editor`)) customElements.define(`${TYP}-editor`, HausanalyseKarteEditor);
  window.customCards = window.customCards || [];
  if (!window.customCards.some((c) => c.type === TYP)) {
    window.customCards.push({
      type: TYP,
      name: "peBs Hausanalyse",
      description: "Status, Befunde mit Kosten, Begründung und Tipp, Kennzahlen, Verlauf, Rückfragen an Claude und die geführte Heizkörper-Messung der peBs Hausanalyse Live.",
      preview: false,
      documentationURL: "https://github.com/bryce2071/peBs-hausanalyse-live-ha",
    });
  }
  globalThis.hausanalyseKarte = {
    ordnen, miniMarkdown, esc, RANG, verlaufGruppen, zeitraumText, antwortText, zahlDe, stufe, messtempHilfe, ausblendenFrage,
    bezugKey, befundBereich, istNeu, wannOptionen, zeitText, HausanalyseKarte,
  };
  console.info(`%c HAUSANALYSE-KARTE %c ${VERSION} `, "color:#fff;background:#43a047", "color:#43a047");
})();
